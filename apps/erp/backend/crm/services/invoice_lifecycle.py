"""Invoice DRAFT lifecycle (Wave C — ERP draft→posted split).

An invoice is born a DRAFT (see ``billing.generate_invoice_from_contract``). These services take it
through its lifecycle: edit while DRAFT (due_date / notes), explicitly ISSUE (renders the PDF,
notifies the buyer), or CANCEL (never once paid). Split out of ``billing.py`` to keep that file
under the 500-line cap; the numbering / PDF-render helpers still live there and are imported here.
"""

from datetime import date
from typing import Optional, Tuple

from django.db import transaction

from notifications.services import spa_link
from notifications.text_format import deal_ref

from ..constants import InvoiceStatusCode
from ..models import ActivityLog
from .billing import _istatus


def _notify_invoice_issued_to_buyer(invoice) -> None:
    """Alert the BUYER team that the invoice is now issued (payable). FK→deal so the deep-link
    derives from it, matching the platform's notification convention."""
    from .deal_notifications import buyer_team_user_ids, notify_deal_users

    deal = invoice.deal
    notify_deal_users(
        buyer_team_user_ids(deal),
        deal=deal,
        title="Счёт выставлен",
        message=f"По сделке {deal_ref(deal)} выставлен счёт {invoice.number} к оплате",
        event_code="invoice.issued",
        event_params={"deal_id": deal.pk, "number": invoice.number},
        # Точная ссылка вместо реестра: раньше человек попадал в общий список счетов и искал
        # там тот, о котором его известили.
        link=spa_link("invoices", invoice.id),
        type_code="INFO",
    )


def notify_seller_invoice_draft(invoice) -> None:
    """Alert the back-office team that an invoice DRAFT was auto-created on deal win — they must
    review it and explicitly issue it (владелец не теряет контроль; ERP canon). FK→deal."""
    from .deal_notifications import notify_deal_users
    from .deal_recipients import deal_event_recipients

    deal = invoice.deal
    # Счёт выставляет тот, у кого `finance.invoice` (бухгалтер), и ответственный сделки; не все продавцы (СОТР-1)
    recipients = deal_event_recipients(deal, "finance.invoice", event="invoice.draft_created")
    notify_deal_users(
        recipients,
        deal=deal,
        title="Счёт создан черновиком",
        message=f"По сделке {deal_ref(deal)} создан счёт {invoice.number} — проверьте и выставьте",
        event_code="invoice.draft_created",
        event_params={"deal_id": deal.pk, "number": invoice.number},
        link=spa_link("invoices", invoice.id),
        type_code="INFO",
    )


def _assert_seller_may_act_on_invoice(invoice, user) -> Optional[str]:
    """Shared seller-side gate for invoice lifecycle actions (issue / cancel): viewer-block,
    own-company staff. Returns an error code or None."""
    from accounts.services import is_seller

    if not (getattr(user, "is_superuser", False) or is_seller(user)):
        return "MEMBER_REQUIRED_FOR_ACTION"
    return None


@transaction.atomic
def _seller_and_bank_details(invoice):
    """Продавец счёта и его платёжные реквизиты строкой — то же, что печатает документ.

    Единственный источник (Rule 8): собираем из компании-продавца счёта, чтобы гейт выпуска
    и печатный блок не разошлись — иначе гейт пропустит счёт, на котором реквизитов нет.
    Возвращает ``(seller_or_None, "р/с: …, МФО: …")``.
    """
    from .billing import _invoice_seller_company

    seller = _invoice_seller_company(invoice)
    if seller is None:
        return None, ""
    currency = getattr(getattr(invoice, "currency", None), "code", None)
    return seller, _bank_details_line(seller, currency)


def _bank_details_line(company, currency_code=None) -> str:
    """Платёжные реквизиты строкой: основной счёт валюты счёта, без него — основной в сумах; пусто — платить не по чему
    (решение владельца 2026-11-11: счета компании — список)."""
    from accounts.services.bank_accounts import bank_details_text

    return bank_details_text(company, currency_code)


def seller_identity_ready(company) -> bool:
    """ИНН и юридический адрес продавца есть — то, что печатает счёт (`rt_documents._parties`: профиль бланка или
    карточка компании). Без них счёт выходит без реквизитов продавца (СЦ-3)."""
    from accounts.models import CompanyDocumentProfile

    row = CompanyDocumentProfile.objects.filter(company=company).only("inn", "legal_address").first()
    inn = (getattr(company, "inn", "") or (row.inn if row else "") or "").strip()
    address = (getattr(company, "legal_address", "") or (row.legal_address if row else "") or "").strip()
    return bool(inn and address)


#: Коды недостающих реквизитов продавца (ответ `SELLER_BANK_DETAILS_REQUIRED`, поле `missing`): порядок — как на странице
#: «Реквизиты и бланк». Клиенты ERP показывают их своими словами; новый код — только вместе с ними.
MISSING_REQUISITE_CODES = ("inn", "legal_address", "bank_account")


def seller_missing_requisites(company, currency_code=None) -> list[str]:
    """Чего не хватает своей компании, чтобы счёт можно было выставить (тот же расчёт, что гейт выпуска, но по пунктам)."""
    from accounts.models import CompanyDocumentProfile

    row = CompanyDocumentProfile.objects.filter(company=company).only("inn", "legal_address").first()
    inn = (getattr(company, "inn", "") or (row.inn if row else "") or "").strip()
    address = (getattr(company, "legal_address", "") or (row.legal_address if row else "") or "").strip()
    missing = []
    if not inn:
        missing.append("inn")
    if not address:
        missing.append("legal_address")
    if not _bank_details_line(company, currency_code):
        missing.append("bank_account")
    return missing


def invoice_missing_requisites(invoice) -> list[str]:
    """Недостающие реквизиты продавца счёта; продавец не выводится — пусто (гейт такой счёт не трогает)."""
    from .billing import _invoice_seller_company

    seller = _invoice_seller_company(invoice)
    if seller is None:
        return []
    return seller_missing_requisites(seller, getattr(getattr(invoice, "currency", None), "code", None))


def own_company_missing_requisites() -> list[str]:
    """Недостающие реквизиты своей компании (продавца каждой сделки); своей компании нет — пусто."""
    from accounts.models import Company
    from accounts.services.own_company_setup import own_company_id_or_none

    company_id = own_company_id_or_none()
    company = Company.objects.filter(pk=company_id).first() if company_id else None
    return seller_missing_requisites(company) if company is not None else []


def invoice_bank_details_ready(invoice) -> bool:
    """Гейт выпуска (`SELLER_BANK_DETAILS_REQUIRED`) этот счёт пропустит: реквизиты продавца есть.

    Подсказка до клика (O3, D26G-6) — тот же расчёт, что гейт, иначе они разойдутся. Выставленный
    счёт (реквизиты заморожены или он выпущен раньше) и счёт без продавца гейт не трогает — `True`.
    """
    if invoice.frozen_bank_details or invoice.status_code != InvoiceStatusCode.DRAFT:
        return True
    seller, details = _seller_and_bank_details(invoice)
    return seller is None or (bool(details) and seller_identity_ready(seller))


def own_company_bank_details_ready() -> bool:
    """У своей компании есть реквизиты для счетов (р/с или МФО — как требует гейт выпуска).

    Признак для «Первого запуска» и вкладки «К выставлению» (D26G-6): продавец каждой сделки —
    своя компания (`_invoice_seller_company`), поэтому её реквизиты и решают, выставится ли счёт.
    Своей компании ещё нет — предупреждать не о чем (шаг «Ваша компания» мастера), `True`.
    """
    from accounts.models import Company
    from accounts.services.own_company_setup import own_company_id_or_none

    company_id = own_company_id_or_none()
    company = Company.objects.filter(pk=company_id).first() if company_id else None
    return company is None or (bool(_bank_details_line(company)) and seller_identity_ready(company))


@transaction.atomic
def issue_invoice(invoice, user) -> Tuple[Optional[object], Optional[str]]:
    """Issue a DRAFT invoice → ISSUED: stamps the issue date, renders the PDF off-thread and
    notifies the buyer. Seller-side action; only DRAFT invoices can be issued."""
    from datetime import timedelta

    from django.utils import timezone

    from .billing import invoice_due_days

    if gate_err := _assert_seller_may_act_on_invoice(invoice, user):
        return None, gate_err
    if invoice.status_code != InvoiceStatusCode.DRAFT:
        return None, "INVOICE_ALREADY_ISSUED"

    # O3 (18-08): счёт без расчётного счёта неоплатен — печатать его молча нельзя. Паттерн
    # Odoo RedirectWarning («Go to the Bank Settings…»): не тихий PDF, а внятная ошибка со
    # ссылкой в настройки. Гейт стоит ИМЕННО на выпуске счёта (как переход draft → open у
    # HubSpot: «all of the details needed to be sent to the buyer»), КП и договор он не трогает.
    seller, bank_details = _seller_and_bank_details(invoice)
    # СЦ-3: и ИНН с юридическим адресом — без них счёт печатается без реквизитов продавца.
    if seller is not None and not (bank_details and seller_identity_ready(seller)):
        # Гейт бьёт ТОЛЬКО когда продавец известен, а реквизиты у него пусты — тогда их и
        # правда некому заполнить, кроме него. Счёт, у которого продавец вообще не выводится
        # (старые/ручные данные), этот гейт не трогает: там другая проблема, документ и так
        # печатает «—» вместо ИНН, и запрет выпуска её не решает.
        return None, "SELLER_BANK_DETAILS_REQUIRED"

    from integration.services import document_events, events

    was_issued = document_events.document_was_issued("invoice", invoice)  # снимок до смены статуса (document.created)
    invoice.status = _istatus(InvoiceStatusCode.ISSUED)
    invoice.issued_at = timezone.localdate()
    updated = ["status", "issued_at", "updated_at"]
    # E3: заморозить редакцию шаблона, действующую в момент выставления, — дальнейшие правки
    # шаблона не должны переписывать уже выставленный счёт.
    from .billing import _invoice_seller_company
    from .document_blocks import frozen_body_for

    invoice.frozen_template_body = frozen_body_for(_invoice_seller_company(invoice), "INVOICE")
    updated.append("frozen_template_body")
    # Снимок реквизитов (Odoo «Recipient Bank» — свойство документа): клиент платит по тому,
    # что напечатано, и смена банка задним числом не переписывает выставленный счёт.
    invoice.frozen_bank_details = bank_details
    updated.append("frozen_bank_details")
    # Срок оплаты отсчитывается от ВЫСТАВЛЕНИЯ, а не от создания черновика: черновик может
    # пролежать неделю, и покупатель получал бы счёт с уже наполовину истёкшим сроком (G1).
    # Дату, выставленную продавцом вручную, не трогаем — это условие конкретного договора.
    if not invoice.due_date_is_manual:
        invoice.due_date = invoice.issued_at + timedelta(days=invoice_due_days(invoice))
        updated.append("due_date")
    invoice.save(update_fields=updated)
    # События шины (rt_bus) — в транзакции выставления: сбой публикации откатывает выставление счёта.
    events.publish_invoice_event("invoice.issued", invoice)
    document_events.publish_document_issued("invoice", invoice, was_issued=was_issued)

    # Render off the request thread, after commit (F1.6 — avoids orphan PDFs on rollback).
    from ..tasks import render_document_pdf

    invoice_id = invoice.id
    transaction.on_commit(lambda: render_document_pdf.delay("invoice", invoice_id))
    ActivityLog.objects.create(
        action="Счёт выставлен",
        detail=f"Счёт {invoice.number} по сделке #{invoice.deal_id}",
        event_code="invoice.issued",
        event_params={"number": invoice.number, "deal_id": invoice.deal_id},
        user=user,
        level="INFO",
        deal=invoice.deal,
        company_id=invoice.deal.company_id,
    )
    # OUTBOX: выставление — состояние документа; письмо, ссылка в мессенджер и уведомление Кабинета контрагенту уходят
    # только через окно «Отправка» (`outbox.send_invoice`). Внутреннее уведомление покупающей команде — не контрагенту.
    _notify_invoice_issued_to_buyer(invoice)
    return invoice, None


def last_letter_on(kind: str, doc, first: Optional[date]) -> Optional[date]:
    """Дата последнего письма с документом: повторная отправка после `first` видна в карточке, а не только первая."""
    from django.utils import timezone
    from portal.models_doclink import DocumentLink

    newest = (
        DocumentLink.objects.filter(**{kind: doc}, email_log__isnull=False, revoked_at__isnull=True)
        .order_by("-created_at")
        .values_list("created_at", flat=True)
        .first()
    )
    later = timezone.localtime(newest).date() if newest else None
    return max(filter(None, (first, later)), default=None)


def client_sending(invoice) -> Tuple[bool, Optional[date]]:
    """Передан ли счёт клиенту и когда (последнее письмо): `(False, None)` — нет; дата `None` — передан, но точная дата
    не записана.

    Дата настоящей отправки видна в истории: первый снимок строки с признаком сделан в тот же день. Перенос finance/0009
    записал в признак дату выставления (или срок) с выключенными триггерами — такой снимок появляется позже, чем дата.
    """
    from django.utils import timezone

    sent_on = invoice.sent_to_client_at
    if sent_on is None:
        return False, None
    first = (
        invoice.events.filter(pgh_label="invoice.snapshot", sent_to_client_at__isnull=False).order_by("pgh_id").first()
    )
    exact = first is not None and timezone.localtime(first.pgh_created_at).date() == sent_on
    return True, last_letter_on("invoice", invoice, sent_on if exact else None)


def _locked_invoice(invoice):
    """Строка счёта под замком транзакции и перечитанная: две отправки с одной подписи идут по очереди, и вторая видит
    счёт уже после первой. Без `select_related`: после ожидания замка соединённые строки остались бы прежними."""
    return type(invoice).objects.select_for_update().get(pk=invoice.pk)


@transaction.atomic
def issue_invoice_from_window(invoice, user, token) -> Tuple[Optional[object], Optional[str]]:
    """«Выставить» с подписью окна «Отправка» или без неё («Только выставить»): проверка подписи, выставление и отправка
    под одним замком — два нажатия идут по очереди. Отказ окна (`SEND_*`) ничего не выставляет."""
    from . import outbox

    invoice = _locked_invoice(invoice)
    if token is not None:
        if refusal := outbox.confirmed("invoice", invoice, token):
            return None, refusal
        if outbox.reaches_nobody("invoice", invoice):
            return None, outbox.NO_RECIPIENTS
    issued, error = issue_invoice(invoice, user)
    if error or token is None:
        return issued, error
    return send_invoice(issued, user, token, confirmed=True)


@transaction.atomic
def send_invoice(invoice, user, token, *, confirmed: bool = False) -> Tuple[Optional[object], Optional[str]]:
    """Отправить выставленный счёт контрагенту: только с подтверждением окна «Отправка» (`token`).

    `confirmed=True` — токен уже проверен тем же запросом до выставления (выставление само меняет версию счёта)."""
    from . import outbox
    from .deal_emails import email_invoice_issued

    if gate_err := _assert_seller_may_act_on_invoice(invoice, user):
        return None, gate_err
    invoice = _locked_invoice(invoice)
    if invoice.status_code in {InvoiceStatusCode.DRAFT, InvoiceStatusCode.CANCELLED}:
        return None, outbox.NOT_SENDABLE
    if not confirmed and (refusal := outbox.confirmed("invoice", invoice, token)):
        return None, refusal
    # некому: признак «передан клиенту» без единого получателя был бы неправдой
    if outbox.reaches_nobody("invoice", invoice):
        return None, outbox.NO_RECIPIENTS
    from django.utils import timezone
    from integration.services import document_events
    from portal.services import notice_sources

    # Клиент видит счёт с этой минуты: признак ставит только отправка через окно (выставление его не ставит).
    was_visible = document_events.document_was_issued("invoice", invoice)
    if invoice.sent_to_client_at is None:
        invoice.sent_to_client_at = timezone.localdate()
    # `updated_at` входит в подпись окна: после любой отправки, и повторной тоже, прежняя подпись не действует
    invoice.save(update_fields=["sent_to_client_at", "updated_at"])
    document_events.publish_document_issued("invoice", invoice, was_issued=was_visible)
    with outbox.permit("invoice", invoice.pk):
        email_invoice_issued(invoice)
    notice_sources.invoice_issued(invoice, bot_reaches=False)
    return invoice, None


def _may_bill(invoice, user) -> bool:
    """Seller side with `finance.invoice` — the gate of `issue`, `send` and `cancel` (view action rights)."""
    from .contract_flow import may

    return not _assert_seller_may_act_on_invoice(invoice, user) and may(user, "finance.invoice")


def can_issue_invoice(invoice, user) -> bool:
    """WAY-TAILS-1: «Выставить счёт» for this viewer — a draft and the right of the action."""
    return invoice.status_code == InvoiceStatusCode.DRAFT and _may_bill(invoice, user)


def can_send_invoice(invoice, user) -> bool:
    """WAY-TAILS-1: «Отправить клиенту» for this viewer — the same statuses as `send_invoice` and the right of the action."""
    closed = {InvoiceStatusCode.DRAFT, InvoiceStatusCode.CANCELLED}
    return invoice.status_code not in closed and _may_bill(invoice, user)


def can_cancel_invoice(invoice, user) -> bool:
    """DOC-CANCEL: «Отменить» в карточке проекта — те же условия, что у `cancel_invoice` и у вьюхи (без записи): своя
    сторона, право `finance.invoice`, не отменён, денег по счёту нет."""
    from decimal import Decimal as D

    from .contract_flow import may

    if _assert_seller_may_act_on_invoice(invoice, user) or not may(user, "finance.invoice"):
        return False
    if invoice.status_code in {InvoiceStatusCode.CANCELLED, InvoiceStatusCode.PAID, InvoiceStatusCode.PARTIAL}:
        return False
    return (invoice.amount_paid or D("0")) == 0


@transaction.atomic
def cancel_invoice(invoice, user, reason: Optional[str] = None) -> Tuple[Optional[object], Optional[str]]:
    """Cancel an invoice → CANCELLED. Seller-side. A paid / partially-paid invoice can NOT be
    cancelled (money already moved). Drops any cached PDF so a stale copy can't be downloaded.

    DOC-CANCEL: `reason` — причина для журнала проекта. `None` — внутренний вызов без человека; строка обязана быть
    непустой (иначе `REASON_REQUIRED`): сотрудник отменяет счёт только с причиной (вьюха всегда передаёт строку)."""
    from decimal import Decimal as D

    clean_reason = (reason or "").strip()
    if reason is not None and not clean_reason:
        return None, "REASON_REQUIRED"
    if gate_err := _assert_seller_may_act_on_invoice(invoice, user):
        return None, gate_err
    if invoice.status_code == InvoiceStatusCode.CANCELLED:
        return None, "INVOICE_ALREADY_CANCELLED"
    if (invoice.amount_paid or D("0")) > 0 or invoice.status_code in {
        InvoiceStatusCode.PAID,
        InvoiceStatusCode.PARTIAL,
    }:
        return None, "INVOICE_CANNOT_CANCEL_PAID"

    was_issued = invoice.status_code != InvoiceStatusCode.DRAFT
    invoice.status = _istatus(InvoiceStatusCode.CANCELLED)
    if invoice.pdf_file:
        invoice.pdf_file.delete(save=False)
    invoice.save(update_fields=["status", "pdf_file", "updated_at"])
    # Подписанный счёт имеет код проверки (QR на PDF у клиента): отменённый не должен оставаться «Действует».
    from .document_verification import revoke_document_verification

    revoke_document_verification(invoice, "Счёт отменён")
    # «Документы» keep a projection of issued invoices (EDS): without the event it says «Выставлен» for ever.
    # A draft was never announced, so there is nothing to take back.
    if was_issued:
        from integration.services import events

        events.publish_invoice_event("invoice.cancelled", invoice, actor=events.build_actor(user) if user else None)
    ActivityLog.objects.create(
        action="Счёт отменён",
        detail=f"Счёт {invoice.number} по сделке #{invoice.deal_id}" + (f": {clean_reason}" if clean_reason else ""),
        event_code="invoice.cancelled",
        event_params={"number": invoice.number, "deal_id": invoice.deal_id, "reason": clean_reason},
        reason=clean_reason,
        user=user,
        level="WARNING",
        deal=invoice.deal,
        company_id=invoice.deal.company_id,
    )
    # Отмена последнего неоплаченного счёта может сделать проект выполненным (акт подписан, остальное оплачено).
    from .projects import log_project_done_once

    log_project_done_once(invoice.deal, user)
    return invoice, None


@transaction.atomic
def update_invoice_draft(invoice, user, *, due_date=None, notes=None) -> Tuple[Optional[object], Optional[str]]:
    """Edit a DRAFT invoice's due_date / notes. Amounts are NEVER hand-edited — they mirror the
    contract/КП (Rule 1). Only DRAFT invoices are editable; ISSUED+ are immutable (trust).

    Seller-side only: the same gate as issue/cancel (own-company staff).
    Closes the hole where the buyer (both sides land in the invoice queryset) or a platform-admin
    viewer could rewrite another seller's draft due_date / notes."""
    if gate_err := _assert_seller_may_act_on_invoice(invoice, user):
        return None, gate_err
    if invoice.status_code != InvoiceStatusCode.DRAFT:
        return None, "INVOICE_NOT_EDITABLE"

    update_fields = ["updated_at"]
    if due_date is not None:
        invoice.due_date = due_date
        # Явно заданный продавцом срок — условие конкретного договора; помечаем, чтобы
        # выставление счёта его не пересчитало (см. issue_invoice).
        invoice.due_date_is_manual = True
        update_fields += ["due_date", "due_date_is_manual"]
    if notes is not None:
        invoice.notes = notes
        update_fields.append("notes")
    invoice.save(update_fields=update_fields)
    return invoice, None

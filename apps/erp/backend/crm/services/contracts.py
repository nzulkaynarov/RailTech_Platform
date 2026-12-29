from typing import Optional, Tuple
from urllib.parse import quote as url_quote

from django.db import transaction

from accounts.models import CustomUser
from core.audit import log_admin_action
from core.currency import BASE_CURRENCY
from crm.services.pdf_storage import save_rendered_pdf
from notifications.text_format import deal_ref

from ..constants import ContractStatusCode, QuoteStatusCode
from ..models import ActivityLog, Quote
from .contract_flow import publish_current_status
from .documents.contract_sheet import freeze_on_issue

# ──────────────────────────────────────────────────────────────────────────
# Contracts
# ──────────────────────────────────────────────────────────────────────────


def _next_contract_number(seller_company=None) -> str:
    # Race-safe per-(company, year) counter (was count()+1 → duplicate-number 500 under
    # load). Carries the seller company so the contract gets THEIR prefix + counter.
    from .numbering import next_document_number

    return next_document_number("CT", company=seller_company)


def _cstatus(code: str):
    """Resolve a ContractStatus lookup row by code (F5.4 — status is a FK now).
    Raises if the code isn't seeded, surfacing a missing migration loudly (IRON RULE 1)."""
    from ..models import ContractStatus

    return ContractStatus.objects.get(code=code)


@transaction.atomic
def _initial_contract_wordings(seller_company) -> dict:
    """Снапшот формулировок договора на момент создания (E4)."""
    from accounts.models import CompanyDocumentProfile

    from ..document_wording import resolve_wording

    # Сырой ряд профиля (не брендовый резолвер _seller_document_profile — тот возвращает None
    # без legal_name/лого, а формулировки D1 живут в профиле независимо от брендинга).
    profile = CompanyDocumentProfile.objects.filter(company=seller_company).first() if seller_company else None
    fields = ("contract_acceptance_text", "contract_liability_text", "contract_extra_terms_text")
    return {field: resolve_wording(profile, field) for field in fields}


# Тот же контракт нумератора, что и у акта: блокировка счётчика живёт до коммита вызывающего.
# Путь «клиент принял КП на публичной странице» работал только потому, что его вызывающий уже
# был атомарным; прямое создание договора из КП падало бы 500.
class _TemplateVariablesUnfilled(Exception):
    """Внутренний сигнал: в договоре по шаблону остались незаполненные места — транзакция откатывается."""

    def __init__(self, missing):
        super().__init__(",".join(missing))
        self.missing = missing


def generate_contract_from_quote(
    quote_id: int,
    actor: Optional[CustomUser] = None,
    notes: str = "",
    send_to_client: bool = True,
    template_id: Optional[int] = None,
) -> Tuple[Optional["Contract"], Optional[str]]:  # noqa: F821
    """Договор из принятого КП по утверждённому шаблону (ДОК-10), см. `_generate_contract_from_quote`.

    Документ с незаполненным местом шаблона не регистрируется: номер не расходуется, договора нет, в журнале сделки —
    запись с перечнем мест (`CONTRACT_TEMPLATE_UNFILLED`)."""
    try:
        return _generate_contract_from_quote(quote_id, actor, notes, send_to_client, template_id)
    except _TemplateVariablesUnfilled as exc:
        quote = Quote.objects.select_related("deal").get(pk=quote_id)
        ActivityLog.objects.create(
            action="Договор не собран: не заполнены места шаблона",
            detail=", ".join(exc.missing),
            event_code="contract.template_unfilled",
            event_params={"deal_id": quote.deal_id, "missing": exc.missing},
            user=actor,
            level="WARNING",
            deal=quote.deal,
            company_id=quote.deal.company_id,
        )
        return None, "CONTRACT_TEMPLATE_UNFILLED"


@transaction.atomic
def _generate_contract_from_quote(
    quote_id: int,
    actor: Optional[CustomUser],
    notes: str,
    send_to_client: bool,
    template_id: Optional[int],
) -> Tuple[Optional["Contract"], Optional[str]]:  # noqa: F821
    """Create a Contract tied to an approved Quote, render its PDF.

    `send_to_client=False` (D2-5, Платформа) оставляет проект в `DRAFT`: клиенту он не виден и не уведомляется, на согласование
    его отправляет бухгалтер действием `send_to_client` (`crm/services/contract_flow.py`). По умолчанию — прежнее
    поведение: договор сразу `PENDING_CLIENT` (так он рождается и после акцепта КП клиентом)."""
    from accounts.services import is_seller

    from ..models import Contract

    # Generating the contract (from the approved КП) is a seller-side action — own-company staff
    # (superuser/internal actor=None bypass).
    if actor is not None and not (getattr(actor, "is_superuser", False) or is_seller(actor)):
        return None, "MEMBER_REQUIRED_FOR_ACTION"
    # Строка КП под блокировкой: два параллельных «сформировать проект» не создадут два договора (D2-5).
    quote = (
        Quote.objects.select_for_update(of=("self",))
        .select_related("deal__company", "status", "quote_currency")
        .get(pk=quote_id)
    )

    # A7 волны 18a: договор — только из ПРИНЯТОГО КП (клиент в кабинете или сотрудник по подтверждению клиента). Из
    # отправленного (SENT) прежде пускало: договор без следа «кто принял», КП истекало, «Подписан» не закрывал сделку.
    if not quote.status or quote.status.code != QuoteStatusCode.APPROVED:
        return None, "CONTRACT_NEEDS_APPROVAL"

    # Reuse existing draft contract if present
    contract = (
        Contract.objects.filter(deal=quote.deal, quote=quote)
        .exclude(
            status__code__in=[ContractStatusCode.CANCELLED],
        )
        .order_by("-created_at")
        .first()
    )

    created = not contract
    if not contract:
        # Seller company = the КП author's owning company → its prefix + per-company counter.
        from .contract_templates import pick_template, seller_of_quote
        from .document_blocks import frozen_body_for
        from .quotes import _quote_seller_company

        seller_company = _quote_seller_company(quote)
        # ДОК-10: только утверждённые шаблоны вида контрагента; нет ни одного — прежний путь (переходный режим).
        chosen, pick_error = pick_template(seller_of_quote(quote), quote.deal.company, template_id)
        if pick_error:
            return None, pick_error
        contract = Contract(
            template=chosen,
            template_edition=chosen.edition if chosen else None,
            # E3: договор сразу уходит клиенту на подпись — редакция шаблона замораживается
            # при создании; правка шаблона после не переписывает отправленный документ.
            frozen_template_body=chosen.body_html if chosen else frozen_body_for(seller_company, "CONTRACT"),
            # E4: формулировки фиксируются на договоре при создании (резолв D1: профиль ->
            # платформа). Дальше менеджер меняет их ВЫБОРОМ согласованного варианта, а
            # перерендер после подписи печатает зафиксированный текст, не живой профиль.
            wording_selections=_initial_contract_wordings(seller_company),
            deal=quote.deal,
            quote=quote,
            number=_next_contract_number(seller_company),
            status=_cstatus(ContractStatusCode.DRAFT),
            total_amount=quote.total_incl_vat,
            # B1: total_amount mirrors quote.total_incl_vat, which the engine computes and stores in
            # the PRESENTATION currency (Quote.quote_currency, UZS by business rule) — NOT in the
            # per-line COST currency (frozen_currency, often USD/EUR on imported equipment). The old
            # first-billable-line probe made the contract PDF print a UZS amount labelled "USD".
            # Nullable by design: the template falls back to UZS, the engine's canonical currency.
            currency=quote.quote_currency,
            created_by=actor,
            notes=notes,
        )
        contract.save()
        if chosen is not None:
            from .contract_templates import unfilled_variables

            missing = unfilled_variables(contract, contract.frozen_template_body)
            if missing:
                raise _TemplateVariablesUnfilled(missing)

    # F5.4: status is a FK lookup now. F1.6: render the PDF AFTER commit, off the
    # request thread — rendering inside this atomic block wrote the file to storage
    # even when a later step rolled the transaction back, orphaning it. on_commit
    # fires only on success; the download endpoint renders lazily if this races behind.
    from integration.services import document_events

    was_draft = contract.status_code == ContractStatusCode.DRAFT
    # ДОК-10 + Х-1: «сразу у клиента» — только если единая проверка `send_blocker` ничего не находит. У нового договора
    # по шаблону она сверяется с правилами компании (авто-отправка, наша подпись, отступления) — отправит `try_auto_send`;
    # у договора вне шаблона визов ещё нет — он остаётся проектом, менеджер видит причину и отправляет договор клиенту
    # после виз (`send-to-client`).
    from_template = contract.template_id is not None
    # OUTBOX: клиенту договор уходит только через окно «Отправка» (`send-to-client` с подтверждением), `send_to_client`
    # здесь сохранён для совместимости вызовов и ничего не отправляет.
    send_now = False
    if send_now and was_draft:
        from .contract_flow import send_blocker

        send_now = send_blocker(contract) is None
    with document_events.watch_document_issue("contract", contract):  # document.created на выпуске (шина rt_bus)
        if was_draft and send_now:
            contract.status = _cstatus(ContractStatusCode.PENDING_CLIENT)
            freeze_on_issue(contract)  # it goes out at once
        contract.save(update_fields=["status", "updated_at"])

    from ..tasks import render_document_pdf

    contract_id = contract.id
    transaction.on_commit(lambda: render_document_pdf.delay("contract", contract_id))

    ActivityLog.objects.create(
        action="Создан договор",
        detail=f"Договор {contract.number} по сделке #{quote.deal_id}",
        event_code="contract.created",
        event_params={"number": contract.number, "deal_id": quote.deal_id},
        user=actor,
        level="INFO",
        deal=quote.deal,
        company_id=quote.deal.company_id,
    )
    if created or (was_draft and send_now):
        publish_current_status(contract, actor)  # `contract.status_changed` — проекция реестра EDS (D2-5)
    # P1: a created contract must not be silent — tell BOTH parties it awaits signature
    # (previously generate set PENDING_CLIENT and nobody was notified → dead-end after accept).
    if send_now:
        _notify_contract_pending(contract)
    elif from_template and created and send_to_client:
        from .contract_templates import try_auto_send

        if try_auto_send(contract):
            contract.refresh_from_db()
    return contract, None


def _notify_contract_pending(contract) -> None:
    """Notify both parties that a contract is awaiting signature (PENDING_CLIENT).

    OUTBOX: только под разрешением окна «Отправка» (`outbox.permit`, выдаёт `contract_flow.apply_transition` после
    подтверждения человеком); без него контрагенту ничего не уходит."""
    from . import outbox

    if not outbox.permitted("contract", contract.pk):
        return
    from notifications.models import Notification, NotificationType
    from notifications.services import push_notification_ws

    info = NotificationType.objects.filter(code="INFO").first()
    # N2: the contract needs BOTH signatures (client + seller), so at PENDING_CLIENT each party's
    # OWN signature is what's outstanding — say «требуется ВАША подпись» per recipient instead of
    # the ambiguous «требуется подпись сторон» (which left neither side knowing who has to act).
    deal_name = contract.deal.title or deal_ref(contract.deal)
    # SIGN-NEXT-1: a side that has already signed is never asked to sign (the director signs before the contract is sent).
    from .contract_flow import signed_by_us

    seller = None if signed_by_us(contract) else _contract_seller_recipient(contract)
    for recipient in {contract.deal.client, seller}:
        if recipient is None:
            continue
        notif = Notification.objects.create(
            user=recipient,
            type=info,
            title="Требуется ваша подпись",
            message=f"Договор {contract.number} по сделке «{deal_name}» готов — требуется ваша подпись.",
            link="/crm/deals",
            deal=contract.deal,
            event_code="contract.signature_required",
            event_params={"number": contract.number, "deal_ref": deal_name},
        )
        push_notification_ws(notif)
    # ДК-3: клиенту — письмо с PDF и личной ссылкой в Кабинет, как у КП. Договор по утверждённому шаблону без отступления
    # уходит сам после принятия КП (`try_auto_send` → `send_blocker`), остальные — после виз; здесь — единственная точка
    # отправки договора клиенту: сюда приходят оба пути.
    from .document_letters import email_document

    email_document("contract", contract)
    from portal.services import notice_sources

    notice_sources.contract_sent(contract)


#: How long the signing view of a contract is kept; the window asks again and it is built anew.
SIGNING_PDF_TTL = 60 * 60


def signing_pdf_key(contract) -> str:
    """One view per edition: any change of the contract gives another key."""
    from .signing_outbound import fingerprint

    stamp = contract.updated_at.isoformat() if contract.updated_at else ""
    return f"signing-pdf:contract:{contract.pk}:{fingerprint('contract', contract)}:{stamp}"


def render_signing_pdf(contract) -> None:
    """SIGN-NEXT-1: the document as it will be signed (number and date, no «ПРОЕКТ») for the visa and signature window.
    The stored `pdf_file` stays the draft until the signature."""
    from django.core.cache import cache

    key = signing_pdf_key(contract)
    _render_contract_pdf(contract, store=lambda _name, content: cache.set(key, content.read(), SIGNING_PDF_TTL))


def _render_contract_pdf(contract, *, store=None) -> None:
    """`store` set: the signing view, handed to the caller instead of the stored file (a numbered contract is no longer
    a project there)."""
    from io import BytesIO

    from django.core.files.base import ContentFile
    from django.template.loader import render_to_string
    from weasyprint import HTML

    # Supplier party = the company that OWNS the КП (authoritative — from the quote, not
    # a preparer's primary membership which can be missing/wrong), plus its branded
    # document profile (shared document_brand_context, mirroring the КП PDF). NEVER a hardcoded
    # platform identity: a contract is a legal document and must name the real counterparty.
    from ..document_wording import document_wording_context
    from .documents import (
        brand_context_for_pdf,
        contract_is_draft,
        document_brand_context,
        document_totals,
        draft_context,
        remember_pdf_state,
    )
    from .documents.blank import place_line
    from .documents.contract_sheet import sheet_of
    from .quotes import _quote_seller_company

    # SIGN-1: договор в DRAFT — проект («ПРОЕКТ», без номера и даты); с отправкой клиенту — документ как прежде.
    is_draft = contract_is_draft(contract) and not (store is not None and contract.number)
    # The signing view reads as the document will be signed, so the page header says it is not signed yet.
    signing = store is not None and not is_draft

    def keep(filename: str, content: ContentFile) -> None:
        if store is not None:
            store(filename, content)
            return
        save_rendered_pdf(contract, filename, content)
        remember_pdf_state("contract", contract.pk, is_draft)

    supplier = _quote_seller_company(contract.quote)
    brand = document_brand_context(supplier)

    # D1: shared 3-line VAT bridge. A contract stores only the gross `total_amount`, so the net/VAT
    # split is derived from the КП vat_rate (document_totals) — same block as КП/инвойс/акт.
    ccy = contract.currency.code if contract.currency else BASE_CURRENCY
    totals = document_totals(
        ccy=ccy,
        vat_rate=contract.quote.vat_rate if contract.quote_id else None,
        total=contract.total_amount,
    )
    # A signed contract's specification (Приложение № 1) is the LEGALLY agreed goods: only
    # billable lines — see the comment on the code path below. Shared by both render paths.
    from .documents.projection import client_billable_lines

    items = client_billable_lines(contract.quote)
    sheet = sheet_of(contract, items, seller=brand.get("seller"), seller_profile=brand.get("seller_profile"))
    sheet_brand = {**brand, "seller": sheet.seller, "seller_profile": sheet.profile}

    # E1b: шаблон компании (или платформенный образец) — тем же механизмом, что акт. Компания
    # правит статьи договора, структурные блоки собирает сервер. Шаблона нет → путь из кода.
    # E3: договор печатает замороженную при создании редакцию; ПЭП-штампы — живые блоки.
    from .document_blocks import company_template_for, render_contract_body

    frozen_body = contract.frozen_template_body
    contract_template = None if frozen_body else company_template_for(supplier, "CONTRACT")
    from .documents import rt_documents

    if rt_documents.enabled("contract"):
        # План 2.6: договор на общем генераторе rt_docs — по шаблону компании, замороженной редакции или образцу.
        from core.seeds.documents import CONTRACT_BODY

        pdf = rt_documents.contract_pdf(
            contract,
            items,
            totals,
            brand,
            draft=is_draft,
            body_html=frozen_body or (contract_template.body_html if contract_template is not None else CONTRACT_BODY),
            template=contract.template,
            signing=signing,
        )
        keep(f"Contract_{contract.number}.pdf", ContentFile(pdf))
        return
    if frozen_body or contract_template is not None:
        html_string = render_to_string(
            "crm/contract_pdf_templated.html",
            {
                "contract": contract,
                "company": sheet.company,
                "body_html": render_contract_body(
                    contract,
                    items,
                    totals,
                    ccy,
                    contract_template,
                    seller=brand.get("seller"),
                    seller_profile=brand.get("seller_profile"),
                    body_html=frozen_body or None,
                    draft=is_draft,
                ),
                "dated_in_body": (
                    sheet.supply
                    and not sheet.legacy
                    and "doc.date" in (frozen_body or sheet.body or contract_template.body_html)
                ),
                **brand_context_for_pdf(sheet_brand),
                **draft_context(is_draft, signing=signing),
            },
        )
        buf = BytesIO()
        HTML(string=html_string).write_pdf(buf)
        keep(f"Contract_{contract.number}.pdf", ContentFile(buf.getvalue()))
        return

    html_string = render_to_string(
        "crm/contract_pdf.html",
        {
            "contract": contract,
            "deal": contract.deal,
            "company": sheet.company,
            "quote": contract.quote,
            "totals": totals,
            # A signed contract's specification (Приложение № 1) is the LEGALLY agreed goods:
            # only billable lines (non-optional ITEM). SECTION/NOTE are not payable line items and
            # optional lines were quoted outside the offer — printing them here as numbered priced
            # rows would misstate what the buyer contracted to pay. billable() = the single filter.
            "items": sheet.items,
            "legacy": sheet.legacy,
            # before CONTRACT-SHEET-1 this preamble had the city typed in
            "place": "г. Ташкент" if sheet.legacy else place_line(sheet.seller, sheet.profile),
            "delivery_terms": sheet.delivery_terms,
            "payment_terms": sheet.payment_terms,
            "ours": sheet.ours,
            "theirs": sheet.theirs,
            **brand_context_for_pdf(sheet_brand),
            **draft_context(is_draft, signing=signing),
            # Формулировки договора: компании либо платформенные (spec-documents-editable).
            **document_wording_context(sheet.profile),
        },
    )
    buf = BytesIO()
    HTML(string=html_string).write_pdf(buf)
    keep(f"Contract_{contract.number}.pdf", ContentFile(buf.getvalue()))


def viewer_can_sign_client(user, contract) -> bool:
    """Подпись договора стороной клиента изнутри ERP невозможна (FIX-13): клиентских аккаунтов нет.

    Клиент подписывает в портале: `sign_contract_by_client(…, portal_contact=…)` (FIX-22) — отдельный путь для
    контакта с `can_act`, подсказка `viewer_can_sign_client` для сериализатора и хаба сделки (зритель — сотрудник
    ERP) остаётся ложной. Единый источник и для сервиса, и для подсказки — чтобы UI не разошёлся с тем, что
    реально разрешено.
    """
    return False


def portal_contact_may_sign(portal_contact, contract) -> bool:
    """Контакт портала подписывает договор СВОЕЙ компании и только с правом `can_act` (инвариант портала)."""
    return bool(
        portal_contact is not None
        and portal_contact.can_act
        and portal_contact.company_id is not None
        and portal_contact.company_id == contract.deal.company_id
    )


def viewer_can_sign_manager(user, contract) -> bool:
    """Подпись договора от своей компании: сотрудник с правом роли `contract.sign` (M1-ERP-05 —
    без вывода из флага `can_sell`). Один источник для `sign_contract_by_manager` и подсказки
    сериализатора."""
    from accounts.services import member_has_permission, primary_seller_company_id

    if user is None or getattr(user, "is_anonymous", False):
        return False
    own_company_id = primary_seller_company_id(user)
    if own_company_id is None:
        return False
    return member_has_permission(user, own_company_id, "contract.sign")


def _rerender_pdf_after_signature(contract) -> None:
    """Перерисовать PDF договора ПОСЛЕ подписи (off-thread, после коммита).

    CONTRACT-SHEET-1: клиент читал этот файл. Согласие, которому нечего к нему добавить, его не трогает.

    PDF рендерится при создании и кэшируется; подпись меняет только строки модели. Без
    перерисовки скачанный «подписанный» договор печатал ПУСТЫЕ линии подписи, хотя шаблон
    ставит ПЭП-штампы (кто/когда/идентификация). Найдено прогоном глазами 2026-08-17: файл
    12:46, подписи 13:05, скачивание — старый файл. Тот же рендер, что и при создании."""
    from ..tasks import render_document_pdf
    from .documents import contract_is_draft, pdf_is_stale
    from .documents.contract_sheet import adds_to_the_file

    if (
        contract.pdf_file
        and not pdf_is_stale("contract", contract.pk, contract.pdf_file, contract_is_draft(contract))
        and not adds_to_the_file(contract)
    ):
        return
    contract_id = contract.id
    transaction.on_commit(lambda: render_document_pdf.delay("contract", contract_id))


@transaction.atomic
def sign_contract_by_client(
    contract_id: int,
    client_user: Optional[CustomUser] = None,
    *,
    portal_contact=None,
) -> Tuple[Optional["Contract"], Optional[str]]:  # noqa: F821
    """Click-to-sign by client. MANUAL MODE — to be replaced by E-IMZO/DocuSign.
    See memory `tech_debt_payment_esign.md`.

    `@transaction.atomic` обязателен: ниже берётся `select_for_update()`, а вне транзакции
    Django поднимает `TransactionManagementError` — покупатель получал 500 и НЕ МОГ подписать
    договор (проход глазами 03-08). Близнец `sign_contract_by_manager` декоратор имел, этот —
    нет: две функции одного двустороннего документа разошлись.

    Субъект подписи — один из двух. `client_user` — администратор платформы (сервисный вызов). `portal_contact`
    (FIX-22) — контакт клиента из портала: клиентских пользователей в ERP нет, поэтому `client_signer` остаётся
    пустым, а кто подписал, пишется в журнал (`contact_id`). Контакт подписывает договор своей компании, с
    `can_act`, и только из «Ожидает подписи клиента» — черновик клиенту не показывается и не подписывается.
    """
    from django.utils import timezone

    from ..models import Contract

    contract = Contract.objects.select_for_update().select_related("deal").get(pk=contract_id)
    if portal_contact is not None:
        if not portal_contact_may_sign(portal_contact, contract):
            return None, "MEMBER_REQUIRED_FOR_ACTION"
        allowed_statuses = {ContractStatusCode.PENDING_CLIENT}
    else:
        # Подпись клиента без контакта портала — только администратором (сервисный вызов).
        if not (getattr(client_user, "is_superuser", False) or viewer_can_sign_client(client_user, contract)):
            return None, "MEMBER_REQUIRED_FOR_ACTION"
        allowed_statuses = {ContractStatusCode.DRAFT, ContractStatusCode.PENDING_CLIENT}
    if contract.status_code not in allowed_statuses:
        return None, "CONTRACT_CLIENT_SIGN_NOT_ALLOWED"
    if portal_contact is not None and contract.remarks.filter(resolution="").exists():
        return None, "CONTRACT_CLIENT_SIGN_NOT_ALLOWED"  # ДП-1: замечания на согласовании — принять редакцию нельзя
    from integration.services import document_events

    before = contract.status_code
    with document_events.watch_document_issue("contract", contract):  # document.created на выпуске (шина rt_bus)
        if before == ContractStatusCode.DRAFT:
            freeze_on_issue(contract)
        contract.client_signer = client_user
        contract.client_signed_at = timezone.now()
        # D2-5: согласие клиента никогда не даёт «Подписан» само: договор подписывают вне платформы (у оператора ЭДО),
        # «Подписан» ставит только скан (`contract_flow.apply_transition("attach_scan")`). Раньше при уже стоявшей
        # подписи продавца статус сразу становился SIGNED — в обход «выставлен у оператора → скан».
        contract.status = _cstatus(ContractStatusCode.PENDING_MANAGER)
        contract.save(update_fields=["client_signer", "client_signed_at", "status", "updated_at"])
    # Клиент в кабинете лишь СОГЛАСИЛ редакцию — это «Согласован клиентом», а не подпись: `contract.signed` по нему
    # не публикуется (решение владельца 2026-11-22), `contract.status_changed` (client_agreed) уходит ниже.
    publish_current_status(
        contract, client_user
    )  # статус «Согласован клиентом» / «Подписан» — проекция реестра EDS (D2-5)
    from .contract_flow import TRANSITIONS

    agreed = TRANSITIONS["client_agreed"]  # тот же текст и код, что у отметки сотрудника, без [MANUAL_MODE]
    event_params = {
        "number": contract.number,
        "deal_id": contract.deal_id,
        "from": before,
        "to": ContractStatusCode.PENDING_MANAGER,
    }
    if portal_contact is not None:
        event_params.update(
            {"channel": "portal", "contact_id": portal_contact.pk, "contact_name": (portal_contact.name or "").strip()}
        )
    ActivityLog.objects.create(
        action=agreed.title,
        detail=f"Договор {contract.number} / сделка #{contract.deal_id}",
        event_code=agreed.event_code,
        event_params=event_params,
        user=client_user,
        contact=portal_contact,
        level="INFO",
        entity_type="contract",
        entity_id=contract.id,
        deal=contract.deal,
        company_id=contract.deal.company_id,
    )
    _notify_client_agreed(contract, portal_contact)
    _finalize_if_signed(contract)
    _rerender_pdf_after_signature(contract)
    return contract, None


def _client_agreed_recipients(contract) -> list:
    """Кому сообщить, что клиент согласовал редакцию: автор КП, ответственный по сделке и те, кто отмечает договор
    подписанным (держатели `contract.sign`), по одному разу. Раньше — только автор КП: нет автора — не узнавал никто, и
    договор после «Принять редакцию» стоял без хода (проход глазами 2026-11-27)."""
    from .contract_remarks import deciders, told

    deal = contract.deal
    candidates = [_contract_seller_recipient(contract), deal.assigned_to, deal.manager, *told(deciders(contract))]
    people, seen = [], set()
    for user in candidates:
        if user is not None and user.is_active and user.pk not in seen:
            seen.add(user.pk)
            people.append(user)
    return people


def _notify_client_agreed(contract, portal_contact) -> None:
    """Клиент согласовал договор в Кабинете — колокольчик тем, чей ход дальше: выставить у оператора и приложить скан
    («Решения»; задача «Отметить подписанным» в очереди Платформы строится из того же статуса договора)."""
    from notifications.services import notify_user

    who = (getattr(portal_contact, "name", "") or "").strip()
    number = contract.number or f"CT-{contract.id}"
    for recipient in _client_agreed_recipients(contract):
        notify_user(
            user=recipient,
            title=f"Клиент согласовал договор {number}",
            message=(f"{who}: " if who else "") + f"договор {number} согласован в кабинете и ожидает подписания.",
            link=f"/eds/projects/{url_quote(contract.deal.number or f'D-{contract.deal_id}', safe='')}",
            deal=contract.deal,
            type_code="INFO",
            event_code="contract.signed_client",
            event_params={"number": number, "contact_name": who},
        )


@transaction.atomic
def sign_contract_by_manager(
    contract_id: int,
    manager_user: CustomUser,
) -> Tuple[Optional["Contract"], Optional[str]]:  # noqa: F821
    """Подпись продавца кликом закрыта (D2-5, SPEC-v3 §2.4): `CONTRACT_SIGN_VIA_SCAN`.

    Договор подписывают вне платформы (оператор ЭДО или бумага); система фиксирует статусы «Выставлен у оператора» и
    «Подписан (скан)» (`crm.services.contract_flow`). Прежний клик давал SIGNED без оператора и скана, а вместе с
    подписью клиента в портале — закрывал сделку в обход обеих проверок. Функция сохранена ради прежних вызывающих:
    права проверяются как раньше, дальше — отказ с кодом (HTTP 409 у `sign-manager/`); подписанный, отменённый
    и отклонённый договор по-прежнему отвечают `CONTRACT_MANAGER_SIGN_NOT_ALLOWED`.
    """
    from ..models import Contract

    contract = Contract.objects.select_for_update().select_related("deal").get(pk=contract_id)
    if not (getattr(manager_user, "is_superuser", False) or viewer_can_sign_manager(manager_user, contract)):
        return None, "MEMBER_REQUIRED_FOR_ACTION"
    if contract.status_code not in {
        ContractStatusCode.DRAFT,
        ContractStatusCode.PENDING_MANAGER,
        ContractStatusCode.PENDING_CLIENT,
    }:
        return None, "CONTRACT_MANAGER_SIGN_NOT_ALLOWED"
    return None, "CONTRACT_SIGN_VIA_SCAN"


def _contract_seller_recipient(contract):
    """The seller-side человек to notify about a contract — the КП author (prepared_by), NOT the
    legacy NULL deal.manager that the old notifications targeted (so the author silently never
    learned the contract was signed / the КП expired). P0/P1 loop fix."""
    quote = getattr(contract, "quote", None)
    return getattr(quote, "prepared_by", None) if quote else None


def _finalize_if_signed(contract) -> None:
    """When BOTH parties have signed, close the loop: auto-advance the deal CONTRACT_SIGNED →
    CLOSED_WON (the contract gate is now satisfied; this also triggers the auto-invoice hook —
    the loop's finish line) and notify both sides. Previously the contract sat SIGNED while the
    deal stayed in CONTRACT_SIGNED forever and the author was never told (dead-end)."""
    if contract.status_code != ContractStatusCode.SIGNED:
        return
    from ..constants import DealStageCode
    from .deals import transition_deal_stage

    # actor=None → internal/system transition (bypasses the admin-viewer actor-guard, logs as auto).
    _, err = transition_deal_stage(
        contract.deal, DealStageCode.CLOSED_WON, actor=None, reason="Контракт подписан обеими сторонами"
    )
    if err:
        # The signature itself succeeded; a stage hiccup must not break it — record, don't raise.
        ActivityLog.objects.create(
            action="Авто-переход в CLOSED_WON не выполнен",
            detail=f"Договор {contract.number} / сделка #{contract.deal_id}: {err}",
            event_code="contract.auto_close_failed",
            event_params={"number": contract.number, "deal_id": contract.deal_id, "error": err},
            level="WARNING",
            deal=contract.deal,
            company_id=contract.deal.company_id,
        )
    _notify_contract_signed(contract)


def _notify_contract_signed(contract) -> None:
    from notifications.models import Notification, NotificationType
    from notifications.services import push_notification_ws

    if contract.status_code != ContractStatusCode.SIGNED:
        return
    info = NotificationType.objects.filter(code="SUCCESS").first()
    for recipient in {contract.deal.client, _contract_seller_recipient(contract)}:
        if recipient is None:
            continue
        notif = Notification.objects.create(
            user=recipient,
            type=info,
            title="Договор подписан",
            message=f"Договор {contract.number} по сделке {deal_ref(contract.deal)} подписан обеими сторонами",
            link="/crm/deals",
            deal=contract.deal,
            event_code="contract.signed",
            event_params={"number": contract.number, "deal_id": contract.deal_id},
        )
        push_notification_ws(notif)  # realtime, not just the 60s poll


@transaction.atomic
def cancel_contract(
    contract_id: int, actor: CustomUser, reason: str = ""
) -> Tuple[Optional["Contract"], Optional[str]]:  # noqa: F821

    from ..models import Contract

    contract = Contract.objects.select_for_update().select_related("deal").filter(pk=contract_id).first()
    if contract is None:
        return None, "CONTRACT_NOT_FOUND"
    if contract.status_code == ContractStatusCode.SIGNED:
        return None, "CONTRACT_SIGNED_CANNOT_CANCEL"
    old_status = contract.status_code
    contract.status = _cstatus(ContractStatusCode.CANCELLED)
    # Причина и автор в `contract.notes` не пишутся: поле печатается в PDF договора («Дополнительные
    # условия») и уходит клиенту. След — в журнале (как у force-варианта).
    contract.save(update_fields=["status", "updated_at"])
    publish_current_status(contract, actor, reason=(reason or "").strip() if isinstance(reason, str) else "")
    reason = reason.strip() if isinstance(reason, str) else ""
    log_admin_action(
        entity_type="contract",
        entity_id=contract_id,
        action="Договор отменён",
        detail=f"Договор #{contract_id} ({old_status} → CANCELLED).",
        event_code="contract.cancelled",
        event_params={"contract_id": contract_id, "from_status": old_status},
        actor=actor,
        reason=reason,
        before={"status": old_status},
        after={"status": ContractStatusCode.CANCELLED},
        deal_id=contract.deal_id,
        company_id=contract.deal.company_id,
    )
    return contract, None


@transaction.atomic
def force_cancel_contract(
    contract_id: int,
    admin_user: CustomUser,
    reason: str = "",
) -> Tuple[Optional["Contract"], Optional[str]]:  # noqa: F821
    """Platform-admin force override: cancel a contract regardless of its status.

    Used for escalations (e.g. fraud, court order, mutual annulment after signing).
    Logged with [FORCE_ADMIN] marker. Reason is mandatory for audit. Viewer-mode
    admins are permitted — force-actions are platform-admin moderation, not bound
    to a CompanyMember.
    """
    from ..models import Contract

    # Администратор ERP — только `is_superuser` (как `IsPlatformAdmin` и force-approve КП): устаревшая
    # системная роль ADMIN без этого флага «администратором» не считается (FIX-43).
    if not getattr(admin_user, "is_superuser", False):
        return None, "PLATFORM_ADMIN_REQUIRED"
    if not isinstance(reason, str) or not reason.strip():
        return None, "FORCE_REASON_REQUIRED"
    reason = reason.strip()
    contract = Contract.objects.select_for_update().select_related("deal").filter(pk=contract_id).first()
    if contract is None:
        return None, "CONTRACT_NOT_FOUND"
    old_status = contract.status_code
    contract.status = _cstatus(ContractStatusCode.CANCELLED)
    # Причина и e-mail администратора в `contract.notes` не пишутся: поле печатается в PDF договора
    # («Дополнительные условия») и уходит клиенту — как и у force-approve КП. Весь след — в журнале ниже.
    contract.save(update_fields=["status", "updated_at"])
    publish_current_status(contract, admin_user, reason=reason)
    # Structured, entity-scoped audit (G2 Gap A) — route through log_admin_action so the
    # override carries reason + entity_type/id + before/after and surfaces on the contract
    # timeline and the «Журнал доступа» page (not a bare, unscoped ActivityLog).
    log_admin_action(
        entity_type="contract",
        entity_id=contract_id,
        action="[FORCE_ADMIN] Договор отменён платформенным админом",
        detail=f"Договор #{contract_id} ({old_status} → CANCELLED).",
        event_code="contract.cancelled_force",
        event_params={"contract_id": contract_id, "from_status": old_status},
        actor=admin_user,
        reason=reason,
        before={"status": old_status},
        after={"status": ContractStatusCode.CANCELLED},
        level="WARNING",
        deal_id=contract.deal_id,
        company_id=contract.deal.company_id,
    )
    return contract, None

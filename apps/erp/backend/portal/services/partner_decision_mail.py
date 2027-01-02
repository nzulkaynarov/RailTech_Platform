"""Письмо партнёру о решении по карточке (PART-3): «опубликована» или «возвращена: причина», ссылка — в «Мои товары».

Получатели — активные контакты компании-источника карточки с правом действовать (`can_act`) и адресом, если партнёру
открыт кабинет с модулем «Мои товары»: письмо со ссылкой в закрытый кабинет бесполезно. Язык письма — по контакту, Reply-To —
сотрудник, принявший решение. Письмо уходит после фиксации решения; сбой почты решение не откатывает (запись `EmailLog`
со статусом FAILED остаётся, а принявшему решение — строка в колокольчике). Состояние письма («поставлено в отправку» →
«принято почтовым сервером» / «не дошло») карточка показывает по `EmailLog` (SEND-TRUE-2). Когда появится маршрутизатор уведомлений кабинета (ADR-0023, NOTIFY-2), отправка перейдёт на него.
"""

from __future__ import annotations

import logging

from django.conf import settings
from django.utils.text import Truncator
from django.utils.translation import gettext_lazy as _
from parties.models import Contact, active_contact_q
from portal.services import letter_state
from portal.services.access import company_access
from portal.services.mail_context import responsible_manager_email

from catalog.models.reviews import ISSUE_FIELDS
from catalog.review_queue import reason_text
from notifications import mail_failure
from notifications.emails import send_templated_email
from notifications.models import EmailLog

logger = logging.getLogger(__name__)

MODULE = "my_products"
PUBLISHED_TEMPLATE = "partner_card_published"
RETURNED_TEMPLATE = "partner_card_returned"
TEMPLATES = {"published": PUBLISHED_TEMPLATE, "returned": RETURNED_TEMPLATE}
#: Имя карточки в теме письма о пакете: вместе с «(+N)» и словами шаблона тема укладывается в 255 знаков.
SUBJECT_NAME_LIMIT = 80
JOURNAL_ENTITY = "product_review"
JOURNAL_CODE = f"admin.{JOURNAL_ENTITY}.letter_sent"

#: Подписи полей замечаний в письме (на языке контакта); перечень полей — `catalog.models.reviews.ISSUE_FIELDS`.
ISSUE_LABELS = {
    "name": _("Наименование"),
    "description": _("Описание"),
    "brand": _("Бренд"),
    "manufacturer_part_number": _("Артикул изготовителя"),
    "gost_drawing": _("ГОСТ / чертёж"),
    "category": _("Категория"),
    "uom": _("Единица измерения"),
    "hs_code": _("Код ТН ВЭД"),
    "price": _("Цена"),
    "valid_until": _("Цена действует до"),
    "other": _("Другое"),
}
assert set(ISSUE_LABELS) == set(ISSUE_FIELDS)  # новое поле замечания без подписи письма не проходит импорт


def list_url() -> str:
    return f"{getattr(settings, 'CABINET_URL', 'http://cabinet.localhost').rstrip('/')}/my-products"


def card_url(product_id: int) -> str:
    return f"{list_url()}?card={product_id}"


def recipients(company) -> list[Contact]:
    """Контакты партнёра, которым писать о решении: с правом действовать, с адресом, при открытом «Мои товары»."""
    _roles, modules = company_access(company.pk)
    if MODULE not in modules:
        return []
    return list(
        Contact.objects.filter(active_contact_q(), company=company, can_act=True).exclude(email="").order_by("id")
    )


def _mail(template: str, contact: Contact, context: dict, reply_to: str | None, ref: tuple | None = None):
    """Одно письмо контакту; строка журнала почты (`QUEUED` или `FAILED`) или `None` — письмо не передано вовсе."""
    try:
        return send_templated_email(
            template,
            context=context,
            to=[contact.email.strip().lower()],
            channel="transactional",
            language=contact.language,
            reply_to=[reply_to] if reply_to else None,
            ref=ref,  # итог почты: отказ — колокольчик тому, кто принял решение (notifications.mail_failure)
            fail_silently=True,
        )
    except Exception:  # noqa: BLE001 — решение уже принято; письмо не должно его ломать
        logger.exception("Partner decision mail failed: template=%s contact=%s", template, contact.pk)
        return None


def _ref(product_id: int, actor) -> tuple[str, str]:
    return ("partner_card", f"{product_id}:{getattr(actor, 'pk', None) or ''}")


def _tell_not_accepted(ref: tuple[str, str], contact: Contact) -> None:
    """Письмо не принято почтовым сервисом уже при передаче: отправителю сразу, а не только в журнале."""
    try:
        mail_failure.notify_sender(*ref, [contact.email.strip().lower()], "mail_not_accepted")
    except Exception:  # noqa: BLE001 — решение уже принято
        logger.exception("Partner decision refusal was not told: ref=%s", ref)


def notify_decision(product, decision: str, *, reason: str = "", issues=(), actor=None) -> int:
    """Письма контактам партнёра о решении `published` / `returned`; сколько писем передано (0 — писать некому)."""
    company = product.source_supplier
    if company is None or decision not in ("published", "returned"):
        return 0
    template = PUBLISHED_TEMPLATE if decision == "published" else RETURNED_TEMPLATE
    reply_to = responsible_manager_email(company.pk, actor)
    ref = _ref(product.pk, actor)
    sent = 0
    told: list[str] = []
    logs: list[EmailLog] = []
    for contact in recipients(company):
        context = {
            "contact_name": contact.name,
            "company_name": company.name,
            "product_name": product.name,
            "card_url": card_url(product.pk),
        }
        if decision == "returned":
            context["reason"] = reason_text(reason, contact.language)
            context["issues"] = [{"label": ISSUE_LABELS[item["field"]], "comment": item["comment"]} for item in issues]
        log = _mail(template, contact, context, reply_to, ref)
        if log is None:
            continue
        sent += 1
        told.append(contact.name or contact.email)
        logs.append(log)
        if log.status == EmailLog.STATUS_FAILED:
            _tell_not_accepted(ref, contact)
    if told:
        _journal(product, decision, told, actor, logs)
    return sent


def batch_context(cards) -> dict:
    """Имя и ссылка письма о решении: одна карточка — как по одной; несколько — список (`cards`, `count`).

    `product_name` и `card_url` есть всегда: сохранённый в редакторе шаблон знает только их. Для нескольких карточек имя —
    первая и число остальных: тема письма не растёт с размером пакета."""
    if len(cards) == 1:
        return {"product_name": cards[0].name, "card_url": card_url(cards[0].pk)}
    return {
        "product_name": f"{Truncator(cards[0].name).chars(SUBJECT_NAME_LIMIT)} (+{len(cards) - 1})",
        "card_url": list_url(),
        "count": len(cards),
        "cards": [{"name": card.name, "card_url": card_url(card.pk)} for card in cards],
    }


def notify_decisions(products, decision: str, *, reason: str = "", actor=None) -> int:
    """CATALOG-REVIEW-BATCH-1: одно письмо на партнёра и контакт о пакете решений; в журнале — у каждой карточки."""
    template = TEMPLATES[decision]
    by_partner: dict[int, list] = {}
    for product in products:
        if product.source_supplier_id:
            by_partner.setdefault(product.source_supplier_id, []).append(product)
    sent = 0
    for cards in by_partner.values():
        company = cards[0].source_supplier
        reply_to = responsible_manager_email(company.pk, actor)
        ref = _ref(cards[0].pk, actor)
        told: list[str] = []
        logs: list[EmailLog] = []
        for contact in recipients(company):
            context = {
                "contact_name": contact.name,
                "company_name": company.name,
                **batch_context(cards),
            }
            if decision == "returned":
                context["reason"] = reason
            log = _mail(template, contact, context, reply_to, ref)
            if log is None:
                continue
            sent += 1
            told.append(contact.name or contact.email)
            logs.append(log)
            if log.status == EmailLog.STATUS_FAILED:
                _tell_not_accepted(ref, contact)
        if told:
            for card in cards:
                _journal(card, decision, told, actor, logs)
    return sent


def _journal(product, decision: str, names: list[str], actor, logs: list[EmailLog]) -> None:
    """Кому поставлено письмо — в журнале рядом с самим решением (OUT-A2); то же читает карточка позиции (`last_letter`)."""
    from django.db import transaction

    from core.audit import log_admin_action

    about = "о публикации карточки" if decision == "published" else "о возврате карточки"
    # «не ушло» — только когда почтовый сервис не принял ни одного письма: «поставлено» было бы неправдой
    queued = any(log.status != EmailLog.STATUS_FAILED for log in logs)
    said = "Партнёру поставлено в отправку письмо" if queued else "Партнёру не ушло письмо"
    try:
        with transaction.atomic():
            log_admin_action(
                entity_type=JOURNAL_ENTITY,
                entity_id=product.pk,
                action=f"{said} {about} — {', '.join(names)}",
                detail=product.name[:200],
                event_code=JOURNAL_CODE,
                event_params={
                    "id": product.pk,
                    "decision": decision,
                    "recipients": names,
                    "email_logs": [log.pk for log in logs],
                },
                actor=actor if getattr(actor, "is_authenticated", False) else None,
            )
    except Exception:  # noqa: BLE001 — письмо уже поставлено в отправку
        logger.exception("Partner decision journal failed: product=%s", product.pk)


def last_letter(product) -> dict | None:
    """Последнее письмо партнёру о карточке: когда, о чём и кому; не писали — `None`."""
    from crm.models import ActivityLog

    entry = (
        ActivityLog.objects.filter(entity_type=JOURNAL_ENTITY, entity_id=product.pk, event_code=JOURNAL_CODE)
        .order_by("-timestamp", "-pk")
        .first()
    )
    if entry is None:
        return None
    params = entry.event_params or {}
    # прежние записи без писем журнала: итог неизвестен — состояния нет
    logs = EmailLog.objects.filter(pk__in=params.get("email_logs") or [])
    state = letter_state.of_logs(logs) or {"state": None}
    return {
        "sent_at": entry.timestamp,
        "decision": params.get("decision"),
        "recipients": params.get("recipients") or [],
        "mail": state | {"queued_on": None} if state["state"] else None,
    }

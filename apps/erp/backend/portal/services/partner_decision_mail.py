"""Письмо партнёру о решении по карточке (PART-3): «опубликована» или «возвращена: причина», ссылка — в «Мои товары».

Получатели — активные контакты компании-источника карточки с правом действовать (`can_act`) и адресом, если партнёру
открыт кабинет с модулем «Мои товары»: письмо со ссылкой в закрытый кабинет бесполезно. Язык письма — по контакту, Reply-To —
сотрудник, принявший решение. Письмо уходит после фиксации решения; сбой почты решение не откатывает (запись `EmailLog`
со статусом FAILED остаётся). Когда появится маршрутизатор уведомлений кабинета (ADR-0023, NOTIFY-2), отправка перейдёт на него.
"""

from __future__ import annotations

import logging

from django.conf import settings
from django.utils.translation import gettext_lazy as _
from parties.models import Contact, active_contact_q
from portal.services.access import company_access
from portal.services.mail_context import responsible_manager_email

from catalog.models.reviews import ISSUE_FIELDS
from catalog.review_queue import reason_text
from notifications.emails import send_templated_email
from notifications.models import EmailLog

logger = logging.getLogger(__name__)

MODULE = "my_products"
PUBLISHED_TEMPLATE = "partner_card_published"
RETURNED_TEMPLATE = "partner_card_returned"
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


def card_url(product_id: int) -> str:
    return f"{getattr(settings, 'CABINET_URL', 'http://cabinet.localhost').rstrip('/')}/my-products?card={product_id}"


def recipients(company) -> list[Contact]:
    """Контакты партнёра, которым писать о решении: с правом действовать, с адресом, при открытом «Мои товары»."""
    _roles, modules = company_access(company.pk)
    if MODULE not in modules:
        return []
    return list(
        Contact.objects.filter(active_contact_q(), company=company, can_act=True).exclude(email="").order_by("id")
    )


def notify_decision(product, decision: str, *, reason: str = "", issues=(), actor=None) -> int:
    """Письма контактам партнёра о решении `published` / `returned`; сколько писем передано (0 — писать некому)."""
    company = product.source_supplier
    if company is None or decision not in ("published", "returned"):
        return 0
    template = PUBLISHED_TEMPLATE if decision == "published" else RETURNED_TEMPLATE
    reply_to = responsible_manager_email(company.pk, actor)
    sent = 0
    told: list[str] = []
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
        try:
            log = send_templated_email(
                template,
                context=context,
                to=[contact.email.strip().lower()],
                channel="transactional",
                language=contact.language,
                reply_to=[reply_to] if reply_to else None,
                fail_silently=True,
            )
            sent += 1
            if (
                getattr(log, "status", None) != EmailLog.STATUS_FAILED
            ):  # fail_silently: сбой виден только в журнале почты
                told.append(contact.name or contact.email)
        except Exception:  # noqa: BLE001 — решение уже принято; письмо не должно его ломать
            logger.exception("Partner decision mail failed: product=%s contact=%s", product.pk, contact.pk)
    if told:
        _journal(product, decision, told, actor)
    return sent


def _journal(product, decision: str, names: list[str], actor) -> None:
    """Кому ушло письмо — в журнале рядом с самим решением (OUT-A2); то же читает карточка позиции (`last_letter`)."""
    from django.db import transaction

    from core.audit import log_admin_action

    about = "о публикации карточки" if decision == "published" else "о возврате карточки"
    try:
        with transaction.atomic():
            log_admin_action(
                entity_type=JOURNAL_ENTITY,
                entity_id=product.pk,
                action=f"Партнёру ушло письмо {about} — {', '.join(names)}",
                detail=product.name[:200],
                event_code=JOURNAL_CODE,
                event_params={"id": product.pk, "decision": decision, "recipients": names},
                actor=actor if getattr(actor, "is_authenticated", False) else None,
            )
    except Exception:  # noqa: BLE001 — письмо уже ушло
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
    return {
        "sent_at": entry.timestamp,
        "decision": params.get("decision"),
        "recipients": params.get("recipients") or [],
    }

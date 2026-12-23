"""Документ до получателя не дошёл (OUT-D): отметка на его ссылке и уведомление отправителю.

Один механизм с отказом почты (`notifications.mail_failure`). Три источника: бот CRM не доставил ссылку
(`crm.document_link.delivery_failed`), шина исчерпала повторы запроса к боту, письмо не встало в очередь или не принято
почтовым сервисом. Отметка живёт на записи `DocumentLink` получателя; повторная отправка выпускает новую ссылку, и
карточка показывает «не доставлено» только у последней ссылки получателя.
"""

from __future__ import annotations

import logging

from django.utils import timezone
from portal.models_doclink import DocumentLink

from notifications import mail_failure

logger = logging.getLogger(__name__)

#: Документы, по которым есть отправитель-сотрудник и блок ссылок в карточке.
KINDS = ("contract", "invoice", "act")
NOT_ENQUEUED = "queue_unavailable"
NOT_ACCEPTED = "mail_not_accepted"
EXHAUSTED = "delivery_exhausted"


def mark(link_pk: int, reason: str) -> bool:
    """Отметить ссылку недоставленной; `False` — уже отмечена (повтор события)."""
    return bool(
        DocumentLink.objects.filter(pk=link_pk, delivery_failed_at__isnull=True).update(
            delivery_failed_at=timezone.now(), delivery_failure=reason[:40]
        )
    )


def superseded_by_newer(link: DocumentLink) -> bool:
    """Тому же получателю уже ушла новая ссылка на этот документ: о прежней неудаче говорить поздно."""
    later = DocumentLink.objects.filter(kind=link.kind, pk__gt=link.pk, **{link.kind: link.document})
    if link.contact_id:
        return later.filter(contact_id=link.contact_id).exists()
    return later.filter(recipient_email=link.recipient_email).exists()


def link_not_delivered(link_id: int, reason: str) -> bool:
    """Бот не доставил ссылку. Только получателю без почты: у кого есть почта, тот получил письмо, бот — копия."""
    link = DocumentLink.objects.select_related("contact", *KINDS).filter(pk=link_id).first()
    if link is None or link.kind not in KINDS or link.recipient_email or not mark(link.pk, reason):
        return False
    if superseded_by_newer(link):
        return False
    name = link.contact.name if link.contact is not None else ""
    return mail_failure.notify_sender(link.kind, str(link.document.pk), [name], reason, by_bot=True)


def letter_not_sent(kind: str, doc, email: str, name: str, reason: str = NOT_ENQUEUED) -> None:
    """Письмо не ушло из ERP вовсе (брокер недоступен): у получателя появляется строка «не доставлено»."""
    from portal.services import doc_links

    link, _raw = doc_links.mint_document_link(kind, doc, email, name)
    DocumentLink.objects.filter(pk=link.pk).update(revoked_at=timezone.now())
    mark(link.pk, reason)
    mail_failure.notify_sender(kind, str(doc.pk), [email], reason)


def mail_bounced(kind: str, ref_id: str, emails: list[str], reason: str) -> None:
    """Отказ почты от CRM: отметить последнюю ссылку этих адресов (уведомление шлёт вызывающий)."""
    if kind not in KINDS or not str(ref_id).isdigit():
        return
    for email in emails:
        link = (
            DocumentLink.objects.filter(kind=kind, recipient_email=email.strip().lower(), **{f"{kind}_id": int(ref_id)})
            .order_by("-pk")
            .first()
        )
        if link is not None:
            mark(link.pk, reason)


def report_dead_deliveries() -> int:
    """Запросы боту в состоянии `dead` за неделю: CRM их не получила или так и не смогла передать (повторы кончились)."""
    from datetime import timedelta

    from integration.services.event_builders import event_type_name
    from rt_bus.django.models import Delivery, Outbox

    dead = Delivery.objects.filter(
        status="dead",
        subscriber="crm",
        event_type=event_type_name("document_link.telegram_requested"),
        updated_at__gte=timezone.now() - timedelta(days=7),
    ).values_list("event_id", flat=True)
    reported = 0
    for envelope in Outbox.objects.filter(pk__in=list(dead)).values_list("envelope", flat=True):
        link_id = envelope["data"]["payload"].get("link_id")
        if link_id and link_not_delivered(link_id, EXHAUSTED):
            reported += 1
    return reported

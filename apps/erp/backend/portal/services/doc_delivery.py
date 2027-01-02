"""Документ до получателя не дошёл (OUT-D): отметка на его ссылке и уведомление отправителю.

Один механизм с отказом почты (`notifications.mail_failure`). Три источника: бот CRM не доставил ссылку
(`crm.document_link.delivery_failed`), шина исчерпала повторы запроса к боту, письмо не встало в очередь или не принято
почтовым сервисом. Отметка живёт на записи `DocumentLink` получателя; повторная отправка выпускает новую ссылку, и
карточка показывает «не доставлено» только у последней ссылки получателя.
"""

from __future__ import annotations

import logging

from django.db import transaction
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
    marked = DocumentLink.objects.filter(pk=link_pk, delivery_failed_at__isnull=True).update(
        delivery_failed_at=timezone.now(), delivery_failure=reason[:40]
    )
    if marked:
        from portal.services import auto_messages

        auto_messages.record_not_delivered(DocumentLink.objects.select_related("contact").get(pk=link_pk))
    return bool(marked)


def superseded_by_newer(link: DocumentLink) -> bool:
    """Тому же получателю уже ушла новая ссылка на этот документ: о прежней неудаче говорить поздно."""
    later = DocumentLink.objects.filter(kind=link.kind, pk__gt=link.pk, **{link.kind: link.document})
    if link.contact_id:
        return later.filter(contact_id=link.contact_id).exists()
    return later.filter(recipient_email=link.recipient_email).exists()


@transaction.atomic  # отметка без уведомления потеряла бы его навсегда: следующий проход отмеченную не берёт
def link_not_delivered(link_id: int, reason: str) -> bool:
    """Бот не доставил ссылку. Только получателю без почты: у кого есть почта, тот получил письмо, бот — копия."""
    link = DocumentLink.objects.select_related("contact", *KINDS).filter(pk=link_id).first()
    if link is None or link.kind not in KINDS or link.recipient_email or not mark(link.pk, reason):
        return False
    if superseded_by_newer(link):
        return False
    name = link.contact.name if link.contact is not None else ""
    return mail_failure.notify_sender(link.kind, str(link.document.pk), [name], reason, by_bot=True)


def has_undelivered(kind: str, doc) -> bool:
    """Есть получатель, до которого последнее сообщение о документе не дошло: строка не скажет просто «отправлен»."""
    failed = DocumentLink.objects.filter(kind=kind, delivery_failed_at__isnull=False, **{kind: doc})
    return any(not superseded_by_newer(link) for link in failed)


def letter_not_sent(kind: str, doc, email: str, name: str, reason: str = NOT_ENQUEUED, sender_id=None) -> None:
    """Письмо не ушло из ERP вовсе (брокер недоступен): у получателя появляется строка «не доставлено»."""
    from portal.services import doc_links

    from accounts.models import CustomUser

    sender = CustomUser.objects.filter(pk=sender_id).first() if sender_id else None
    link, _raw = doc_links.mint_document_link(kind, doc, email, name, created_by=sender)
    DocumentLink.objects.filter(pk=link.pk).update(revoked_at=timezone.now())
    mark(link.pk, reason)
    mail_failure.notify_sender(kind, str(doc.pk), [email], reason, sender=sender)


def sender_of_letter(log_id: int):
    """Сотрудник, отправивший письмо этой ссылки (`created_by`); `None` — система или прежняя ссылка."""
    link = DocumentLink.objects.select_related("created_by").filter(email_log_id=log_id).first()
    return link.created_by if link is not None else None


def mail_bounced(log_id: int, reason: str) -> None:
    """Отказ почты: отметить ссылку именно этого письма (уведомление шлёт вызывающий).

    Запоздалый возврат первого письма не трогает дошедшее второе; у ссылок без связи с письмом (прежние) — ничего.
    """
    for pk in DocumentLink.objects.filter(email_log_id=log_id).values_list("pk", flat=True):
        mark(pk, reason)


def report_dead_deliveries() -> int:
    """Что шина за неделю так и не доставила в CRM (повторы кончились): запросы боту и письма с документом."""
    from datetime import timedelta

    from integration.services.event_builders import event_type_name
    from rt_bus.django.models import Delivery, Outbox

    from notifications.mail_bus import MAIL_REQUESTED

    bot_request = event_type_name("document_link.telegram_requested")
    dead = Delivery.objects.filter(
        status="dead",
        subscriber="crm",
        event_type__in=[bot_request, MAIL_REQUESTED],
        updated_at__gte=timezone.now() - timedelta(days=7),
    ).values_list("event_id", flat=True)
    reported = 0
    for event_type, envelope in Outbox.objects.filter(pk__in=list(dead)).values_list("type", "envelope"):
        data = envelope["data"]
        try:  # по одному: сбой на одной записи не теряет остальные, а свою оставляет на следующий проход
            if event_type == MAIL_REQUESTED:
                reported += _letter_exhausted(data)
            elif link_id := data["payload"].get("link_id"):
                reported += link_not_delivered(link_id, EXHAUSTED)
        except Exception:  # noqa: BLE001
            logger.exception("undelivered %s was not reported", event_type)
    return reported


@transaction.atomic
def _letter_exhausted(data: dict) -> bool:
    """Запрос письма с документом не дошёл до почтового сервиса: то же, что отказ принять письмо."""
    from notifications.mail_bus import EMAIL_LOG_KEY

    ref, match = data.get("ref") or {}, EMAIL_LOG_KEY.match(str(data.get("request_key", "")))
    if ref.get("kind") == "partner_card" and match is not None:
        return _partner_letter_exhausted(str(ref.get("id") or ""), int(match.group(1)))
    if ref.get("kind") not in KINDS or match is None:
        return False
    link = DocumentLink.objects.filter(email_log_id=int(match.group(1))).first()
    if link is None or not mark(link.pk, NOT_ACCEPTED) or superseded_by_newer(link):
        return False
    return mail_failure.notify_sender(
        link.kind, str(ref["id"]), [link.recipient_email], NOT_ACCEPTED, sender=link.created_by
    )


def _partner_letter_exhausted(ref_id: str, log_id: int) -> bool:
    """Письмо партнёру о решении по карточке ссылки не имеет: отказ — на строке журнала писем."""
    from core.models import EmailLog

    log = EmailLog.objects.select_for_update().filter(pk=log_id, status=EmailLog.STATUS_QUEUED).first()
    if log is None:
        return False
    log.status, log.error = EmailLog.STATUS_FAILED, EXHAUSTED
    log.save(update_fields=["status", "error"])
    return mail_failure.notify_sender("partner_card", ref_id, list(log.to_emails or []), NOT_ACCEPTED)

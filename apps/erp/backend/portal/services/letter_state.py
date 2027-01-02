"""SEND-TRUE-2: состояние письма на самом объекте — тот же словарь, что у писем CRM (`MailState` / `MailRefusalReason`).

`queued` — поставлено в отправку, `sent` — почтовый сервер принял (это не «доставлено»), `failed` — не принял или вернул
отчётом. Источник — журнал писем ERP (`EmailLog`): итог приходит событиями `crm.mail.sent|failed`, состояние меняется
только по отчёту с идентификатором своего письма (`mail_bus`). Для счёта, договора и акта письмо связано со ссылкой
получателя (`DocumentLink.email_log`), учитывается последняя ссылка каждого получателя с почтой; ссылки бота не письма.
"""

from __future__ import annotations

from typing import Iterable, Optional

from django.core.cache import cache
from django.utils import timezone

QUEUED, SENT, FAILED = "queued", "sent", "failed"
REASONS = (
    "refused",
    "mailbox_not_found",
    "domain_not_found",
    "mailbox_full",
    "unreachable",
    "not_configured",
    "other",
)
#: Головы `EmailLog.error` и `DocumentLink.delivery_failure` -> причина (как `delivery_of` CRM).
_REASON = {
    "rejected": "refused",
    "mailbox_not_found": "mailbox_not_found",
    "domain_not_found": "domain_not_found",
    "mailbox_full": "mailbox_full",
    "unavailable": "unreachable",
    "auth_failed": "unreachable",
    "tls_failed": "unreachable",
    "invalid_host": "unreachable",
    "smtp_not_configured": "not_configured",
    "secrets_key_missing": "not_configured",
    "secrets_key_changed": "not_configured",
}
#: Сколько письмо считается «в отправке», пока задача не выпустила ссылку получателя (рендер PDF, очередь).
PENDING_TTL = 10 * 60


def reason_of(code: str) -> str:
    return _REASON.get((code or "").partition(":")[0].strip(), "other")


def value(state: str, reason: Optional[str] = None) -> dict:
    return {"state": state, "reason": reason if state == FAILED else None}


def of_logs(logs: Iterable) -> Optional[dict]:
    """Состояние нескольких писем об одном: отказ любого важнее очереди, очередь — важнее «принято»."""
    from core.models import EmailLog

    states = []
    for log in logs:
        if log.status == EmailLog.STATUS_FAILED:
            states.append(value(FAILED, reason_of(log.error)))
        elif log.status == EmailLog.STATUS_QUEUED:
            states.append(value(QUEUED))
        else:
            states.append(value(SENT))
    return _worst(states)


def _worst(states: list[dict]) -> Optional[dict]:
    for wanted in (FAILED, QUEUED, SENT):
        for item in states:
            if item["state"] == wanted:
                return item
    return None


def _pending_key(kind: str, doc_id: int) -> str:
    return f"letter-pending:{kind}:{doc_id}"


def mark_pending(kind: str, doc_id: int) -> None:
    """Письмо по документу поставлено в очередь, ссылок получателей ещё нет: до них карточка говорит «в отправке»."""
    cache.set(_pending_key(kind, doc_id), timezone.now(), PENDING_TTL)


def of_document(kind: str, doc) -> Optional[dict]:
    """Состояние письма с договором, счётом или актом; `None` — писем с известным итогом не было."""
    from portal.models_doclink import DocumentLink

    latest: dict[str, DocumentLink] = {}
    links = (
        DocumentLink.objects.filter(kind=kind, **{kind: doc})
        .exclude(recipient_email="")
        .select_related("email_log")
        .order_by("pk")
    )
    for link in links:
        if link.email_log is None and link.delivery_failed_at is None:
            continue  # ссылка без письма (прежняя или выпущенная не для письма) не заслоняет письмо
        key = f"contact:{link.contact_id}" if link.contact_id else link.recipient_email
        latest[key] = link
    pending = cache.get(_pending_key(kind, doc.pk))
    if pending is not None and not any(link.created_at >= pending for link in latest.values()):
        return value(QUEUED)
    states = []
    for link in latest.values():
        if link.delivery_failed_at is not None:
            error = link.email_log.error if link.email_log is not None else ""
            # причина отчёта точнее кода «не принято», записанного на ссылке
            states.append(value(FAILED, reason_of(error) if error else reason_of(link.delivery_failure)))
        else:
            states.append(of_logs([link.email_log]))
    return _worst(states)

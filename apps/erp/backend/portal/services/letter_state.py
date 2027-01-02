"""SEND-TRUE-2: состояние письма на самом объекте — тот же словарь, что у писем CRM (`MailState` / `MailRefusalReason`).

`queued` — поставлено в отправку, `sent` — почтовый сервер принял (это не «доставлено»), `failed` — не принял или вернул
отчётом. Источник — журнал писем ERP (`EmailLog`): итог приходит событиями `crm.mail.sent|failed`, состояние меняется
только по отчёту с идентификатором своего письма (`mail_bus`). Для счёта, договора и акта письмо связано со ссылкой
получателя (`DocumentLink.email_log`); ссылки бота не письма.

Учитываются только письма ПОСЛЕДНЕЙ отправки: каждая отправка из окна (и напоминание по таймеру) оставляет в журнале
запись со списком адресатов (`record_send`). Прежний отказ человеку, которого в новой отправке нет, и письмо прежней
редакции акта на экран не попадают.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Iterable, Optional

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
#: Сколько письмо считается «в отправке», пока задача не выпустила ссылку получателя (рендер PDF, очередь, повторы).
#: Позже — не прежнее состояние, а «отправить не удалось» с «Отправить ещё раз».
QUEUE_WAIT = timedelta(hours=1)
#: Запись журнала об отправке: `entity_type` — `letter_<вид документа>`, `entity_id` — id документа.
SEND_CODE = "letter.queued"


def reason_of(code: str) -> str:
    return _REASON.get((code or "").partition(":")[0].strip(), "other")


def value(state: str, reason: Optional[str] = None, queued_on=None) -> dict:
    return {"state": state, "reason": reason if state == FAILED else None, "queued_on": queued_on}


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


def record_send(kind: str, doc_id: int, emails: Iterable[str], sender_id: Optional[int] = None) -> None:
    """Отправка поставлена: кому уходят письма. Вызывать в транзакции самой отправки."""
    from accounts.models import CustomUser
    from core.audit import log_admin_action

    log_admin_action(
        entity_type=f"letter_{kind}",
        entity_id=doc_id,
        action="Письмо по документу поставлено в отправку",
        event_code=SEND_CODE,
        event_params={"emails": sorted({e.strip().lower() for e in emails})},
        actor=CustomUser.objects.filter(pk=sender_id).first() if sender_id else None,
    )


def last_send(kind: str, doc_id: int):
    """Последняя отправка документа или `None` (отправляли до появления записи)."""
    from crm.models import ActivityLog

    return (
        ActivityLog.objects.filter(entity_type=f"letter_{kind}", entity_id=doc_id, event_code=SEND_CODE)
        .order_by("-pk")
        .first()
    )


def _of_link(link) -> dict:
    if link.delivery_failed_at is not None:
        error = link.email_log.error if link.email_log is not None else ""
        # причина отчёта точнее кода «не принято», записанного на ссылке
        return value(FAILED, reason_of(error or link.delivery_failure))
    return of_logs([link.email_log])


def of_document(kind: str, doc) -> Optional[dict]:
    """Состояние письма с договором, счётом или актом; `None` — последняя отправка писем не слала."""
    from portal.models_doclink import DocumentLink

    # акт, выпущенный заново и ещё не переданный: письма прежней редакции — не о нём
    if kind == "act" and doc.sent_to_client_at is None:
        return None
    issued = doc.issuer_signed_at if kind == "act" else None
    send = last_send(kind, doc.pk)
    if send is not None and issued is not None and send.timestamp < issued:
        send = None
    since = send.timestamp if send is not None else issued
    links = DocumentLink.objects.filter(kind=kind, **{kind: doc}).exclude(recipient_email="")
    if since is not None:
        links = links.filter(created_at__gte=since)

    latest: dict[str, DocumentLink] = {}
    for link in links.select_related("email_log").order_by("pk"):
        if link.email_log is None and link.delivery_failed_at is None:
            continue  # ссылка без письма (выпущенная не для письма) не заслоняет письмо
        latest[link.recipient_email.strip().lower()] = link

    if send is None:
        states = [_of_link(link) for link in latest.values()]
        sent_at = max((link.created_at for link in latest.values()), default=None)
    else:
        waiting = value(QUEUED) if timezone.now() - send.timestamp < QUEUE_WAIT else value(FAILED, "other")
        emails = (send.event_params or {}).get("emails") or []
        states = [_of_link(latest[email]) if email in latest else waiting for email in emails]
        sent_at = send.timestamp
    found = _worst(states)
    if found is None:
        return None
    return found | {"queued_on": timezone.localdate(sent_at)}

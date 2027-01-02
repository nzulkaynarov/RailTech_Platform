"""Окно «Отправка» на стороне ERP: счёт, договор и акт уходят контрагенту только после подтверждения человеком (OUTBOX,
DECISIONS 2026-12-15 п. 3).

Что здесь:

* `window(kind, doc)` — то, что окно показывает до нажатия: кому (люди контрагента с адресом и каналами), как, от кого
  (исполнитель сделки), адрес для ответа, язык, файл. Получателей и каналы выбирает тот же код, которым документ уходит
  на самом деле (`auto_messages.describe_*`), правила у экрана нет. Вместе с описанием окно выдаёт `token` — подпись
  показанного (версия документа, получатели, каналы, язык, исполнитель и адрес для ответа).
* `confirmed(kind, doc, token)` — «нажато в окне»: запрос отправки без токена или с токеном, не совпавшим с тем, что
  сейчас ушло бы (получатели или каналы изменились после того, как окно открыли), отклоняется
  (`SEND_CONFIRMATION_REQUIRED`, `SEND_WINDOW_STALE`).
* `permit(kind, doc_id)` — единственное разрешение на письмо с документом: `document_letters.email_document` для счёта и
  договора без него ничего не отправляет. Выдаёт разрешение только код, прошедший `confirmed`.

Письма-напоминания по таймеру (`reminder=True`) — отдельное сообщение реестра автосообщений, выключено настройкой.
"""

from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator, Optional

from django.utils.crypto import constant_time_compare, salted_hmac

from crm.constants import ActStatusCode

logger = logging.getLogger(__name__)

#: Виды документов, чья отправка контрагенту идёт только через окно.
WINDOW_KINDS = ("invoice", "contract", "act")

CONFIRMATION_REQUIRED = "SEND_CONFIRMATION_REQUIRED"
WINDOW_STALE = "SEND_WINDOW_STALE"
NOT_SENDABLE = "SEND_NOT_AVAILABLE"
NO_RECIPIENTS = "SEND_NO_RECIPIENTS"

_permits: ContextVar[frozenset] = ContextVar("outbox_permits", default=frozenset())


_senders: ContextVar[tuple] = ContextVar("outbox_senders", default=())


@contextmanager
def permit(kind: str, doc_id: int, sender=None) -> Iterator[None]:
    """Разрешение письма с документом на время блока: выдаётся только после подтверждения окна.

    `sender` — сотрудник, нажавший «Отправить»: ему придёт отказ почты (SEND-TRUE-2)."""
    token = _permits.set(_permits.get() | {(kind, int(doc_id))})
    key = (kind, int(doc_id), getattr(sender, "pk", None))
    senders = _senders.set((*_senders.get(), key))
    try:
        yield
    finally:
        _permits.reset(token)
        _senders.reset(senders)


def sender_id(kind: str, doc_id: int) -> Optional[int]:
    return next((pk for k, d, pk in reversed(_senders.get()) if (k, d) == (kind, int(doc_id))), None)


def permitted(kind: str, doc_id: int) -> bool:
    return (kind, int(doc_id)) in _permits.get()


def _description(kind: str, doc) -> dict:
    from portal.services import auto_messages

    describe = {
        "invoice": auto_messages.describe_issue_invoice,
        "contract": auto_messages.describe_send_contract,
        "act": auto_messages.describe_issue_act,
    }
    return describe[kind](doc)


def _language(kind: str, doc, recipients: list[dict]) -> str:
    from portal.services import doc_links

    deal = doc.deal
    for person in recipients:
        contact = doc_links.deal_recipient_contact(deal, person["address"], "") if person["address"] else None
        if contact is not None and contact.language:
            return contact.language
    return "ru"


def sender_of(deal) -> dict:
    from crm.services import calculation as calc
    from crm.services.request_executor import reply_to_for, shown_executor, signature_by

    person = shown_executor(deal)
    return {
        "from_name": calc.person_name(person) if person is not None else "",
        # SIG-3: тот, чьими данными CRM подпишет письмо — окно показывает ту же подпись
        "signature_executor_id": signature_by(person)["executor_id"],
        "reply_to": reply_to_for(deal),
    }


def _signature(kind: str, doc, recipients: list[dict], description: dict) -> str:
    """Что подтверждает человек в окне: документ в его нынешней версии, кому, как, от кого, на каком языке."""
    sender = sender_of(doc.deal)
    updated = getattr(doc, "updated_at", None)
    payload = {
        "kind": kind,
        "version": updated.isoformat() if updated else "",
        "recipients": sorted((p["address"], p["name"], tuple(sorted(p["channels"]))) for p in recipients),
        "title": description.get("title", ""),
        "language": _language(kind, doc, recipients),
        "from_name": sender["from_name"],
        "reply_to": sorted(sender["reply_to"] or []),
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def _token(doc, recipients: list[dict], description: dict, kind: str, subject: str = "") -> str:
    """`subject` — к чему подписано окно, когда самого документа ещё нет (акт перед выпуском — счёт)."""
    key = subject or str(doc.pk)
    return salted_hmac("outbox.send-window", f"{key}:{_signature(kind, doc, recipients, description)}").hexdigest()


def _last_sent_on(kind: str, doc):
    """Когда акт отправляли в последний раз — окно называет дату и переспрашивает перед повтором."""
    # у возвращённого акта (окно «Выпустить заново») отправки новой выдачи ещё не было
    if kind != "act" or doc.sent_to_client_at is None or doc.status_code != ActStatusCode.ISSUED:
        return None
    from django.utils import timezone

    reminded = doc.reminder_sent_at
    return timezone.localtime(reminded).date() if reminded else doc.sent_to_client_at


def reaches_nobody(kind: str, doc) -> bool:
    return bool(_description(kind, doc)["reaches_nobody"])


def token_for(kind: str, doc, subject: str = "") -> str:
    description = _description(kind, doc)
    return _token(doc, description["recipients"], description, kind, subject)


def _mark_document_letter(deal, recipients: list[dict]) -> list[dict]:
    """SIG-3: who gets the signed document letter — the same list `document_letters` mails to. Other people of the
    window get a Cabinet notice, which carries no employee signature."""
    from portal.services import doc_links

    mailed = {email for email, _name in doc_links.deal_recipients(deal)}
    return [
        {**p, "document_letter": "email" in p["channels"] and (p["address"] or "").strip().lower() in mailed}
        for p in recipients
    ]


def window(kind: str, doc, subject: str = "") -> dict[str, Any]:
    """Описание окна «Отправка» для счёта, договора или акта (то, что покажет экран)."""
    description = _description(kind, doc)
    recipients = description["recipients"]
    channels: list[str] = []
    for person in recipients:
        for channel in person["channels"]:
            if channel not in channels:
                channels.append(channel)
    from portal.services.doc_link_kinds import spec_of
    from sales.services.deal_numbers import request_number_of

    recipients = _mark_document_letter(doc.deal, recipients)
    sender = sender_of(doc.deal)
    return {
        "kind": kind,
        # WAY-OUT: «получателей нет» ведёт в карточку контрагента, где добавляют человека
        "company_id": doc.deal.company_id,
        # WAY-2: «make this person the request contact» is done in the window — it needs the request
        "request_number": request_number_of(doc.deal) or None,
        "number": spec_of(kind).number(doc) or "",
        "title": description["title"],
        "recipients": recipients,
        "unreachable": description.get("unreachable", []),
        "last_sent_on": _last_sent_on(kind, doc),
        "channels": channels,
        "reaches_nobody": description["reaches_nobody"],
        "from_name": sender["from_name"],
        "signature_executor_id": sender["signature_executor_id"],
        "reply_to": sender["reply_to"],
        # Входящий ящик компании добавляет почтовый сервис CRM к каждому письму документа (`merge_reply_to`).
        "reply_to_company_mailbox": True,
        "language": _language(kind, doc, recipients),
        "attachment_pdf": bool(description["attachment_pdf"]),
        "token": _token(doc, recipients, description, kind, subject),
    }


def confirmed(kind: str, doc, token: Optional[str], subject: str = "") -> Optional[str]:
    """`None` — окно подтверждено и показанное совпадает с тем, что уйдёт; иначе код отказа."""
    if not token:
        return CONFIRMATION_REQUIRED
    if not constant_time_compare(token, token_for(kind, doc, subject)):
        return WINDOW_STALE
    return None

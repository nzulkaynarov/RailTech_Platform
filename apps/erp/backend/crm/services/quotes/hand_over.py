"""«Передано клиенту вне системы» (КЛИЕНТ-ЗА-1): менеджер сам отдал КП клиенту — лично, на бумаге, в мессенджере.

Способ отправки рядом с почтой и Telegram, но без канала: ни e-mail, ни Telegram, ни кабинет не нужны. КП проходит ту же
отправку, что и обычная (`QuoteLifecycleService.send_to_client`: гейты цены и курса, заморозка, номер, срок, публичная
ссылка, стадия заявки), только письмо и сообщение бота не создаются (`channels=[]`). Записывается: как, кому, когда,
файл (скан или фото, необязательно) и кто записал — на КП (`send_report.handed_over`) и в журнал. После этого работает
«Клиент принял / отклонил» (`client_decision`).

Коды ошибок (`{"detail": CODE}`): 403 `ROLE_NOT_PERMITTED`, 404 `QUOTE_NOT_FOUND`; 400 `HOW_INVALID`,
`RECIPIENT_NAME_REQUIRED`, `OCCURRED_ON_INVALID`, `OCCURRED_ON_IN_FUTURE`, `FILE_INVALID` и коды гейтов отправки
(`QUOTE_BELOW_COST`, `FX_RATE_MISSING`, `QUOTE_HAS_UNPRICED_LINES`, `INVALID_STATUS`…).
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import Any, Optional, Tuple

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from crm.models import Quote

#: Как КП передали клиенту (контракт `HandOverHow` BFF).
HOW = ("in_person", "paper", "messenger", "other")
HOW_WORDS = {
    "in_person": "лично",
    "paper": "на бумаге",
    "messenger": "мессенджер",
    "other": "другим способом",
}
TO_MAX = 200
NOTE_MAX = 200


@dataclass(frozen=True)
class HandOverInput:
    how: str
    to_name: str
    occurred_on: str = ""
    note: str = ""
    file: Any = None


class _Refused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _validated(data: HandOverInput) -> Tuple[str, str, datetime.date, str]:
    """Поля до любой записи; возвращает (способ, кому, дата, пометка). Дата по умолчанию — сегодня, не из будущего."""
    if data.how not in HOW:
        raise _Refused("HOW_INVALID")
    to_name = (data.to_name or "").strip()
    if not to_name or len(to_name) > TO_MAX:
        raise _Refused("RECIPIENT_NAME_REQUIRED")
    raw = (data.occurred_on or "").strip()
    try:
        occurred_on = datetime.date.fromisoformat(raw) if raw else timezone.localdate()
    except ValueError:
        raise _Refused("OCCURRED_ON_INVALID") from None
    if occurred_on > timezone.localdate():
        raise _Refused("OCCURRED_ON_IN_FUTURE")
    note = (data.note or "").strip()
    if len(note) > NOTE_MAX:
        raise _Refused("NOTE_TOO_LONG")
    if data.file is not None and getattr(data.file, "size", 0):
        from core.validators import validate_document_upload

        try:
            validate_document_upload(data.file)
        except ValidationError:
            raise _Refused("FILE_INVALID") from None
    return data.how, to_name, occurred_on, note


def _store_file(quote, actor, file_obj):
    from sourcing.models import Attachment

    return Attachment.objects.create(
        file=file_obj,
        original_filename=(getattr(file_obj, "name", "") or "handed-over")[:255],
        quote=quote,
        uploaded_by=actor,
    )


def hand_over_record(quote) -> Optional[dict[str, Any]]:
    """Запись «передано клиенту» с КП (`None` — КП передавали каналами или не отправляли)."""
    report = quote.send_report if isinstance(quote.send_report, dict) else {}
    record = report.get("handed_over")
    return record if isinstance(record, dict) else None


@transaction.atomic
def _hand_over(quote_id: int, actor, data: HandOverInput) -> Quote:
    from crm.services.quotes import QuoteLifecycleService
    from crm.services.quotes._shared import _log_quote, lock_deal_then_quote

    how, to_name, occurred_on, note = _validated(data)
    quote = lock_deal_then_quote(quote_id, "status")  # заявка → КП, как у принятия и отзыва
    if quote is None:
        raise _Refused("QUOTE_NOT_FOUND")
    justification = f"Одобрено директором {quote.outgoing_number}".strip()[:500] if quote.outgoing_number else ""
    try:
        # Без каналов: письмо и сообщение бота не создаются, остальное — как при обычной отправке (все гейты на месте).
        QuoteLifecycleService.send_to_client(
            quote_id, actor, justification=justification, channels=[], handed_over=True
        )
    except ValueError as exc:
        code = str(exc)
        raise _Refused(code if code.isupper() and len(code) <= 64 else "INVALID_STATUS") from None
    quote.refresh_from_db()
    attachment = _store_file(quote, actor, data.file) if data.file is not None and data.file.size else None
    record = {
        "how": how,
        "to_name": to_name,
        "occurred_on": occurred_on.isoformat(),
        "note": note,
        "recorded_by_id": getattr(actor, "pk", None),
        "recorded_by_name": (actor.get_full_name() or actor.email) if actor is not None else "",
        "recorded_at": timezone.now().isoformat(),
        "file_attachment_id": attachment.pk if attachment else None,
        "file_name": attachment.original_filename if attachment else "",
    }
    report = dict(quote.send_report or {})
    report.update(
        {
            "requested": [],
            "sent_via": [],
            "skipped": [],
            "error": None,
            "handed_over": record,
        }
    )
    quote.send_report = report
    quote.save(update_fields=["send_report", "updated_at"])
    _log_quote(
        quote,
        actor,
        f"Передано клиенту: {HOW_WORDS[how]}, {to_name}, {occurred_on.strftime('%d.%m.%Y')}",
        note,
        event_code="quote.handed_over",
        event_params={
            "number": quote.number or quote.pk,
            "how": how,
            "to_name": to_name,
            "occurred_on": record["occurred_on"],
        },
    )
    return quote


def hand_over_to_client(quote_id: int, actor, data: HandOverInput) -> Tuple[Optional[Quote], Optional[str]]:
    """Отметить КП «Передано клиенту вне системы»; `(КП, None)` или `(None, код ошибки)`. Отказ — ничего не записано.

    Право проверяет вызывающий (`can_send_quote_to_client`, как у «Отправить клиенту»)."""
    try:
        return _hand_over(quote_id, actor, data), None
    except _Refused as refused:
        return None, refused.code

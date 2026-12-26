"""Поставка за клиента (КЛИЕНТ-ЗА-2): сотрудник записывает приёмку и претензию со слов клиента и закрывает претензию.

Клиент и поставщик вправе подключиться через кабинеты, но их отсутствие шаг не блокирует: тот же сервис, что в кабинете
(`delivery_lines.accept_delivery_line` / `dispute_delivery_line`), сотрудник — действующее лицо с источником
(`on_behalf.OnBehalf`: канал, лицо клиента, дата, файл по желанию). Следом идут те же итоги: исполнение `ACCEPTED`,
сделка `CLOSED_WON`, события шины. Право — `fulfillment.manage` (как отметки доставки). Один вызов — одна транзакция.

Повтор того же запроса тем же сотрудником (ответ потерялся, «Сохранить» нажали снова) — не ошибка и не действие.
Другой файл — уже не тот же запрос (сравнивается содержимое, не имя): отказ с `side = you`.

Коды (`{"detail": CODE}`): 403 `ROLE_NOT_PERMITTED`; 404 `NOT_FOUND`; 409 `FULFILLMENT_NOT_READY`,
`DELIVERY_LINE_ALREADY_ACCEPTED`, `DELIVERY_LINE_ALREADY_DISPUTED`, `DELIVERY_LINE_NOT_DELIVERED`,
`DELIVERY_LINE_NOT_SHIPPED`, `DELIVERY_LINE_NOT_DISPUTED` (причина и выход — `refusal_details`); 400 `RECORD_ACTION_INVALID`, `LINE_NOT_FOUND`, `REASON_REQUIRED`, `NOTE_REQUIRED`,
`RESOLUTION_INVALID`, `CHANNEL_INVALID`, `COUNTERPARTY_PERSON_REQUIRED`, `OCCURRED_ON_INVALID`, `OCCURRED_ON_IN_FUTURE`,
`EVIDENCE_INVALID`.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Optional, Tuple

from django.core.exceptions import ValidationError
from django.db import transaction

from crm.services.quotes.on_behalf import build_on_behalf

ACTIONS = ("accept", "claim", "settle")

HTTP_STATUS = {
    "ROLE_NOT_PERMITTED": 403,
    "NOT_FOUND": 404,
    "FULFILLMENT_NOT_READY": 409,
    "DELIVERY_LINE_ALREADY_ACCEPTED": 409,
    "DELIVERY_LINE_ALREADY_DISPUTED": 409,
    "DELIVERY_LINE_NOT_DELIVERED": 409,
    "DELIVERY_LINE_NOT_SHIPPED": 409,
    "DELIVERY_LINE_NOT_DISPUTED": 409,
}


@dataclass(frozen=True)
class ClientRecord:
    action: str
    line_nos: tuple = ()
    channel: str = ""
    counterparty_person: str = ""
    occurred_on: str = ""
    note: str = ""
    outcome: str = ""
    evidence: Any = None


class _Refused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class _Repeated(Exception):
    """Это уже записано этим же запросом: откатить всё начатое и ответить успехом без событий и строк журнала."""


def _evidence(file_obj) -> None:
    if file_obj is None:
        return
    from core.validators import validate_document_upload

    try:
        if not getattr(file_obj, "size", 0):
            raise ValidationError("empty")
        validate_document_upload(file_obj)
    except ValidationError:
        raise _Refused("EVIDENCE_INVALID") from None


def _source(actor, data: ClientRecord, **evidence):
    try:
        return build_on_behalf(actor, data.channel, data.counterparty_person, data.occurred_on, data.note, **evidence)
    except ValueError as error:
        raise _Refused(str(error)) from None


def _digest(file_obj) -> str:
    digest = hashlib.sha256()
    file_obj.seek(0)
    for chunk in iter(lambda: file_obj.read(64 * 1024), b""):
        digest.update(chunk)
    file_obj.seek(0)
    return digest.hexdigest()


def _same_file(lines: list, file_obj) -> bool:
    """Приложенный к повтору файл — тот же по содержимому, что сохранён при записи (без файла сравнивать нечего)."""
    from sourcing.models import Attachment

    if file_obj is None:
        return True
    ids = {line.decision_meta.get("evidence_attachment_id") for line in lines}
    stored = list(Attachment.objects.filter(pk__in=ids - {None}))
    if not stored or len(stored) != len(ids):
        return False
    wanted = _digest(file_obj)
    try:
        return all(row.file.size == file_obj.size and _digest(row.file) == wanted for row in stored)
    except OSError:
        return False  # сохранённого файла не прочитать — молча считать запрос повтором нельзя


def _repeats(lines: list, actor, data: ClientRecord) -> bool:
    """Все строки запроса уже решены именно так: тот же сотрудник, решение, источник (канал, лицо, дата, файл) и текст.
    Всё остальное — другой человек, клиент в Кабинете, другое решение или источник — не повтор."""
    from sales.models import DeliveryLineStatus

    if data.action == "settle":
        return all(
            line.status == DeliveryLineStatus.ACCEPTED
            and line.resolution == data.outcome
            and line.resolution_note == data.note.strip()
            and (line.decision_meta.get("settlement") or {}).get("recorded_by_id") == actor.pk
            for line in lines
        )
    name = (getattr(data.evidence, "name", "") or "evidence")[:255] if data.evidence is not None else ""
    kind, status = {
        "accept": ("accepted", DeliveryLineStatus.ACCEPTED),
        "claim": ("claim", DeliveryLineStatus.DISPUTED),
    }[data.action]
    wanted = _source(actor, data, evidence_name=name).meta(kind)
    same = ("channel", "counterparty_person", "occurred_on", "comment", "recorded_by_id", "evidence_name")
    return all(
        line.status == status
        and line.decision_meta.get("kind") == kind
        and all(line.decision_meta.get(key) == wanted[key] for key in same)
        and (kind != "claim" or line.remark == data.note.strip())
        for line in lines
    ) and _same_file(lines, data.evidence)


def _on_behalf(actor, data: ClientRecord, deal_id: int):
    """Источник со слов клиента; файл — вложение сделки (по желанию)."""
    _evidence(data.evidence)
    attachment = None
    if data.evidence is not None:
        from sourcing.models import Attachment

        attachment = Attachment.objects.create(
            file=data.evidence,
            original_filename=(getattr(data.evidence, "name", "") or "evidence")[:255],
            deal_id=deal_id,
            uploaded_by=actor,
        )
    return _source(
        actor,
        data,
        evidence_attachment_id=attachment.pk if attachment else None,
        evidence_name=attachment.original_filename if attachment else "",
    )


def _lines(deal_id: int, line_nos: tuple) -> list:
    from sales.models import DeliveryLine, Fulfillment
    from sales.services.delivery_lines import sync_delivery_lines

    fulfillment = Fulfillment.objects.select_related("status").filter(deal_id=deal_id).first()
    if fulfillment is None:
        raise _Refused("FULFILLMENT_NOT_READY")
    sync_delivery_lines([fulfillment])
    # Строки под блокировкой: второе окно ждёт первое и читает уже его решение, а не повторяет запись молча.
    lines = list(DeliveryLine.objects.select_for_update().filter(deal_id=deal_id).order_by("line_no"))
    if line_nos:
        wanted = set(line_nos)
        if not wanted <= {line.line_no for line in lines}:
            raise _Refused("LINE_NOT_FOUND")
        lines = [line for line in lines if line.line_no in wanted]
    return lines


@transaction.atomic
def _record(deal_id: int, actor, data: ClientRecord) -> None:
    from sales.models import DeliveryLineStatus
    from sales.services import delivery_lines as svc

    if data.action not in ACTIONS:
        raise _Refused("RECORD_ACTION_INVALID")
    if data.action == "settle":
        (line,) = _single(_lines(deal_id, data.line_nos))
        if _repeats([line], actor, data):
            raise _Repeated
        _, error = svc.settle_delivery_line(line.pk, actor, data.outcome, data.note)
        if error:
            raise _Refused(error)
        return
    lines = _lines(deal_id, data.line_nos)
    if data.action == "claim":
        _single(lines)
    # под той же блокировкой строк и до файла: повтор не заводит ни вложения, ни записей
    if lines and _repeats(lines, actor, data):
        raise _Repeated
    on_behalf = _on_behalf(actor, data, deal_id)
    if data.action == "claim":
        (line,) = lines
        _, error = svc.dispute_delivery_line(line.pk, None, data.note, on_behalf=on_behalf)
        if error:
            raise _Refused(error)
        return
    # Приёмка: названные строки или все доставленные. Названная строка, не ждущая приёмки, и поставка без единой
    # такой строки — отказ с причиной: окно устарело или товар ещё не у клиента.
    todo = [line for line in lines if line.status == DeliveryLineStatus.DELIVERED]
    waiting = [line.status for line in lines if line.status != DeliveryLineStatus.DELIVERED]
    if (data.line_nos and waiting) or not todo:
        raise _Refused(svc.line_state_refusal(waiting))
    for line in todo:
        _, error = svc.accept_delivery_line(line.pk, None, on_behalf=on_behalf)
        if error:
            raise _Refused(error)


def _single(lines: list) -> list:
    if len(lines) != 1:
        raise _Refused("LINE_NOT_FOUND")
    return lines


def record_client_delivery(deal_id: int, actor, data: ClientRecord) -> Tuple[bool, Optional[str]]:
    """Записать приёмку, претензию или итог претензии; `(True, None)` или `(False, код)`. Отказ — всё откатывается."""
    from sales.models import Deal
    from sales.services.delivery_progress import may_mark

    if not may_mark(actor):
        return False, "ROLE_NOT_PERMITTED"
    if not Deal.objects.filter(pk=deal_id).exists():
        return False, "NOT_FOUND"
    try:
        _record(deal_id, actor, data)
    except _Repeated:
        return True, None
    except _Refused as refused:
        return False, refused.code
    return True, None


#: Отказ «уже решено» → в каком состоянии искать строку и какая запись журнала говорит, кто это сделал.
_DECIDED = {
    "DELIVERY_LINE_ALREADY_ACCEPTED": ("accepted", ("delivery.line_accepted", "delivery.line_settled")),
    "DELIVERY_LINE_ALREADY_DISPUTED": ("disputed", ("delivery.line_disputed",)),
    "DELIVERY_LINE_NOT_DISPUTED": ("accepted", ("delivery.line_settled",)),
}


def _decision_log(deal_id: int, codes: tuple, line_ids: list):
    """Последняя запись журнала о решении по этим строкам или `None`."""
    from sales.models import ActivityLog

    return (
        ActivityLog.objects.filter(deal_id=deal_id, event_code__in=codes, event_params__line_id__in=line_ids)
        .select_related("user", "contact")
        .order_by("-timestamp", "-id")
        .first()
    )


def _staff_name(user) -> str:
    return (user.get_full_name() or "").strip() or user.email


def _decider(deal_id: int, status: str, codes: tuple, line_nos: tuple, actor) -> dict:
    """Кто и когда уже решил строку: `{by, side, at}` по последней записи журнала (`side` — `you`, `staff` или
    `client`); не нашли — пусто."""
    from sales.models import DeliveryLine

    lines = DeliveryLine.objects.filter(deal_id=deal_id, status=status)
    if line_nos:
        lines = lines.filter(line_no__in=line_nos)
    log = _decision_log(deal_id, codes, list(lines.values_list("pk", flat=True)))
    if log is None:
        return {}
    at = log.timestamp.isoformat()
    if log.user_id:
        side = "you" if actor is not None and log.user_id == actor.pk else "staff"
        return {"by": _staff_name(log.user), "side": side, "at": at}
    name = (log.contact.name or "").strip() if log.contact_id else ""
    return {"by": name, "side": "client", "at": at} if name else {}


def portal_decision(line, contact) -> dict:
    """WAY-ACCEPT-2: почему клиенту отказано по строке — `{state, side, by, at}` для Кабинета. `state` — `accepted`,
    `disputed`, `settled` (претензию закрыл сотрудник), `not_delivered` или `not_shipped`; `side` — `you` (этот
    контакт), `colleague` (другой человек компании клиента) или `staff` (сотрудник, со слов клиента)."""
    from sales.models import DeliveryLineStatus
    from sales.services.delivery_lines import NOT_DELIVERED, line_state_refusal

    empty = {"side": None, "by": None, "at": None}
    if line.status == DeliveryLineStatus.ACCEPTED:
        state = "settled" if line.resolution else "accepted"
        codes = ("delivery.line_accepted", "delivery.line_settled")
    elif line.status == DeliveryLineStatus.DISPUTED:
        state, codes = "disputed", ("delivery.line_disputed",)
    else:
        refused = line_state_refusal([line.status])
        return {"state": "not_delivered" if refused == NOT_DELIVERED else "not_shipped", **empty}
    log = _decision_log(line.deal_id, codes, [line.pk])
    if log is None:
        return {"state": state, **empty}
    at = log.timestamp.isoformat()
    if log.user_id:
        # почту сотрудника клиенту не называем: без имени — только «наш сотрудник»
        return {"state": state, "side": "staff", "by": (log.user.get_full_name() or "").strip() or None, "at": at}
    if not log.contact_id:  # the author's account is gone: the time stays, nobody is named or guessed
        return {"state": state, "side": None, "by": None, "at": at}
    side = "you" if contact is not None and log.contact_id == contact.pk else "colleague"
    name = (log.contact.name or "").strip()
    return {"state": state, "side": side, "by": name or None, "at": at}


def refusal_details(deal_id: int, code: str, line_nos: tuple = (), actor=None) -> dict:
    """WAY-OUT: что добавить к отказу по строке — кто и когда уже решил (`by`, `side`, `at`) или кто делает следующий шаг (`who_can`:
    отгружает и отмечает «Доставлено»)."""
    from sales.models import Deal
    from sales.services.delivery_lines import NOT_DELIVERED, NOT_SHIPPED

    from crm.services.projects import delivery_markers

    if code in (NOT_DELIVERED, NOT_SHIPPED):
        return {"who_can": delivery_markers(Deal.objects.get(pk=deal_id))}
    if code in _DECIDED:
        status, codes = _DECIDED[code]
        return _decider(deal_id, status, codes, line_nos, actor)
    return {}


def line_actions(line, user) -> list:
    """Действия по строке для карточки проекта: приёмка и претензия у доставленной, итог — у оспоренной."""
    from sales.models import DeliveryLineStatus
    from sales.services.delivery_lines import claim_refusal
    from sales.services.delivery_progress import may_mark

    if not may_mark(user):
        return []
    if line.status == DeliveryLineStatus.DELIVERED:
        return ["accept", *(["claim"] if claim_refusal(line) is None else [])]
    if line.status == DeliveryLineStatus.DISPUTED:
        return ["settle"]
    return []


def claim_times(deal) -> dict:
    """CLAIM-LATE-2: `{line id: when its claim was filed}`, by the journal — `accepted_at` moves when it is settled."""
    from sales.models import ActivityLog

    rows = ActivityLog.objects.filter(deal=deal, event_code="delivery.line_disputed").order_by("pk")
    return {params.get("line_id"): at for params, at in rows.values_list("event_params", "timestamp")}


def line_record(line, claimed_at=None) -> Optional[dict]:
    """Кто записал решение по строке, откуда оно и текст претензии (карточка проекта). `None` — решения нет или клиент
    сам принял строку. Претензию клиента из кабинета показывают всем, кто видит карточку: `kind` пуст."""
    meta = line.decision_meta if isinstance(line.decision_meta, dict) else {}
    settled = meta.get("settlement") if isinstance(meta.get("settlement"), dict) else {}
    from sales.models import DeliveryLineStatus

    open_claim = line.status == DeliveryLineStatus.DISPUTED and bool(line.remark)
    if not meta.get("channel") and not settled and not line.resolution and not open_claim:
        return None
    claim = line.remark if meta.get("kind") == "claim" or line.resolution or open_claim else ""
    return {
        "kind": meta.get("kind") or "",
        "recorded_by_name": meta.get("recorded_by_name") or "",
        "channel": meta.get("channel") or "",
        "counterparty_person": meta.get("counterparty_person") or "",
        "occurred_on": meta.get("occurred_on"),
        "evidence_name": meta.get("evidence_name") or "",
        "claim": claim,
        "claimed_at": claimed_at if claim else None,
        "resolution": line.resolution or "",
        "resolution_note": line.resolution_note or "",
        "settled_by_name": settled.get("recorded_by_name") or "",
    }


__all__ = [
    "ClientRecord",
    "HTTP_STATUS",
    "line_actions",
    "line_record",
    "portal_decision",
    "record_client_delivery",
    "refusal_details",
]

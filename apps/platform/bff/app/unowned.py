"""«Без ответственного» (RESP-3b): объекты, чей ответственный отключён или служебная запись, —
одним списком из CRM, ERP и EDS.

BFF не решает: что считать объектом без ответственного, кто видит и кто может передать — в системах
(CRM — держатель «распоряжаться чужими лидами», ERP — тот, кто ведёт заявки, EDS — автор резолюции
или держатель `letters.resolve`). Здесь — сбор трёх ответов, склейка и передача принявшему тем
действием системы, которое уже есть: CRM `/unowned/hand-over`, ERP «Передать коллеге», EDS
«Перепоручить». Система отказала в праве — её строк нет; не ответила — `partial`.
"""

from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import structlog

from app.clients.crm_proxy import crm_error
from app.clients.eds import eds_error
from app.errors import PlatformError
from app.feeds.numbers import (
    client_path,
    lead_ref,
    letter_task_path,
    mail_ref,
    outgoing_document_path,
    quote_route_path,
    request_path,
)
from app.feeds.text import segment
from app.schemas_unowned import UnownedItem, UnownedList, UnownedProposed

log = structlog.get_logger()
Call = Callable[..., Awaitable[httpx.Response]]
CRM_PATH, ERP_PATH, EDS_PATH = "/api/v1/unowned", "/api/v1/calc/orphans/", "/api/v1/orphans"


async def _read(call: Call, backend: str, path: str) -> tuple[Any | None, bool]:
    """(тело, сбой): отказ в праве (403) — «для вас пусто», не сбой; 5xx и обрыв — сбой."""
    try:
        response = await call(backend, "GET", path)
    except (httpx.HTTPError, PlatformError):
        log.warning("unowned_source_failed", backend=backend)
        return None, True
    if response.status_code in (401, 403):
        return None, False
    if response.status_code != 200:
        return None, True
    try:
        return response.json(), False
    except ValueError:
        return None, True


def _proposed(raw: Any) -> UnownedProposed | None:
    if isinstance(raw, dict) and isinstance(raw.get("id"), int):
        return UnownedProposed(id=str(raw["id"]), name=str(raw.get("name") or ""))
    return None


Reader = Callable[[Any, str], Awaitable[tuple[Any | None, bool]]]


def _crm_path(kind: str, object_id: int) -> str | None:
    """The screen of the row; a CRM deal has none — the row is only handed over."""
    if kind == "lead":
        return lead_ref(object_id, None).path
    if kind == "client":
        return client_path(object_id)
    if kind == "mail":
        return mail_ref(object_id, "", None).path
    return None


def _step_path(row: dict[str, Any]) -> str | None:
    """A visa opens its document's approval card; a quote route has none and opens by the route id.
    Both cards read the document first, so a closed document means no link. A viewer whom EDS keeps
    out of the route still reads a document open to him in the register. The step is passed on from
    the row in every case."""
    can_open = row.get("can_open") is True
    document_id = row.get("document_id")
    if not (isinstance(document_id, str) and document_id):
        return quote_route_path(str(row["id"])) if can_open else None
    if row.get("document_visible") is not True:
        return None
    if can_open:
        return f"/eds/approvals/{segment(document_id)}"
    return outgoing_document_path(document_id)


async def collect(call: Call) -> UnownedList:
    async def read(backend: str, path: str) -> tuple[Any | None, bool]:
        return await _read(call, backend, path)

    return await collect_with(read)


def _crm_id(value: Any) -> str | None:
    return str(value) if isinstance(value, int) and value > 0 else None


async def collect_with(read: Reader) -> UnownedList:
    """Список из трёх систем; `read(backend, path)` отдаёт (тело, сбой) — прямой вызов или кэш
    Главной."""
    items: list[UnownedItem] = []
    failed = False

    body, bad = await read("crm", CRM_PATH)
    failed |= bad
    if isinstance(body, dict):
        raw_proposals = body.get("proposed")
        proposals: dict[str, Any] = raw_proposals if isinstance(raw_proposals, dict) else {}
        for row in body.get("items") or []:
            kind = row["kind"]
            former = row.get("former") or {}
            items.append(
                UnownedItem(
                    key=f"crm:{kind}:{row['id']}",
                    system="crm",
                    kind=kind,
                    id=str(row["id"]),
                    title=str(row.get("title") or ""),
                    former=former.get("name"),
                    former_id=str(former["id"]) if former.get("id") is not None else None,
                    proposed=_proposed(proposals.get(str(former.get("id")))),
                    path=_crm_path(kind, int(row["id"])),
                )
            )

    body, bad = await read("erp", ERP_PATH)
    failed |= bad
    for row in (body or {}).get("results", []) if isinstance(body, dict) else []:
        items.append(
            UnownedItem(
                key=f"erp:request:{row['id']}",
                system="erp",
                kind="request",
                id=str(row["id"]),
                title=f"{row.get('number') or ''} {row.get('title') or ''}".strip(),
                former=row.get("former"),
                former_id=str(row["former_crm_user_id"]) if row.get("former_crm_user_id") else None,
                path=request_path(str(row["number"])) if row.get("number") else None,
            )
        )

    body, bad = await read("eds", EDS_PATH)
    failed |= bad
    for row in (body or {}).get("items", []) if isinstance(body, dict) else []:
        items.append(
            UnownedItem(
                key=f"eds:instruction:{row['id']}",
                system="eds",
                kind="instruction",
                id=str(row["id"]),
                title=f"{row.get('letter_number') or ''} · {row.get('subject') or ''}".strip(" ·"),
                former=(row.get("person") or {}).get("full_name") or None,
                former_id=_crm_id((row.get("person") or {}).get("crm_user_id")),
                path=letter_task_path(str(row["letter_id"])),
            )
        )
    for row in (body or {}).get("steps", []) if isinstance(body, dict) else []:
        items.append(
            UnownedItem(
                key=f"eds:approval:{row['id']}",
                system="eds",
                kind="approval",
                id=str(row["id"]),
                title=f"{row.get('title') or ''} · {row.get('label') or ''}".strip(" ·"),
                former=(row.get("person") or {}).get("full_name") or None,
                former_id=_crm_id((row.get("person") or {}).get("crm_user_id")),
                path=_step_path(row),
            )
        )
    return UnownedList(items=items, total=len(items), partial=failed)


def _bad_key(key: str) -> PlatformError:
    return PlatformError(
        "VALIDATION_FAILED",
        "Ключ строки не разобрать: обновите страницу.",
        status_code=422,
        reason="bad_key",
        details={"fields": ["keys"], "key": key},
    )


def _parse(key: str) -> tuple[str, str, str]:
    parts = key.split(":", 2)
    if len(parts) != 3 or parts[0] not in ("crm", "erp", "eds") or not parts[2]:
        raise _bad_key(key)
    system, kind, object_id = parts
    if system != "eds" and not object_id.isdigit():
        raise _bad_key(key)
    return system, kind, object_id


async def hand_over(call: Call, key: str, to_user_id: str) -> None:
    system, kind, object_id = _parse(key)
    target = int(to_user_id)
    if system == "crm":
        response = await call(
            "crm",
            "POST",
            f"{CRM_PATH}/hand-over",
            json={"kind": kind, "id": int(object_id), "to_user_id": target},
        )
        if response.status_code != 204:
            raise crm_error(response)
    elif system == "eds" and kind == "approval":
        response = await call(
            "eds",
            "POST",
            f"/api/v1/approvals/{object_id}/reassign-step",
            json={"crm_user_id": target},
        )
        if response.status_code != 204:
            raise eds_error(response)
    elif system == "eds":
        response = await call(
            "eds",
            "POST",
            f"/api/v1/instructions/{object_id}/reassign",
            json={"crm_user_id": target},
        )
        if response.status_code != 200:
            raise eds_error(response)
    else:
        await _erp_request(call, int(object_id), target)


async def _erp_request(call: Call, deal_id: int, crm_user_id: int) -> None:
    """ERP знает своих пользователей: коллега из CRM переводится в ERP по списку тех, кому заявку
    можно передать."""
    from app.api.erp_calc import calc_error

    options = await call("erp", "GET", f"/api/v1/calc/{deal_id}/executors/")
    if options.status_code != 200:
        raise calc_error(options)
    mine = next(
        (o for o in options.json().get("results", []) if o.get("crm_user_id") == crm_user_id), None
    )
    if mine is None:
        raise PlatformError(
            "VALIDATION_FAILED",
            "Этот сотрудник не ведёт заявки: выберите другого.",
            status_code=422,
            source="erp",
            details={"reason": "executor_not_eligible", "fields": ["to_user_id"]},
        )
    response = await call(
        "erp", "POST", f"/api/v1/calc/{deal_id}/executor/", json={"executor": mine["id"]}
    )
    if response.status_code != 200:
        raise calc_error(response)


async def hand_over_many(
    call: Call, keys: list[str], to_user_id: str
) -> tuple[int, list[tuple[str, str]]]:
    """Одна передача — один вызов страницы: строки идут по очереди,
    отказ одной не стопорит остальные. Не передано ничего — первый отказ уходит как есть
    (с «кто может»); иначе — число переданных и список отказов."""
    handed = 0
    refused: list[tuple[str, str]] = []
    first: PlatformError | None = None
    for key in dict.fromkeys(keys):
        try:
            await hand_over(call, key, to_user_id)
            handed += 1
        except PlatformError as error:
            refused.append((key, error.body.reason or error.body.code))
            first = first or error
    if handed == 0 and first is not None:
        raise first
    return handed, refused


async def close_instruction(call: Call, key: str, reason: str | None) -> None:
    """Закрыть поручение отключённого (EDS): причина по умолчанию — «Исполнитель отключён»."""
    _, _, object_id = _parse(key)
    response = await call(
        "eds",
        "POST",
        f"/api/v1/instructions/{object_id}/close",
        json={"reason": (reason or "").strip() or "Исполнитель отключён"},
    )
    if response.status_code != 200:
        raise eds_error(response)

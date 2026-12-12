"""Admin · Должности: очередь «не из справочника» (DM-POSITIONS-1; контракт: tag `admin`).

Справочник должностей ведёт ERP (PTY-15), код у сотрудника — CRM. Сведения «кто с каким текстом»
есть
только в CRM: BFF берёт сводку у неё, а создание должности и привязку делает через API систем —
без общих таблиц. Права и правило «не выше своего уровня» решают системы (ERP `settings.edit`,
CRM `users:write`); привязка недоступных сотрудников пропускается и считается в `skipped`.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends

from app.clients.crm_users import crm_error
from app.deps import Authed, require
from app.errors import PlatformError, backend_reason, from_backend
from app.schemas_positions import (
    PositionAddIn,
    PositionLinkIn,
    PositionLinkResult,
    UnlistedPosition,
    UnlistedPositionList,
    suggest_code,
)

router = APIRouter(tags=["admin"])

Reader = Annotated[Authed, Depends(require("admin", "read"))]
Writer = Annotated[Authed, Depends(require("admin", "full"))]
ERP_DICTIONARY = "/api/v1/dictionaries/staff-positions"


async def _taken_codes(authed: Authed) -> list[str]:
    """Коды справочника, включая выключенные; ERP не ответил — без проверки занятости."""
    try:
        response = await authed.call(
            "erp", "GET", ERP_DICTIONARY, params={"include_hidden": "true"}
        )
        if response.status_code != 200:
            return []
        return [str(row["code"]) for row in response.json().get("items", [])]
    except (PlatformError, ValueError, KeyError, TypeError, AttributeError):
        return []


async def _bind(authed: Authed, text: str, code: str) -> PositionLinkResult:
    response = await authed.call(
        "crm", "POST", "/api/v1/users/positions/link", json={"text": text, "code": code}
    )
    if response.status_code != 200:
        raise crm_error(response)
    body: dict[str, Any] = response.json()
    return PositionLinkResult(bound=int(body["bound"]), skipped=int(body["skipped"]))


@router.get(
    "/admin/staff-positions/unlisted",
    response_model=UnlistedPositionList,
    operation_id="listUnlistedStaffPositions",
)
async def list_unlisted(authed: Reader) -> UnlistedPositionList:
    """Тексты должностей сотрудников без должности из справочника и число людей с каждым."""
    response = await authed.call("crm", "GET", "/api/v1/users/positions/unlisted")
    if response.status_code != 200:
        raise crm_error(response)
    rows: list[dict[str, Any]] = response.json()
    taken = await _taken_codes(authed) if rows else []
    items: list[UnlistedPosition] = []
    for row in rows:
        code = suggest_code(str(row["text"]), taken)
        taken.append(code)  # два текста не получают один предложенный код
        items.append(
            UnlistedPosition(text=str(row["text"]), count=int(row["count"]), suggested_code=code)
        )
    return UnlistedPositionList(items=items)


@router.post(
    "/admin/staff-positions/unlisted/add",
    response_model=PositionLinkResult,
    operation_id="addUnlistedStaffPosition",
)
async def add_unlisted(body: PositionAddIn, authed: Writer) -> PositionLinkResult:
    """Создать должность (название по-русски — этот текст) и привязать к ней всех с этим текстом.

    Занятый код — 409 `CONFLICT` с `details.reason = code_taken`: поправьте код и повторите."""
    created = await authed.call(
        "erp",
        "POST",
        ERP_DICTIONARY,
        json={"code": body.code, "name": {"ru": " ".join(body.text.split())}},
    )
    if created.status_code != 201:
        err = from_backend("erp", created)
        reason = backend_reason(created)
        if reason and err.body.details is not None:
            err.body.details["reason"] = reason
        raise err
    return await _bind(authed, body.text, body.code)


@router.post(
    "/admin/staff-positions/unlisted/link",
    response_model=PositionLinkResult,
    operation_id="linkUnlistedStaffPosition",
)
async def link_unlisted(body: PositionLinkIn, authed: Writer) -> PositionLinkResult:
    """Привязать всех с этим текстом к существующей должности из справочника."""
    return await _bind(authed, body.text, body.code)

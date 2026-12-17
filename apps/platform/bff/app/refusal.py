"""Отказ называет выход (WAY-OUT): причина, кто может, что сделать — одна форма отказов BFF.

Список «кто может» берётся из CRM `/team/holders` (шов ACCESS-HINT, второго нет): имя и
должность, без почты, телефона и идентификаторов; спрашивающего, владельца и служебных
записей в списке нет (правило CRM).
"""

from collections.abc import Awaitable, Callable
from typing import Any, Literal

import httpx
from pydantic import BaseModel

from app.errors import PlatformError


class RefusalPerson(BaseModel):
    """Кто может: имя и должность, больше ничего (схема `RefusalPerson` контракта)."""

    name: str
    position: str | None = None


NextAction = Literal["remind", "ask", "take", "open"]
Call = Callable[..., Awaitable[httpx.Response]]

_FORBIDDEN_TEXT = "Раздел или действие не положены вашей роли."


async def holder_rows(call: Call, resource: str, need: str) -> list[dict[str, Any]] | None:
    """Строки CRM «кто держит раздел не ниже `need`»; не прочиталось — `None` («не известно»).

    403 CRM — у спрашивающего раздел есть: `PlatformError` «подсказки не нужно».
    """
    try:
        response = await call(
            "crm", "GET", "/api/v1/team/holders", params={"section": resource, "level": need}
        )
    except PlatformError:
        return None
    if response.status_code == 403:
        raise not_for_holder()
    if response.status_code != 200:
        return None
    return list(response.json())


async def grantor_rows(call: Call, resource: str, need: str) -> list[dict[str, Any]] | None:
    """Строки CRM «кто может выдать раздел» (правило выдачи, ADR-0033 п. 6); нет — `None`."""
    try:
        response = await call(
            "crm", "GET", "/api/v1/team/granters", params={"section": resource, "level": need}
        )
    except PlatformError:
        return None
    if response.status_code == 403:
        raise not_for_holder()  # раздел у спрашивающего есть: список держателей ему не отдаём
    if response.status_code != 200:
        return None
    return list(response.json())


def not_for_holder() -> PlatformError:
    return PlatformError(
        "FORBIDDEN", "Раздел у вас есть: подсказки об отказе не нужно.", status_code=403
    )


def who_can_of(rows: list[dict[str, Any]] | None) -> list[dict[str, str]] | None:
    """Только имя и должность: ни почты, ни телефона, ни идентификаторов."""
    if rows is None:
        return None
    people: list[dict[str, str]] = []
    for row in rows:
        name = str(row.get("full_name") or row.get("name") or "").strip()
        if not name or "@" in name or name.startswith("Сотрудник #"):
            continue  # у записи нет имени: почта и «Сотрудник #N» людьми не называем
        position = str(row.get("position") or "").strip()
        people.append({"name": name, **({"position": position} if position else {})})
    return people


def next_action(
    action: NextAction, label: str | None = None, target: str | None = None
) -> dict[str, str]:
    return {
        "action": action,
        **({"label": label} if label else {}),
        **({"target": target} if target else {}),
    }


async def forbidden_for(
    call: Call,
    resource: str,
    need: str,
    *,
    message: str = _FORBIDDEN_TEXT,
    reason: str | None = None,
) -> PlatformError:
    """403 «нет права на раздел»: `details.resource/need` и `who_can` — те, у кого раздел есть.

    Список не прочитался (или раздел у спрашивающего есть) — без `who_can`: экран запросит сам.
    """
    try:
        people = who_can_of(await holder_rows(call, resource, need))
    except Exception:  # noqa: BLE001 — подсказка к отказу не должна превращать 403 в 500
        people = None
    return PlatformError(
        "FORBIDDEN",
        message,
        status_code=403,
        details={"resource": resource, "need": need},
        reason=reason,
        who_can=people,
    )


#: Кто решает шаг без человека в ERP: резолюция письма и одобрение КП — разделы каталога
_STEP_SECTION = {"resolution": "eds.inbox", "quote_approval": "eds.drafts"}


async def name_step_deciders(call: Call, waiting: Any) -> None:
    """«Сейчас ждём»: шаг без человека в ERP называет тех, кто его решает (шов ACCESS-HINT)."""
    section = _STEP_SECTION.get(getattr(waiting, "step", ""))
    if section is None:
        return
    try:
        rows = await holder_rows(call, section, "full")
    except Exception:  # noqa: BLE001 — подсказка не должна ронять карточку
        return
    people = who_can_of(rows)
    if people is not None:
        waiting.who_can = [RefusalPerson(**p) for p in people]


#: Право шага маршрута EDS -> раздел каталога Платформы, чьи держатели его решают
_STEP_PERMISSION_SECTION = {
    "payments.confirm": "eds.payments",
    "memos.approve": "eds.memo.approve",
    "approvals.decide": "eds.drafts",
}


_STEP_ELSEWHERE = "Шаг назначен другому сотруднику."


async def name_current_step_holders(
    call: Call,
    error: PlatformError,
    load_route: Callable[[], Awaitable[Any]],
) -> PlatformError:
    """`not_your_step`: шаг ждёт другого — называем исполнителя ТЕКУЩЕГО шага маршрута EDS.

    Порядок: (1) именованный исполнитель шага (имя в самом шаге или адресат служебки, чей
    `crm_user_id` назначен на шаг) — данные EDS, CRM не нужен; (2) у шага только право — держатели
    раздела этого права по правилу ACCESS-HINT, но только тому, у кого раздела нет; (3) раздел у
    спрашивающего есть (CRM отвечает 403) или данных нет — без имён, текст «шаг назначен другому
    сотруднику». `load_route` отдаёт `(маршрут, адресат | None)`; не прочиталось — отказ как был.
    """
    details = error.body.details or {}
    if details.get("reason") != "not_your_step" or error.body.who_can is not None:
        return error
    try:
        approval, addressee = await load_route()
        steps = approval.get("steps") if isinstance(approval, dict) else None
        current = next(
            (s for s in steps or [] if isinstance(s, dict) and s.get("status") == "current"), None
        )
        assignee = (current or {}).get("assignee")
        if not isinstance(assignee, dict):
            return error
        named = _named_assignee(assignee, addressee)
        if named is not None:
            error.body.who_can = [named]
            return error
        permission = assignee.get("permission")
        section = _STEP_PERMISSION_SECTION.get(permission) if isinstance(permission, str) else None
        people = who_can_of(await holder_rows(call, section, "full")) if section else None
    except Exception:  # noqa: BLE001 — подсказка не должна менять отказ (403 CRM — раздел у спрашивающего есть)
        people = None
    if people:
        error.body.who_can = people
    else:
        error.body.message = _STEP_ELSEWHERE
    return error


def _named_assignee(assignee: dict[str, Any], addressee: Any) -> dict[str, str] | None:
    """Исполнитель шага по имени: имя в шаге, иначе адресат служебки с тем же `crm_user_id`."""
    people = who_can_of([assignee])
    if people:
        return people[0]
    uid = assignee.get("crm_user_id")
    if uid is not None and isinstance(addressee, dict) and addressee.get("crm_user_id") == uid:
        found = who_can_of([addressee])
        return found[0] if found else None
    return None

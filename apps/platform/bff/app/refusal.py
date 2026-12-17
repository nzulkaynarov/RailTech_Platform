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


async def holder_rows(
    call: Call, resource: str, need: str, *, peers: bool = False
) -> list[dict[str, Any]] | None:
    """Строки CRM «кто держит раздел не ниже `need`»; не прочиталось — `None` («не известно»).

    403 CRM — у спрашивающего раздел есть: `PlatformError` «подсказки не нужно». `peers` — отказ
    в шаге («не ваш шаг»): раздел у спрашивающего есть, нужны остальные его держатели, CRM
    отвечает списком без 403.
    """
    params: dict[str, str] = {"section": resource, "level": need}
    if peers:
        params["peers"] = "true"
    try:
        response = await call("crm", "GET", "/api/v1/team/holders", params=params)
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
        rows = await holder_rows(call, section, "full", peers=True)
    except Exception:  # noqa: BLE001 — подсказка не должна ронять карточку
        return
    people = who_can_of(rows)
    if people is not None:
        waiting.who_can = [RefusalPerson(**p) for p in people]


async def name_holders_on_refusal(
    call: Call, error: PlatformError, reasons: dict[str, str]
) -> PlatformError:
    """Объектный отказ (`not_your_step`: шаг ждёт другого) называет держателей раздела шага.

    `reasons`: подкод отказа -> раздел каталога, чьи держатели решают такой шаг. Нет подкода
    в таблице или список не прочитался — отказ уходит как был.
    """
    details = error.body.details or {}
    section = reasons.get(str(details.get("reason") or ""))
    if section is None or error.body.who_can is not None:
        return error
    try:
        people = who_can_of(await holder_rows(call, section, "full", peers=True))
    except Exception:  # noqa: BLE001 — подсказка не должна менять отказ
        return error
    if people is not None:
        error.body.who_can = people
    return error


async def name_deal_holders(call: Call, error: PlatformError, section: str) -> PlatformError:
    """Отказ домена в действии по сделке (ERP 403: «нет права на счёт, договор, акт») называет
    держателей раздела сделки: тот же шов, что у `forbidden_for`; список не прочитался — как был."""
    if error.body.code != "FORBIDDEN" or error.body.who_can is not None:
        return error
    try:
        people = who_can_of(await holder_rows(call, section, "full", peers=True))
    except Exception:  # noqa: BLE001 — подсказка не должна менять отказ
        return error
    if people is not None:
        error.body.who_can = people
    return error

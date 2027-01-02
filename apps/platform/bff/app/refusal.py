"""Отказ называет выход (WAY-OUT): причина, кто может, что сделать — одна форма отказов BFF.

Список «кто может» берётся из CRM `/team/holders` (шов ACCESS-HINT, второго нет): имя и
должность, без почты, телефона и идентификаторов; спрашивающего, владельца и служебных
записей в списке нет (правило CRM). Пустой список не значит «никто»: CRM говорит заголовком, что
есть неназванный (WHO-CAN-TRUE-1), а здесь это признак `unnamed_holders` без имени.
"""

from collections.abc import Awaitable, Callable
from typing import Any, Literal, NamedTuple

import httpx
from pydantic import BaseModel

from app.errors import PlatformError


class RefusalPerson(BaseModel):
    """Кто может: имя и должность, больше ничего (схема `RefusalPerson` контракта)."""

    name: str
    position: str | None = None
    assign: bool | None = None  # не держит право, а может его назначить (права не держит никто)
    nameless: bool | None = None  # держит право, но имени у записи нет: слова — на экране


NextAction = Literal["remind", "ask", "take", "open"]
Call = Callable[..., Awaitable[httpx.Response]]

_FORBIDDEN_TEXT = "Раздел или действие не положены вашей роли."


class HolderRows(NamedTuple):
    """Ответ CRM «кто держит раздел»."""

    rows: list[dict[str, Any]]
    #: назвать некого, но раздел держит тот, кого CRM в список не берёт (владелец платформы)
    unnamed: bool


async def holder_rows(call: Call, resource: str, need: str) -> HolderRows | None:
    """Кто держит раздел не ниже `need` (CRM); не прочиталось — `None` («не известно»).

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
    rows = list(response.json())
    if rows and not who_can_of(rows):
        # Держатели есть, но без имени (только почта): это они, а не «кто ведёт настройки».
        # Слова — на экране, на языке читающего (WHO-CAN-TRUE-2).
        rows = [{**row, "full_name": "", "nameless": True} for row in rows]
    hidden = response.headers.get("X-Unnamed-Holders") == "true"
    return HolderRows(rows, hidden and not rows)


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


def who_can_of(rows: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    """Имя, должность, `assign` (может назначить право, не держит его); ни почты, ни телефона.

    `nameless` — держатель без имени: имя пустое, экран называет его словами на своём языке."""
    if rows is None:
        return None
    people: list[dict[str, Any]] = []
    for row in rows:
        name = str(row.get("full_name") or row.get("name") or "").strip()
        nameless = row.get("nameless") is True
        if nameless:
            name = ""
        elif not name or "@" in name or name.startswith("Сотрудник #"):
            continue  # у записи нет имени: почта и «Сотрудник #N» людьми не называем
        position = str(row.get("position") or "").strip()
        people.append(
            {
                "name": name,
                **({"position": position} if position else {}),
                **({"assign": True} if row.get("assign") is True else {}),
                **({"nameless": True} if nameless else {}),
            }
        )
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
        found = await holder_rows(call, resource, need)
    except Exception:  # noqa: BLE001 — подсказка к отказу не должна превращать 403 в 500
        found = None
    return PlatformError(
        "FORBIDDEN",
        message,
        status_code=403,
        details={"resource": resource, "need": need},
        reason=reason,
        who_can=None if found is None else who_can_of(found.rows),
        unnamed_holders=True if found is not None and found.unnamed else None,
    )


#: Кто решает шаг без человека в ERP: резолюция письма и одобрение КП — разделы каталога
_STEP_SECTION = {"resolution": "eds.inbox", "quote_approval": "eds.drafts"}


async def name_step_deciders(call: Call, waiting: Any) -> None:
    """«Сейчас ждём»: шаг без человека в ERP называет тех, кто его решает (шов ACCESS-HINT)."""
    section = _STEP_SECTION.get(getattr(waiting, "step", ""))
    if section is None:
        return
    try:
        found = await holder_rows(call, section, "full")
    except Exception:  # noqa: BLE001 — подсказка не должна ронять карточку
        return
    if found is not None:
        waiting.who_can = [RefusalPerson(**p) for p in who_can_of(found.rows) or []]
        waiting.unnamed_holders = found.unnamed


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
    """`not_your_step`: шаг ждёт другого — называем решающего ТЕКУЩЕГО шага маршрута EDS.

    В EDS шаг назначен как `{crm_user_id, permission}` без имени. Порядок: (1) шаг назначен
    адресату служебки (`crm_user_id` совпал с `Document.addressee`) — называем его по данным
    EDS, CRM не нужен; (2) шаг по праву — держатели раздела этого права по правилу ACCESS-HINT,
    но только тому, у кого раздела нет; (3) раздел у спрашивающего есть (CRM отвечает 403) или
    данных нет — без имён, текст «шаг назначен другому сотруднику». `load_route` отдаёт
    `(маршрут, адресат | None)`; не прочиталось — тот же текст.
    """
    details = error.body.details or {}
    if details.get("reason") != "not_your_step" or error.body.who_can is not None:
        return error
    people: list[dict[str, str]] | None = None
    unnamed = False
    try:
        approval, addressee = await load_route()
        steps = approval.get("steps") if isinstance(approval, dict) else None
        current = next(
            (s for s in steps or [] if isinstance(s, dict) and s.get("status") == "current"), None
        )
        assignee = (current or {}).get("assignee")
        if isinstance(assignee, dict):
            people = _addressee_of(assignee, addressee)
            if people is None:
                permission = assignee.get("permission")
                section = (
                    _STEP_PERMISSION_SECTION.get(permission)
                    if isinstance(permission, str)
                    else None
                )
                found = await holder_rows(call, section, "full") if section else None
                if found is not None:
                    people, unnamed = who_can_of(found.rows), found.unnamed
    except Exception:  # noqa: BLE001 — подсказка не меняет отказ (CRM 403: раздел у вас есть)
        people = None
    if people:
        error.body.who_can = people
    else:
        error.body.message = _STEP_ELSEWHERE
        if unnamed:
            error.body.who_can, error.body.unnamed_holders = [], True
    return error


def _addressee_of(assignee: dict[str, Any], addressee: Any) -> list[dict[str, str]] | None:
    """Шаг назначен адресату служебки: тот же `crm_user_id`, имя — из `Document.addressee`."""
    uid = assignee.get("crm_user_id")
    if uid is None or not isinstance(addressee, dict) or addressee.get("crm_user_id") != uid:
        return None
    return who_can_of([addressee]) or None

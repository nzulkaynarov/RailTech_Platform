"""Пользователи и роли Платформы в CRM для Admin · Оргструктура и Ролевая матрица.

`GET/POST/PATCH /api/v1/users*`, `/users/{id}/invite`, `/api/v1/platform-roles*` (R-1). Вызовы идут
от имени сотрудника через `Authed.call` (токен CRM из сессии). Право на операцию и инварианты
(«хотя бы один активный администратор и директор», «роль с сотрудниками не удаляется», «системная
роль неизменна») решает CRM; здесь — только перевод ответов и ошибок CRM в формат `Error` контракта.
"""

from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from app.clients.base import Backend
from app.clients.crm_integrations import integration_error
from app.errors import PlatformError, backend_code, backend_reason, from_backend

Call = Callable[..., Awaitable[httpx.Response]]
STEP_UP_HEADER = "X-Step-Up-Token"

LAST_ADMIN_MESSAGE = (
    "Нельзя снять роль администратора или отключить последнего администратора. "
    "Сначала назначьте администратором другого сотрудника."
)
LAST_DIRECTOR_MESSAGE = (
    "Нельзя снять роль «Директор» у последнего сотрудника с ней или отключить его. "
    "Сначала выдайте роль «Директор» другому сотруднику."
)
EMAIL_EXISTS_MESSAGE = "Сотрудник с такой почтой уже есть."
ACTIVE_LEADS_MESSAGE = (
    "У сотрудника есть лиды в работе. Выберите коллегу, которому их передать, и повторите."
)
ROLE_IN_USE_MESSAGE = (
    "Роль выдана сотрудникам ({employees}). Сначала назначьте им другие роли в Оргструктуре, "
    "затем удалите роль."
)
ROLE_SYSTEM_MESSAGE = "Системную роль нельзя изменить или удалить."
NAME_TAKEN_MESSAGE = "Роль с таким названием уже есть."
ROLE_VERSION_MESSAGE = "Роль изменена другим пользователем — обновите страницу."
ACCESS_VERSION_MESSAGE = "Права сотрудника изменил другой человек — обновите страницу."
ACCESS_NOT_DERIVABLE_MESSAGE = "Права этого сотрудника меняются набором ролей."
ACCESS_NOT_MATERIALIZED_MESSAGE = "У сотрудника нет личных прав: сначала выдайте ему набор."
GRANT_EXCEEDS_MESSAGE = "Вы не можете выдать больше, чем имеете сами."
GRANT_TARGET_MESSAGE = "Нельзя менять сотрудника с доступом выше вашего."
GRANT_HOLDER_MESSAGE = "Эту роль держит сотрудник с доступом выше вашего: менять её нельзя."
GRANT_EXCEEDS_REASON = "grant_exceeds_own"
ROLES_REQUIRED_MESSAGE = "Нужна хотя бы одна роль. Чтобы закрыть сотруднику доступ, отключите его."
# Поля CRM -> поля контракта BFF (`details.fields`).
_FIELDS = {
    "full_name": "name",
    "platform_role_ids": "role_ids",
    "email": "email",
    "position": "position",
    "position_code": "position_code",
    "transfer_to_user_id": "transfer_to_user_id",
}


def _details(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    details = body.get("details") if isinstance(body, dict) else None
    return details if isinstance(details, dict) else {}


def _fields(response: httpx.Response) -> list[str]:
    details = _details(response)
    names = [e.get("field") for e in details.get("errors") or [] if isinstance(e, dict)]
    names.append(details.get("field"))
    return sorted({_FIELDS.get(str(n), str(n)) for n in names if n})


def crm_error(response: httpx.Response) -> PlatformError:
    """Ответ CRM 4xx -> ошибка контракта; остальное решает общий перевод `from_backend`.

    У каждого 409 `details.reason` — код CRM (нижний регистр), `code` — код контракта.
    """
    status = response.status_code
    code = backend_code(response)
    reason = backend_reason(response)
    base = from_backend("crm", response)
    if status == 409:
        details = _details(response)
        if code == "last_admin":
            return _replace(base, "LAST_ADMIN", LAST_ADMIN_MESSAGE, reason=code)
        if code == "last_director":
            return _replace(base, "LAST_DIRECTOR", LAST_DIRECTOR_MESSAGE, reason=code)
        if code == "role_system":
            return _replace(base, "ROLE_SYSTEM", ROLE_SYSTEM_MESSAGE, reason=code)
        if code == "role_in_use":
            users = details.get("users")
            count = users if isinstance(users, int) else 0
            message = ROLE_IN_USE_MESSAGE.format(employees=count)
            return _replace(base, "ROLE_IN_USE", message, reason=code, employees=count)
        if code == "access_version_conflict":
            current = details.get("current")
            extra = {"current_version": current} if isinstance(current, int) else {}
            return _replace(base, "CONFLICT", ACCESS_VERSION_MESSAGE, reason=code, **extra)
        if code == "access_not_derivable":
            kind = details.get("reason")
            named = {"kind": kind} if isinstance(kind, str) else {}
            return _replace(base, "CONFLICT", ACCESS_NOT_DERIVABLE_MESSAGE, reason=code, **named)
        if code == "access_not_materialized":
            return _replace(base, "CONFLICT", ACCESS_NOT_MATERIALIZED_MESSAGE, reason=code)
        if code == "role_version_conflict":
            current = details.get("current")
            extra = {"current_version": current} if isinstance(current, int) else {}
            return _replace(base, "CONFLICT", ROLE_VERSION_MESSAGE, reason=code, **extra)
        if reason == "email_taken":
            return _replace(base, "EMAIL_EXISTS", EMAIL_EXISTS_MESSAGE, reason=reason)
        if code == "user_has_active_leads":
            return _replace(base, "CONFLICT", ACTIVE_LEADS_MESSAGE, reason=code)
        if details.get("field") == "name":
            return _replace(base, "CONFLICT", NAME_TAKEN_MESSAGE, reason="name_taken")
        if code is not None:
            base.body.details = {**(base.body.details or {}), "reason": reason or code}
    if status == 403 and code == GRANT_EXCEEDS_REASON:
        # ADR-0033 п. 6: выдача выше своего уровня; разделы и поля — для текста на экране (ru/uz/en)
        details = _details(response)
        sections = [str(x) for x in details.get("sections") or []]
        fields = [str(x) for x in details.get("fields") or []]
        levels = details.get("levels")
        kind = details.get("kind")
        message = {"target": GRANT_TARGET_MESSAGE, "holder": GRANT_HOLDER_MESSAGE}.get(
            str(kind), GRANT_EXCEEDS_MESSAGE
        )
        return _replace(
            base,
            "FORBIDDEN",
            message,
            reason=GRANT_EXCEEDS_REASON,
            kind=str(kind or "grant"),
            sections=sections,
            fields=fields,
            levels={str(k): str(v) for k, v in levels.items()} if isinstance(levels, dict) else {},
        )
    if status == 422 and code == "roles_required":
        fields = ["role_ids"]
        return _replace(base, "ROLES_REQUIRED", ROLES_REQUIRED_MESSAGE, reason=code, fields=fields)
    if (
        status == 422
        and reason is not None
        and reason.startswith(("deputy_", "position_", "second_factor_"))
    ):
        # Замещение (СОТР-1) и второй фактор (WAY-2): причину показывает экран
        base.body.details = {**(base.body.details or {}), "reason": reason}
    if status == 422 and (fields := _fields(response)):
        base.body.details = {**(base.body.details or {}), "fields": fields}
    return base


def roles_required() -> PlatformError:
    """422 `ROLES_REQUIRED` (0.6.0, R3-D-1): пустой набор ролей сотрудника BFF в CRM не шлёт; отказ
    CRM `roles_required` (например, другим путём) переводится в тот же код в `crm_error`."""
    return PlatformError(
        "ROLES_REQUIRED",
        ROLES_REQUIRED_MESSAGE,
        status_code=422,
        details={"fields": ["role_ids"]},
    )


def _replace(base: PlatformError, code: str, message: str, **extra: Any) -> PlatformError:
    return PlatformError(
        code,
        message,
        status_code=base.status_code,
        source="crm",
        details={**(base.body.details or {}), **extra},
    )


class CrmUsers:
    def __init__(self, call: Call) -> None:
        self._call = call

    async def _json(
        self,
        method: str,
        path: str,
        expected: int,
        *,
        json: Any = None,
        step_up: str | None = None,
        preparatory: bool = False,
    ) -> Any:
        backend: Backend = "crm"
        headers = {STEP_UP_HEADER: step_up} if step_up else None
        response = await self._call(
            backend, method, path, json=json, headers=headers, preparatory=preparatory
        )
        if response.status_code != expected:
            raise crm_error(response)
        return response.json() if response.content else None

    async def list_all(self) -> list[dict[str, Any]]:
        users: list[dict[str, Any]] = await self._json("GET", "/api/v1/users", 200)
        return users

    async def service_ids(self) -> list[int]:
        """Id служебных записей: узкий маршрут для любого сотрудника, без списка людей и почты."""
        ids: list[int] = await self._json("GET", "/api/v1/team/service-ids", 200)
        return ids

    async def get(self, user_id: str) -> dict[str, Any]:
        user: dict[str, Any] = await self._json("GET", f"/api/v1/users/{user_id}", 200)
        return user

    async def create(self, payload: dict[str, Any], step_up: str | None = None) -> dict[str, Any]:
        """Создать пользователя; `temporary_password` наружу не отдаётся и в журнал не пишется.
        Роль при создании — выдача роли: `step_up` — свежий код второго фактора (ДВ-4б)."""
        created = await self._json("POST", "/api/v1/users", 201, json=payload, step_up=step_up)
        user: dict[str, Any] = created["user"]
        return user

    async def update(
        self, user_id: str, payload: dict[str, Any], step_up: str | None = None
    ) -> dict[str, Any]:
        user: dict[str, Any] = await self._json(
            "PATCH", f"/api/v1/users/{user_id}", 200, json=payload, step_up=step_up
        )
        return user

    async def set_access(
        self, user_id: str, payload: dict[str, Any], step_up: str | None = None
    ) -> dict[str, Any]:
        """Записать личную строку прав: матрица разделов, поля и версия (правило выдачи, второй
        фактор при повышении, «последний владелец и директор» проверяет CRM)."""
        written: dict[str, Any] = await self._json(
            "PUT", f"/api/v1/users/{user_id}/access", 200, json=payload, step_up=step_up
        )
        return written

    async def reset_second_factor(
        self, user_id: str, reason: str, step_up: str | None = None
    ) -> None:
        """Сбросить второй фактор сотрудника (ДВ-4б): причина — в журнале CRM, сессии сотрудника
        закрываются, при следующем входе он настраивает фактор заново."""
        await self._json(
            "POST",
            f"/api/v1/users/{user_id}/second-factor/reset",
            204,
            json={"reason": reason},
            step_up=step_up,
        )

    async def invite(self, user_id: str, step_up: str | None = None) -> None:
        """Письмо-приглашение с одноразовой ссылкой «Задайте пароль» (коннектор «Почта» CRM)."""
        await self._json("POST", f"/api/v1/users/{user_id}/invite", 200, step_up=step_up)

    async def erp_sync(self, user_id: str) -> dict[str, Any]:
        """Повторить выдачу доступа в ERP (или отзыв): CRM ставит задачу, ответ — карточка."""
        user: dict[str, Any] = await self._json("POST", f"/api/v1/users/{user_id}/erp-sync", 200)
        return user

    async def telegram_check(self, user_id: str) -> dict[str, Any]:
        """«Проверить ещё раз»: проверочное сообщение сотруднику; итог — доставлено или причина."""
        result: dict[str, Any] = await self._json(
            "POST", f"/api/v1/users/{user_id}/telegram-check", 200
        )
        return result

    async def web_lead_signal(self) -> dict[str, Any]:
        """Доходит ли сигнал о новом запросе с сайта в Telegram (CRM `/users/telegram-signal`)."""
        state: dict[str, Any] = await self._json("GET", "/api/v1/users/telegram-signal", 200)
        return state

    async def reset_password_email(
        self, user_id: str, step_up: str | None = None
    ) -> dict[str, Any]:
        """Письмо со ссылкой на новый пароль (коннектор «Почта» CRM); сессии сотрудника гаснут.

        Ошибки переводит `integration_error`: «почта не подключена» -> 409 `NOT_CONFIGURED`,
        «нет ключа шифрования» -> 409 `SECRETS_KEY_MISSING`; 404 и 403 CRM — как есть.
        """
        backend: Backend = "crm"
        response = await self._call(
            backend,
            "POST",
            f"/api/v1/users/{user_id}/reset-password/email",
            headers={STEP_UP_HEADER: step_up} if step_up else None,
        )
        if response.status_code != 200:
            raise integration_error(response)
        queued: dict[str, Any] = response.json()
        return queued


ROLES = "/api/v1/platform-roles"


class CrmRoles:
    """Роли Платформы в CRM: чтение — `users:read`, изменение — `users:write`."""

    def __init__(self, call: Call) -> None:
        self._users = CrmUsers(call)

    async def list_all(self) -> list[dict[str, Any]]:
        roles: list[dict[str, Any]] = await self._users._json("GET", ROLES, 200)
        return roles

    async def get(self, role_id: str) -> dict[str, Any]:
        role: dict[str, Any] = await self._users._json("GET", f"{ROLES}/{role_id}", 200)
        return role

    async def create(self, payload: dict[str, Any]) -> dict[str, Any]:
        role: dict[str, Any] = await self._users._json("POST", ROLES, 201, json=payload)
        return role

    async def update(
        self, role_id: str, payload: dict[str, Any], step_up: str | None = None
    ) -> dict[str, Any]:
        """Правка набора: если она поднимает строку держателя — `step_up` (код второго фактора)."""
        role: dict[str, Any] = await self._users._json(
            "PATCH", f"{ROLES}/{role_id}", 200, json=payload, step_up=step_up
        )
        return role

    async def delete(self, role_id: str) -> None:
        await self._users._json("DELETE", f"{ROLES}/{role_id}", 204)

    async def preview(self, payload: dict[str, Any]) -> dict[str, Any]:
        preview: dict[str, Any] = await self._users._json(
            "POST", f"{ROLES}/preview", 200, json=payload, preparatory=True
        )
        return preview

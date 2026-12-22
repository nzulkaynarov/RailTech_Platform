"""Клиент ERP для сотрудников (FIX-11, M3-CRM-06): провижининг и отзыв сессий.

`POST /api/integration/v1/users/provision` (идемпотентно по `crm_user_id`) и
`DELETE /api/integration/v1/users/{crm_user_id}/sessions` — CONTRACTS §2, `erp-integration.yaml`.
Адрес и сервисный токен — те же, что у передачи клиента (коннектор «ERP» в «Подключениях»).
Ошибки — доменные исключения: временные (`UpstreamUnavailableError`) и «коннектор не настроен»
(`ConflictError` с `ERP_NOT_CONFIGURED`) задача повторяет, постоянные (e-mail занят,
`ValidationFailedError`) — нет (решает `ErpAccessService`); пользователю они не показываются,
их видит админ в центре внешних сервисов (ADR-0024). Значения секретов не логируются.
"""

import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from app.domain.errors import (
    ConflictError,
    Reason,
    UpstreamUnavailableError,
    ValidationFailedError,
)
from app.integrations.erp_http import ErpIntegrationHttp, bad_response


@dataclass(frozen=True, slots=True)
class ProvisionPayload:
    crm_user_id: int
    email: str
    name: str
    role: str
    permissions: tuple[str, ...]
    is_active: bool = True
    # Системные роли ERP из CRM (`SystemRoleCode`, FIX-63): `None` — поле не отправляется (ERP роли
    # не трогает), `()` — снять все ранее выданные из CRM.
    role_codes: tuple[str, ...] | None = None
    # ТЕСТ-2: «Показывать тестовые» — ERP шлёт записи тестовых компаний только таким сотрудникам
    show_test: bool | None = None
    # RESP-2: служебная запись — ERP не предлагает её людьми; `None` — поле не отправляется
    is_service: bool | None = None
    # SIGN-POS: должность ведёт CRM; `position` — русский снимок (`""` — снята), `position_code` —
    # код справочника или `None` (текст без кода). `position is None` — поля не отправляются.
    position_code: str | None = None
    position: str | None = None
    # RESP-3: суперпользователь ERP для настроек (владелец) при `role="backoffice"`; `None` — поле
    # не отправляется, ERP выводит суперпользователя из `role == "admin"` (прежнее поведение).
    superuser: bool | None = None

    def as_json(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "crm_user_id": self.crm_user_id,
            "email": self.email,
            "name": self.name,
            "role": self.role,
            "permissions": list(self.permissions),
            "is_active": self.is_active,
        }
        if self.role_codes is not None:
            body["role_codes"] = list(self.role_codes)
        if self.show_test is not None:
            body["show_test"] = self.show_test
        if self.is_service is not None:
            body["is_service"] = self.is_service
        if self.superuser is not None:
            body["superuser"] = self.superuser
        if self.position is not None:
            body["position"] = self.position
            body["position_code"] = self.position_code
        return body


class ErpUsersClient(Protocol):
    async def provision_user(self, payload: ProvisionPayload) -> int:
        """Создать или обновить сотрудника в ERP; возвращает `erp_user_id`."""
        ...

    async def revoke_sessions(self, crm_user_id: int, transfer_to: int | None = None) -> bool:
        """Отозвать все сессии; `False` — в ERP такого сотрудника нет (отзывать нечего).

        `transfer_to` — сотрудник CRM, принимающий заявки и зоны отключаемого (RESP-3b)."""
        ...


class HttpxErpUsersClient(ErpIntegrationHttp):
    async def provision_user(self, payload: ProvisionPayload) -> int:
        response = await self._send(
            "POST",
            "/users/provision",
            json=payload.as_json(),
            extra_headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        if response.status_code == 409:
            raise ConflictError(
                f"erp refused the user: {response.text[:200]}", reason=Reason.ERP_EMAIL_CONFLICT
            )
        if response.status_code in (400, 422):
            raise ValidationFailedError(
                f"erp validation error: {response.text[:300]}", reason=Reason.ERP_BAD_RESPONSE
            )
        if response.status_code not in (200, 201):
            raise bad_response(response)
        try:
            return int(response.json()["erp_user_id"])
        except (ValueError, KeyError, TypeError) as exc:
            raise UpstreamUnavailableError(
                f"bad json from erp: {type(exc).__name__}", reason=Reason.ERP_BAD_RESPONSE
            ) from exc

    async def revoke_sessions(self, crm_user_id: int, transfer_to: int | None = None) -> bool:
        path = f"/users/{int(crm_user_id)}/sessions"
        if transfer_to is not None:
            path += f"?transfer_to={int(transfer_to)}"
        response = await self._send("DELETE", path)
        if response.status_code == 404:
            return False
        if response.status_code != 204:
            raise bad_response(response)
        return True

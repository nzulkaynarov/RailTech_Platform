"""Первый запуск и временные пароли (W13-A4, контракт BFF 0.10.0).

CRM: `/api/v1/setup/state` и `/setup/admin` (без токена: сотрудника ещё нет), `/setup/checklist`,
`/integrations/erp`, `/integrations/smtp`, `/users*` (с токеном администратора).
ERP: `setup/status/` и `setup/company/` токеном администратора.
Решает бэкенд (код первого запуска, пароль, право, «компания уже есть»); здесь — вызовы, разбор
ответов моделями CRM и перевод ошибок в формат `Error`.

Временный пароль проходит через этот модуль один раз — из ответа CRM в ответ BFF. Он не попадает в
журнал, ошибки, кэш и сессию: функции возвращают его вызывающему и ничего не запоминают.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from app.clients import crm_models as crm
from app.clients.base import SETUP_TIMEOUT_SECONDS, BackendUnavailableError, cookie_value
from app.clients.crm import REFRESH_COOKIE, CrmClient
from app.clients.crm_users import STEP_UP_HEADER
from app.errors import (
    PlatformError,
    backend_reason,
    backend_unavailable,
    from_backend,
)
from app.kept import Kept
from app.schemas_setup import (
    STEP_KEYS,
    CompanyBlocker,
    SetupCabinet,
    SetupCabinetCheck,
    SetupCompanyStatus,
    SetupStep,
)

Call = Callable[..., Awaitable[httpx.Response]]

SETUP = "/api/v1/setup"
SETUP_LOCK_SECONDS = 15 * 60

CODE_INVALID_MESSAGE = "Код неверный. Скопируйте его из журнала сервера (crm-api) без изменений."
CODE_EXPIRED_MESSAGE = (
    "Код устарел. Откройте /setup заново: система выдаст новый код в журнале сервера."
)
LOCKED_MESSAGE = "Слишком много неверных кодов. Повторите через 15 минут."
SETUP_DONE_MESSAGE = "Администратор уже создан. Войдите в Платформу."
# CRM создала администратора, но не ответила в срок: первый запуск выполнен.
SETUP_DONE_LATE_REASON = "created_before_timeout"
SETUP_DONE_LATE_MESSAGE = "Первый запуск выполнен, CRM ответила с задержкой. Войдите в Платформу."
COMPANY_EXISTS_MESSAGE = "Своя компания уже создана."
COMPANY_FORBIDDEN_MESSAGE = "Создать свою компанию может только администратор ERP."
# Куда ведёт шаг «ERP» мастера (как STEP_TARGET.erp в SPA).
ERP_STEP_LINK = "/admin/integrations?card=erp&panel=open"
ERP_NOT_CONNECTED_MESSAGE = (
    "ERP не подключена. Сначала подключите ERP (Администрирование — Внешние интеграции — ERP), "
    "затем создайте компанию."
)

# Поле CRM -> поле контракта (`details.fields`).
_SETUP_FIELDS = {"full_name": "name", "code": "code", "email": "email", "password": "password"}


class ErpSetupStatus(BaseModel):
    setup_required: bool
    can_setup: bool
    # D26G-6: реквизиты своей компании для счетов; старый ERP поля не шлёт — не предупреждаем
    bank_details_ready: bool = True


class ErpCompanyCreated(BaseModel):
    id: int
    name: str


def _details(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    details = body.get("details") if isinstance(body, dict) else None
    return details if isinstance(details, dict) else {}


def setup_error(response: httpx.Response) -> PlatformError:
    """Отказ CRM на `/setup/admin` -> код контракта. Остальное решает общий перевод."""
    status = response.status_code
    reason = backend_reason(response)
    base = from_backend("crm", response)
    if status == 409 and reason == "setup_done":
        return PlatformError(
            "SETUP_DONE",
            SETUP_DONE_MESSAGE,
            status_code=409,
            source="crm",
            details={"reason": reason},
        )
    if status == 422 and reason == "setup_code_invalid":
        return PlatformError(
            "SETUP_CODE_INVALID",
            CODE_INVALID_MESSAGE,
            status_code=422,
            source="crm",
            details={"reason": reason, "fields": ["code"]},
        )
    if status == 422 and reason == "setup_code_expired":
        return PlatformError(
            "SETUP_CODE_EXPIRED",
            CODE_EXPIRED_MESSAGE,
            status_code=422,
            source="crm",
            details={"reason": reason, "fields": ["code"]},
        )
    if status == 422 and reason == "setup_locked":
        return PlatformError(
            "SETUP_LOCKED",
            LOCKED_MESSAGE,
            status_code=429,
            source="crm",
            details={"reason": reason, "fields": ["code"]},
            headers={"Retry-After": str(SETUP_LOCK_SECONDS)},
        )
    if status == 422:
        details = _details(response)
        names = [e.get("field") for e in details.get("errors") or [] if isinstance(e, dict)]
        names.append(details.get("field"))
        fields = sorted({_SETUP_FIELDS.get(str(n), str(n)) for n in names if n})
        extra: dict[str, Any] = {"fields": fields} if fields else {}
        if reason:
            extra["reason"] = reason
        base.body.details = {**(base.body.details or {}), **extra}
    return base


async def fetch_state(client: CrmClient) -> crm.SetupState:
    """Нужен ли экран «Первый запуск» и название компании для заголовка (задача «Н3»).
    Без токена."""
    try:
        response = await client.send("GET", f"{SETUP}/state")
    except BackendUnavailableError as exc:
        raise backend_unavailable("crm", exc.reason) from exc
    if response.status_code != 200:
        raise from_backend("crm", response)
    try:
        return crm.SetupState.model_validate(response.json())
    except (ValueError, ValidationError) as exc:
        raise backend_unavailable("crm", "bad_setup_state") from exc


async def create_admin(
    client: CrmClient, payload: dict[str, str], client_ip: str | None
) -> str | None:
    """Создать первого администратора. Возвращает refresh-токен семьи, которую CRM открыла при
    входе после создания: вызывающий её гасит (сессию Платформы открывает обычный вход)."""
    try:
        response = await client.send(
            "POST",
            f"{SETUP}/admin",
            json=payload,
            headers={"X-Forwarded-For": client_ip} if client_ip else None,
            wait_seconds=SETUP_TIMEOUT_SECONDS,
        )
    except BackendUnavailableError as exc:
        if await _admin_exists(client):
            # Ответ не дошёл, а администратор уже создан: «не удалось связаться» было бы неправдой.
            raise PlatformError(
                "SETUP_DONE",
                SETUP_DONE_LATE_MESSAGE,
                status_code=409,
                source="crm",
                details={"reason": SETUP_DONE_LATE_REASON},
            ) from exc
        raise backend_unavailable("crm", exc.reason) from exc
    if response.status_code != 200:
        raise setup_error(response)
    return cookie_value(response, REFRESH_COOKIE)


async def _admin_exists(client: CrmClient) -> bool:
    """После таймаута `/setup/admin`: CRM отвечает на `/setup/state` и администратор уже есть."""
    try:
        return not (await fetch_state(client)).needs_setup
    except PlatformError:
        return False


# --- чек-лист -----------------------------------------------------------------------------------


async def _get(call: Call, backend: str, path: str) -> Any | None:
    """JSON ответа 200 или `None`: бэкенд не ответил, отказал или нет права — шаг `unknown`.
    Истёкшая сессия (401) не «неизвестность» — она идёт наружу."""
    try:
        response = await call(backend, "GET", path)
    except PlatformError as exc:
        if exc.status_code == 401:
            raise
        return None
    if response.status_code != 200:
        return None
    try:
        return response.json()
    except ValueError:
        return None


def _parse[T: BaseModel](model: type[T], raw: Any | None) -> T | None:
    if raw is None:
        return None
    try:
        return model.model_validate(raw)
    except ValidationError:
        return None


def _state(done: bool | None) -> str:
    if done is None:
        return "unknown"
    return "done" if done else "todo"


def _crm_item_done(checklist: crm.SetupChecklist | None, key: str) -> bool | None:
    if checklist is None:
        return None
    item = next((i for i in checklist.items if i.key.value == key), None)
    if item is None or item.unchecked:
        return None  # проверка не выполнялась (O-4): не «Готово» и не «Не сделано»
    return item.done


@dataclass(frozen=True)
class ChecklistFacts:
    """Что о шагах сказали CRM и ERP; мастер «кто и что может» собирает `api/setup.py`."""

    steps: list[SetupStep]
    company: SetupCompanyStatus | None
    company_blocker: CompanyBlocker | None


async def _erp_setup_status(call: Call, kept: Kept[Any]) -> Any | None:
    """ERP `setup/status/`, shared for a moment. Another person's failed read is not ours."""
    ran = False

    async def load() -> Any | None:
        nonlocal ran
        ran = True
        return await _get(call, "erp", "/api/v1/setup/status/")

    try:
        value = await kept.get(load)
    except PlatformError:
        if ran:
            raise
        return await load()
    if value is None and not ran:
        return await load()
    return value


async def build_checklist(call: Call, erp_status: Kept[Any]) -> ChecklistFacts:
    """Свод состояния пяти шагов и шага «своя компания». BFF не оценивает: все пять шагов приносит
    CRM `/setup/checklist` (W13C-F1, Q-W13-A4-2: ключи `bot`, `erp`, `mail`, `models`,
    `first_employee`). Что CRM не отдала — `unknown`; CRM не ответила совсем — 503.

    Шаг «своя компания» спрашивает ERP только когда ERP сопряжена: без сопряжения вызов ERP
    бесполезен (сессии ERP у администратора нет), а ожидание — тупик. Причина отсутствия данных
    о компании — `company_blocker`: `erp_not_connected` (сначала подключите ERP) или
    `erp_unavailable` (ERP не ответила)."""
    checklist_raw = await _get(call, "crm", f"{SETUP}/checklist")
    checklist = _parse(crm.SetupChecklist, checklist_raw)
    if checklist is None:
        raise backend_unavailable("crm", "setup_checklist")
    facts: dict[str, bool | None] = {key: _crm_item_done(checklist, key) for key in STEP_KEYS}
    steps = [SetupStep(key=key, state=_state(facts[key])) for key in STEP_KEYS]
    company: SetupCompanyStatus | None = None
    blocker: CompanyBlocker | None = None
    if facts["erp"] is False:
        blocker = "erp_not_connected"
    else:
        status = _parse(ErpSetupStatus, await _erp_setup_status(call, erp_status))
        if status is None:
            blocker = "erp_unavailable"
        else:
            company = SetupCompanyStatus(
                required=status.setup_required,
                can_setup=status.can_setup,
                bank_details_ready=status.bank_details_ready,
            )
    return ChecklistFacts(steps=steps, company=company, company_blocker=blocker)


# --- своя компания (ERP) ------------------------------------------------------------------------


def company_error(response: httpx.Response) -> PlatformError:
    """Отказ ERP `setup/company/` -> код контракта."""
    status = response.status_code
    base = from_backend("erp", response)
    if status == 403:
        base.body.message = COMPANY_FORBIDDEN_MESSAGE
        return base
    if status == 409:
        return PlatformError(
            "OWN_COMPANY_ALREADY_EXISTS",
            COMPANY_EXISTS_MESSAGE,
            status_code=409,
            source="erp",
            details={"backend_status": 409},
        )
    if status == 422:
        try:
            body = response.json()
        except ValueError:
            body = None
        fields: list[str] = []
        messages: dict[str, str] = {}
        if isinstance(body, dict):
            for name, problem in body.items():
                fields.append(str(name))
                first = problem[0] if isinstance(problem, list) and problem else problem
                if isinstance(first, str):
                    messages[str(name)] = first
        base.body.details = {
            **(base.body.details or {}),
            "fields": sorted(fields),
            "messages": messages,
        }
    return base


async def ensure_erp_connected(call: Call) -> None:
    """409 `ERP_NOT_CONNECTED`, если CRM знает, что коннектор ERP не задан (сопряжения нет).

    CRM не ответила или не отдала состояние — не блокируем: решает сама ERP (503 или ответ)."""
    status = _parse(crm.ErpStatusOut, await _get(call, "crm", "/api/v1/integrations/erp"))
    if status is not None and not status.configured:
        raise PlatformError(
            "ERP_NOT_CONNECTED",
            ERP_NOT_CONNECTED_MESSAGE,
            status_code=409,
            source="bff",
            details={"reason": "erp_not_connected", "link": ERP_STEP_LINK},
        )


async def create_company(call: Call, payload: dict[str, Any]) -> ErpCompanyCreated:
    await ensure_erp_connected(call)
    response = await call("erp", "POST", "/api/v1/setup/company/", json=payload)
    if response.status_code != 201:
        raise company_error(response)
    created = _parse(ErpCompanyCreated, _safe_json(response))
    if created is None:
        raise backend_unavailable("erp", "bad_company_response")
    return created


def _safe_json(response: httpx.Response) -> Any | None:
    try:
        return response.json()
    except ValueError:
        return None


# --- временный пароль (без почты) ---------------------------------------------------------------


async def create_user_with_password(
    call: Call,
    payload: dict[str, Any],
    failure: Callable[[httpx.Response], PlatformError],
    step_up: str | None = None,
) -> tuple[dict[str, Any], str]:
    """`POST /users` CRM: пользователь и временный пароль «показывается один раз». `step_up` —
    свежий код второго фактора: роль при создании — выдача роли (ДВ-4б)."""
    headers = {"X-Step-Up-Token": step_up} if step_up else None
    response = await call("crm", "POST", "/api/v1/users", json=payload, headers=headers)
    if response.status_code != 201:
        raise failure(response)
    body = _safe_json(response)
    if not isinstance(body, dict) or not isinstance(body.get("user"), dict):
        raise backend_unavailable("crm", "bad_user_response")
    password = body.get("temporary_password")
    if not isinstance(password, str) or not password:
        raise backend_unavailable("crm", "no_temporary_password")
    user: dict[str, Any] = body["user"]
    return user, password


async def reset_user_password(
    call: Call,
    user_id: str,
    failure: Callable[[httpx.Response], PlatformError],
    step_up: str | None = None,
) -> str:
    """`POST /users/{id}/reset-password` CRM: новый временный пароль, прежний и сессии сотрудника
    перестают действовать; почта не нужна. `step_up` — свежий код администратора."""
    headers = {STEP_UP_HEADER: step_up} if step_up else None
    response = await call("crm", "POST", f"/api/v1/users/{user_id}/reset-password", headers=headers)
    if response.status_code != 200:
        raise failure(response)
    reset = _parse(crm.PasswordReset, _safe_json(response))
    if reset is None or not reset.temporary_password:
        raise backend_unavailable("crm", "no_temporary_password")
    return reset.temporary_password


# --- адрес кабинета клиента (D17G-3) --------------------------------------------------------------

CABINET = f"{SETUP}/cabinet"


def _cabinet_error(response: httpx.Response) -> PlatformError:
    """Отказ CRM -> `Error`; неверный адрес (422) подсвечивает поле `url`."""
    error = from_backend("crm", response)
    if response.status_code == 422:
        error.body.details = {**(error.body.details or {}), "fields": ["url"]}
    return error


def _cabinet_body[T: BaseModel](model: type[T], response: httpx.Response) -> T:
    if response.status_code != 200:
        raise _cabinet_error(response)
    found = _parse(model, _safe_json(response))
    if found is None:
        raise backend_unavailable("crm", "bad_cabinet_response")
    return found


async def get_cabinet(call: Call) -> SetupCabinet:
    found = _cabinet_body(crm.CabinetUrlOut, await call("crm", "GET", CABINET))
    return SetupCabinet(url=found.url, source=found.source.value, env_url=found.env_url)


async def save_cabinet(call: Call, url: str) -> SetupCabinet:
    found = _cabinet_body(crm.CabinetUrlOut, await call("crm", "PUT", CABINET, json={"url": url}))
    return SetupCabinet(url=found.url, source=found.source.value, env_url=found.env_url)


async def check_cabinet(call: Call, url: str | None) -> SetupCabinetCheck:
    response = await call(
        "crm", "POST", f"{CABINET}/check", json={"url": url}, probe=True, preparatory=True
    )
    found = _cabinet_body(crm.CabinetCheckOut, response)
    return SetupCabinetCheck(
        result=found.result.value, url=found.url, status_code=found.status_code
    )

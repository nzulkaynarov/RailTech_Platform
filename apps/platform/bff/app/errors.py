"""Единый формат ошибок BFF — схема `Error` из packages/contracts/openapi/platform-bff.yaml."""

import contextlib
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Literal, cast

import httpx
import structlog
from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from redis.exceptions import RedisError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.cookies import clear_session_cookies
from app.write_state import read_put_off

log = structlog.get_logger()

Source = Literal["bff", "crm", "erp", "eds"]

_CODES: dict[int, tuple[str, str]] = {
    status.HTTP_401_UNAUTHORIZED: ("SESSION_EXPIRED", "Сессия истекла. Войдите снова."),
    status.HTTP_403_FORBIDDEN: ("FORBIDDEN", "Раздел или действие не положены вашей роли."),
    status.HTTP_404_NOT_FOUND: ("NOT_FOUND", "Не найдено."),
    status.HTTP_409_CONFLICT: ("CONFLICT", "Объект изменился. Обновите страницу."),
    status.HTTP_429_TOO_MANY_REQUESTS: (
        "TOO_MANY_REQUESTS",
        "Слишком много запросов. Повторите позже.",
    ),
    status.HTTP_503_SERVICE_UNAVAILABLE: ("BACKEND_UNAVAILABLE", "Сервис временно недоступен."),
}


_NAMED_4XX: dict[int, str] = {
    status.HTTP_400_BAD_REQUEST: "BAD_REQUEST",
    status.HTTP_405_METHOD_NOT_ALLOWED: "METHOD_NOT_ALLOWED",
}


def _fallback(status_code: int) -> tuple[str, str]:
    """Статус вне таблицы: 4xx — нейтральный код по статусу, INTERNAL_ERROR — только 5xx."""
    if 400 <= status_code < 500:
        code = _NAMED_4XX.get(status_code, f"HTTP_{status_code}")
        return code, "Запрос не может быть выполнен."
    return "INTERNAL_ERROR", "Ошибка сервера."


class ErrorBody(BaseModel):
    code: str
    message: str
    source: Source
    details: dict[str, Any] | None = None
    # WAY-OUT: отказ называет выход — подкод, кто может (имя и должность), что сделать
    reason: str | None = None
    who_can: list[dict[str, Any]] | None = None
    #: WHO-CAN-TRUE-1: `who_can` пуст, но такой человек есть и по правилу не назван
    unnamed_holders: bool | None = None
    next: dict[str, str] | None = None


class PlatformError(Exception):
    """Ошибка с кодом контракта; бросается из маршрутов и клиентов CRM и ERP."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int,
        source: Source = "bff",
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        clear_session: bool = False,
        reason: str | None = None,
        who_can: list[dict[str, Any]] | None = None,
        unnamed_holders: bool | None = None,
        next: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.body = ErrorBody(
            code=code,
            message=message,
            source=source,
            details=details,
            reason=reason,
            who_can=who_can,
            unnamed_holders=unnamed_holders,
            next=next,
        )
        self.status_code = status_code
        self.headers = headers
        # Сессии больше нет: вместе с ошибкой браузеру уходит сброс cookie `rt_pf_*`.
        self.clear_session = clear_session


def error_response(
    status_code: int, body: ErrorBody, headers: dict[str, str] | None = None
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=body.model_dump(exclude_none=True),
        headers=headers,
    )


async def _platform_error(request: Request, exc: Exception) -> JSONResponse:
    err = cast(PlatformError, exc)
    if read_put_off() and err.status_code in (429, 503):
        log.warning("reread_put_off", backend=err.body.source)
        err = done_not_reread(err.body.source)
    if (err.body.details or {}).get("reason") == USER_THROTTLED:
        # the screen's route template: no ids and nothing about the person
        route = request.scope.get("route")
        log.warning(
            "backend_throttled",
            reason=USER_THROTTLED,
            backend=err.body.source,
            endpoint=getattr(route, "path", None),
        )
    response = error_response(err.status_code, err.body, err.headers)
    if err.clear_session:
        settings = getattr(request.app.state, "settings", None)
        clear_session_cookies(response, secure=settings.cookie_secure if settings else True)
    return response


async def _redis_error(_: Request, exc: Exception) -> JSONResponse:
    log.error("redis_error", error=type(exc).__name__)
    code, message = _CODES[status.HTTP_503_SERVICE_UNAVAILABLE]
    return error_response(
        status.HTTP_503_SERVICE_UNAVAILABLE, ErrorBody(code=code, message=message, source="bff")
    )


async def _http_error(_: Request, exc: Exception) -> JSONResponse:
    err = cast(StarletteHTTPException, exc)
    code, message = _CODES.get(err.status_code) or _fallback(err.status_code)
    body = ErrorBody(code=code, message=message, source="bff")
    return error_response(err.status_code, body, dict(err.headers) if err.headers else None)


async def _validation_error(_: Request, exc: Exception) -> JSONResponse:
    err = cast(RequestValidationError, exc)
    fields = [".".join(str(p) for p in e["loc"]) for e in err.errors()]
    body = ErrorBody(
        code="VALIDATION_FAILED",
        message="Проверьте заполнение полей.",
        source="bff",
        details={"fields": fields},
    )
    return error_response(status.HTTP_422_UNPROCESSABLE_CONTENT, body)


async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
    log.error("unhandled_error", exc_info=exc)
    body = ErrorBody(code="INTERNAL_ERROR", message="Ошибка сервера.", source="bff")
    return error_response(status.HTTP_500_INTERNAL_SERVER_ERROR, body)


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(PlatformError, _platform_error)
    app.add_exception_handler(RedisError, _redis_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(Exception, _unhandled)


def session_expired() -> PlatformError:
    """Сессии нет, истекла или отозвана: 401 и сброс cookie."""
    code, message = _CODES[status.HTTP_401_UNAUTHORIZED]
    return PlatformError(code, message, status_code=401, clear_session=True)


def backend_unavailable(source: Source, reason: str | None = None) -> PlatformError:
    code, message = _CODES[status.HTTP_503_SERVICE_UNAVAILABLE]
    details = {"reason": reason} if reason else None
    return PlatformError(code, message, status_code=503, source=source, details=details)


ACCOUNT_LOCKED_MESSAGE = "Учётная запись временно заблокирована. Повторите позже."

_MESSAGES: dict[str, str] = {
    **dict(_CODES.values()),
    "VALIDATION_FAILED": "Проверьте заполнение полей.",
    "ACCOUNT_LOCKED": ACCOUNT_LOCKED_MESSAGE,
}
_DEFAULT_RETRY_AFTER = 60
_BACKEND_CODES: dict[int, str] = {
    status.HTTP_403_FORBIDDEN: "FORBIDDEN",
    status.HTTP_404_NOT_FOUND: "NOT_FOUND",
    status.HTTP_409_CONFLICT: "CONFLICT",
    status.HTTP_422_UNPROCESSABLE_CONTENT: "VALIDATION_FAILED",
    status.HTTP_423_LOCKED: "ACCOUNT_LOCKED",
    status.HTTP_429_TOO_MANY_REQUESTS: "TOO_MANY_REQUESTS",
}


STEP_UP = "step_up_required"  # код отказа CRM: нужен свежий код второго фактора (ДВ-4б)


def backend_code(response: httpx.Response) -> str | None:
    """Код ошибки бэкенда: у CRM `code` в теле, у ERP `detail`."""
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    value = body.get("code") or body.get("detail")
    return value if isinstance(value, str) else None


#: Реквизиты, которых ERP может не хватить для счёта (`missing` в отказе «Выставить счёт»).
REQUISITE_CODES = ("inn", "legal_address", "bank_account")


def backend_missing_requisites(response: httpx.Response) -> list[str]:
    """Недостающие реквизиты из отказа ERP (`missing`); чужие коды отбрасываются."""
    try:
        body = response.json()
    except ValueError:
        return []
    raw = body.get("missing") if isinstance(body, dict) else None
    if not isinstance(raw, list):
        return []
    return [code for code in REQUISITE_CODES if code in raw]


def backend_reason(response: httpx.Response) -> str | None:
    """Подкод `details.reason` ошибки CRM (например `wrong_password`)."""
    try:
        body = response.json()
    except ValueError:
        return None
    details = body.get("details") if isinstance(body, dict) else None
    reason = details.get("reason") if isinstance(details, dict) else None
    return reason if isinstance(reason, str) else None


def retry_after_seconds(response: httpx.Response) -> int:
    """Секунды до повтора целым: `Retry-After` бэкенда (секунды или дата), иначе `until` CRM."""
    raw = response.headers.get("Retry-After")
    if raw is not None:
        try:
            return max(int(float(raw)), 1)
        except ValueError:
            with contextlib.suppress(TypeError, ValueError, IndexError):
                return max(int((parsedate_to_datetime(raw) - datetime.now(UTC)).total_seconds()), 1)
    try:
        until = response.json()["details"]["until"]
        return max(int((datetime.fromisoformat(until) - datetime.now(UTC)).total_seconds()), 1)
    except (ValueError, KeyError, TypeError):
        return _DEFAULT_RETRY_AFTER


def backend_who_can(source: Source, response: httpx.Response) -> list[dict[str, Any]] | None:
    """WAY-OUT: «кто может» из тела отказа ERP (403, 409): имя и должность; нет — `None`."""
    if source != "erp" or response.status_code not in (403, 409):
        return None
    try:
        body = response.json()
    except ValueError:
        return None
    raw = body.get("who_can") if isinstance(body, dict) else None
    if not isinstance(raw, list):
        return None
    from app.refusal import who_can_of  # позже импорта: refusal сам берёт PlatformError отсюда

    return who_can_of([p for p in raw if isinstance(p, dict)]) or []


def backend_body_reason(response: httpx.Response) -> str | None:
    """Подкод `reason` верхнего уровня тела отказа ERP (`visa_assignee_not_in_erp`)."""
    try:
        body = response.json()
    except ValueError:
        return None
    reason = body.get("reason") if isinstance(body, dict) else None
    return reason if isinstance(reason, str) and reason.isidentifier() else None


#: `details.reason`: the action went through, only the read after it did not
DONE_NOT_REREAD = "done_not_reread"


def done_not_reread(source: Source | None) -> PlatformError:
    return PlatformError(
        "BACKEND_UNAVAILABLE",
        "Действие выполнено, но обновить данные не получилось. Не повторяйте его — обновите экран.",
        status_code=503,
        source=source or "bff",
        details={"reason": DONE_NOT_REREAD},
    )


#: `details.reason` of a backend's own «too many requests» on a read or on the session refresh
USER_THROTTLED = "user_throttled"


def throttled(source: Source, response: httpx.Response) -> PlatformError:
    """A backend put the person off: 429 with the reason and the wait, never «unavailable»."""
    error = from_backend(source, response)
    seconds = retry_after_seconds(response)
    error.body.message = f"Слишком много запросов за минуту. Подождите {seconds} с."
    error.body.details = {**(error.body.details or {}), "reason": USER_THROTTLED}
    return error


def from_backend(source: Source, response: httpx.Response) -> PlatformError:
    """Ответ бэкенда 4xx -> ошибка BFF в формате `Error`; код и статус бэкенда — в `details`."""
    code = _BACKEND_CODES.get(response.status_code)
    if code is None:
        return backend_unavailable(source, f"HTTP {response.status_code}")
    if response.status_code == status.HTTP_403_FORBIDDEN and backend_code(response) == STEP_UP:
        # ДВ-4б: чувствительному действию нужен свежий код второго фактора; `details.reason`
        # = `second_factor_not_enrolled` — фактор ещё не включён (сначала включить в профиле).
        return PlatformError(
            "STEP_UP_REQUIRED",
            "Введите свежий код из приложения-аутентификатора.",
            status_code=403,
            source=source,
            details={
                "backend_status": 403,
                "backend_code": STEP_UP,
                **({"reason": r} if (r := backend_reason(response)) else {}),
            },
        )
    message = _MESSAGES[code]
    details: dict[str, Any] = {"backend_status": response.status_code}
    if (b_code := backend_code(response)) is not None:
        details["backend_code"] = b_code
    who_can = backend_who_can(source, response)
    if who_can is not None and (reason := backend_body_reason(response)) is not None:
        details["reason"] = reason
    headers = None
    if code in ("TOO_MANY_REQUESTS", "ACCOUNT_LOCKED"):
        headers = {"Retry-After": str(retry_after_seconds(response))}
    return PlatformError(
        code,
        message,
        status_code=429 if code == "TOO_MANY_REQUESTS" else response.status_code,
        source=source,
        details=details,
        headers=headers,
        who_can=who_can,
    )

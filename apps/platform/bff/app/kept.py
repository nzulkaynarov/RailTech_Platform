"""Ответы бэкендов для публичных маршрутов, в памяти процесса BFF.

Правило: публичный маршрут без сессии не вызывает бэкенд на каждый запрос. Значение (или отказ)
живёт заданное время, одновременные запросы делят один вызов. У каждого процесса BFF — своё.
"""

from collections.abc import Awaitable, Callable
from itertools import count
from time import monotonic
from typing import Any

import httpx
from starlette.types import ASGIApp, Receive, Scope, Send

from app.clients import crm_models as crm
from app.single_flight import single_flight

# Найденный логотип меняют редко; «нет логотипа» и сбой перепроверяются быстрее.
LOGO_SECONDS = 300.0
NO_LOGO_SECONDS = 60.0
# Название компании живёт минуту; ответ «администратора ещё нет» и сбой — секунды.
STATE_SECONDS = 60.0
FIRST_RUN_SECONDS = 5.0
HEALTH_SECONDS = 5.0
# ERP's setup status behind the banner of every page of an administrator (SRV-LIMITS-2).
SETUP_STATUS_SECONDS = 30.0

_serial = count()


class Kept[T]:
    def __init__(self, ttl: Callable[[T], float], *, failure_ttl: float = 0.0) -> None:
        self._ttl = ttl
        self._failure_ttl = failure_ttl
        self.drop()

    def drop(self) -> None:
        """Забыть значение; вызов, начатый раньше, его уже не вернёт."""
        self._key = f"kept:{next(_serial)}"
        self._until = 0.0
        self._value: T | None = None
        self._error: Exception | None = None

    async def get(self, load: Callable[[], Awaitable[T]]) -> T:
        if monotonic() < self._until:
            if self._error is not None:
                raise self._error.with_traceback(None)
            return self._value  # type: ignore[return-value]  # T сам может быть None
        key = self._key

        async def fetch() -> T:
            try:
                value = await load()
            except Exception as exc:
                if key == self._key:
                    self._error, self._until = exc, monotonic() + self._failure_ttl
                raise
            if key == self._key:
                self._value, self._error = value, None
                self._until = monotonic() + self._ttl(value)
            return value

        return await single_flight(key, fetch)


class PublicAnswers:
    """Всё, что публичные маршруты показывают из бэкендов; создаётся вместе с приложением."""

    def __init__(self) -> None:
        self.logo: Kept[httpx.Response | None] = Kept(
            lambda file: NO_LOGO_SECONDS if file is None else LOGO_SECONDS
        )
        self.setup_state: Kept[crm.SetupState] = Kept(
            lambda state: FIRST_RUN_SECONDS if state.needs_setup else STATE_SECONDS,
            failure_ttl=FIRST_RUN_SECONDS,
        )
        # (CRM жива, ERP жива)
        self.health: Kept[tuple[bool, bool]] = Kept(lambda _: HEALTH_SECONDS)
        # ERP `setup/status/`, only a finished setup: `None` (not read) and «setup required» are
        # asked again at once. A setup action of this process drops it (`DropSetupStatus`).
        self.erp_setup_status: Kept[Any] = Kept(
            lambda status: SETUP_STATUS_SECONDS if _set_up(status) else 0.0
        )


def _set_up(status: Any) -> bool:
    """Only a fully ready company is kept: the drop below reaches this process alone, so a «not yet»
    kept in the other worker would be shown to the very person who has just added it."""
    return (
        isinstance(status, dict)
        and status.get("setup_required") is False
        and status.get("bank_details_ready") is not False
    )


#: Writes under these paths change what ERP's setup status says
_SETUP_PATHS = ("/api/v1/setup", "/api/v1/admin/company")


class DropSetupStatus:
    """A setup action makes the kept setup status stale, whatever it answered."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        writes = (
            scope["type"] == "http"
            and scope["method"] not in ("GET", "HEAD", "OPTIONS")
            and scope["path"].startswith(_SETUP_PATHS)
        )
        try:
            await self.app(scope, receive, send)
        finally:
            if writes:
                scope["app"].state.public.erp_setup_status.drop()

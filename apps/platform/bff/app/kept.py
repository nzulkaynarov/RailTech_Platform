"""Ответы бэкендов для публичных маршрутов, в памяти процесса BFF.

Правило: публичный маршрут без сессии не вызывает бэкенд на каждый запрос. Значение (или отказ)
живёт заданное время, одновременные запросы делят один вызов. У каждого процесса BFF — своё.
"""

from collections.abc import Awaitable, Callable
from itertools import count
from time import monotonic

import httpx

from app.clients import crm_models as crm
from app.single_flight import single_flight

# Найденный логотип меняют редко; «нет логотипа» и сбой перепроверяются быстрее.
LOGO_SECONDS = 300.0
NO_LOGO_SECONDS = 60.0
# Название компании из «Реквизитов» видно не позже чем через минуту. Пока администратора нет,
# CRM выдаёт код первого запуска на этот запрос, поэтому такой ответ и сбой живут секунды.
STATE_SECONDS = 60.0
FIRST_RUN_SECONDS = 5.0
HEALTH_SECONDS = 5.0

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

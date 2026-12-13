"""Справочник должностей для CRM (DM-POSITIONS-1): читается из ERP, карточка сотрудника не ждёт ERP.

Источник один — ERP (PTY-15, DIC-staff_position). Цепочка чтения: память (`ttl_s`) → ERP (короткий
таймаут) → последняя полученная копия в CRM (служебный ключ таблицы `settings`, с экрана не
правится; в модели — кэш `caches` с источником `erp-integration GET /dictionaries/staff-positions`
и видом хранения `db`) → пустой список. Копия пишется в базу только при изменении списка.
Подписей должностей в коде нет: начальной копии нет, список наполняет компания в ERP.
"""

import asyncio
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

import structlog
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.errors import DomainError
from app.domain.staff_positions import StaffPosition, find, parse_staff_position
from app.models.leads import Setting

if TYPE_CHECKING:
    from app.services.user_views import UserView

logger = structlog.get_logger(__name__)

DEFAULT_TTL_S = 60.0
FAIL_MEMO_S = 30.0
COPY_KEY = "staff_positions_copy"  # служебный ключ: нет в SETTINGS_MODELS — с экрана не правится


class StaffPositionClient(Protocol):
    async def staff_positions(self) -> list[StaffPosition]: ...


class StaffPositionSource(Protocol):
    async def get(self) -> list[StaffPosition]:
        """Значения справочника; всегда список (ERP лежит — копия, нет копии — пусто)."""
        ...

    async def refresh(self) -> list[StaffPosition]:
        """То же, но ERP читается в обход памяти: код мог быть добавлен только что."""
        ...


class StaffPositionCopyStore(Protocol):
    async def load(self) -> list[StaffPosition] | None: ...

    async def save(self, positions: list[StaffPosition]) -> None: ...


def _dump(position: StaffPosition) -> dict[str, Any]:
    return {
        "code": position.code,
        "name": position.names(),
        "is_active": position.is_active,
        "sort_order": position.sort_order,
    }


def parse_copy(value: object) -> list[StaffPosition] | None:
    if not isinstance(value, dict) or not isinstance(value.get("items"), list):
        return None  # нет копии или чужой формат: «списка нет»
    parsed = [parse_staff_position(item) for item in value["items"]]
    return [p for p in parsed if p is not None] or None


async def copy_in(session: AsyncSession) -> list[StaffPosition]:
    """Сохранённая копия справочника в этой сессии (без ERP): для показа там, где ERP не ждут."""
    row = await session.get(Setting, COPY_KEY)
    return parse_copy(row.value if row is not None else None) or []


class SqlStaffPositionCopyStore:
    """Последний удачный ответ ERP — строка таблицы `settings` (копия для чтения)."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def load(self) -> list[StaffPosition] | None:
        async with self._sessions() as session:
            row = await session.get(Setting, COPY_KEY)
        return parse_copy(row.value if row is not None else None)

    async def save(self, positions: list[StaffPosition]) -> None:
        value = {"saved_at": datetime.now(UTC).isoformat(), "items": [_dump(p) for p in positions]}
        stmt = insert(Setting).values(key=COPY_KEY, value=value)
        stmt = stmt.on_conflict_do_update(
            index_elements=[Setting.key], set_={"value": value, "updated_at": datetime.now(UTC)}
        )
        async with self._sessions() as session, session.begin():
            await session.execute(stmt)


class StaffPositionsService:
    def __init__(
        self,
        client: StaffPositionClient,
        copy: StaffPositionCopyStore | None = None,
        *,
        ttl_s: float = DEFAULT_TTL_S,
        fail_memo_s: float = FAIL_MEMO_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._copy = copy
        self._ttl_s = ttl_s
        self._fail_memo_s = fail_memo_s
        self._clock = clock
        self._cached: list[StaffPosition] | None = None
        self._loaded_at = 0.0
        self._failed_at: float | None = None
        self._last_saved: list[StaffPosition] | None = None  # что лежит в копии
        self._lock = asyncio.Lock()

    def _fresh(self) -> list[StaffPosition] | None:
        if self._cached is not None and self._clock() - self._loaded_at < self._ttl_s:
            return self._cached
        return None

    def _erp_known_down(self) -> bool:
        return self._failed_at is not None and self._clock() - self._failed_at < self._fail_memo_s

    async def get(self) -> list[StaffPosition]:
        fresh = self._fresh()
        if fresh is not None:
            return fresh
        if self._erp_known_down():
            return await self._fallback()
        return await self._load(use_memory=True)

    async def refresh(self) -> list[StaffPosition]:
        """Прочитать ERP в обход срока памяти (код не найден: справочник могли дополнить).

        Недавний сбой ERP не пропускаем: код только что добавили, а ответа нет — берём копию."""
        return await self._load(use_memory=False)

    async def _load(self, *, use_memory: bool) -> list[StaffPosition]:
        async with self._lock:
            if use_memory:
                fresh = self._fresh()
                if fresh is not None:
                    return fresh
                if self._erp_known_down():
                    return await self._fallback()
            try:
                loaded = await self._client.staff_positions()
            except DomainError as exc:
                self._failed_at = self._clock()
                logger.warning("staff_positions_erp_unavailable", reason=exc.details.get("reason"))
                return await self._fallback()
            self._cached, self._loaded_at, self._failed_at = loaded, self._clock(), None
        await self._remember(loaded)
        return loaded

    async def _remember(self, loaded: list[StaffPosition]) -> None:
        if self._copy is None or not loaded:
            return
        try:
            if self._last_saved is None:
                self._last_saved = await self._copy.load()
            if self._last_saved == loaded:
                return  # копия уже такая же: пишем только при изменении списка
            await self._copy.save(loaded)
            self._last_saved = loaded
        except Exception:  # копия — запас; сбой записи не должен ломать карточку
            logger.warning("staff_positions_copy_not_saved", exc_info=True)

    async def _fallback(self) -> list[StaffPosition]:
        """ERP недоступен: устаревшая память → сохранённая копия → пустой список."""
        if self._cached is not None:
            return self._cached
        if self._copy is not None:
            try:
                stored = await self._copy.load()
            except Exception:
                logger.warning("staff_positions_copy_unreadable", exc_info=True)
                stored = None
            if stored:
                self._last_saved = stored
                return stored
        return []


def with_position_names(view: "UserView", catalog: list[StaffPosition]) -> "UserView":
    """Названия выбранной должности из сохранённой копии (ERP не ждём); нет в копии — `None`."""
    found = find(view.position_code, catalog)
    return replace(view, position_names=found.names()) if found else view

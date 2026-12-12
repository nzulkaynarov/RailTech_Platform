"""Справочник причин закрытия для CRM (DM-CLOSE-REASONS-1): читается из ERP, закрытие не ждёт ERP.

Источник один — ERP (REF-08, DIC-close_reason). Цепочка чтения: память (`ttl_s`) → ERP (короткий
таймаут) → последняя полученная копия в CRM (служебный ключ таблицы `settings`, не редактируется
с экрана и не попадает в форму настроек; начальную копию кладёт миграция CRM) → пустой список.
Сбой ERP запоминается на `fail_memo_s`: в это время запросы к ERP не идут и под замком не ждут.
Поэтому `get()` не бросает исключений: ни `close_options`, ни закрытие лида отказом не дают 502.
"""

import asyncio
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Protocol

import structlog
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.close_reasons import CloseReason
from app.domain.errors import DomainError
from app.integrations.erp_dictionaries import ErpDictionaryClient
from app.models.leads import Setting

logger = structlog.get_logger(__name__)

DEFAULT_TTL_S = 60.0
FAIL_MEMO_S = 30.0
COPY_KEY = "close_reasons_copy"  # служебный ключ: нет в SETTINGS_MODELS — с экрана не правится


class CloseReasonSource(Protocol):
    async def get(self) -> list[CloseReason]:
        """Значения справочника; всегда список (ERP лежит — копия, нет копии — только `OTHER`)."""
        ...


class CloseReasonCopyStore(Protocol):
    async def load(self) -> list[CloseReason] | None: ...

    async def save(self, reasons: list[CloseReason]) -> None: ...


def _dump(reason: CloseReason) -> dict[str, Any]:
    return {
        "code": reason.code,
        "name": {"ru": reason.name_ru, "uz": reason.name_uz, "en": reason.name_en},
        "is_active": reason.is_active,
        "applies_to_lead": reason.applies_to_lead,
        "applies_to_request": reason.applies_to_request,
        "requires_comment": reason.requires_comment,
        "sort_order": reason.sort_order,
    }


class SqlCloseReasonCopyStore:
    """Последний удачный ответ ERP — строка таблицы `settings` (копия для чтения)."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def load(self) -> list[CloseReason] | None:
        from app.integrations.erp_dictionaries import parse_close_reason

        async with self._sessions() as session:
            row = await session.get(Setting, COPY_KEY)
        value = row.value if row is not None else None
        if not isinstance(value, dict) or not isinstance(value.get("items"), list):
            return None  # нет копии или чужой формат: «списка нет»
        parsed = [parse_close_reason(item) for item in value["items"]]
        reasons = [r for r in parsed if r is not None]
        return reasons or None

    async def save(self, reasons: list[CloseReason]) -> None:
        value = {"saved_at": datetime.now(UTC).isoformat(), "items": [_dump(r) for r in reasons]}
        stmt = insert(Setting).values(key=COPY_KEY, value=value)
        stmt = stmt.on_conflict_do_update(
            index_elements=[Setting.key], set_={"value": value, "updated_at": datetime.now(UTC)}
        )
        async with self._sessions() as session, session.begin():
            await session.execute(stmt)


class CloseReasonsService:
    def __init__(
        self,
        client: ErpDictionaryClient,
        copy: CloseReasonCopyStore | None = None,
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
        self._cached: list[CloseReason] | None = None
        self._loaded_at = 0.0
        self._failed_at: float | None = None
        self._last_saved: list[CloseReason] | None = (
            None  # что лежит в копии (записано или прочитано)
        )
        self._lock = asyncio.Lock()

    def _fresh(self) -> list[CloseReason] | None:
        if self._cached is not None and self._clock() - self._loaded_at < self._ttl_s:
            return self._cached
        return None

    def _erp_known_down(self) -> bool:
        return self._failed_at is not None and self._clock() - self._failed_at < self._fail_memo_s

    async def get(self) -> list[CloseReason]:
        fresh = self._fresh()
        if fresh is not None:
            return fresh
        if self._erp_known_down():
            return await self._fallback()
        async with self._lock:
            # Пока ждали замок, другой запрос уже мог получить ответ или запомнить сбой.
            fresh = self._fresh()
            if fresh is not None:
                return fresh
            if self._erp_known_down():
                return await self._fallback()
            try:
                loaded = await self._client.close_reasons()
            except DomainError as exc:
                self._failed_at = self._clock()
                logger.warning("close_reasons_erp_unavailable", reason=exc.details.get("reason"))
                return await self._fallback()
            self._cached, self._loaded_at, self._failed_at = loaded, self._clock(), None
        await self._remember(loaded)
        return loaded

    async def _remember(self, loaded: list[CloseReason]) -> None:
        if self._copy is None or not loaded:
            return
        try:
            if self._last_saved is None:
                self._last_saved = await self._copy.load()
            if self._last_saved == loaded:
                return  # копия уже такая же: запись раз в минуту с каждого процесса не нужна
            await self._copy.save(loaded)
            self._last_saved = loaded
        except Exception:  # копия — запас; сбой записи не должен ломать закрытие
            logger.warning("close_reasons_copy_not_saved", exc_info=True)

    async def _fallback(self) -> list[CloseReason]:
        """ERP недоступен: устаревшая память → сохранённая копия → пустой список."""
        if self._cached is not None:
            return self._cached
        if self._copy is not None:
            try:
                stored = await self._copy.load()
            except Exception:
                logger.warning("close_reasons_copy_unreadable", exc_info=True)
                stored = None
            if stored:
                self._last_saved = stored
                return stored
        return []

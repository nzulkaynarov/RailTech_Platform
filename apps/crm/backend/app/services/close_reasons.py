"""Справочник причин закрытия для CRM (DM-CLOSE-REASONS-1): читается из ERP, в памяти — кэш.

Источник один — ERP (REF-08, DIC-close_reason); эта копия помечена копией
(`DIC-close_reason.copies`): живёт `ttl_s` секунд, нигде не сохраняется и не правится. Сбой ERP
при имеющемся кэше не мешает работе — берётся последнее известное значение; без кэша выбор
причины отвечает 502 (`erp_unavailable`), а показ подписи деградирует до текста записи.
"""

import asyncio
import time
from collections.abc import Callable
from typing import Protocol

import structlog

from app.domain.close_reasons import CloseReason
from app.domain.errors import ConflictError, DomainError, Reason
from app.integrations.erp_dictionaries import ErpDictionaryClient

logger = structlog.get_logger(__name__)

DEFAULT_TTL_S = 60.0


class CloseReasonSource(Protocol):
    async def get(self) -> list[CloseReason]:
        """Значения справочника; без связи с ERP и без кэша — ошибка домена (502)."""
        ...

    async def get_or_empty(self) -> list[CloseReason]:
        """То же для показа подписей: сбой ERP — пустой список, а не ошибка экрана."""
        ...


class CloseReasonsService:
    def __init__(
        self,
        client: ErpDictionaryClient,
        *,
        ttl_s: float = DEFAULT_TTL_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._ttl_s = ttl_s
        self._clock = clock
        self._cached: list[CloseReason] | None = None
        self._loaded_at = 0.0
        self._lock = asyncio.Lock()

    async def get(self) -> list[CloseReason]:
        async with self._lock:
            if self._cached is not None and self._clock() - self._loaded_at < self._ttl_s:
                return self._cached
            try:
                fresh = await self._client.close_reasons()
            except ConflictError as exc:
                if exc.details.get("reason") != Reason.ERP_NOT_CONFIGURED.value:
                    raise
                # Коннектор ERP не настроен: справочника нет, закрытие — «Другое».
                return []
            except DomainError:
                if self._cached is None:
                    raise
                logger.warning("close_reasons_stale", age_s=round(self._clock() - self._loaded_at))
                return self._cached
            self._cached, self._loaded_at = fresh, self._clock()
            return fresh

    async def get_or_empty(self) -> list[CloseReason]:
        try:
            return await self.get()
        except DomainError:
            logger.warning("close_reasons_unavailable")
            return []

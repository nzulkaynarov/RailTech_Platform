"""Постановка задач синхронизации с ERP в очередь после коммита (пользователи и роли)."""

from collections.abc import Awaitable
from typing import Protocol

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.repositories import users as repo

logger = structlog.get_logger(__name__)


class ErpSyncEnqueue(Protocol):
    """Поставить в очередь синхронизацию с ERP (`tasks.erp_users.enqueue_erp_sync`).

    `transfer_to` — кому ERP передаёт объекты отключаемого (RESP-3b), только для отзыва. Протокол, а
    не `Callable[..., …]`: посредник без третьего аргумента молча терял отзыв (приёмка 70)."""

    def __call__(
        self, action: str, user_id: int, transfer_to: int | None = None, /
    ) -> Awaitable[object]: ...


async def enqueue_sync(
    sessions: async_sessionmaker[AsyncSession],
    enqueue: ErpSyncEnqueue | None,
    action: str | None,
    user_id: int,
    transfer_to: int | None = None,
) -> None:
    """Задача в очередь; сбой очереди не роняет запрос — он оседает в `erp_sync_error` и в ленте."""
    if action is None or enqueue is None:
        return
    try:
        if transfer_to is None:
            await enqueue(action, user_id)
        else:
            await enqueue(action, user_id, transfer_to)
    except Exception:
        logger.exception("erp_sync_enqueue_failed", user_id=user_id, action=action)
        async with sessions() as session, session.begin():
            await repo.set_erp_sync_error(
                session, user_id, f"{action}: задача не поставлена в очередь"
            )

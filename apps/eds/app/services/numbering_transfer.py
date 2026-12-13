"""Разовый перенос настройки нумерации в ERP (SET-01, DM-NUMBERING-1, «расширить»): `eds.numbering.snapshot`.

До этого среза настройку держал только EDS. При старте воркера EDS публикует то, что человек задал здесь (строки
`number_labels`, отличные от умолчаний кода); ERP кладёт значение вида, только если своего у неё нет, и подтверждает
событием `erp.numbering.updated`. Повтор безопасен, нечего переносить — события нет.
"""

from rt_bus.sqlalchemy import AsyncBus
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services import events, numbering


async def publish_snapshot(bus: AsyncBus, session_factory: async_sessionmaker[AsyncSession]) -> bool:
    """Опубликовать снимок настройки; `False` — задано только умолчание, переносить нечего."""
    async with session_factory() as session, session.begin():
        registry = await numbering.configured_registry(session)
        if not registry:
            return False
        data = {"registry": registry, "mode": "if_absent"}
        await events.publish(bus, session, "numbering.snapshot", data, subject="numbering")
        return True

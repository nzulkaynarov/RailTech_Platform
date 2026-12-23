"""Перенос настройки нумерации в ERP (SET-01, DM-NUMBERING-1): `eds.numbering.snapshot` при старте воркера.

Настройку пишет только ERP; здесь остаётся то, что человек задал в EDS, пока писала она. Снимки два:
- `if_absent` — что отличается от умолчаний: ERP кладёт значение вида, только если своего у неё нет;
- `apply` с временем последней записи копии: ERP принимает его, только если эта запись новее известной ей (сохранение в
  EDS, не дошедшее до ERP раньше). Копию пишут лишь события ERP, поэтому после переезда снимок ничего не меняет.
Повтор безопасен; в обоих случаях ERP подтверждает принятое событием `erp.numbering.updated`.
"""

from rt_bus.sqlalchemy import AsyncBus
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services import events, numbering


async def publish_snapshot(bus: AsyncBus, session_factory: async_sessionmaker[AsyncSession]) -> bool:
    """Опубликовать снимки настройки; `False` — переносить нечего."""
    async with session_factory() as session, session.begin():
        sent = False
        if registry := await numbering.configured_registry(session):
            data = {"registry": registry, "mode": "if_absent"}
            await events.publish(bus, session, "numbering.snapshot", data, subject="numbering")
            sent = True
        if written := await numbering.last_written_registry(session):
            latest = written[1].isoformat().replace("+00:00", "Z")
            data = {"registry": written[0], "mode": "apply", "written_at": latest}
            await events.publish(bus, session, "numbering.snapshot", data, subject="numbering")
            sent = True
        return sent

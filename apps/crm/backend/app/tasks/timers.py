"""Периодические задачи Procrastinate. Cron — в UTC (Ташкент = UTC+5, без DST)."""

from datetime import UTC, datetime

import structlog

from app.container import get_container
from app.services.contact_reconcile import count_without_person
from app.services.timers import mark_unresponsive
from app.tasks.queue import queue

logger = structlog.get_logger(__name__)


@queue.periodic(cron="17 * * * *", periodic_id="unresponsive")
@queue.task(name="mark_unresponsive", queue="timers", queueing_lock="mark_unresponsive")
async def mark_unresponsive_task(timestamp: int) -> int:
    c = get_container()
    return await mark_unresponsive(
        c.session_factory, c.settings_service, datetime.fromtimestamp(timestamp, UTC)
    )


@queue.periodic(cron="40 1 * * *", periodic_id="contacts_without_person")  # 06:40 Ташкент
@queue.task(name="contacts_without_person", queue="timers", queueing_lock="contacts_without_person")
async def contacts_without_person_task(timestamp: int) -> None:
    """PTY-16: сколько контактов CRM ещё не связаны с человеком ERP — числом в журнале."""
    del timestamp
    async with get_container().session_factory() as session:
        handed, outside = await count_without_person(session)
    logger.info("contacts_without_erp_person", handed_over=handed, not_handed_over=outside)

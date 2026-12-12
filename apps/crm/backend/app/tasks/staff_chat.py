"""Staff leaves the team channel and client groups (ОНБ-1.2): removal task, daily reconciliation."""

import structlog
from procrastinate import RetryStrategy

from app.container import get_container
from app.tasks.queue import queue

logger = structlog.get_logger(__name__)
RETRY = RetryStrategy(max_attempts=5, exponential_wait=30)


@queue.task(name="staff_chat_removal", queue="notify", retry=RETRY)
async def staff_chat_removal(user_id: int, tg_user_id: int) -> int:
    result = await get_container().staff_channel.remove_member(user_id, tg_user_id)
    return result.removed


@queue.task(name="staff_menu_removal", queue="notify", retry=RETRY)
async def staff_menu_removal(tg_user_id: int) -> bool:
    """The chat of an unlinked employee returns to the common client menu."""
    from app.bot import commands
    from app.services.staff_senders import StaffSenders

    c = get_container()
    bot = await c.telegram_bot()
    if bot is None or c.settings.telegram_dry_run:
        return False
    if await StaffSenders(c.session_factory).find(tg_user_id) is not None:
        return False  # the account is linked to an employee again: the staff menu stays
    from app.services.client_bot import ClientBotService

    client_bot = ClientBotService(c.session_factory, c.settings_service)
    if (await client_bot.status(tg_user_id)).lead_id is not None:
        # A former lead or client: back to the client menu of the chat, not the common one.
        return await commands.refresh_chat_menu(bot, client_bot, c.settings_service, tg_user_id)
    return await commands.remove_chat_menu(bot, tg_user_id)


@queue.periodic(cron="30 21 * * *", periodic_id="staff_chat_reconcile")  # 02:30 Tashkent
@queue.task(name="staff_chat_reconcile", queue="notify", queueing_lock="staff_chat_reconcile")
async def staff_chat_reconcile(timestamp: int) -> int:
    return await get_container().staff_channel.reconcile()


async def enqueue_staff_chat_removal(user_id: int, tg_user_id: int) -> None:
    """Queue the removal; a queue failure is only logged: the daily job covers deactivated staff.

    The private chat menu of the released Telegram account is dropped too (staff menu → client one).
    """
    try:
        await staff_chat_removal.defer_async(user_id=user_id, tg_user_id=tg_user_id)
    except Exception:
        logger.exception("staff_chat_removal_enqueue_failed", user_id=user_id)
    try:
        await staff_menu_removal.defer_async(tg_user_id=tg_user_id)
    except Exception:
        logger.exception("staff_menu_removal_enqueue_failed", user_id=user_id)

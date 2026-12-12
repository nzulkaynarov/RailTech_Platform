"""Личные сообщения сотрудника боту не идут в клиентский разговор (TG-STAFF-DM-1).

Бот один для клиентов и сотрудников. Привязанный действующий сотрудник пишет боту (текст,
`/start`, команда, кнопка меню, контакт, файл, голосовое, нажатие старой кнопки) — клиентский
путь не запускается: ни лида, ни разговора, ни задач сигналов, ни модели. Сотрудник получает
короткий ответ со ссылкой на Платформу не чаще раза в `DM_NOTICE_WINDOW`. Исключение —
`/start staff_<код>` (привязка): его ведёт `staff_link`.

Middleware ставится первым среди внешних: ограничитель частоты и «технические работы» пишут в
переписку до хендлера.
"""

import time
from collections.abc import Callable
from typing import Any

import structlog
from aiogram import BaseMiddleware, Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    TelegramObject,
)

from app.bot.middlewares import Handler
from app.domain import staff_telegram as rules
from app.services.settings import SettingsService
from app.services.staff_senders import StaffSender, StaffSenders

logger = structlog.get_logger(__name__)


def _is_staff_link_start(message: Message) -> bool:
    parts = (message.text or "").split(maxsplit=1)
    if not parts or parts[0].split("@")[0] != "/start":
        return False
    return rules.staff_code_of(parts[1].strip() if len(parts) > 1 else None) is not None


def private_sender(event: TelegramObject) -> tuple[int, int] | None:
    """(chat_id, tg_user_id) личного чата; группы и канал команды — не наши."""
    if isinstance(event, Message):
        if event.chat.type == "private" and event.from_user is not None:
            return event.chat.id, event.from_user.id
        return None
    if (
        isinstance(event, CallbackQuery)
        and event.message is not None
        and event.message.chat.type == "private"
    ):
        return event.message.chat.id, event.from_user.id
    return None


class StaffSenderGuard(BaseMiddleware):
    def __init__(
        self,
        staff: StaffSenders,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._staff = staff
        self._clock = clock
        self._told: dict[int, float] = {}

    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        target = private_sender(event)
        if target is None or (isinstance(event, Message) and _is_staff_link_start(event)):
            return await handler(event, data)
        chat_id, tg_user_id = target
        sender = await self._staff.find(tg_user_id)
        if sender is None:
            return await handler(event, data)
        if isinstance(event, CallbackQuery):
            await event.answer()
        bot: Bot | None = data.get("bot")
        settings: SettingsService | None = data.get("settings")
        if bot is not None and settings is not None:
            await self._notice(bot, settings, chat_id, tg_user_id, sender)
        logger.info("tg_staff_dm_skipped", user_id=sender.user_id)
        return None

    async def _notice(
        self,
        bot: Bot,
        settings: SettingsService,
        chat_id: int,
        tg_user_id: int,
        sender: StaffSender,
    ) -> None:
        now = self._clock()
        window = rules.DM_NOTICE_WINDOW.total_seconds()
        if now - self._told.get(tg_user_id, -window * 2) < window:
            return
        self._told[tg_user_id] = now
        button = InlineKeyboardButton(
            text=rules.text(rules.DM_BUTTON, sender.language),
            url=(await settings.links()).dashboard(),
        )
        try:
            await bot.send_message(
                chat_id,
                rules.text(rules.DM_NOTICE, sender.language),
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button]]),
            )
        except TelegramAPIError as exc:
            logger.warning("tg_staff_dm_notice_failed", error=type(exc).__name__)

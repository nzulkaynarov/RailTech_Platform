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
#: Ключ workflow data: результат поиска сотрудника (`StaffSender | None`); нет ключа — не искали.
LOOKED_UP = "staff_sender"


async def _is_staff_link_start(message: Message, bot: Bot | None) -> bool:
    """`/start staff_<код>`; с `@бот` — только если это наш бот."""
    parts = (message.text or "").split(maxsplit=1)
    if not parts:
        return False
    command, _, mention = parts[0].partition("@")
    if command != "/start":
        return False
    if rules.staff_code_of(parts[1].strip() if len(parts) > 1 else None) is None:
        return False
    if not mention:
        return True
    try:
        username = (await bot.me()).username if bot is not None else None
    except TelegramAPIError:
        return False
    return (username or "").lower() == mention.lower()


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
        bot: Bot | None = data.get("bot")
        if target is None or (
            isinstance(event, Message) and await _is_staff_link_start(event, bot)
        ):
            return await handler(event, data)
        chat_id, tg_user_id = target
        sender = await self._staff.find(tg_user_id)
        # The lookup is shared with ClientStatusMiddleware (one query per message).
        data[LOOKED_UP] = sender
        if sender is None:
            return await handler(event, data)
        if isinstance(event, CallbackQuery):
            try:
                await event.answer()
            except TelegramAPIError as exc:  # late answer ("query is too old") is harmless
                logger.info("tg_staff_callback_answer_failed", error=type(exc).__name__)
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
            self._told[tg_user_id] = now  # only after a delivered notice
        except TelegramAPIError as exc:
            logger.warning("tg_staff_dm_notice_failed", error=type(exc).__name__)

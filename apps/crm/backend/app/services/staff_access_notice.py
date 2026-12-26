"""Уведомление сотруднику: администратор выдал средство его входа или вернул доступ (SEC-CRM-5).

Колокольчик, письмо (если коннектор «Почта» настроен) и личное сообщение бота (если привязан
Telegram). У приглашения и ссылки для пароля письмо уже есть — это само действие; второго нет.
Каналов нет — остаётся запись журнала самого действия. Сбой доставки не бросается: действие уже
сделано, а временный пароль в ответе терять нельзя.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.errors import ConflictError
from app.domain.staff_access_notice import NoticeKind, notice_letter, notice_texts
from app.models.auth import User
from app.repositories import users as repo
from app.services import staff_notifications as bell
from app.services.mail import MailService
from app.services.mail_templates import RenderedEmail, resolve_language
from app.services.staff_notifier import Sender, StaffNotifier

logger = structlog.get_logger(__name__)
TEMPLATE = "access_changed"
TELEGRAM_TIMEOUT_S = 5
_OWN_LETTER: tuple[NoticeKind, ...] = ("invite", "reset_link")


class StaffAccessNotice:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        mail: MailService,
        bot_provider: Callable[[], Awaitable[Sender | None]],
    ) -> None:
        self._sessions = sessions
        self._mail = mail
        self._bot_provider = bot_provider

    async def send(
        self, actor_id: int, user_id: int, kind: NoticeKind, *, deputy_id: int | None = None
    ) -> None:
        if actor_id == user_id:
            return
        async with self._sessions() as session:
            user = await repo.get(session, user_id)
            admin = await repo.get(session, actor_id)
        if user is None or admin is None or not user.is_active:
            return
        title, sentence = notice_texts(
            user.language, kind, admin=admin.full_name, when=_local_now(user.timezone)
        )
        channels = [("bell", self._bell), ("telegram", self._telegram)]
        if kind not in _OWN_LETTER:
            channels.append(("mail", self._letter))
        for channel, deliver in channels:
            try:
                await deliver(user, title, sentence)
            except Exception:
                logger.exception(
                    "staff_access_notice_failed", user_id=user_id, kind=kind, channel=channel
                )

    async def _bell(self, user: User, title: str, sentence: str) -> None:
        async with self._sessions() as session, session.begin():
            bell.add_in(
                session,
                [user.id],
                kind=TEMPLATE,
                tab="system",
                title=title,
                subtitle=sentence,
            )

    async def _telegram(self, user: User, title: str, sentence: str) -> None:
        notifier = StaffNotifier(self._sessions, await self._bot_provider())
        async with asyncio.timeout(TELEGRAM_TIMEOUT_S):
            await notifier.direct(user.id, sentence, key=f"{TEMPLATE}:{user.id}")

    async def _letter(self, user: User, title: str, sentence: str) -> None:
        try:
            await self._mail.ensure_configured()
        except ConflictError:
            return
        lang = resolve_language(user.language)
        body = notice_letter(lang, name=user.full_name, sentence=sentence)
        await self._mail.send_rendered(
            TEMPLATE, user.email, RenderedEmail(title, body, lang), user_id=user.id
        )


def _local_now(timezone: str | None) -> str:
    try:
        zone = ZoneInfo(timezone or "Asia/Tashkent")
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("Asia/Tashkent")
    return datetime.now(UTC).astimezone(zone).strftime("%d.%m.%Y %H:%M")

"""Личные сообщения сотрудникам от бота (Q-010): алерты админам, сообщения лидов менеджеру.

Без кнопок (CONVENTIONS.md §11): только текст и ссылка на карточку в CRM. Бот может написать
человеку, только если тот нажал «Старт» в боте, — отказ Telegram логируется и не роняет вызов.
"""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from html import escape
from typing import Any, Protocol

import structlog
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.company_conversation import is_company_conversation
from app.domain.errors import ConflictError, Reason, ValidationFailedError
from app.domain.platform_links import LinkBase
from app.domain.platform_roles import handles_leads
from app.domain.staff_notify import (
    Staff,
    alert_recipients,
    lead_dm_due,
    lead_dm_target,
    lead_dm_text,
    new_lead_recipients,
    web_lead_dm_text,
)
from app.models.auth import Role, User, UserRole
from app.models.leads import Conversation, Lead, Message
from app.repositories import platform_roles as platform_roles_repo
from app.services import channel_texts as tx
from app.services.user_platform import grants_of

logger = structlog.get_logger(__name__)
TEST_TEXT = "✅ Проверка доставки: личные уведомления CRM приходят сюда."
# Таймаут запроса к Bot API для сотрудников и канала: недоступный Telegram не держит задачу
# минутами (по умолчанию у aiogram — 60 с).
SEND_TIMEOUT_S = 10


class Sender(Protocol):
    async def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        parse_mode: Any = ...,
        request_timeout: int | None = ...,
    ) -> Any: ...


class StaffNotifier:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], bot: Sender | None) -> None:
        self._sessions = sessions
        self._bot = bot

    async def alert_admins(self, text: str, key: str) -> int:
        """Алерт в личку подписанным админам; возвращает число доставленных сообщений."""
        if self._bot is None:
            return 0
        async with self._sessions() as session:
            staff = await _staff(session)
        delivered = 0
        for chat_id in alert_recipients(staff):
            if await self._try_send(chat_id, text, key=key):
                delivered += 1
        return delivered

    async def alert_recipient_ids(self) -> list[int]:
        """Кому уйдёт алерт в личку (без отправки): активные админы с Telegram и подпиской."""
        async with self._sessions() as session:
            return alert_recipients(await _staff(session))

    async def direct(self, user_id: int, text: str, key: str) -> bool:
        """Личное сообщение одному сотруднику (ответ на обращение): без Telegram — `False`."""
        if self._bot is None:
            return False
        async with self._sessions() as session:
            user = await session.get(User, user_id)
        if user is None or not user.is_active or user.tg_user_id is None:
            return False
        return await self._deliver(user_id, user.tg_user_id, escape(text), key=key)

    async def lead_message(
        self, lead_id: int, now: datetime, window: timedelta, links: LinkBase
    ) -> bool:
        """Новое сообщение лида → ответственному менеджеру, не чаще раза за `window`."""
        if self._bot is None:
            return False
        async with self._sessions() as session, session.begin():
            lead = await session.get(Lead, lead_id, with_for_update=True)
            if lead is None or lead.erased_at is not None or lead.assigned_user_id is None:
                return False
            if not lead_dm_due(lead.manager_notified_at, now, window):
                return False
            manager = await _staff(session, user_id=lead.assigned_user_id)
            target = lead_dm_target(
                lead.owner_mode,
                manager[0] if manager else None,
                company_conversation=is_company_conversation(
                    lead.owner_mode, lead.assigned_user_id, lead.client_id, lead.qualification
                ),
            )
            if target is None:
                return False
            text = await _last_lead_text(session, lead_id)
            body = lead_dm_text(lead.display_name, text, links.lead(lead_id), lead_id)
            user_id = lead.assigned_user_id
        if not await self._deliver(user_id, target, body, key="lead_message", lead_id=lead_id):
            return False
        # Окно тишины — только после доставки: иначе отказ Telegram глушит уведомления на окно.
        async with self._sessions() as session, session.begin():
            lead = await session.get(Lead, lead_id, with_for_update=True)
            if lead is not None:
                lead.manager_notified_at = now
        return True

    async def handed_over(self, lead_id: int, user_id: int, links: LinkBase) -> bool:
        """«Передать коллеге» → личное сообщение новому ответственному."""
        if self._bot is None:
            return False
        async with self._sessions() as session:
            user = await session.get(User, user_id)
            lead = await session.get(Lead, lead_id)
        if user is None or lead is None or not user.is_active or user.tg_user_id is None:
            return False
        # Личные сообщения о лидах отключены в профиле — остаётся колокольчик.
        if not user.notify_leads:
            return False
        url = escape(links.lead(lead_id), quote=True)
        body = tx.HANDOVER_DM.format(
            lead_id=lead_id,
            name=escape(lead.display_name or tx.NO_NAME),
            link=tx.CRM_OPEN.format(url=url),
        )
        return await self._deliver(user_id, user.tg_user_id, body, key="handover", lead_id=lead_id)

    async def web_lead(
        self,
        lead_id: int,
        links: LinkBase,
        minutes: int,
        *,
        overdue: bool = False,
        repeat: bool = False,
    ) -> int:
        """Запрос с сайта (D1-9) → личное сообщение менеджерам с включёнными уведомлениями о лидах.

        Новый запрос без ответственного — всем подписанным. Повторный (`repeat`) — только
        ответственному за лида, нет ответственного — никому. `overdue` — напоминание «никто не
        взял»: всем подписанным, пока лид не взят. Возвращает число доставленных сообщений; отказ
        Telegram одному менеджеру остальным не мешает.
        """
        if self._bot is None:
            return 0
        async with self._sessions() as session:
            lead = await session.get(Lead, lead_id)
            if lead is None or lead.erased_at is not None:
                return 0
            staff = await _staff(session)
            need = await _last_web_request(session, lead_id) if repeat else None
        if repeat:
            # Повторный запрос известного клиента: только ответственному; нет его — никому
            # (первый запрос этого лида уже разослан, а «Моя очередь» показывает карточку).
            staff = [s for s in staff if s.user_id == lead.assigned_user_id]
        template = tx.WEB_LEAD_OVERDUE_DM if overdue else tx.NEW_WEB_LEAD_DM
        body = web_lead_dm_text(
            template,
            name=lead.display_name or "",
            company=lead.company_name,
            need=need or lead.need_summary,
            minutes=minutes,
            lead_url=links.lead(lead_id),
            lead_id=lead_id,
        )
        delivered = 0
        for chat_id in new_lead_recipients(staff):
            if await self._try_send(chat_id, body, key="web_lead", lead_id=lead_id):
                delivered += 1
        return delivered

    async def _deliver(self, user_id: int, chat_id: int, text: str, **log: object) -> bool:
        """Личное сообщение сотруднику с отметкой «Telegram отказал» в профиле."""
        failed: datetime | None = None
        try:
            ok = await self._try_send(chat_id, text, raise_forbidden=True, **log)
        except TelegramForbiddenError:
            ok, failed = False, datetime.now(UTC)
        if ok or failed is not None:
            await self._mark_dm(user_id, failed)
        return ok

    async def _mark_dm(self, user_id: int, failed_at: datetime | None) -> None:
        async with self._sessions() as session, session.begin():
            await session.execute(
                update(User).where(User.id == user_id).values(tg_dm_failed_at=failed_at)
            )

    async def test_message(self, user_id: int) -> None:
        """«Проверить доставку» из профиля; отказ Telegram → понятная ошибка с его текстом."""
        if self._bot is None:
            raise ConflictError("bot is not configured", reason=Reason.BOT_NOT_CONFIGURED)
        async with self._sessions() as session:
            tg_user_id = await session.scalar(select(User.tg_user_id).where(User.id == user_id))
        if tg_user_id is None:
            raise ValidationFailedError(
                "telegram is not linked", reason=Reason.TELEGRAM_NOT_LINKED, field="tg_user_id"
            )
        try:
            await self._bot.send_message(tg_user_id, TEST_TEXT, request_timeout=SEND_TIMEOUT_S)
        except TelegramAPIError as exc:
            logger.info("staff_test_dm_refused", user_id=user_id, error=exc.message)
            raise ConflictError(
                "telegram refused", reason=Reason.TELEGRAM_REFUSED, telegram_error=exc.message
            ) from exc
        await self._mark_dm(user_id, None)  # доставка работает — снять предупреждение в профиле

    async def _try_send(
        self, chat_id: int, text: str, *, raise_forbidden: bool = False, **log: object
    ) -> bool:
        if self._bot is None:
            return False
        try:
            await self._bot.send_message(
                chat_id, text, parse_mode="HTML", request_timeout=SEND_TIMEOUT_S
            )
        except TelegramForbiddenError as exc:
            logger.warning("staff_dm_forbidden", error=exc.message, **log)
            if raise_forbidden:
                raise
            return False
        except TelegramAPIError as exc:
            # Человек не нажал «Старт» или заблокировал бота — не повод ронять монитор/задачу.
            logger.warning("staff_dm_failed", error=exc.message, **log)
            return False
        logger.info("staff_dm_sent", **log)
        return True


async def _staff(session: AsyncSession, user_id: int | None = None) -> list[Staff]:
    stmt = select(User)
    if user_id is not None:
        stmt = stmt.where(User.id == user_id)
    users: Sequence[User] = (await session.scalars(stmt.order_by(User.id))).all()
    roles_stmt = select(UserRole.user_id, Role.name).join(Role, Role.id == UserRole.role_id)
    roles: dict[int, list[str]] = {}
    for uid, name in (await session.execute(roles_stmt)).all():
        roles.setdefault(uid, []).append(name)
    platform = await platform_roles_repo.roles_by_user(session)
    return [
        Staff(
            user_id=u.id,
            roles=tuple(roles.get(u.id, ())),
            # Без ролей Платформы (старые записи) — прежний признак: базовая роль `manager`.
            handles_leads=handles_leads(grants_of(platform[u.id]))
            if u.id in platform
            else "manager" in roles.get(u.id, ()),
            is_active=u.is_active,
            tg_user_id=u.tg_user_id,
            notify_system=u.notify_system,
            notify_leads=u.notify_leads,
        )
        for u in users
    ]


async def _last_web_request(session: AsyncSession, lead_id: int) -> str | None:
    """Текст последнего повторного запроса с сайта (входящее сообщение канала `web`)."""
    return await session.scalar(
        select(Message.text)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Conversation.lead_id == lead_id,
            Conversation.channel == "web",
            Message.role == "lead",
        )
        .order_by(Message.id.desc())
        .limit(1)
    )


async def _last_lead_text(session: AsyncSession, lead_id: int) -> str:
    text = await session.scalar(
        select(Message.text)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.lead_id == lead_id, Message.role == "lead")
        .order_by(Message.id.desc())
        .limit(1)
    )
    return text or ""

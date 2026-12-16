"""Личные сообщения сотрудникам от бота (Q-010): алерты админам, сообщения лидов менеджеру.

Без кнопок (CONVENTIONS.md §11): только текст и ссылка на карточку в CRM. Бот может написать
человеку, только если тот нажал «Старт» в боте, — отказ Telegram логируется и не роняет вызов.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from html import escape
from typing import Any, Protocol

import structlog
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramNetworkError,
    TelegramNotFound,
    TelegramRetryAfter,
    TelegramServerError,
    TelegramUnauthorizedError,
)
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.company_conversation import is_company_conversation
from app.domain.errors import ConflictError, Reason, ValidationFailedError
from app.domain.platform_links import LinkBase
from app.domain.staff_notify import (
    Staff,
    alert_recipients,
    lead_dm_due,
    lead_dm_target,
    lead_dm_text,
    receives_in_telegram,
    refusal_reason,
    web_lead_audience,
    web_lead_dm_text,
    web_lead_signal_reaches_nobody,
)
from app.domain.stages import lead_number
from app.models.auth import Role, User, UserRole
from app.models.leads import Conversation, Lead, Message
from app.repositories import lead_mail
from app.repositories import platform_roles as platform_roles_repo
from app.services import channel_texts as tx
from app.services.user_platform import leads_handled
from app.services.web_lead_fallback import SignalKind, WebLeadFallback, WebLeadSignal

logger = structlog.get_logger(__name__)
TEST_TEXT = "✅ Проверка доставки: личные уведомления CRM приходят сюда."
# Таймаут запроса к Bot API для сотрудников и канала: недоступный Telegram не держит задачу
# минутами (по умолчанию у aiogram — 60 с).
SEND_TIMEOUT_S = 10
# Сбой самой связи (сеть, 5xx, лимит запросов): не отказ сотрудника, метку «не доходит» не ставит.
_TRANSIENT = (TelegramNetworkError, TelegramRetryAfter, TelegramServerError, TimeoutError)
# Ошибка бота, а не человека (токен отозван, неверный адрес Bot API): как «бот не подключён».
_BOT_FAULT = (TelegramUnauthorizedError, TelegramNotFound)


@dataclass(frozen=True, slots=True)
class DmResult:
    """Итог личного сообщения: доставлено; отказ Telegram с кодом причины; временный сбой."""

    delivered: bool
    refusal: str | None = None  # `not_started` | `blocked` | `other`, только при отказе
    transient: bool = False
    bot_off: bool = False  # ошибка самого бота: метку не трогаем, проверка вернёт `bot_off`


@dataclass(frozen=True, slots=True)
class DeliveryCheck:
    """«Проверить ещё раз»: доставлено или причина (`not_started`, `blocked`, `other` — отказ
    Telegram; `not_linked` — не привязан; `bot_off` — бот не подключён; `inactive` — сотрудник
    отключён; `temporary` — сбой)."""

    delivered: bool
    reason: str | None = None
    checked_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class WebLeadSignalState:
    """Куда сейчас идёт сигнал о новом запросе с сайта (для Главной администратора)."""

    recipients: int  # кому он адресован
    in_telegram: int  # из них — у кого Telegram работает
    reaches_nobody: bool  # получателей нет вовсе или ни у одного Telegram не работает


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
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        bot: Sender | None,
        fallback: WebLeadFallback | None = None,
    ) -> None:
        self._sessions = sessions
        self._bot = bot
        self._fallback = fallback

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
            number=lead_number(lead_id),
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
        request_id: int | None = None,
    ) -> int:
        """Запрос с сайта (D1-9) → личное сообщение менеджерам с включёнными уведомлениями о лидах.

        Новый запрос без ответственного — всем подписанным. Повторный (`repeat`) — ответственному
        за лида; нет ответственного — всем подписанным, как первый запрос, с текстом нового
        сообщения; ответственным считается только действующий, принимающий лиды и с включёнными
        уведомлениями о лидах — иначе лид для сигнала «невзят». `request_id` — сообщение, ради
        которого поставлена задача (нет — последнее). `overdue` — напоминание «никто не
        взял»: всем подписанным, пока лид не взят. Возвращает число доставленных сообщений; отказ
        Telegram одному менеджеру остальным не мешает. Кому в Telegram не дошло (не привязан,
        отказ, сбой связи, бот не подключён) — тому письмом и в колокольчик (`WebLeadFallback`);
        отказ Telegram ставит сотруднику метку «не доходит» с причиной, сбой связи — нет.
        """
        async with self._sessions() as session:
            lead = await session.get(Lead, lead_id)
            if lead is None or lead.erased_at is not None:
                return 0
            staff = await _staff(session)
            request = await _web_request(session, lead_id, request_id) if repeat else None
        owner = [s for s in staff if s.user_id == lead.assigned_user_id]
        if repeat and web_lead_audience(owner):
            # Повторный запрос по лиду с действующим ответственным: только ему. Невзятый (в том
            # числе ответственный отключён, не ведёт лиды или не получает уведомления) — всем,
            # как первый: запрос клиента не теряется.
            staff = owner
        need = request.text if request else lead.need_summary
        template = (
            tx.WEB_LEAD_OVERDUE_DM
            if overdue
            else tx.REPEAT_WEB_LEAD_DM
            if repeat
            else tx.NEW_WEB_LEAD_DM
        )
        body = web_lead_dm_text(
            template,
            name=lead.display_name or "",
            company=lead.company_name,
            need=need,
            minutes=minutes,
            lead_url=links.lead(lead_id),
            lead_id=lead_id,
        )
        audience = web_lead_audience(staff)
        kind: SignalKind = "overdue" if overdue else "repeat" if repeat else "new"
        signal = WebLeadSignal(
            lead_id=lead_id,
            kind=kind,
            event_id=request.id if request else None,
            company=lead.company_name,
            name=lead.display_name,
            need=need,
            received_at=request.created_at if request else lead.created_at,
        )
        lead_url = links.lead(lead_id)
        # Кому Telegram недоступен вовсе (не привязан, бот не подключён) — запасной путь сразу:
        # ждать им нечего, и сбой в цикле ниже их сигнал не отменит.
        reachable = [p for p in audience if p.tg_user_id is not None and self._bot is not None]
        await self._fallback_for(
            signal, [p.user_id for p in audience if p not in reachable], lead_url
        )
        delivered = 0
        undelivered: list[int] = []
        reached: set[int] = set()
        try:
            for person in reachable:
                chat_id = person.tg_user_id
                if chat_id is None or chat_id in reached:
                    continue
                try:
                    result = await self._send_dm(
                        person.user_id, chat_id, body, key="web_lead", lead_id=lead_id
                    )
                except Exception as exc:  # noqa: BLE001 - один получатель не отменяет остальных
                    logger.warning("staff_dm_error", error_type=type(exc).__name__, lead_id=lead_id)
                    result = DmResult(False, transient=True)
                if result.delivered:
                    delivered += 1
                    reached.add(chat_id)
                else:
                    undelivered.append(person.user_id)
        finally:
            await self._fallback_for(signal, undelivered, lead_url)
        return delivered

    async def _fallback_for(
        self, signal: WebLeadSignal, user_ids: list[int], lead_url: str
    ) -> None:
        """Запасной путь для недоставленных; его сбой сигнал Telegram не отменяет."""
        if not user_ids or self._fallback is None:
            return
        try:
            await self._fallback.deliver(signal, user_ids, lead_url)
        except Exception:
            logger.exception("web_lead_fallback_error", lead_id=signal.lead_id)

    async def web_lead_signal_state(self) -> WebLeadSignalState:
        """Доходит ли сигнал о новом запросе с сайта хоть до одного получателя в Telegram."""
        async with self._sessions() as session:
            staff = await _staff(session)
        audience = web_lead_audience(staff)
        if self._bot is None:  # бот не подключён или Telegram выключен: не доходит никому
            return WebLeadSignalState(recipients=len(audience), in_telegram=0, reaches_nobody=True)
        return WebLeadSignalState(
            recipients=len(audience),
            in_telegram=sum(receives_in_telegram(s) for s in audience),
            reaches_nobody=web_lead_signal_reaches_nobody(staff),
        )

    async def check_delivery(self, user_id: int) -> DeliveryCheck:
        """«Проверить ещё раз» (админ): проверочное сообщение сотруднику; метка и причина — как у
        рассылки (отказ ставит, доставка снимает). Не привязан, бот не подключён и сбой связи
        метку не меняют."""
        now = datetime.now(UTC)
        if self._bot is None:
            return DeliveryCheck(False, "bot_off", now)
        async with self._sessions() as session:
            row = (
                await session.execute(
                    select(User.tg_user_id, User.is_active).where(User.id == user_id)
                )
            ).first()
        if row is None or not row.is_active:
            return DeliveryCheck(False, "inactive", now)
        if row.tg_user_id is None:
            return DeliveryCheck(False, "not_linked", now)
        result = await self._send_dm(user_id, row.tg_user_id, TEST_TEXT, key="check_delivery")
        if result.delivered:
            return DeliveryCheck(True, None, now)
        if result.bot_off:
            return DeliveryCheck(False, "bot_off", now)
        return DeliveryCheck(False, result.refusal or "temporary", now)

    async def _deliver(self, user_id: int, chat_id: int, text: str, **log: object) -> bool:
        """Личное сообщение сотруднику с отметкой «Telegram отказал» в профиле."""
        return (await self._send_dm(user_id, chat_id, text, **log)).delivered

    async def _send_dm(self, user_id: int, chat_id: int, text: str, **log: object) -> DmResult:
        """Одно личное сообщение сотруднику и итог для метки: отказ Telegram (в том числе «chat not
        found» — бот не запущен у сотрудника) ставит метку «не доходит» с причиной, доставка её
        снимает, сбой связи оставляет как есть."""
        if self._bot is None:
            return DmResult(False, transient=True)
        try:
            await self._bot.send_message(
                chat_id, text, parse_mode="HTML", request_timeout=SEND_TIMEOUT_S
            )
        except _TRANSIENT as exc:
            logger.warning("staff_dm_unreachable", error=repr(exc), **log)
            return DmResult(False, transient=True)
        except _BOT_FAULT as exc:
            logger.warning("staff_dm_bot_fault", error=exc.message, **log)
            return DmResult(False, transient=True, bot_off=True)
        except TelegramAPIError as exc:
            reason = refusal_reason(exc.message)
            logger.warning("staff_dm_refused", error=exc.message, reason=reason, **log)
            await self._mark_safely(user_id, datetime.now(UTC), reason)
            return DmResult(False, refusal=reason)
        except Exception as exc:  # noqa: BLE001 - ответ не разобран, сбой клиента: не отказ человека
            logger.warning("staff_dm_error", error_type=type(exc).__name__, **log)
            return DmResult(False, transient=True)
        logger.info("staff_dm_sent", **log)
        await self._mark_safely(user_id, None)
        return DmResult(True)

    async def _mark_safely(
        self, user_id: int, failed_at: datetime | None, reason: str | None = None
    ) -> None:
        """Метка — дополнение к доставке: сбой записи итог не меняет."""
        try:
            await self._mark_dm(user_id, failed_at, reason)
        except Exception:
            logger.exception("staff_dm_mark_failed", user_id=user_id)

    async def _mark_dm(
        self, user_id: int, failed_at: datetime | None, reason: str | None = None
    ) -> None:
        async with self._sessions() as session, session.begin():
            await session.execute(
                update(User)
                .where(User.id == user_id)
                .values(tg_dm_failed_at=failed_at, tg_dm_failed_reason=reason)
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

    async def _try_send(self, chat_id: int, text: str, **log: object) -> bool:
        if self._bot is None:
            return False
        try:
            await self._bot.send_message(
                chat_id, text, parse_mode="HTML", request_timeout=SEND_TIMEOUT_S
            )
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
            handles_leads=leads_handled(platform.get(u.id), roles.get(u.id, ())),
            is_active=u.is_active,
            tg_user_id=u.tg_user_id,
            notify_system=u.notify_system,
            notify_leads=u.notify_leads,
            tg_dm_failed=u.tg_dm_failed_at is not None,
            is_service=u.is_service,
        )
        for u in users
    ]


@dataclass(frozen=True, slots=True)
class WebRequest:
    id: int
    text: str
    created_at: datetime


async def _web_request(
    session: AsyncSession, lead_id: int, request_id: int | None = None
) -> WebRequest | None:
    """Повторный запрос с сайта (входящее сообщение канала `web`): с `request_id` — именно он,
    без него — последний (задачи, поставленные до выкладки, аргумента не несут)."""
    stmt = (
        select(Message.id, Message.text, Message.created_at)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Conversation.lead_id == lead_id,
            Conversation.channel == "web",
            Message.role == "lead",
        )
    )
    if request_id is not None:
        stmt = stmt.where(Message.id == request_id)
    row = (await session.execute(stmt.order_by(Message.id.desc()).limit(1))).first()
    return WebRequest(row.id, row.text or "", row.created_at) if row else None


async def _last_lead_text(session: AsyncSession, lead_id: int) -> str:
    """The client's latest words: a lead message or a linked letter, whichever is later."""
    row = (
        await session.execute(
            select(Message.text, Message.created_at)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.lead_id == lead_id, Message.role == "lead")
            .order_by(Message.id.desc())
            .limit(1)
        )
    ).first()
    letter = await lead_mail.latest_letter(session, lead_id)
    if letter is not None and (row is None or letter.received_at > row.created_at):
        text = (letter.text or "").strip() or letter.subject
        # The sender of an unchecked letter may be anyone: the manager reads it with that mark
        return text if letter.sender_auth == "verified" else f"{tx.SENDER_UNVERIFIED}: {text}"
    return (row.text if row else "") or ""

"""Просьба о номере телефона и ссылка на бота для существующего лида (КАН-4, КАН-5, LIST 94).

Менеджер (или «Взять» само) просит номер тем каналом, который выбрал клиент: бот с кнопкой
«Поделиться номером» или письмо. Просьба никого не блокирует: ни состояние лида, ни строка
`client_notices` не меняются (на новый вид сообщения нужна была бы миграция), след — аудит
`lead.phone_request`.
Ссылка на бота — та же подписанная `lead_…` (`ClientNoticeService.bot_link`), только по запросу
сотрудника с правом работы с лидом и с записью в журнал; сама ссылка в журнал не пишется.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final, Literal

import structlog
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot import keyboards
from app.domain import client_texts
from app.domain.errors import ConflictError, NotFoundError, Reason
from app.domain.phone_asks import asks_left, counted
from app.models.auth import AuditLog
from app.models.leads import Lead, TelegramIdentity
from app.repositories import cabinet_chat as cabinet_repo
from app.repositories import crm as crm_repo
from app.repositories import leads as repo
from app.schemas.settings import Language
from app.security import audit
from app.security.principal import Principal
from app.services.client_notices import ClientNoticeService
from app.services.mail import MailService
from app.services.mail_templates import RenderedEmail
from app.services.settings import SettingsService

logger = structlog.get_logger(__name__)

BotProvider = Callable[[], Awaitable[Bot | None]]

ACTION: Final = "lead.phone_request"
BOT_LINK_ACTION: Final = "lead.bot_link"
MAIL_TEMPLATE: Final = "phone_request"
# Повторная просьба тому же клиенту раньше этого срока не уходит: кнопку нажали дважды, «Взять»
# после «Запросить номер».
COOLDOWN: Final = timedelta(hours=1)
SEND_TIMEOUT_S: Final = 10

Skipped = Literal["phone_known", "recent"]


@dataclass(frozen=True, slots=True)
class PhoneRequestResult:
    sent: bool
    channel: Literal["telegram", "email"] | None = None
    #: `limit`, `automatic_email` — только у автоматической просьбы («Взять»; по почте она сама не
    #: уходит, OUT-A1); кнопка менеджера их не получает.
    reason: Skipped | Literal["limit", "automatic_email"] | None = None


async def requested_at(session: AsyncSession, lead_id: int) -> datetime | None:
    """Когда клиента в последний раз просили о номере (аудит); null — не просили."""
    stmt = (
        select(AuditLog.created_at)
        .where(
            AuditLog.entity_type == "lead",
            AuditLog.entity_id == str(lead_id),
            AuditLog.action == ACTION,
        )
        .order_by(AuditLog.id.desc())
        .limit(1)
    )
    found: datetime | None = await session.scalar(stmt)
    return found


async def phone_known(session: AsyncSession, lead: Lead) -> bool:
    """Номер есть у лида, в боте или у основного контакта клиента: просить нечего."""
    if lead.phone_e164 or await crm_repo.tg_phone(session, lead.id):
        return True
    return bool(await crm_repo.client_primary_phone(session, lead.client_id))


async def ask_block(
    session: AsyncSession,
    lead: Lead,
    channel: str | None,
    limit: int,
    *,
    automatic: bool,
) -> Literal["phone_known", "recent", "limit", "automatic_email"] | None:
    """Why a phone request is not made now: the one predicate for the request itself and for the
    line shown before «Взять». `None` — nothing stops it. The manager's button is bound only by
    the known phone and the pause; the automatic one (by «Взять») also by the limit and the
    channel (by mail nothing is asked automatically)."""
    if await phone_known(session, lead):
        return "phone_known"
    last = await requested_at(session, lead.id)
    if last is not None and datetime.now(UTC) - last < COOLDOWN:
        return "recent"
    if automatic and not asks_left(lead.qualification, limit):
        return "limit"
    if automatic and channel == "email":
        return "automatic_email"
    return None


async def live_identity(session: AsyncSession, lead_id: int) -> TelegramIdentity | None:
    return await session.scalar(
        select(TelegramIdentity)
        .where(
            TelegramIdentity.lead_id == lead_id,
            TelegramIdentity.is_blocked.is_(False),
            TelegramIdentity.notifications_off_at.is_(None),
        )
        .order_by(TelegramIdentity.id)
        .limit(1)
    )


async def auto_ask_expected(
    session: AsyncSession, lead: Lead, channel: str | None, limit: int, *, bot_ready: bool
) -> bool:
    """«Взять» попросит номер само: тот же `ask_block`, что у `request_phone(automatic=True)`, и то,
    без чего просьба не уйдёт: канал — Telegram, у клиента живой чат, бот подключён."""
    if not bot_ready or channel != "telegram":
        return False
    if await ask_block(session, lead, channel, limit, automatic=True) is not None:
        return False
    return await live_identity(session, lead.id) is not None


class PhoneRequestService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        settings: SettingsService,
        mail: MailService,
        notices: ClientNoticeService,
        bot_provider: BotProvider,
        telegram_dry_run: bool,
    ) -> None:
        self._sessions = sessions
        self._settings = settings
        self._mail = mail
        self._notices = notices
        self._bot_provider = bot_provider
        self._dry_run = telegram_dry_run

    async def request_phone(
        self, who: Principal, lead_id: int, *, automatic: bool = False
    ) -> PhoneRequestResult:
        """Просьба о номере выбранным клиентом каналом. 409 `no_reply_channel` — просить некуда.

        `automatic` — просьба от «Взять» (CHAN-3): считается в лимите автоматических просьб за лид
        (`bot.phone_auto_requests`, вместе с просьбой бота при передаче); кнопка менеджера
        «Запросить номер» лимитом не ограничена."""
        async with self._sessions() as session:
            lead = await _lead(session, lead_id)
            limit = (await self._settings.get()).bot.phone_auto_requests
            via = (await cabinet_repo.reply_vias(session, [lead]))[lead_id]
            blocked_by = await ask_block(session, lead, via.channel, limit, automatic=automatic)
            if blocked_by is not None:
                return PhoneRequestResult(False, reason=blocked_by)
            identity = await live_identity(session, lead_id)
        # Пишем только в канал решения CRM (`via`): выбор клиента, согласие и недоставка уже учтены.
        channel: Literal["telegram", "email"] | None = None
        if via.channel == "telegram" and identity is not None:
            if await self._via_telegram(lead, identity):
                channel = "telegram"
        elif via.channel == "email":
            await self._via_email(lead)
            channel = "email"
        if channel is None:
            raise ConflictError(
                "no channel to ask the lead for a phone",
                reason=Reason.NO_REPLY_CHANNEL,
                blocked=via.blocked,
            )
        async with self._sessions() as session, session.begin():
            await audit.record(
                session, who.actor, ACTION, "lead", lead_id, after={"channel": channel}
            )
            counted_lead = await repo.get_lead(session, lead_id, for_update=True)
            if automatic and counted_lead is not None:
                counted_lead.qualification = counted(counted_lead.qualification)
        return PhoneRequestResult(True, channel)

    async def bot_link(self, who: Principal, lead_id: int) -> str:
        """Подписанная ссылка на бота для лида (КАН-5); 409 `no_bot_channel` — бот не настроен."""
        async with self._sessions() as session:
            await _lead(session, lead_id)
        url = await self._notices.bot_link(lead_id)
        if url is None:
            raise ConflictError("the bot has no username yet", reason=Reason.NO_BOT_CHANNEL)
        async with self._sessions() as session, session.begin():
            await audit.record(session, who.actor, BOT_LINK_ACTION, "lead", lead_id)
        return url

    async def _via_telegram(self, lead: Lead, identity: TelegramIdentity) -> bool:
        """Сообщение в бот с кнопкой «Поделиться номером»; False — Telegram не принял."""
        bot = await self._bot_provider()
        if bot is None:
            return False
        cfg = await self._settings.get()
        language: Language = client_texts.lang(lead.language)  # type: ignore[assignment]
        text = cfg.texts.phone_request.get(language)
        if self._dry_run:
            logger.info("phone_request_dry_run", lead_id=lead.id)
            return True
        try:
            sent = await bot.send_message(
                identity.tg_user_id,
                text,
                reply_markup=keyboards.phone_request(cfg, language),
                request_timeout=SEND_TIMEOUT_S,
            )
        except (TelegramAPIError, OSError, TimeoutError):
            logger.warning("phone_request_telegram_failed", lead_id=lead.id)
            return False
        async with self._sessions() as session, session.begin():
            conversation = await repo.open_conversation(session, lead.id)
            if conversation is not None:
                await repo.add_message(
                    session,
                    conversation_id=conversation.id,
                    role="bot",
                    text=text,
                    tg_message_id=getattr(sent, "message_id", None),
                    meta={"notice": MAIL_TEMPLATE},
                )
        return True

    async def _via_email(self, lead: Lead) -> None:
        cfg = await self._settings.get()
        link = await self._notices.bot_link(lead.id) if lead.reply_to == "telegram" else None
        mail = client_texts.phone_request_mail(
            lead.language, lead.display_name, cfg.operator.name, link
        )
        await self._mail.send_rendered(
            MAIL_TEMPLATE,
            (lead.email or "").strip(),
            RenderedEmail(mail.subject, mail.body, client_texts.lang(lead.language)),
        )


async def _lead(session: AsyncSession, lead_id: int) -> Lead:
    lead = await repo.get_lead(session, lead_id)
    if lead is None or lead.erased_at is not None:
        raise NotFoundError("lead not found")
    return lead

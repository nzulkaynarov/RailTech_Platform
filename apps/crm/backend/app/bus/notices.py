"""Сообщения Telegram по событиям ERP: считаются в транзакции обработки, уходят после коммита.

Обработчик события (`ErpEventsService.apply`) кладёт сообщения в `erp_event_notices` той же
транзакцией, что и изменения зеркала. Отправка — отдельным шагом после коммита (`deliver`, его
вызывает `CrmBus.process_inbox`), поэтому:
* откат транзакции или автоповтор обработчика сообщений не задваивает (строка либо есть, либо нет);
* падение воркера между коммитом и отправкой сообщение не теряет — его досылает сборщик (`sweep`,
  раз в минуту) не позже суток: устаревшее «счёт выставлен» вредит;
* каждый адресат получает сообщение один раз даже при частичном сбое: ушедшие записываются в `sent`.
Постоянные отказы Telegram (бот заблокирован, чат не найден) повторов не вызывают; сетевые сбои,
лимиты и 5xx — повторяются сборщиком.

Сообщение клиенту «Заявка принята» (D1-9, SPEC-v3 §8) — бот, а если у клиента нет Telegram — письмо:
элемент с `email` уходит письмом тому, у кого не нашлось чата. Письмо ставит в очередь `MailService`
(повторы и итог — в `email_log`); ключ `"<номер>:mail"` в `sent` не даёт отправить его дважды. Итог
элементов с `track` записывается в `client_notices` для карточки клиента.

Адрес письма берётся в момент отправки (`contact_master`): у переданного клиента его ведёт ERP. Пока
она не отвечает, письмо не уходит и повторяется сборщиком; в `client_notices` — «ждёт», через
`WARN_AFTER` ответственному уходит колокольчик, а через сутки — ещё один: «не отправлено».
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bus import notice_mail
from app.config import Settings
from app.integrations.erp_contacts import ErpContactsReader
from app.models.auth import User
from app.models.clients import Client
from app.models.integrations import ErpEventNotice
from app.models.notices import ClientNotice
from app.models.staff_tickets import StaffNotification
from app.services import contact_master, lead_signal, test_delivery
from app.services.mail import MailService
from app.services.mail_templates import RenderedEmail

logger = structlog.get_logger(__name__)

#: Неотправленное сообщение старше этого сборщик не досылает.
UNSENT_MAX_AGE = timedelta(hours=24)
#: Сообщение моложе этого сборщик не трогает: его отправит задача после обработки события.
SWEEP_AFTER = timedelta(seconds=60)
#: Аренда строки на время отправки: дольше таймаута Telegram, короче интервала сборщика.
LEASE = timedelta(seconds=45)
SWEEP_LIMIT = 100
SEND_TIMEOUT_S = 10
#: Запас аренды сверх «число отправок × таймаут».
LEASE_RESERVE_S = 30
#: Сколько письмо ждёт ERP молча; дольше — ответственный узнаёт из колокольчика.
WARN_AFTER = timedelta(minutes=15)
#: Код `domain/notice_errors`: адрес ведёт ERP, а она не отвечает.
ERP_SILENT = "erp_unavailable"
NOT_SENT = "Письмо клиенту «Заявка принята» не отправлено"
_WHY_NOWHERE = {
    contact_master.Refusal.NO_COMPANY: (
        "В ERP нет компании этого клиента, а адрес берётся оттуда. Сообщите о заявке сами."
    ),
    contact_master.Refusal.NO_CONTACT: (
        "Контакты из карточки не связаны с контактами в ERP, а адрес берётся оттуда. "
        "Сообщите о заявке сами."
    ),
    contact_master.Refusal.NO_ADDRESS: (
        "У контактов из карточки в ERP нет действующего адреса. "
        "Сообщите о заявке сами или добавьте адрес."
    ),
    contact_master.Refusal.ARCHIVED: (
        "Контакты клиента в ERP в архиве, писать некому. Сообщите о заявке сами."
    ),
}

BotProvider = Callable[[], Awaitable[Bot | None]]


@dataclass(frozen=True, slots=True)
class _Send:
    key: str
    chat_id: int
    text: str
    markup: InlineKeyboardMarkup | None
    track: str | None = None
    client_id: int = 0


@dataclass(frozen=True, slots=True)
class _Mail:
    key: str
    template: str
    content: RenderedEmail
    client_id: int
    track: str | None
    staff_user_id: int | None
    created_at: datetime


# (track, канал, статус, код ошибки, клиент) — итог для `client_notices`.
_Result = tuple[str, str, str, str | None, int]


@dataclass(frozen=True, slots=True)
class _Plan:
    sends: list[_Send]
    mails: list[_Mail]
    # Telegram сейчас недоступен (бота нет, выключен, dry-run): отправки отложены до сборщика.
    deferred: bool = False


def _lease_for(sends: int) -> timedelta:
    return max(LEASE, timedelta(seconds=sends * SEND_TIMEOUT_S + LEASE_RESERVE_S))


def _transient(exc: Exception) -> bool:
    """Сбой, который может пройти сам: сеть, лимит, 5xx Telegram. Остальное — отказ адресату."""
    return isinstance(
        exc,
        TelegramNetworkError | TelegramRetryAfter | TelegramServerError | OSError | TimeoutError,
    )


def _markup(buttons: list[list[str]]) -> InlineKeyboardMarkup | None:
    if not buttons:
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=label, url=url)] for label, url in buttons]
    )


class ErpEventNotices:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        bot_provider: BotProvider,
        config: Settings,
        mail: MailService | None = None,
        *,
        contacts: ErpContactsReader,
    ) -> None:
        self._sessions = sessions
        self._bot_provider = bot_provider
        self._config = config
        self._mail = mail
        self._contacts = contacts

    @staticmethod
    def add(session: AsyncSession, event_id: str, items: list[dict[str, Any]]) -> None:
        """Записать сообщения события в транзакции обработки (ключ — id события шины).

        Повторной записи по тому же id нет: обработка идёт в одной транзакции со статусом inbox,
        откат уносит и эту строку, а обработанное событие второй раз не выполняется.
        """
        session.add(ErpEventNotice(event_id=uuid.UUID(event_id), items=items, sent=[]))

    async def deliver(self, event_id: str) -> int:
        """Отправить сообщения события после коммита; возвращает число отправленных."""
        key = uuid.UUID(event_id)
        plan = await self._claim(key)
        if not plan.sends and not plan.mails:
            return 0
        done: list[str] = []
        results: list[_Result] = []
        retry = await self._telegram(event_id, plan.sends, done, results) or plan.deferred
        for mail in plan.mails:
            try:
                recipient = await contact_master.client_email(
                    self._sessions, self._contacts, mail.client_id
                )
            except contact_master.ErpSilentError:
                retry = True
                await self._waits(key, mail)
                continue
            if recipient.email is None:
                await self._nowhere(key, mail, recipient.refusal)
                continue
            outcome = await notice_mail.send(
                self._mail, mail.template, recipient.email, mail.content
            )
            if outcome == "error":
                retry = True
                continue
            done.append(mail.key)
            if mail.track:
                skipped = outcome in ("skipped", "undeliverable")
                status = "skipped" if skipped else "queued"
                error = (
                    "address_undeliverable"
                    if outcome == "undeliverable"
                    else "smtp_not_configured"
                    if skipped
                    else None
                )
                results.append((mail.track, "email", status, error, mail.client_id))
        await self._release(key, done, retry=retry, results=results)
        return len(done)

    async def _telegram(
        self, event_id: str, sends: list[_Send], done: list[str], results: list[_Result]
    ) -> bool:
        """Отправки в Telegram; True — что-то стоит повторить (сеть, лимит, бота нет)."""
        if not sends:
            return False
        bot = await self._bot_provider()
        if bot is None:
            return True
        retry = False
        for send in sends:
            try:
                await bot.send_message(
                    chat_id=send.chat_id,
                    text=send.text,
                    reply_markup=send.markup,
                    request_timeout=SEND_TIMEOUT_S,
                )
            except (TelegramAPIError, OSError, TimeoutError, ValueError) as exc:
                logger.warning(
                    "erp_event_telegram_failed",
                    event_id=event_id,
                    tg_user_id=send.chat_id,
                    error=type(exc).__name__,
                    transient=_transient(exc),
                )
                if _transient(exc):
                    retry = True
                    continue
                if send.track:
                    failed = (send.track, "telegram", "failed", "telegram_failed", send.client_id)
                    results.append(failed)
            else:
                if send.track:
                    results.append((send.track, "telegram", "sent", None, send.client_id))
            done.append(send.key)
        return retry

    async def sweep(self, limit: int = SWEEP_LIMIT) -> int:
        """Досылает сообщения, которые не ушли (воркер упал, бота не было, сеть); раз в минуту.

        Сообщения старше суток закрываются без отправки. Возвращает число отправленных.
        """
        now = datetime.now(UTC)
        async with self._sessions() as session, session.begin():
            await self._give_up(session, now)
            pending = list(
                await session.scalars(
                    select(ErpEventNotice.event_id)
                    .where(
                        ErpEventNotice.notified_at.is_(None),
                        ErpEventNotice.created_at < now - SWEEP_AFTER,
                    )
                    .order_by(ErpEventNotice.created_at)
                    .limit(limit)
                )
            )
        sent = 0
        for event_id in pending:
            sent += await self.deliver(str(event_id))
        if sent:
            logger.warning("erp_event_notices_swept", notified=sent)
        return sent

    async def _claim(self, key: uuid.UUID) -> _Plan:
        """Взять строку в аренду и посчитать, что ещё не отправлено. Пусто — слать нечего."""
        now = datetime.now(UTC)
        async with self._sessions() as session, session.begin():
            row = await session.get(ErpEventNotice, key, with_for_update=True)
            if row is None or row.notified_at is not None:
                return _Plan([], [])
            if row.lease_until is not None and row.lease_until > now:
                return _Plan([], [])  # сообщение шлёт параллельный воркер
            plan = await self._targets(session, row)
            if self._config.telegram_dry_run or await self._bot_provider() is None:
                # Бота нет или он выключен: Telegram дождётся сборщика (до суток), письма уходят
                # сразу.
                if plan.sends and not plan.mails:
                    return _Plan([], [])
                plan = _Plan([], plan.mails, deferred=bool(plan.sends))
            if not plan.sends and not plan.mails:
                row.notified_at = now
                return plan
            # Аренда: все отправки по таймауту каждой + запас; сборщик не пошлёт то же дважды.
            row.lease_until = now + _lease_for(len(plan.sends) + len(plan.mails))
            return plan

    async def _release(
        self,
        key: uuid.UUID,
        done: list[str],
        *,
        retry: bool,
        results: list[_Result] | None = None,
    ) -> None:
        async with self._sessions() as session, session.begin():
            row = await session.get(ErpEventNotice, key, with_for_update=True)
            if row is None:
                return
            row.sent = [*row.sent, *done]
            row.lease_until = None
            if not retry:
                row.notified_at = datetime.now(UTC)
            for track, channel, status, error, client_id in results or []:
                await notice_mail.record(
                    session,
                    kind=track,
                    client_id=client_id,
                    channel=channel,
                    status=status,
                    error=error,
                    dedupe_key=_dedupe_key(track, key, channel, client_id),
                )
                # Telegram подключили, пока письмо ждало ERP: ждать больше нечего.
                if channel == "telegram" and (
                    waiting := await _waiting(session, track, key, client_id)
                ):
                    waiting.status, waiting.error = "skipped", None

    async def _waits(self, key: uuid.UUID, mail: _Mail) -> None:
        """Письмо ждёт ERP: отметка в карточке, а долгое ожидание — в колокольчик."""
        if mail.track is None:
            return
        async with self._sessions() as session, session.begin():
            if await session.get(ErpEventNotice, key, with_for_update=True) is None:
                return
            await notice_mail.record(
                session,
                kind=mail.track,
                client_id=mail.client_id,
                channel="email",
                status="queued",
                error=ERP_SILENT,
                dedupe_key=_dedupe_key(mail.track, key, "email", mail.client_id),
            )
            if mail.created_at <= datetime.now(UTC) - WARN_AFTER:
                await _ring(
                    session,
                    mail.staff_user_id,
                    mail.client_id,
                    notice_key=f"erp_mail_wait:{key}",
                    title="Письмо клиенту «Заявка принята» ещё не отправлено",
                    subtitle="ERP не отвечает, а адрес берётся из неё. Отправим, когда ответит.",
                )

    async def _nowhere(
        self, key: uuid.UUID, mail: _Mail, refusal: contact_master.Refusal | None
    ) -> None:
        """Писать некуда: письмо этой строки закрывается здесь же, в одной транзакции с
        колокольчиком, — адрес, появившийся потом, не отправит его вслед «не отправлено»."""
        async with self._sessions() as session, session.begin():
            row = await session.get(ErpEventNotice, key, with_for_update=True)
            if row is None:
                return
            row.sent = [*row.sent, mail.key]
            if mail.track is None:
                return
            if refusal is None:
                waiting = await _waiting(session, mail.track, key, mail.client_id)
                if waiting is None:
                    return
                if mail.created_at > datetime.now(UTC) - WARN_AFTER:
                    waiting.status, waiting.error = "skipped", None  # никто о нём не слышал
                    return
                refusal = contact_master.Refusal.NO_ADDRESS
            await notice_mail.record(
                session,
                kind=mail.track,
                client_id=mail.client_id,
                channel="email",
                status="skipped",
                error="CONTACT_CHANNEL_REQUIRED",
                dedupe_key=_dedupe_key(mail.track, key, "email", mail.client_id),
            )
            await _ring(
                session,
                mail.staff_user_id,
                mail.client_id,
                notice_key=f"erp_mail_lost:{key}",
                title=NOT_SENT,
                subtitle=_WHY_NOWHERE[refusal],
            )

    async def _give_up(self, session: AsyncSession, now: datetime) -> None:
        """Закрыть сообщения старше суток; о письме, прождавшем ERP, — сказать. Строку, которую
        сейчас отправляют (`lease_until`), не трогать: иначе «ушло» и «не отправлено» сразу."""
        rows = await session.scalars(
            select(ErpEventNotice)
            .where(
                ErpEventNotice.notified_at.is_(None),
                ErpEventNotice.created_at < now - UNSENT_MAX_AGE,
                or_(ErpEventNotice.lease_until.is_(None), ErpEventNotice.lease_until <= now),
            )
            .with_for_update(skip_locked=True)
        )
        for row in rows:
            row.notified_at = now
            for item in row.items:
                track, client_id = item.get("track"), item.get("client_id", 0)
                if not track or not item.get("email"):
                    continue
                waiting = await _waiting(session, track, row.event_id, client_id)
                if waiting is None:
                    continue
                waiting.status = "failed"
                await _ring(
                    session,
                    item.get("staff_user_id"),
                    client_id,
                    notice_key=f"erp_mail_lost:{row.event_id}",
                    title=NOT_SENT,
                    subtitle="ERP не отвечала сутки. Сообщите клиенту о заявке сами.",
                )

    async def _targets(self, session: AsyncSession, row: ErpEventNotice) -> _Plan:
        already = set(row.sent)
        sends: list[_Send] = []
        mails: list[_Mail] = []
        for index, item in enumerate(row.items):
            chats: list[int] = []
            variants: dict[str, Any] = {}
            languages: dict[int, str] = {}
            markup: InlineKeyboardMarkup | None = None
            kind = item.get("kind")
            if kind == "client":
                markup = _markup(item.get("buttons") or [])
                chats = await notice_mail.client_chats(
                    session, item["client_id"], with_leads=bool(item.get("track"))
                )
                muted = set(item.get("muted_chats") or [])
                chats = [chat_id for chat_id in chats if chat_id not in muted]
                variants = item.get("variants") or {}
                languages = await notice_mail.chat_languages(session, chats) if variants else {}
            elif kind == "staff":
                tg_user_id = await session.scalar(
                    select(User.tg_user_id).where(
                        User.id == item["user_id"], User.is_active.is_(True)
                    )
                )
                chats = [tg_user_id] if tg_user_id else []
            for chat_id in chats:
                key = f"{index}:{chat_id}"
                if key not in already:
                    text, chat_markup = item["text"], markup
                    variant = variants.get(languages.get(chat_id, "")) if kind == "client" else None
                    if variant:  # текст на языке самого контакта; нет его лида — общий
                        text, chat_markup = variant["text"], _markup(variant.get("buttons") or [])
                    sends.append(
                        _Send(
                            key,
                            chat_id,
                            text,
                            chat_markup,
                            item.get("track"),
                            item.get("client_id", 0),
                        )
                    )
            if kind == "client" and item.get("email") and not chats:
                mail = _mail_for(index, item, already, row.created_at)
                if mail is not None:
                    mails.append(mail)
        return _Plan(sends, mails)


def _dedupe_key(track: str, event_id: uuid.UUID, channel: str, client_id: int) -> str:
    return f"{track}:{event_id}:{channel}:{client_id}"


async def _waiting(
    session: AsyncSession, track: str, event_id: uuid.UUID, client_id: int
) -> ClientNotice | None:
    """Отметка письма, которое всё ещё ждёт ERP."""
    return await session.scalar(
        select(ClientNotice).where(
            ClientNotice.dedupe_key == _dedupe_key(track, event_id, "email", client_id),
            ClientNotice.error == ERP_SILENT,
            ClientNotice.status == "queued",
        )
    )


def _mail_for(
    index: int, item: dict[str, Any], already: set[str], created_at: datetime
) -> _Mail | None:
    """Письмо вместо бота: клиенту без Telegram, если оно ещё не ушло. Адрес — при отправке."""
    key = f"{index}:mail"
    if key in already:
        return None
    return _Mail(
        key,
        item.get("track") or "erp_event",
        notice_mail.rendered(item),
        item["client_id"],
        item.get("track"),
        item.get("staff_user_id"),
        created_at,
    )


async def _ring(
    session: AsyncSession,
    user_id: int | None,
    client_id: int,
    *,
    notice_key: str,
    title: str,
    subtitle: str,
) -> None:
    """Колокольчик одному ответственному (`lead_signal.one_responsible`) — один раз на
    `notice_key`, через шлюз (`test_delivery`)."""
    told = await session.scalar(
        select(StaffNotification.id).where(StaffNotification.notice_key == notice_key).limit(1)
    )
    if told is not None:
        return
    person = await lead_signal.one_responsible(session, user_id)
    if person is None:
        logger.warning("erp_event_mail_nobody_to_tell", client_id=client_id)
        return
    is_test = await session.scalar(select(Client.is_test).where(Client.id == client_id))
    await test_delivery.deliver_staff(
        session,
        [person],
        test=bool(is_test),
        bell={
            "kind": "client_letter_not_sent",
            "tab": "clients",
            "title": title,
            "subtitle": subtitle,
            "object_kind": "client",
            "object_id": str(client_id),
            "notice_key": notice_key,
        },
    )

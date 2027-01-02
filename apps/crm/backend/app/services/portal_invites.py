"""Приглашение клиента в кабинет: итог для менеджера и «Отправить повторно другим каналом» (D1-9,
Q-FIX23-1).

Первое приглашение уходит из ERP при передаче клиента (`erp_handoff`): письмом, и/или Telegram —
событием боту CRM
(`erp_invite_delivery`). Раньше ошибка оставалась в логе, а менеджер не знал, что клиент так и не
получил приглашения.
Теперь каждая попытка — строка `client_notices` (`kind=portal_invite`) со статусом, каналом и
причиной словами, а карточка
клиента и лида отдаёт последнюю попытку, доступные каналы контакта и действие «повторить другим
каналом».

Состояния: Telegram — `queued` с `detail.telegram=pending`, пока бот не доставит
(`resolve_telegram`): `sent`, либо `failed` с причиной (бот заблокирован, контакт ни разу не писал
боту). Письмо ERP передаёт почтовому сервису CRM (W18A-P1), поэтому «ERP приняла письмо» — ещё не
«отправлено»: ERP возвращает ключ письма (`email_request_key`, B-MAIL-1), он хранится в
`detail.email_key`, а итог письма (в очереди · отправлено · не отправлено с причиной) карточка берёт
при чтении из своего журнала почты (`email_log` по `source=erp` и `request_key`, `_mail_state`) —
новых событий и полей не нужно. Строка попытки без ключа (до B-MAIL-1) показывается как раньше.
"""

from collections.abc import AsyncIterator, Collection, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import Any, Final, Literal

import structlog
from sqlalchemy import ColumnElement, and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.errors import (
    ConflictError,
    DomainError,
    NotFoundError,
    Reason,
    UpstreamUnavailableError,
)
from app.domain.mail_delivery import CANCELLED_ERROR, NOT_CONFIGURED_ERROR, REISSUED_ERROR
from app.domain.notice_errors import error_text
from app.integrations.erp import ErpClient, HandoffResult
from app.models.clients import Client, ClientContact
from app.models.email import EmailLog
from app.models.notices import ClientNotice
from app.schemas.notices import InvitationOut
from app.security import audit
from app.security.principal import Principal
from app.services.erp_acceptance_code import contact_telegram

logger = structlog.get_logger(__name__)

KIND: Final = "portal_invite"
#: Код `invite.error` ERP: приглашение выключено в запросе передачи (`invite.send=false`)
INVITE_NOT_REQUESTED: Final = "INVITE_NOT_REQUESTED"
#: Как долго итог бота, обогнавший ответ ERP, ждёт свою попытку (и как долго «ждёт бота» попытка).
ORPHAN_WINDOW: Final = timedelta(minutes=10)
# Ссылка приглашения живёт 24 часа (как `INVITE_LINK_TTL` в ERP): позже отзывать нечего
INVITE_LINK_TTL: Final = timedelta(hours=24)
Channel = Literal["email", "telegram"]
#: A claim of «Отправить» older than this belongs to a process that died: the letter waits again.
CLAIM_TTL: Final = timedelta(minutes=10)
#: How long one «Отправить» issues invitations; the rest stays in the list for the next press.
SEND_BUDGET: Final = timedelta(seconds=40)
#: Why an invitation was not issued: the press ran out of time before reaching it.
NOT_REACHED: Final = "not_reached"
#: An invitation of this client is being issued right now (the card or «Отправить» of the batch).
IN_PROGRESS: Final = Reason.INVITE_IN_PROGRESS.value


@dataclass(frozen=True, slots=True)
class Reach:
    """Что у контакта есть для приглашения сейчас."""

    email: bool
    telegram: bool

    def channels(self) -> list[Channel]:
        return [c for c, ok in (("email", self.email), ("telegram", self.telegram)) if ok]  # type: ignore[misc]


def suggest(tried: list[str], reach: Reach) -> Literal["email", "telegram", "both"] | None:
    """Канал для «Отправить повторно другим каналом»: не тот, что уже пробовали, если есть."""
    available = reach.channels()
    others = [c for c in available if c not in tried]
    if others:
        return others[0]
    if len(available) == 2:
        return "both"
    return available[0] if available else None


async def primary_contact(session: AsyncSession, client_id: int) -> ClientContact | None:
    return await session.scalar(
        select(ClientContact)
        .where(ClientContact.client_id == client_id)
        .order_by(ClientContact.is_primary.desc(), ClientContact.id)
        .limit(1)
    )


async def reach_of(session: AsyncSession, client: Client, contact: ClientContact | None) -> Reach:
    """Email — если он есть; Telegram — если бот знает, куда писать контакту."""
    if contact is None:
        return Reach(False, False)
    return Reach(
        email=bool((contact.email or "").strip()),
        telegram=await contact_telegram(session, contact) is not None,
    )


def requested_channel(contact: ClientContact | None, reach: Reach) -> str:
    """Что просим у ERP: выбор менеджера на контакте, иначе всё, что у контакта есть (приоритет —
    Telegram и почта)."""
    preferred = contact.preferred_channel if contact is not None else None
    if preferred in ("email", "telegram", "both"):
        return preferred
    if reach.email and reach.telegram:
        return "both"
    return "email" if reach.email else "telegram"


def invite_channels(contact: ClientContact | None, reach: Reach) -> list[str]:
    """Список для `HandoffInvitePayload.channels`: предпочитаемый канал или всё доступное."""
    wanted = requested_channel(contact, reach)
    return ["telegram", "email"] if wanted == "both" else [wanted]


async def record_handoff(session: AsyncSession, client: Client, result: HandoffResult) -> None:
    """Итог приглашения из ответа передачи клиента в ERP — в транзакции передачи
    (`erp_handoff._complete`)."""
    if result.invite_error == INVITE_NOT_REQUESTED:
        return  # PARTNER-GUARD: приглашение выключено сотрудником — не попытка и не сбой
    contact = await primary_contact(session, client.id)
    reach = await reach_of(session, client, contact)
    sent = [c for c in result.invite_sent_via if c in ("email", "telegram")]
    requested = requested_channel(contact, reach)
    error = None if sent else _error_code(result.invite_error, reach)
    notice = _notice(client.id, contact, sent, requested, error, None)
    _remember_email(notice, result.invite_email_key)
    await _adopt_orphan(session, notice)
    session.add(notice)


def _error_code(erp_error: str | None, reach: Reach) -> str:
    """Код причины; контакт только с телефоном (нет ни почты, ни Telegram) важнее кода ERP."""
    if not reach.email and not reach.telegram:
        return "CONTACT_CHANNEL_REQUIRED"
    return erp_error or "CONTACT_CHANNEL_REQUIRED"


def _notice(
    client_id: int,
    contact: ClientContact | None,
    sent: list[str],
    requested: str,
    error: str | None,
    user_id: int | None,
) -> ClientNotice:
    telegram_pending = "telegram" in sent
    only_pending = telegram_pending and "email" not in sent
    if error is not None:
        status = "failed"
    elif only_pending:
        status = "queued"
    else:
        status = "sent"
    detail: dict[str, Any] = {"sent_via": sent}
    if telegram_pending:
        detail["telegram"] = "pending"
    channel = ("both" if len(sent) == 2 else sent[0]) if sent else requested
    return ClientNotice(
        kind=KIND,
        client_id=client_id,
        contact_id=contact.id if contact is not None else None,
        channel=channel,
        status=status,
        error=error,
        detail=detail,
        sent_at=datetime.now(UTC) if status == "sent" else None,
        requested_by_user_id=user_id,
    )


@dataclass(frozen=True, slots=True)
class MissedInvite:
    """An invitation whose letter waits for mail settings; the journal row is that letter."""

    email_log_id: int
    client_id: int
    contact_id: int | None


@dataclass(frozen=True, slots=True)
class InviteFailure:
    email_log_id: int
    reason: str


@dataclass(frozen=True, slots=True)
class InvitesSent:
    accepted: int
    failed: list[InviteFailure]


def _claimable(stale: datetime) -> ColumnElement[bool]:
    """The letter waits, or its claim was left by a process that died before the answer."""
    return or_(
        EmailLog.error == NOT_CONFIGURED_ERROR,
        and_(EmailLog.error == REISSUED_ERROR, EmailLog.updated_at < stale),
    )


def _still_waits(notice: ClientNotice, attempts: Sequence[ClientNotice]) -> bool:
    if "email" not in (notice.detail.get("sent_via") or []) or notice.detail.get("revoked_at"):
        return False
    return not any(
        later.id > notice.id
        and later.client_id == notice.client_id
        and (later.contact_id == notice.contact_id or None in (later.contact_id, notice.contact_id))
        and later.detail.get("sent_via")
        and not later.detail.get("orphan")
        for later in attempts
    )


class PortalInviteService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], erp_client: ErpClient) -> None:
        self._sessions = sessions
        self._erp = erp_client

    @property
    def sessions(self) -> async_sessionmaker[AsyncSession]:
        return self._sessions

    async def current(self, session: AsyncSession, client_id: int) -> InvitationOut | None:
        """Последняя попытка приглашения и каналы контакта; `None` — клиента нет или приглашений не
        было."""
        client = await session.get(Client, client_id)
        if client is None:
            return None
        notice = await session.scalar(
            select(ClientNotice)
            .where(ClientNotice.client_id == client_id, ClientNotice.kind == KIND)
            .order_by(ClientNotice.id.desc())
            .limit(1)
        )
        contact = (
            await session.get(ClientContact, notice.contact_id)
            if notice is not None and notice.contact_id is not None
            else await primary_contact(session, client_id)
        )
        reach = await reach_of(session, client, contact)
        if notice is None:
            if client.erp_company_id is None:
                return None
            return _out_without_notice(client, contact, reach)
        return _out(notice, client, contact, reach, await _mail_state(session, notice))

    async def resend(
        self, who: Principal, client_id: int, channel: str, contact_id: int | None
    ) -> InvitationOut:
        """Повторное приглашение каналом; ошибка доставки — в ответе (`status=failed`), не 5xx.
        Пока приглашение этому клиенту выпускается, второе — 409 `invite_in_progress`."""
        async with self._issuing(client_id) as free:
            if not free:
                raise ConflictError("invitation is being issued", reason=Reason.INVITE_IN_PROGRESS)
            return await self._issue(who, client_id, channel, contact_id)

    @asynccontextmanager
    async def _issuing(self, client_id: int) -> AsyncIterator[bool]:
        """One issue per client at a time, held over the ERP call: every `invite` of ERP sends a
        letter and kills the previous link. Yields False when another issue holds it — nobody
        waits. An advisory lock, not the client row: `_issue` locks the row in its own transaction.
        """
        async with self._sessions() as session, session.begin():
            key = func.hashtext(f"portal_invite_issue:{client_id}")
            yield bool(await session.scalar(select(func.pg_try_advisory_xact_lock(key))))

    async def _issue(
        self, who: Principal, client_id: int, channel: str, contact_id: int | None
    ) -> InvitationOut:
        async with self._sessions() as session:
            client = await session.get(Client, client_id)
            if client is None:
                raise NotFoundError("client not found")
            if client.erp_company_id is None:
                raise ConflictError("client is not in erp", reason=Reason.CLIENT_NOT_IN_ERP)
            contact = await self._contact(session, client, contact_id)
            reach = await reach_of(session, client, contact)
        sent: list[str] = []
        error: str | None = None
        email_key: str | None = None
        if not reach.email and not reach.telegram:
            error = "CONTACT_CHANNEL_REQUIRED"
        else:
            sent, error, email_key = await self._ask_erp(client_id, channel, contact)
        async with self._sessions() as session, session.begin():
            await _lock_client(session, client_id)
            notice = _notice(client_id, contact, sent, channel, error, who.user_id)
            _remember_email(notice, email_key)
            await _adopt_orphan(session, notice)
            session.add(notice)
            await session.flush()
            await session.refresh(notice)  # created_at — серверное значение
            await audit.record(
                session,
                who.actor,
                "client.invite_resend",
                "client",
                client_id,
                after={"channel": channel, "sent_via": sent, "error": error},
            )
            return _out(notice, client, contact, reach, await _mail_state(session, notice))

    async def revoke(self, who: Principal, client_id: int) -> InvitationOut:
        """«Отозвать приглашение»: ERP гасит неиспользованную ссылку и код последнего письма.

        Попытка помечается отозванной (`detail.revoked_at`), в журнале CRM — запись.
        Использованное приглашение (человек уже вошёл) — 409 `invite_used`, отзывать нечего —
        409 `invite_not_active`."""
        async with self._sessions() as session:
            client = await session.get(Client, client_id)
            if client is None:
                raise NotFoundError("client not found")
            if client.erp_company_id is None:
                raise ConflictError("client is not in erp", reason=Reason.CLIENT_NOT_IN_ERP)
            notice = await self._latest(session, client_id)
            if (
                notice is None
                or "email" not in (notice.detail.get("sent_via") or [])
                or notice.detail.get("revoked_at")
                or notice.detail.get("revoke_blocked")
            ):
                raise ConflictError("nothing to revoke", reason="invite_not_active")
            contact_id, notice_id, issued_before = notice.contact_id, notice.id, notice.created_at
        try:
            await self._erp.revoke_client_invite(
                client_id, contact_id, who.full_name, issued_before
            )
        except ConflictError as exc:
            if exc.details.get("reason") in ("invite_used", "invite_not_active"):
                # ERP: «отзывать нечего» — запоминаем, кнопка у записи пропадает
                await self._remember_blocked(client_id, notice_id, str(exc.details["reason"]))
            raise
        # Помечается прочитанная запись, а не «последняя»: повтор другим менеджером создал новую
        # запись с живой ссылкой — отзыв её не касается
        async with self._sessions() as session, session.begin():
            await _lock_client(session, client_id)
            notice = await session.get(ClientNotice, notice_id)
            if notice is None:
                raise NotFoundError("notice not found")
            notice.detail = {**notice.detail, "revoked_at": datetime.now(UTC).isoformat()}
            await audit.record(
                session,
                who.actor,
                "client.invite_revoke",
                "client",
                client_id,
                after={"notice": notice.id, "contact_id": notice.contact_id},
            )
        async with self._sessions() as session:
            out = await self.current(session, client_id)
        if out is None:
            raise NotFoundError("client not found")
        return out

    async def _remember_blocked(self, client_id: int, notice_id: int, reason: str) -> None:
        async with self._sessions() as session, session.begin():
            await _lock_client(session, client_id)
            notice = await session.get(ClientNotice, notice_id)
            if notice is not None:
                notice.detail = {**notice.detail, "revoke_blocked": reason}

    @staticmethod
    async def _latest(session: AsyncSession, client_id: int) -> ClientNotice | None:
        return await session.scalar(
            select(ClientNotice)
            .where(ClientNotice.client_id == client_id, ClientNotice.kind == KIND)
            .order_by(ClientNotice.id.desc())
            .limit(1)
        )

    async def missed(self) -> list[MissedInvite]:
        """Приглашения, письмо которых не ушло, пока почта не была настроена (СЦ-3), по строке
        журнала этого письма. Приглашение ждёт, пока его не заменила более поздняя попытка того же
        контакта, ушедшая хоть одним каналом, и пока его не отозвали: неудачный перевыпуск его из
        списка не убирает."""
        stale = datetime.now(UTC) - CLAIM_TTL
        async with self._sessions() as session:
            waiting = (
                await session.execute(
                    select(EmailLog.id, EmailLog.request_key)
                    .where(
                        EmailLog.source == "erp",
                        EmailLog.status == "skipped_no_smtp",
                        _claimable(stale),
                    )
                    .order_by(EmailLog.id)
                )
            ).all()
            keys = [str(key) for _, key in waiting if key]
            if not keys:
                return []
            own = (
                await session.scalars(
                    select(ClientNotice).where(
                        ClientNotice.kind == KIND, ClientNotice.detail["email_key"].astext.in_(keys)
                    )
                )
            ).all()
            attempts = (
                await session.scalars(
                    select(ClientNotice).where(
                        ClientNotice.kind == KIND,
                        ClientNotice.client_id.in_({n.client_id for n in own}),
                    )
                )
            ).all()
        by_key = {str(n.detail["email_key"]): n for n in own}
        found: list[MissedInvite] = []
        for log_id, key in waiting:
            notice = by_key.get(str(key))
            if notice is None or notice.client_id is None or not _still_waits(notice, attempts):
                continue
            found.append(MissedInvite(int(log_id), notice.client_id, notice.contact_id))
        return found

    async def send_missed(self, who: Principal, ids: Collection[int]) -> InvitesSent:
        """Перевыпустить названные пропущенные приглашения письмом; сбой одного не останавливает
        остальных. Считаются принятые ERP (письмо ушло в очередь), остальные — с причиной и
        остаются ждать. Дольше `SEND_BUDGET` не идём: Платформа ждёт ответа."""
        accepted = 0
        failed: list[InviteFailure] = []
        deadline = monotonic() + SEND_BUDGET.total_seconds()
        for pending in await self.missed():
            if pending.email_log_id not in ids:
                continue
            if monotonic() >= deadline:
                failed.append(InviteFailure(pending.email_log_id, NOT_REACHED))
                continue
            async with self._issuing(pending.client_id) as free:
                if not free:
                    failed.append(InviteFailure(pending.email_log_id, IN_PROGRESS))
                    continue
                # The list was read once: re-read under the lock, the card may have replaced the row
                if pending.email_log_id not in {p.email_log_id for p in await self.missed()}:
                    continue
                # Claimed before the call: a process that dies leaves the claim to expire
                if not await self._claim(pending.email_log_id):
                    continue
                try:
                    out = await self._issue(who, pending.client_id, "email", pending.contact_id)
                except Exception:
                    logger.warning(
                        "portal_invite_missed_failed",
                        client_id=pending.client_id,
                        exc_info=True,
                    )
                    await self._release(pending.email_log_id)
                    failed.append(InviteFailure(pending.email_log_id, "other"))
                    continue
                if "email" in out.sent_via:
                    accepted += 1
                else:
                    await self._release(pending.email_log_id)
                    failed.append(InviteFailure(pending.email_log_id, out.error or "other"))
        return InvitesSent(accepted, failed)

    async def cancel_missed(self, ids: Collection[int], cancelled_by: int | None) -> list[int]:
        """«Не отправлять»: приглашения уходят из пачки. Returns the ids that were dropped."""
        wanted = [p.email_log_id for p in await self.missed() if p.email_log_id in ids]
        if not wanted:
            return []
        async with self._sessions() as session, session.begin():
            dropped = await session.scalars(
                update(EmailLog)
                .where(EmailLog.id.in_(wanted), _claimable(datetime.now(UTC) - CLAIM_TTL))
                .values(
                    error=CANCELLED_ERROR,
                    cancelled_at=datetime.now(UTC),
                    cancelled_by=cancelled_by,
                )
                .returning(EmailLog.id)
            )
            return [int(i) for i in dropped.all()]

    async def _claim(self, email_log_id: int) -> bool:
        async with self._sessions() as session, session.begin():
            claimed = await session.scalar(
                update(EmailLog)
                .where(EmailLog.id == email_log_id, _claimable(datetime.now(UTC) - CLAIM_TTL))
                .values(error=REISSUED_ERROR)
                .returning(EmailLog.id)
            )
        return claimed is not None

    async def _release(self, email_log_id: int) -> None:
        async with self._sessions() as session, session.begin():
            await session.execute(
                update(EmailLog)
                .where(EmailLog.id == email_log_id, EmailLog.error == REISSUED_ERROR)
                .values(error=NOT_CONFIGURED_ERROR)
            )

    async def _ask_erp(
        self, client_id: int, channel: str, contact: ClientContact | None
    ) -> tuple[list[str], str | None, str | None]:
        try:
            result = await self._erp.invite_client(
                client_id, channel, contact.id if contact is not None else None
            )
        except ConflictError as exc:
            if exc.details.get("reason") == Reason.CLIENT_NOT_IN_ERP:
                return [], "not_in_erp", None
            if exc.details.get("reason") == Reason.ERP_NOT_CONFIGURED:
                return [], "erp_not_configured", None
            raise
        except UpstreamUnavailableError:
            return [], "erp_unavailable", None
        except DomainError as exc:
            logger.warning("invite_resend_erp_rejected", client_id=client_id, error=exc.message)
            return [], "erp_unavailable", None
        sent = [c for c in result.sent_via if c in ("email", "telegram")]
        error = None if sent else (result.error or "CONTACT_CHANNEL_REQUIRED")
        return sent, error, result.email_key

    @staticmethod
    async def _contact(
        session: AsyncSession, client: Client, contact_id: int | None
    ) -> ClientContact | None:
        if contact_id is None:
            return await primary_contact(session, client.id)
        contact = await session.get(ClientContact, contact_id)
        if contact is None or contact.client_id != client.id:
            raise NotFoundError("contact not found")
        return contact

    async def resolve_telegram(
        self, client_id: int, contact_id: int | None, error: str | None
    ) -> None:
        """Итог доставки приглашения ботом: `error=None` — сообщение ушло.

        Событие ERP может прийти раньше HTTP-ответа ERP, и строки попытки ещё нет: итог пишется
        строкой-сиротой (`detail.orphan`), а `record_handoff` / `resend` подставляют его в свою
        строку и удаляют сироту (`_adopt_orphan`). Сирота без своей попытки (приглашение из самой
        ERP) остаётся обычной записью истории.
        """
        cutoff = datetime.now(UTC) - ORPHAN_WINDOW
        async with self._sessions() as session, session.begin():
            await _lock_client(session, client_id)
            notice = await session.scalar(
                select(ClientNotice)
                .where(
                    ClientNotice.client_id == client_id,
                    ClientNotice.kind == KIND,
                    ClientNotice.detail["telegram"].astext == "pending",
                    ClientNotice.created_at >= cutoff,
                )
                .order_by(ClientNotice.id.desc())
                .limit(1)
                .with_for_update()
            )
            if notice is None:
                contact = await session.get(ClientContact, contact_id) if contact_id else None
                notice = _notice(client_id, contact, ["telegram"], "telegram", None, None)
                notice.detail = {**notice.detail, "orphan": True}
                session.add(notice)
            _apply_telegram_result(notice, error)


async def _lock_client(session: AsyncSession, client_id: int) -> None:
    """Блокировка клиента — та же, что у `ErpHandoffService._complete`: запись попытки и итог бота
    идут по очереди (порядок везде «клиент → строки»), иначе при READ COMMITTED сирота и ожидающая
    попытка не увидят друг друга."""
    await session.get(Client, client_id, with_for_update=True)


def _apply_telegram_result(notice: ClientNotice, error: str | None) -> None:
    """Итог доставки ботом в строку попытки: ушло — `sent`; не ушло — `failed`, если письмо тоже не
    ушло."""
    email_went = "email" in (notice.detail.get("sent_via") or [])
    notice.detail = {**notice.detail, "telegram": "failed" if error else "sent"}
    if error is None:
        notice.status, notice.error, notice.sent_at = "sent", None, datetime.now(UTC)
    elif email_went:
        notice.status, notice.sent_at = "sent", notice.sent_at or datetime.now(UTC)
        notice.detail = {**notice.detail, "telegram_error": error}
    else:
        notice.status, notice.error = "failed", error


async def _adopt_orphan(session: AsyncSession, notice: ClientNotice) -> None:
    """Итог бота уже записан сиротой (событие обогнало ответ ERP): подставить в новую попытку."""
    if notice.detail.get("telegram") != "pending":
        return
    conditions = [
        ClientNotice.client_id == notice.client_id,
        ClientNotice.kind == KIND,
        ClientNotice.detail["orphan"].astext == "true",
        ClientNotice.created_at >= datetime.now(UTC) - ORPHAN_WINDOW,
    ]
    if notice.contact_id is not None:
        conditions.append(ClientNotice.contact_id == notice.contact_id)
    orphan = await session.scalar(
        select(ClientNotice)
        .where(*conditions)
        .order_by(ClientNotice.id.desc())
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if orphan is None:
        return
    failed = orphan.detail.get("telegram") == "failed"
    _apply_telegram_result(notice, orphan.error if failed else None)
    await session.delete(orphan)


_EMAIL_ERRORS: Final = frozenset(
    {
        "CONTACT_EMAIL_REQUIRED",
        "EMAIL_DELIVERY_FAILED",
        "email_failed",
        "smtp_not_configured",
        "secrets_key_missing",
        CANCELLED_ERROR,
    }
)
_TELEGRAM_ERRORS: Final = frozenset(
    {
        "CONTACT_TELEGRAM_REQUIRED",
        "telegram_blocked",
        "telegram_failed",
        "no_telegram",
        "cabinet_not_configured",
        "bot_not_configured",
    }
)


def _failed_channels(error: str | None, channel: str) -> list[str]:
    """Какой канал подвёл по коду причины; неясно — все, что просили."""
    if error in _EMAIL_ERRORS:
        return ["email"]
    if error in _TELEGRAM_ERRORS:
        return ["telegram"]
    return ["email", "telegram"] if channel in ("both", "none") else [channel]


def _out(
    notice: ClientNotice,
    client: Client,
    contact: ClientContact | None,
    reach: Reach,
    mail: "MailState | None" = None,
) -> InvitationOut:
    status, error, sent_at, sent = _effective(notice, mail)
    tried = _failed_channels(error, notice.channel) if error else sent
    return InvitationOut(
        id=notice.id,
        channel=notice.channel,
        status=status,
        error=error,
        error_text=error_text(error),
        created_at=notice.created_at,
        sent_at=sent_at,
        contact_id=contact.id if contact is not None else notice.contact_id,
        contact_name=contact.full_name if contact is not None else None,
        sent_via=sent,
        available_channels=reach.channels(),
        suggested_channel=suggest(tried, reach),
        can_resend=client.erp_company_id is not None,
        can_revoke=_can_revoke(notice, client, status, sent_at),
        revoked_at=_revoked_at(notice),
    )


def _revoked_at(notice: ClientNotice) -> datetime | None:
    raw = notice.detail.get("revoked_at")
    return datetime.fromisoformat(raw) if isinstance(raw, str) else None


def _can_revoke(
    notice: ClientNotice, client: Client, status: str, sent_at: datetime | None
) -> bool:
    """Письмо ушло или в очереди, не отозвано, ссылка живёт (24 часа с отправки), ERP не отказывала.

    Вошёл ли человек, CRM не знает (дату входа знает Платформа и прячет кнопку сама): отказ ERP
    «уже вошёл» / «отзывать нечего» запоминается в записи (`revoke_blocked`) — кнопка пропадает."""
    started = sent_at or notice.created_at
    return (
        client.erp_company_id is not None
        and status in ("sent", "queued")
        and "email" in (notice.detail.get("sent_via") or [])
        and _revoked_at(notice) is None
        and not notice.detail.get("revoke_blocked")
        and datetime.now(UTC) < started + INVITE_LINK_TTL
    )


def _out_without_notice(
    client: Client, contact: ClientContact | None, reach: Reach
) -> InvitationOut:
    """Клиент в ERP, а приглашений не было (передан до D1-9): показываем, куда можно пригласить."""
    now = datetime.now(UTC)
    return InvitationOut(
        id=0,
        channel="none",
        status="skipped",
        error=None,
        error_text=None,
        created_at=now,
        contact_id=contact.id if contact is not None else None,
        contact_name=contact.full_name if contact is not None else None,
        available_channels=reach.channels(),
        suggested_channel=suggest([], reach),
        can_resend=client.erp_company_id is not None,
    )


# ── Итог письма-приглашения из журнала почты CRM (B-MAIL-1) ─────────────────────────────────────

#: Причины журнала почты, у которых есть слова для менеджера (`notice_errors.ERRORS`); остальное —
#: «письмо не ушло: почтовый сервер отказал» (`email_failed`), текст SMTP менеджеру не нужен.
_MAIL_REASONS: Final = frozenset({"smtp_not_configured", "secrets_key_missing", CANCELLED_ERROR})


@dataclass(frozen=True, slots=True)
class MailState:
    """Итог письма-приглашения: `queued` (ещё в очереди или событие в пути), `sent`, `failed`."""

    status: Literal["queued", "sent", "failed"]
    error: str | None = None
    sent_at: datetime | None = None


def _remember_email(notice: ClientNotice, email_key: str | None) -> None:
    """Ключ письма ERP — в строку попытки: по нему карточка берёт итог из журнала почты."""
    if email_key and "email" in (notice.detail.get("sent_via") or []):
        notice.detail = {**notice.detail, "email_key": email_key}


async def _mail_state(session: AsyncSession, notice: ClientNotice) -> MailState | None:
    """Итог письма попытки по журналу почты.

    `None` — письма в попытке нет или ключа нет (попытка до B-MAIL-1)."""
    key = notice.detail.get("email_key")
    if not key or "email" not in (notice.detail.get("sent_via") or []):
        return None
    row = await session.scalar(
        select(EmailLog).where(EmailLog.source == "erp", EmailLog.request_key == key)
    )
    return mail_state_of(row)


def mail_state_of(row: EmailLog | None) -> MailState:
    """Строка журнала → итог; строки ещё нет — запрос ERP в пути по шине, это «в очереди»."""
    if row is None or row.status == "queued":
        return MailState("queued")
    if row.status == "sent":
        return MailState("sent", sent_at=row.sent_at)
    reason = row.error if row.error in _MAIL_REASONS else "email_failed"
    return MailState("failed", error=reason)


def _effective(
    notice: ClientNotice, mail: MailState | None
) -> tuple[str, str | None, datetime | None, list[str]]:
    """Статус для менеджера с учётом письма: (статус, причина, когда ушло, каналы, которыми ушло).

    Письмо в очереди — «в очереди», пока Telegram не доставил; письмо не ушло — каналы без почты и
    причина письма, если Telegram тоже не дошёл.
    """
    sent = [c for c in (notice.detail.get("sent_via") or []) if c in ("email", "telegram")]
    if mail is None:
        return notice.status, notice.error, notice.sent_at, sent
    telegram = notice.detail.get("telegram") if "telegram" in sent else None
    if mail.status == "sent":
        return "sent", None, mail.sent_at or notice.sent_at, sent
    others = [c for c in sent if c != "email"]
    if telegram == "sent":
        return "sent", None, notice.sent_at, others
    if mail.status == "queued":
        return "queued", None, None, sent
    if telegram == "pending":
        return "queued", None, None, others
    return "failed", mail.error, None, others

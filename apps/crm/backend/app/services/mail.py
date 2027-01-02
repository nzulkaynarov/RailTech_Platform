"""Отправка писем сотрудникам через коннектор «Почта» (M3-CRM-08, ARCHITECTURE §18).

`send()` — в пути запроса только рендер и запись в журнал `email_log`; само письмо уходит задачей
Procrastinate (`tasks/mail.py` → `deliver()`), чтобы медленный релей не держал запрос. Без
коннектора письмо не ставится: в журнале `skipped_no_smtp`, вызывающему — 409 `smtp_not_configured`
(«Настройте коннектор «Почта»»). Тело письма содержит временный пароль, поэтому до отправки лежит
в журнале только шифртекстом (`SECRETS_KEY`) и стирается после отправки или последней попытки.
Исключение (MAIL-2, DECISIONS 2026-11-11 п. 3): текст писем без секретов (документы, письма EDS
и ERP) хранится год ради «Почта · Отправленные» и «Отправить ещё раз» (`resend()`); письма со
входом, паролем, кодом или приглашением (`keeps_body()` — нет) стираются как прежде и не
повторяются.
Рассылки клиентам этим сервисом не делаются (ARCHITECTURE §18).

Выключатель «Почта» в центре внешних сервисов (ADR-0024) — пауза очереди: письмо остаётся в
журнале `queued` (тело шифртекстом) и не ставится в очередь, воркер `queued` не отправляет;
`resume_queued()` при включении ставит ожидающие письма в очередь заново.

Один отправитель ансамбля (W18A-P1, B-INB-6): письма ERP и EDS приходят запросом по шине
(`app/services/mail_requests.py`) и уходят тем же `deliver()` — с HTML, ответом на другой адрес
и вложениями по ссылке (`app/integrations/mail_attachments.py`). Временная ошибка (сеть, TLS,
вход, 4xx) оставляет строку `queued` с причиной и повторяется задачей; постоянная (5xx на адрес,
отправителя или данные, недоступное вложение) или последняя попытка — `failed` с причиной.
Итог письма другой системы с `notify` уходит ей событием `crm.mail.sent|failed` в той же
транзакции, что и статус (`app/bus/events.py`).
"""

from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Final

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bus import events as bus_events
from app.config import Settings
from app.domain.errors import (
    ConflictError,
    MailTemplateMissingError,
    RateLimitedError,
    Reason,
)
from app.domain.mail_delivery import (
    CANCELLED_ERROR,
    LEAD_REPLY,
    NOT_CONFIGURED_ERROR,
    RESEND_WINDOW,
    RESENDS_PER_HOUR,
    lead_notice_key,
)
from app.domain.mail_kinds import kind_of
from app.integrations.mail_attachments import AttachmentError, AttachmentFetcher
from app.integrations.smtp import SmtpProbeError, SmtpResolution, SmtpTransport, resolve_smtp
from app.models.auth import User
from app.models.email import EMAIL_STATUSES, EmailLog
from app.models.leads import Lead
from app.security.secrets_store import SecretCipher, SecretsKeyError, SecretsStore
from app.services import bounces, mail_delivery, mail_outgoing, mail_templates, staff_notifications
from app.services.settings import SettingsService

logger = structlog.get_logger(__name__)

MAX_ATTEMPTS: Final = 3
LOG_LIMIT: Final = 50
Enqueue = Callable[[int], Awaitable[object]]
Paused = Callable[[], Awaitable[bool]]
#: Письмо `queued` старше этого срока сборщик ставит в очередь снова (потерянная постановка).
SWEEP_AFTER: Final = timedelta(minutes=2)
#: Срок хранения текста отправленного письма (DECISIONS 2026-11-11 п. 3): дальше — только
#: адресат, тема и статус.
BODY_RETENTION: Final = timedelta(days=365)
#: Запас до конца срока ссылок на вложения: повтор, который не успеет скачать вложение, не
#: предлагается.
LINKS_MARGIN: Final = timedelta(minutes=10)


def keeps_body(row: EmailLog) -> bool:
    """Хранить ли текст письма после отправки (просмотр и повтор): нет — у писем с секретом
    (`domain/mail_kinds.py`)."""
    return not kind_of(row.template, row.purpose).secret


#: A bot link of a letter to a lead (`start_link.issue_lead_link`).
_BOT_LINK_MARK: Final = "?start="


def can_resend(row: EmailLog, now: datetime | None = None, *, resent: bool = False) -> bool:
    """«Отправить ещё раз» (MAIL-2): письмо не в очереди, текст хранится, нет секрета, а ссылки на
    вложения (письма ERP и EDS) ещё живы — иначе документ отправляют заново из его карточки."""
    if row.status == "queued" or row.body_ciphertext is None or not keeps_body(row):
        return False
    # SEND-TRUE-1: a reply to a lead is repeated only when it was refused, and only once: the
    # message moves to the copy (`resent` — a letter that repeats this one exists)
    if row.template == LEAD_REPLY and (resent or mail_delivery.of(row).state != "failed"):
        return False
    if row.links_ciphertext is None:
        return True
    border = (now or datetime.now(UTC)) + LINKS_MARGIN
    return row.links_expire_at is not None and row.links_expire_at > border


async def _check_reply_resend(session: AsyncSession, original: EmailLog) -> None:
    """The conditions of «Send again» under the message, checked where the letter is made."""
    lead = await session.get(Lead, int(original.ref_id or 0))
    if lead is None or (lead.email or "").strip().lower() != original.to_email.lower():
        raise ConflictError(
            "the lead has another address",
            reason=Reason.MAIL_NOT_RESENDABLE,
            why="address_changed",
        )
    if await bounces.is_blocked(session, original.to_email):
        raise ConflictError("address is undeliverable", reason=Reason.EMAIL_UNDELIVERABLE)
    recent = await session.scalar(
        select(func.count())
        .select_from(EmailLog)
        .where(
            EmailLog.template == LEAD_REPLY,
            EmailLog.to_email == original.to_email,
            EmailLog.resent_from.is_not(None),
            EmailLog.created_at >= datetime.now(UTC) - RESEND_WINDOW,
        )
    )
    if (recent or 0) >= RESENDS_PER_HOUR:
        raise RateLimitedError(
            "too many resends to this address",
            reason=Reason.RATE_LIMITED,
            retry_after_s=int(RESEND_WINDOW.total_seconds()),
        )


#: Письма ERP, которые отправляют из карточки документа (запасной признак к `ref_kind`).
#: Reply of a manager to a lead by e-mail: «Reply-To» is the shared mailbox like in a document
#: letter, so the client's answer comes back to the lead (CONV-1).
LEAD_REPLY_TEMPLATE = LEAD_REPLY
DOCUMENT_TEMPLATES = frozenset(
    {
        "quote_sent",
        "document_link_sent",
        "generated_document",
        "partner_document_sent",
        "supplier_order",
        "price_request",
    }
)


def is_document_mail(row: EmailLog) -> bool:
    """Письмо документа: ERP передаёт `ref=(вид, id)` у КП, документов и заказа поставщику, по нему
    и отбираем (приглашение в кабинет, `invitation`, не документ). Запасные признаки: шаблон из
    `DOCUMENT_TEMPLATES` и ссылки на вложения. В пачку «Отправить» не входят: документ уходит из
    своей карточки через окно подтверждения."""
    if row.source == "erp" and row.ref_kind not in (None, "invitation"):
        return True
    return row.template in DOCUMENT_TEMPLATES or row.links_ciphertext is not None


async def _never_paused() -> bool:
    return False


@dataclass(frozen=True, slots=True)
class EmailLogView:
    id: int
    to_email: str
    subject: str
    template: str
    lang: str
    status: str
    error: str | None
    attempts: int
    user_id: int | None
    requested_by: int | None
    created_at: datetime
    sent_at: datetime | None
    source: str = "crm"
    purpose: str | None = None
    attachments: int = 0
    bounce: dict[str, object] | None = None
    bounce_address: str | None = None
    refusal_reason: str | None = None
    cancelled_at: datetime | None = None
    cancelled_by_name: str | None = None


class MailService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        store: SecretsStore,
        cipher: SecretCipher | None,
        config: Settings,
        settings: SettingsService,
        transport: SmtpTransport,
        enqueue: Enqueue,
        *,
        max_attempts: int = MAX_ATTEMPTS,
        paused: Paused = _never_paused,
        fetcher: AttachmentFetcher | None = None,
        receiving: Callable[[], Awaitable[bool]] | None = None,
        mailbox_address: Callable[[], Awaitable[str | None]] | None = None,
    ) -> None:
        self._sessions = sessions
        # Настроен ли приём в общий ящик (IMAP «Подключений»): письма документов просят ответ и на
        # публичный адрес отправителя; приёма нет — ответ в ящик никто не прочтёт, адрес не
        # добавляется
        self._receiving = receiving
        self._mailbox_address = mailbox_address
        self._store = store
        self._cipher = cipher
        self._config = config
        self._settings = settings
        self._transport = transport
        self._enqueue = enqueue
        self._max_attempts = max_attempts
        self._paused = paused
        self._fetcher = fetcher

    @property
    def transport(self) -> SmtpTransport:
        return self._transport

    @property
    def cipher(self) -> SecretCipher | None:
        return self._cipher

    async def enqueue(self, email_log_ids: list[int]) -> int:
        """Поставить строки в очередь отправки (после коммита их записи); пауза — не ставить."""
        if not email_log_ids or await self._paused():
            return 0
        for email_log_id in email_log_ids:
            await self._enqueue(email_log_id)
        return len(email_log_ids)

    async def resolution(self) -> SmtpResolution:
        return await resolve_smtp(self._store, self._config, self._settings)

    async def configured(self) -> bool:
        return (await self.resolution()).connection is not None

    async def ensure_configured(self) -> None:
        """Понятная ошибка там, где письмо ожидается, — до смены пароля, а не после."""
        if not await self.configured():
            raise ConflictError(
                "smtp connector is not configured", reason=Reason.SMTP_NOT_CONFIGURED
            )
        if self._cipher is None:
            raise ConflictError("SECRETS_KEY is not set", reason=Reason.SECRETS_KEY_MISSING)

    async def send(
        self,
        template: str,
        to: str,
        context: Mapping[str, str],
        *,
        lang: str | None = None,
        user_id: int | None = None,
        requested_by: int | None = None,
    ) -> EmailLogView:
        """Рендер → строка журнала `queued` (тело шифртекстом) → задача очереди.

        Без коннектора: строка `skipped_no_smtp` и 409 `smtp_not_configured`.
        """
        try:
            rendered = mail_templates.render(template, lang, **context)
        except mail_templates.TemplateMissingError as exc:
            # Ошибка развёртывания (нет каталога шаблонов): понятный ответ API, детали — в лог.
            logger.error("mail_template_missing", template=template, lang=lang, error=str(exc))
            raise MailTemplateMissingError from exc
        return await self.send_rendered(
            template, to, rendered, user_id=user_id, requested_by=requested_by
        )

    async def send_rendered(
        self,
        template: str,
        to: str,
        rendered: mail_templates.RenderedEmail,
        *,
        user_id: int | None = None,
        requested_by: int | None = None,
        ref: tuple[str, str] | None = None,
        thread_headers: dict[str, str] | None = None,
        cc: Sequence[str] = (),
    ) -> EmailLogView:
        """Письмо с уже готовым текстом (клиентские тексты D1-9 — `domain/client_texts.py`): та же
        очередь,
        тот же журнал и те же ошибки, что у `send`; `template` — метка в журнале."""
        row = EmailLog(
            to_email=to.strip().lower(),
            subject=rendered.subject,
            template=template,
            lang=rendered.lang,
            status="queued",
            user_id=user_id,
            requested_by=requested_by,
            ref_kind=ref[0] if ref else None,
            ref_id=ref[1] if ref else None,
            # Ответ в ту же цепочку (W18A-P2): `In-Reply-To`, `References`.
            thread_headers={**(thread_headers or {}), **({"Cc": ", ".join(cc)} if cc else {})}
            or None,
        )
        connection = (await self.resolution()).connection
        if connection is None or self._cipher is None:
            row.status = "skipped_no_smtp"
            row.error = "smtp_not_configured" if connection is None else "secrets_key_missing"
            # СЦ-3: письмо без секрета хранится, чтобы уйти после подключения почты («Отправить»).
            if connection is None and self._cipher is not None and keeps_body(row):
                row.body_ciphertext = self._cipher.encrypt(rendered.body)
                if rendered.html:
                    row.html_ciphertext = self._cipher.encrypt(rendered.html)
            view = await self._insert(row)
            logger.warning("email_skipped_no_smtp", template=template, email_log_id=view.id)
            if connection is None:
                raise ConflictError(
                    "smtp connector is not configured", reason=Reason.SMTP_NOT_CONFIGURED
                )
            raise ConflictError("SECRETS_KEY is not set", reason=Reason.SECRETS_KEY_MISSING)
        row.body_ciphertext = self._cipher.encrypt(rendered.body)
        if rendered.html:
            row.html_ciphertext = self._cipher.encrypt(rendered.html)
        view = await self._insert(row)
        if await self._paused():
            logger.info("email_held_paused", template=template, email_log_id=view.id)
            return view
        try:
            await self._enqueue(view.id)
        except Exception as exc:
            logger.error("email_enqueue_failed", email_log_id=view.id, exc_info=True)
            await self._finish(
                view.id, "failed", f"queue: {type(exc).__name__}", clear_body=True, notify=False
            )
            raise
        logger.info("email_queued", template=template, email_log_id=view.id, user_id=user_id)
        return view

    async def deliver(self, email_log_id: int) -> bool:
        """Задача очереди: отправить письмо `queued`.

        Возвращает True, если письмо ушло; False — отправлять нечего или итог «ошибка».
        Временная ошибка бросается дальше (повтор задачи), пока остаются попытки; строка остаётся
        `queued` с причиной в `error`.
        """
        if await self._paused():
            logger.info("email_delivery_paused", email_log_id=email_log_id)
            return False
        async with self._sessions() as session:
            row = await session.get(EmailLog, email_log_id)
            if row is None or row.status != "queued":
                return False
            attempt = row.attempts + 1
            try:
                outgoing = mail_outgoing.decode(row, self._cipher)
            except mail_outgoing.UndeliverableError as exc:
                outgoing, reason = None, exc.reason
            document = is_document_mail(row)
        if outgoing is None:
            await self._finish(email_log_id, "failed", reason, attempts=attempt, clear_body=True)
            return False
        last = attempt >= self._max_attempts
        connection = (await self.resolution()).connection
        if connection is None:
            await self._finish(email_log_id, "failed", "smtp_not_configured", attempts=attempt)
            return False
        if document or row.template == LEAD_REPLY_TEMPLATE:
            box = await self._reply_mailbox(connection.from_email)
            outgoing = replace(
                outgoing, reply_to=mail_outgoing.merge_reply_to(outgoing.reply_to, box)
            )
        try:
            files = await mail_outgoing.download(self._fetcher, outgoing.refs)
            message_id = await mail_outgoing.send(self._transport, connection, outgoing, files)
        except (SmtpProbeError, AttachmentError) as exc:
            error = mail_outgoing.error_text(exc)
            return await self._failed_attempt(
                email_log_id, attempt, error, last or exc.permanent, exc
            )
        except Exception as exc:  # noqa: BLE001 — непредвиденный сбой отправки — тоже попытка
            error = f"unexpected: {type(exc).__name__}"
            return await self._failed_attempt(email_log_id, attempt, error, last, exc)
        await self._finish(email_log_id, "sent", None, attempts=attempt, message_id=message_id)
        logger.info("email_sent", email_log_id=email_log_id)
        return True

    async def own_addresses(self) -> list[str]:
        """Our own addresses (sender of the company mail, the shared mailbox login): never a
        recipient of a copy of a reply."""
        found: list[str] = []
        connection = (await self.resolution()).connection
        if connection is not None:
            found.append(connection.from_email)
        if self._mailbox_address is not None:
            try:
                found.append(await self._mailbox_address() or "")
            except Exception:  # the settings are unreadable: the copy list is shorter, not broken
                logger.warning("own_mailbox_unavailable", exc_info=True)
        return list(dict.fromkeys(a.strip().lower() for a in found if a))

    async def _reply_mailbox(self, sender_address: str) -> str | None:
        """Публичный адрес отправителя карточки «Почта» — если приём в общий ящик настроен.

        Сбой чтения настроек не прячется: предупреждение в журнале, письмо уходит с одним
        исполнителем."""
        if self._receiving is None:
            return None
        try:
            return sender_address if await self._receiving() else None
        except Exception:  # не читаются настройки приёма: ответ только исполнителю, но не молча
            logger.warning("reply_mailbox_unavailable", exc_info=True)
            return None

    async def is_undeliverable(self, email: str | None) -> bool:
        """The address bounced for good: automatic mail to it is skipped until it is edited."""
        async with self._sessions() as session:
            return await bounces.is_blocked(session, email)

    async def _failed_attempt(
        self, email_log_id: int, attempt: int, error: str, final: bool, exc: Exception
    ) -> bool:
        """Неудачная попытка считается всегда (иначе строка `queued` без роста `attempts`
        крутилась бы у сборщика вечно): последняя или постоянная — `failed` с причиной, иначе
        повтор задачи."""
        logger.warning(
            "email_send_failed",
            email_log_id=email_log_id,
            error=error,
            attempt=attempt,
            final=final,
        )
        status = "failed" if final else "queued"
        await self._finish(email_log_id, status, error, attempts=attempt)
        if final:
            return False
        raise exc

    async def sweep(self, now: datetime | None = None) -> int:
        """Сборщик: письма `queued` с телом, которые давно не ушли (постановка потерялась после
        коммита), — снова в очередь. Повторная постановка безопасна: задача с блокировкой по
        строке, а отправленная строка уже не `queued`."""
        await self.purge_bodies(now)
        if await self._paused():
            return 0
        border = (now or datetime.now(UTC)) - SWEEP_AFTER
        async with self._sessions() as session:
            ids = (
                await session.scalars(
                    select(EmailLog.id)
                    .where(
                        EmailLog.status == "queued",
                        EmailLog.body_ciphertext.is_not(None),
                        EmailLog.updated_at < border,
                    )
                    .order_by(EmailLog.id)
                    .limit(200)
                )
            ).all()
        for email_log_id in ids:
            await self._enqueue(email_log_id)
        if ids:
            logger.info("email_queue_swept", count=len(ids))
        return len(ids)

    async def purge_bodies(self, now: datetime | None = None) -> int:
        """Текст писем старше срока хранения стирается; адресат, тема, статус и ссылка на документ
        остаются."""
        border = (now or datetime.now(UTC)) - BODY_RETENTION
        async with self._sessions() as session, session.begin():
            result = await session.execute(
                update(EmailLog)
                .where(
                    EmailLog.status.in_(("sent", "failed", "skipped_no_smtp")),
                    EmailLog.created_at < border,
                    EmailLog.body_ciphertext.is_not(None),
                )
                .values(body_ciphertext=None, html_ciphertext=None, links_ciphertext=None)
            )
        purged = int(getattr(result, "rowcount", 0) or 0)
        if purged:
            logger.info("email_bodies_purged", count=purged)
        return purged

    async def resend(self, email_log_id: int, requested_by: int | None) -> EmailLogView:
        """«Отправить ещё раз» (MAIL-2): новая строка журнала с тем же адресатом, темой, текстом и
        вложениями — в очередь. Исходная строка не меняется; итог повтора в шину не уходит (у копии
        нет ключа запроса). Ответ лиду переезжает в переписке на новую строку (SEND-TRUE-1): второй
        повтор той же строки — 409, иначе клиент получил бы два письма."""
        async with self._sessions() as session:
            row = await session.get(EmailLog, email_log_id)
            if row is None or not can_resend(row):
                raise ConflictError("mail cannot be resent", reason=Reason.MAIL_NOT_RESENDABLE)
        await self.ensure_configured()
        if row.template == LEAD_REPLY_TEMPLATE and row.ref_kind == "lead":
            view = await self._resend_reply(row, _copy_of(row, requested_by))
        else:
            view = await self._resend_plain(email_log_id, requested_by)
        if not await self._paused():
            await self._enqueue(view.id)
        logger.info("email_resent", email_log_id=view.id, original_id=email_log_id)
        return view

    async def _resend_plain(self, email_log_id: int, requested_by: int | None) -> EmailLogView:
        """The original is locked while its copy is written: «Отправить» of the waiting letters
        waits for it and then sees the copy."""
        async with self._sessions() as session, session.begin():
            row = await session.get(EmailLog, email_log_id, with_for_update=True)
            if row is None or not can_resend(row):
                raise ConflictError("mail cannot be resent", reason=Reason.MAIL_NOT_RESENDABLE)
            copy = _copy_of(row, requested_by)
            session.add(copy)
            await session.flush()
            await session.refresh(copy)
            return _view(copy)

    async def _resend_reply(self, original: EmailLog, copy: EmailLog) -> EmailLogView:
        async with self._sessions() as session, session.begin():
            # Locked like in `_resend_plain`: a reply that waits for mail goes only once.
            locked = await session.get(EmailLog, original.id, with_for_update=True)
            if locked is None or not can_resend(locked):
                raise ConflictError("mail was sent again", reason=Reason.MAIL_NOT_RESENDABLE)
            message = await mail_delivery.lead_reply_message(session, original)
            if message is None:
                raise ConflictError("mail was sent again", reason=Reason.MAIL_NOT_RESENDABLE)
            await _check_reply_resend(session, original)
            session.add(copy)
            await session.flush()
            await session.refresh(copy)
            message.meta = {**message.meta, "email_log_id": copy.id}
            lead = await session.get(Lead, int(original.ref_id or 0), with_for_update=True)
            if lead is not None:  # the answer is on its way again
                lead.last_human_msg_at = datetime.now(UTC)
            key = lead_notice_key(original.ref_id or "", original.id)
            await staff_notifications.resolve_in(session, notice_keys=[key])
            return _view(copy)

    async def _missed(
        self,
        session: AsyncSession,
        *,
        documents: bool = False,
        only: Collection[int] | None = None,
    ) -> list[EmailLog]:
        """Письма, не ушедшие, пока почта не была настроена, и которые можно отправить сейчас
        (СЦ-3): текст хранится, секрета нет, ссылки живы. Письма EDS — из документа; письма
        документов ERP (КП, письма с вложением) в пачку не входят (`documents=True` — только они,
        для строки «Документы отправьте из их карточек»)."""
        now = datetime.now(UTC)
        stmt = (
            select(EmailLog)
            .where(
                EmailLog.status == "skipped_no_smtp",
                EmailLog.error == NOT_CONFIGURED_ERROR,
                EmailLog.source.is_distinct_from("eds"),
                EmailLog.body_ciphertext.is_not(None),
            )
            .order_by(EmailLog.id)
        )
        if only is not None:
            # «Отправить» and «Не отправлять» lock their rows: a second press, or the other button,
            # waits and then no longer sees a row that left the batch.
            stmt = stmt.where(EmailLog.id.in_(only)).with_for_update()
        rows = (await session.scalars(stmt)).all()
        # A separate statement after the lock: a copy written while we waited is visible here.
        repeated = set(
            (
                await session.scalars(
                    select(EmailLog.resent_from).where(
                        EmailLog.resent_from.in_([row.id for row in rows]),
                        EmailLog.status.in_(("queued", "sent")),
                    )
                )
            ).all()
        )
        return [
            row
            for row in rows
            if row.id not in repeated
            and is_document_mail(row) is documents
            and can_resend(row, now)
        ]

    def link_expired(self, row: EmailLog, now: datetime | None = None) -> bool:
        """The letter carries a link of ours that no longer works."""
        ttl = kind_of(row.template, row.purpose).link_ttl
        if ttl is None or row.body_ciphertext is None or self._cipher is None:
            return False
        if (now or datetime.now(UTC)) - row.created_at < ttl:
            return False
        try:
            return _BOT_LINK_MARK in self._cipher.decrypt(row.body_ciphertext)
        except SecretsKeyError:
            return False

    def unreadable(self, row: EmailLog) -> bool:
        """The kept text does not open (the encryption key was changed): it cannot be sent."""
        if row.body_ciphertext is None or self._cipher is None:
            return False
        try:
            self._cipher.decrypt(row.body_ciphertext)
        except SecretsKeyError:
            return True
        return False

    async def missed_rows(self, session: AsyncSession) -> list[EmailLog]:
        """The letters «Отправить» would take, oldest first."""
        return await self._missed(session)

    async def missed_count(self) -> int:
        async with self._sessions() as session:
            return len(await self._missed(session))

    async def missed_documents_count(self) -> int:
        """Письма документов, ждущие отправки из своих карточек (в пачку «Отправить» не входят)."""
        async with self._sessions() as session:
            return len(await self._missed(session, documents=True))

    async def cancel_missed(self, ids: Collection[int], cancelled_by: int | None) -> list[int]:
        """«Не отправлять»: the letters leave the batch; the text stays, so that a person can still
        send one of them from «Отправленные». Returns the ids that were dropped."""
        async with self._sessions() as session, session.begin():
            rows = await self._missed(session, only=ids)
            for row in rows:
                row.error = CANCELLED_ERROR
                row.cancelled_at, row.cancelled_by = datetime.now(UTC), cancelled_by
            return [row.id for row in rows]

    async def send_missed(self, ids: Collection[int], requested_by: int | None) -> int:
        """«Отправить» названные пропущенные письма (только из пачки): та же строка журнала снова в
        очереди — итог уйдёт в шину с исходным ключом запроса. На паузе почты строки ждут
        `resume_queued`, как у `resend`."""
        await self.ensure_configured()
        async with self._sessions() as session, session.begin():
            found = await self._missed(session, only=ids)
            rows = [row for row in found if not self.unreadable(row)]
            for row in rows:
                row.status, row.error, row.attempts = "queued", None, 0
                row.requested_by = requested_by
            ids = [row.id for row in rows]
        if ids and not await self._paused():
            for email_log_id in ids:
                await self._enqueue(email_log_id)
        logger.info("email_missed_requeued", count=len(ids))
        return len(ids)

    async def resume_queued(self) -> int:
        """После паузы: письма `queued` с телом — снова в очередь. Возвращает их число."""
        async with self._sessions() as session:
            ids = (
                await session.scalars(
                    select(EmailLog.id)
                    .where(EmailLog.status == "queued", EmailLog.body_ciphertext.is_not(None))
                    .order_by(EmailLog.id)
                )
            ).all()
        for email_log_id in ids:
            await self._enqueue(email_log_id)
        logger.info("email_queue_resumed", count=len(ids))
        return len(ids)

    async def list_log(
        self, status: str | None = None, limit: int = LOG_LIMIT
    ) -> list[EmailLogView]:
        stmt = (
            select(EmailLog).order_by(EmailLog.created_at.desc(), EmailLog.id.desc()).limit(limit)
        )
        if status in EMAIL_STATUSES:
            stmt = stmt.where(EmailLog.status == status)
        if status == "skipped_no_smtp":
            # «Пропущено: почта не настроена»: a letter an employee dropped is not one of them.
            stmt = stmt.where(EmailLog.error.is_distinct_from(CANCELLED_ERROR))
        async with self._sessions() as session:
            rows = (await session.scalars(stmt)).all()
            names = await user_names(session, {row.cancelled_by for row in rows})
        return [_view(row, names.get(row.cancelled_by or 0)) for row in rows]

    async def _insert(self, row: EmailLog) -> EmailLogView:
        async with self._sessions() as session, session.begin():
            session.add(row)
            await session.flush()
            await session.refresh(row)  # server_default: created_at, attempts
            return _view(row)

    async def _finish(
        self,
        email_log_id: int,
        status: str,
        error: str | None,
        *,
        attempts: int | None = None,
        clear_body: bool = False,
        message_id: str | None = None,
        notify: bool = True,
    ) -> None:
        async with self._sessions() as session, session.begin():
            row = await session.get(EmailLog, email_log_id)
            if row is None:
                return
            row.status, row.error = status, error
            if attempts is not None:
                row.attempts = attempts
            if message_id:
                row.message_id = message_id[:255]
            if status == "sent":
                row.sent_at = datetime.now(UTC)
            if clear_body or (status in ("sent", "failed") and not keeps_body(row)):
                row.body_ciphertext = None
                row.html_ciphertext = None
                row.links_ciphertext = None
            if status in ("sent", "failed"):
                await bus_events.mail_result(session, row)
            if status == "failed" and notify:
                await mail_delivery.refused(session, row)
                # A reply the queue did not take is rolled back with its message (`notify` off)
                await mail_delivery.recount_after_refusal(session, row)


def _copy_of(row: EmailLog, requested_by: int | None) -> EmailLog:
    return EmailLog(
        to_email=row.to_email,
        subject=row.subject,
        template=row.template,
        lang=row.lang,
        status="queued",
        user_id=row.user_id,
        requested_by=requested_by,
        body_ciphertext=row.body_ciphertext,
        html_ciphertext=row.html_ciphertext,
        links_ciphertext=row.links_ciphertext,
        links_expire_at=row.links_expire_at,
        attachments=row.attachments,
        source=row.source,
        purpose=row.purpose,
        ref_kind=row.ref_kind,
        ref_id=row.ref_id,
        reply_to=row.reply_to,
        thread_headers=row.thread_headers,
        resent_from=row.id,
    )


async def user_names(session: AsyncSession, ids: Collection[int | None]) -> dict[int, str]:
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    found = await session.execute(select(User.id, User.full_name).where(User.id.in_(wanted)))
    return {int(user_id): str(name) for user_id, name in found.all()}


def _view(row: EmailLog, cancelled_by_name: str | None = None) -> EmailLogView:
    return EmailLogView(
        id=row.id,
        to_email=row.to_email,
        subject=row.subject,
        template=row.template,
        lang=row.lang,
        status=row.status,
        error=row.error,
        attempts=row.attempts,
        user_id=row.user_id,
        requested_by=row.requested_by,
        created_at=row.created_at,
        sent_at=row.sent_at,
        source=row.source or "crm",
        purpose=row.purpose,
        attachments=len(row.attachments or []),
        bounce={"reason": row.bounce_reason, "status": row.bounce_status, "at": row.bounced_at}
        if row.bounced_at is not None and row.bounce_reason
        else None,
        bounce_address=row.bounce_address,
        refusal_reason=row.refusal_reason,
        cancelled_at=row.cancelled_at,
        cancelled_by_name=cancelled_by_name,
    )

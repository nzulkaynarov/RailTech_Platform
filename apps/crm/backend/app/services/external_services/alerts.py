"""Оповещения центра внешних сервисов (M3-CRM-12, ADR-0024): Telegram и почта по `service_alerts`.

Telegram: личные сообщения админам с подпиской на системные уведомления (`StaffNotifier`), канал
команды — запасной путь (`fallback`), всегда (`always`) или никогда (`never`). Почта: письмо
активным админам с e-mail и дополнительным адресам через `MailService` (шаблон `service_alert`).
Каналы прикрывают друг друга: при сбое Telegram письмо уходит, при сбое почты — сообщение.
Ошибка доставки не роняет проверку — оповещение считается отправленным, если дошло хоть куда-то.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from html import escape
from typing import Any, Literal

import structlog
from aiogram.exceptions import TelegramAPIError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.external_cause import OPEN_LINE
from app.domain.external_incidents import AlertText
from app.models.auth import Role, User, UserRole
from app.schemas.settings_alerts import ServiceAlertsSettings
from app.services.mail import MailService
from app.services.settings import SettingsService
from app.services.staff_notifier import SEND_TIMEOUT_S, StaffNotifier

logger = structlog.get_logger(__name__)
BotProvider = Callable[[], Awaitable[Any]]
Paused = Callable[[str], Awaitable[bool]]
# Итог отправки: `sent` — дошло хоть куда-то; остальное — почему не дошло.
Outcome = Literal["sent", "no_paths", "no_recipients", "all_failed"]
UnreachableReason = Literal["no_paths", "no_recipients"]


@dataclass(frozen=True, slots=True)
class Reach:
    """Дойдёт ли оповещение хоть до кого-то при настройках (без обращения к Telegram и почте)."""

    reachable: bool
    reason: UnreachableReason | None = None


def alert_reach(
    rules: ServiceAlertsSettings,
    *,
    telegram_admins: int,
    channel_set: bool,
    admin_emails: int,
) -> Reach:
    """Единственное место, где решается «оповещение никому не придёт».

    `no_paths` — все пути выключены; `no_recipients` — пути включены, но адресатов нет (нет админа
    с Telegram и подпиской, нет канала команды, нет почты админов и дополнительных адресов).
    Канал при `fallback` и `always` считается путём: `fallback` берёт то, что не дошло в личку.
    """
    paths = (
        rules.telegram_admins,
        rules.telegram_channel != "never",
        rules.email_admins,
        bool(rules.extra_emails),
    )
    if not any(paths):
        return Reach(False, "no_paths")
    has_recipient = (
        (rules.telegram_admins and telegram_admins > 0)
        or (rules.telegram_channel != "never" and channel_set)
        or (rules.email_admins and admin_emails > 0)
        or bool(rules.extra_emails)
    )
    return Reach(True) if has_recipient else Reach(False, "no_recipients")


def telegram_html(alert: AlertText, url: str | None) -> str:
    """Сообщение Telegram; «Открыть: …» — ссылка на «Подключения» Платформы, если адрес известен."""
    lines = [
        f'Открыть: <a href="{escape(url, quote=True)}">Платформа → Admin → Подключения</a>'
        if url and line == OPEN_LINE
        else escape(line)
        for line in alert.lines
    ]
    return "\n".join([f"<b>{escape(alert.subject)}</b>", *lines])


def mail_body(alert: AlertText, url: str | None) -> str:
    """Тело письма; к строке «Открыть: …» добавляется полный адрес."""
    lines = [
        f"{line.removesuffix('.')}: {url}" if url and line == OPEN_LINE else line
        for line in alert.lines
    ]
    return "\n".join(lines)


class AlertSender:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        settings: SettingsService,
        bot: BotProvider,
        mail: MailService,
        paused: Paused,
    ) -> None:
        self._sessions = sessions
        self._settings = settings
        self._bot = bot
        self._mail = mail
        self._paused = paused

    async def reach(self) -> Reach:
        """Дойдёт ли оповещение: настройки и списки адресатов, без вызовов Telegram и почты."""
        cfg = await self._settings.get()
        rules = cfg.service_alerts
        telegram = (
            len(await StaffNotifier(self._sessions, None).alert_recipient_ids())
            if rules.telegram_admins
            else 0
        )
        emails = len(await self._admin_emails()) if rules.email_admins else 0
        return alert_reach(
            rules,
            telegram_admins=telegram,
            channel_set=cfg.notifications.channel_id is not None,
            admin_emails=emails,
        )

    async def send(self, alert: AlertText, key: str) -> Outcome:
        telegram = await self._telegram(alert, key)
        email = await self._email(alert, key)
        if telegram or email:
            logger.info("external_alert_sent", service=key, telegram=telegram, email=email)
            return "sent"
        reach = await self.reach()
        reason: Outcome = reach.reason or "all_failed"
        logger.warning("external_alert_undelivered", service=key, reason=reason)
        return reason

    async def _telegram(self, alert: AlertText, key: str) -> bool:
        cfg = await self._settings.get()
        rules = cfg.service_alerts
        bot = await self._bot()
        if bot is None:
            return False
        html = telegram_html(alert, (await self._settings.links()).integrations())
        delivered = 0
        if rules.telegram_admins:
            delivered = await StaffNotifier(self._sessions, bot).alert_admins(html, f"svc:{key}")
        channel = cfg.notifications.channel_id
        wants_channel = rules.telegram_channel == "always" or (
            rules.telegram_channel == "fallback" and delivered == 0
        )
        if wants_channel and channel is not None:
            try:
                await bot.send_message(
                    channel, html, parse_mode="HTML", request_timeout=SEND_TIMEOUT_S
                )
                delivered += 1
            except TelegramAPIError as exc:
                logger.warning("external_alert_channel_failed", service=key, error=exc.message)
        return delivered > 0

    async def _email(self, alert: AlertText, key: str) -> bool:
        cfg = await self._settings.get()
        rules = cfg.service_alerts
        if await self._paused("mail") or not await self._mail.configured():
            return False
        recipients = list(rules.extra_emails)
        if rules.email_admins:
            recipients = [*await self._admin_emails(), *recipients]
        sent = False
        for to in dict.fromkeys(recipients):
            context = {
                "subject": alert.subject,
                "body": mail_body(alert, (await self._settings.links()).integrations()),
                "company": cfg.operator.name,
            }
            try:
                await self._mail.send("service_alert", to, context)
                sent = True
            except Exception as exc:  # noqa: BLE001 — сбой письма не роняет проверку
                logger.warning("external_alert_email_failed", service=key, error=type(exc).__name__)
        return sent

    async def _admin_emails(self) -> list[str]:
        stmt = (
            select(User.email)
            .join(UserRole, UserRole.user_id == User.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(Role.name == "admin", User.is_active.is_(True))
            .order_by(User.id)
        )
        async with self._sessions() as session:
            return [e for e in (await session.scalars(stmt)).all() if e]

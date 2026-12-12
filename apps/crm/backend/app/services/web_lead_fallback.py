"""Запасной путь сигнала о запросе с сайта: письмо и пункт в колокольчик (TG-SIGNAL-FALLBACK).

Сигнал «Новый запрос с сайта» и напоминание «не взят в срок» идут сотруднику в Telegram
(`staff_notifier.web_lead`). Если там не дошло — не привязан, отказ, сбой сети, бот выключен, —
тот же сигнал уходит этому сотруднику письмом (коннектор «Почта») и строкой в колокольчике
(`staff_notifications`, вкладка «Решения»). Повторная обработка того же события ничего не
дублирует: строка колокольчика с ключом `web_lead:<лид>:<событие>` у получателя одна (частичный
уникальный индекс), письмо уходит только вместе с новой строкой. Без почты письма нет — не ошибка,
колокольчик остаётся.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.errors import ConflictError
from app.domain.stages import lead_number
from app.models.auth import User
from app.models.email import EmailLog
from app.models.staff_tickets import StaffNotification
from app.services import mail_templates
from app.services import staff_notifications as bell
from app.services.mail import MailService

logger = structlog.get_logger(__name__)

SignalKind = Literal["new", "repeat", "overdue"]
KIND_NEW: Final = "web_lead"
KIND_OVERDUE: Final = "web_lead_overdue"
#: Виды строк колокольчика, на которые действует уникальный индекс по `(user_id, notice_key)`.
BELL_KINDS: Final = (KIND_NEW, KIND_OVERDUE)
PREVIEW_CHARS: Final = 120

#: Заголовок строки колокольчика по виду сигнала. Строка повторного запроса хранится видом
#: `web_lead` (под тот же уникальный индекс), отличается только заголовком.
_BELL_TITLE: Final = {
    "new": {
        "ru": "Новый запрос с сайта {number}",
        "uz": "Saytdan yangi sörov {number}",
        "en": "New web request {number}",
    },
    "repeat": {
        "ru": "Новое сообщение по запросу с сайта {number}",
        "uz": "Saytdan sörov {number} böyiça yangi xabar",
        "en": "New message on web request {number}",
    },
    "overdue": {
        "ru": "Запрос с сайта {number} ждёт ответа",
        "uz": "Saytdan sörov {number} javob kutmoqda",
        "en": "Web request {number} is waiting for a reply",
    },
}
_SOURCE: Final = {"ru": "сайт", "uz": "sayt", "en": "website"}


@dataclass(frozen=True, slots=True)
class WebLeadSignal:
    """Что случилось с запросом: данные письма и колокольчика (из формы; текст не экранируется —
    письмо и колокольчик текстовые)."""

    lead_id: int
    kind: SignalKind
    #: Различает события одного лида: у повторного запроса — id его сообщения.
    event_id: int | None
    company: str | None
    name: str | None
    need: str | None
    received_at: datetime


def signal_key(signal: WebLeadSignal) -> str:
    """Ключ идемпотентности строки колокольчика: лид + событие (получатель — в самой строке)."""
    event = f"repeat:{signal.event_id}" if signal.kind == "repeat" else signal.kind
    return f"web_lead:{signal.lead_id}:{event}"


def _preview(text: str | None) -> str:
    flat = " ".join((text or "").split())
    return flat[: PREVIEW_CHARS - 1].rstrip() + "…" if len(flat) > PREVIEW_CHARS else flat


def _who(signal: WebLeadSignal, number: str) -> str:
    for value in (signal.company, signal.name):
        flat = " ".join((value or "").split())  # перевод строки в теме письма — ошибка отправки
        if flat:
            return flat
    return number


def _received(at: datetime, timezone: str, lang: str) -> str:
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    return f"{at.astimezone(zone):%d.%m.%Y, %H:%M} · {_SOURCE[lang]}"


class WebLeadFallback:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        mail: MailService,
    ) -> None:
        self._sessions = sessions
        self._mail = mail

    async def deliver(self, signal: WebLeadSignal, user_ids: Sequence[int], url: str) -> int:
        """Письмо и колокольчик каждому из `user_ids` (`url` — адрес карточки лида); возвращает,
        скольким отправлено впервые."""
        recipients = list(dict.fromkeys(user_ids))
        if not recipients:
            return 0
        mail_ready = await self._mail_ready()
        notified = 0
        for user_id in recipients:
            try:
                if await self._notify(signal, user_id, url, mail_ready=mail_ready):
                    notified += 1
            except Exception:
                # Один получатель не должен лишить остальных сигнала.
                logger.exception(
                    "web_lead_fallback_failed", lead_id=signal.lead_id, user_id=user_id
                )
        return notified

    async def _notify(
        self, signal: WebLeadSignal, user_id: int, url: str, *, mail_ready: bool
    ) -> bool:
        async with self._sessions() as session:
            user = await session.get(User, user_id)
        if user is None or not user.is_active:
            return False
        lang = mail_templates.resolve_language(user.language)
        number = lead_number(signal.lead_id)
        who = _who(signal, number)
        need = _preview(signal.need)
        verify_unsent = False
        try:
            fresh = await self._bell(signal, user_id, lang, number, who, need)
        except Exception:
            # Строка не записана не из-за дубля: письмо всё равно нужно, но повторная обработка
            # события не должна слать его снова — перед отправкой смотрим журнал писем.
            logger.exception("web_lead_bell_failed", lead_id=signal.lead_id, user_id=user_id)
            fresh, verify_unsent = True, True
        if not fresh:
            return False  # это событие уже разослано (повторная обработка)
        if mail_ready:
            await self._send_mail(
                signal, user, lang, number, who, need, url, verify_unsent=verify_unsent
            )
        return True

    async def _bell(
        self, signal: WebLeadSignal, user_id: int, lang: str, number: str, who: str, need: str
    ) -> bool:
        """Строка колокольчика; `False` — такая уже есть."""
        key = signal_key(signal)
        kind = KIND_OVERDUE if signal.kind == "overdue" else KIND_NEW
        try:
            async with self._sessions() as session, session.begin():
                exists = await session.scalar(
                    select(StaffNotification.id)
                    .where(
                        StaffNotification.user_id == user_id,
                        StaffNotification.notice_key == key,
                    )
                    .limit(1)
                )
                if exists is not None:
                    return False
                bell.add_in(
                    session,
                    [user_id],
                    kind=kind,
                    tab="decisions",
                    title=_BELL_TITLE[signal.kind][lang].format(number=number),
                    subtitle=" · ".join(part for part in (who, need) if part) or None,
                    object_kind="lead",
                    object_id=str(signal.lead_id),
                    object_number=number,
                    notice_key=key,
                )
        except IntegrityError:
            return False  # параллельная обработка того же события успела раньше
        return True

    async def _mail_ready(self) -> bool:
        try:
            await self._mail.ensure_configured()
        except ConflictError:
            logger.info("web_lead_fallback_mail_skipped", why="mail_not_configured")
            return False
        except Exception:
            logger.exception("web_lead_fallback_mail_check_failed")
            return False
        return True

    async def _already_mailed(self, ref: tuple[str, str]) -> bool:
        async with self._sessions() as session:
            found = await session.scalar(
                select(EmailLog.id)
                .where(EmailLog.ref_kind == ref[0], EmailLog.ref_id == ref[1])
                .limit(1)
            )
        return found is not None

    async def _send_mail(
        self,
        signal: WebLeadSignal,
        user: User,
        lang: str,
        number: str,
        who: str,
        need: str,
        url: str,
        *,
        verify_unsent: bool,
    ) -> None:
        template = {"new": "web_lead", "repeat": "web_lead_repeat", "overdue": "web_lead_overdue"}[
            signal.kind
        ]
        # Связь письма с событием и получателем: журнал писем — вторая защита от повтора.
        ref = ("web_lead", f"{signal_key(signal)}:{user.id}"[:64])
        try:
            if verify_unsent and await self._already_mailed(ref):
                return
            rendered = mail_templates.render(
                template,
                lang,
                number=number,
                who=who,
                need=need or "—",
                received=_received(signal.received_at, user.timezone, lang),
                url=url,
            )
            await self._mail.send_rendered(template, user.email, rendered, user_id=user.id, ref=ref)
        except Exception:
            # Колокольчик уже записан; письмо — вторая половина пути, ошибка остаётся в журнале.
            logger.exception(
                "web_lead_fallback_mail_failed", lead_id=signal.lead_id, user_id=user.id
            )


__all__ = ["BELL_KINDS", "KIND_NEW", "KIND_OVERDUE", "WebLeadFallback", "WebLeadSignal"]

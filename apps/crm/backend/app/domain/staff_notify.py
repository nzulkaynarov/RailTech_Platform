"""Личные уведомления сотрудникам от бота (Q-010, аудит 2026-10-12 §3 п. 8).

Чистые правила: кому из сотрудников писать, когда можно снова написать менеджеру
о сообщении лида и текст уведомления. Отправку делает `services/staff_notifier.py`.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from html import escape
from typing import Final

from app.domain.stages import lead_number

PREVIEW_CHARS: Final = 120
# Почему Telegram не доставил личное сообщение сотруднику (`users.tg_dm_failed_reason`).
TG_REASONS: Final = ("not_started", "blocked", "other")


@dataclass(frozen=True, slots=True)
class Staff:
    """Сотрудник глазами рассылки: роли, подписки и привязанный Telegram."""

    user_id: int
    roles: tuple[str, ...]
    is_active: bool
    tg_user_id: int | None
    notify_system: bool
    notify_leads: bool
    handles_leads: bool = False  # право вести лиды по матрицам ролей Платформы (`crm.leads: full`)
    tg_dm_failed: bool = False  # Telegram отказал в личном сообщении (метка «не доходит»)
    is_service: bool = False  # служебная учётная запись: сигналы о запросах ей не адресуются


def alert_recipients(staff: Iterable[Staff]) -> list[int]:
    """Telegram-id активных админов, подписанных на системные алерты; без дублей, по порядку."""
    seen: list[int] = []
    for s in staff:
        if (
            s.is_active
            and "admin" in s.roles
            and s.notify_system
            and s.tg_user_id is not None
            and s.tg_user_id not in seen
        ):
            seen.append(s.tg_user_id)
    return seen


def web_lead_audience(staff: Iterable[Staff]) -> list[Staff]:
    """Кому адресован сигнал о запросе с сайта: те, кому поручены лиды (право `crm.leads: full` в
    ролях Платформы) и кто подписан на уведомления о лидах (D1-9). Администратор лидов не получает
    только потому, что он администратор по старой базовой роли (СОТР-1). Служебные учётные записи
    не входят никогда. Telegram не обязателен: кому он не дошёл, сигнал идёт письмом и в
    колокольчик. Единственное место, где собирается эта аудитория."""
    return [
        s for s in staff if s.is_active and not s.is_service and s.handles_leads and s.notify_leads
    ]


def receives_in_telegram(person: Staff) -> bool:
    """Сигнал дойдёт в Telegram: привязан и отказа нет."""
    return person.tg_user_id is not None and not person.tg_dm_failed


def web_lead_signal_reaches_nobody(staff: Iterable[Staff]) -> bool:
    """«Сигнал о новом запросе с сайта не доходит в Telegram ни одному сотруднику»: получателей
    нет вовсе или ни у одного нет работающего Telegram."""
    return not any(receives_in_telegram(s) for s in web_lead_audience(staff))


def refusal_reason(message: str) -> str:
    """Код причины по тексту отказа Telegram: `not_started` (бот не запущен у сотрудника: чата с
    ботом нет), `blocked` (сотрудник остановил бота), иначе `other` (например, «user is
    deactivated»)."""
    text = message.lower()
    if "chat not found" in text or "can't initiate conversation" in text:
        return "not_started"
    if "blocked by the user" in text:
        return "blocked"
    return "other"


def lead_dm_target(
    owner_mode: str, manager: Staff | None, *, company_conversation: bool = False
) -> int | None:
    """Кому писать о новом сообщении лида: ответственному менеджеру лида в работе у человека или
    беседы известного контакта компании (КОНТР-1а, бот при этом отвечает)."""
    if (owner_mode != "human" and not company_conversation) or manager is None:
        return None
    if not (manager.is_active and manager.notify_leads):
        return None
    return manager.tg_user_id


def lead_dm_due(last_sent_at: datetime | None, now: datetime, window: timedelta) -> bool:
    """Не чаще одного уведомления по лиду за окно."""
    return last_sent_at is None or now - last_sent_at >= window


def lead_dm_text(lead_name: str, text: str, lead_url: str, lead_id: int) -> str:
    """HTML: превью экранировано, ссылка — `<a href>` (сырой адрес не показывается).

    `lead_url` — готовый адрес лида (Платформа или старая CRM, `LinkBase.lead`)."""
    preview = " ".join(text.split())
    if len(preview) > PREVIEW_CHARS:
        preview = preview[: PREVIEW_CHARS - 1].rstrip() + "…"
    name = escape(lead_name.strip())
    number = lead_number(lead_id)
    who = f"лида {number} {name}" if name else f"лида {number}"
    body = f"«{escape(preview)}»" if preview else "(вложение)"
    link = escape(lead_url, quote=True)
    return f'💬 Новое сообщение от {who}: {body} — <a href="{link}">открыть</a>'


def web_lead_dm_text(
    template: str,
    *,
    name: str,
    company: str | None,
    need: str | None,
    minutes: int,
    lead_url: str,
    lead_id: int,
) -> str:
    """HTML-текст о запросе с сайта (`NEW_WEB_LEAD_DM`/`WEB_LEAD_OVERDUE_DM`): всё из формы
    экранировано."""
    preview = " ".join((need or "").split())
    if len(preview) > PREVIEW_CHARS:
        preview = preview[: PREVIEW_CHARS - 1].rstrip() + "…"
    who = escape(name.strip()) or lead_number(lead_id)
    if company and company.strip():
        who += f" ({escape(company.strip())})"
    link = escape(lead_url, quote=True)
    return template.format(
        number=lead_number(lead_id),
        who=who,
        need=f"«{escape(preview)}»" if preview else "без описания",
        minutes=minutes,
        link=f'<a href="{link}">открыть</a>',
    )

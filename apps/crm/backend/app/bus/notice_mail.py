"""Письмо клиенту — запасной канал сообщений по событиям ERP (D1-9, SPEC-v3 §8): бот, иначе письмо.

Помощники `ErpEventNotices` (`app/bus/notices.py`): отправка через `MailService` и запись итога в
`client_notices` для карточки клиента. Адрес выбирает `services/contact_master.client_email`: у
переданного клиента его ведёт ERP.
"""

from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.errors import ConflictError
from app.models.leads import Lead, TelegramIdentity
from app.models.notices import ClientNotice
from app.services.mail import MailService
from app.services.mail_templates import RenderedEmail

logger = structlog.get_logger(__name__)


async def client_chats(session: AsyncSession, client_id: int, *, with_leads: bool) -> list[int]:
    """Telegram клиента: аккаунты, привязанные к клиенту; `with_leads` — ещё и аккаунты его лидов
    (так передача в ERP берёт `telegram_user_id`), не заблокировавшие бота."""
    condition = TelegramIdentity.client_id == client_id
    if with_leads:
        lead_ids = select(Lead.id).where(Lead.client_id == client_id)
        condition = condition | TelegramIdentity.lead_id.in_(lead_ids)
    rows = await session.scalars(
        select(TelegramIdentity.tg_user_id)
        .where(
            condition,
            TelegramIdentity.is_blocked.is_(False),
            # Отключил уведомления в кабинете (NOTIFY-1) — не берём и через лида клиента.
            TelegramIdentity.notifications_off_at.is_(None),
        )
        .order_by(TelegramIdentity.id)
    )
    return list(dict.fromkeys(rows.all()))


async def chat_languages(session: AsyncSession, chat_ids: list[int]) -> dict[int, str]:
    """Язык каждого Telegram-чата — по лиду самого человека (его беседа с ботом): сообщение идёт на
    языке контакта, а не последнего лида компании. Чата без лида в словаре нет."""
    if not chat_ids:
        return {}
    rows = await session.execute(
        select(TelegramIdentity.tg_user_id, Lead.language)
        .join(Lead, Lead.id == TelegramIdentity.lead_id)
        .where(TelegramIdentity.tg_user_id.in_(chat_ids), Lead.erased_at.is_(None))
    )
    return dict(rows.all())


def rendered(item: dict[str, Any]) -> RenderedEmail:
    mail = item["email"]
    return RenderedEmail(mail["subject"], mail["body"], mail.get("lang", "ru"))


async def send(mail: MailService | None, template: str, to: str, content: RenderedEmail) -> str:
    """`queued` — письмо в очереди; `skipped` — слать нечем (почта не настроена, постоянно);
    `undeliverable` — адрес вернул отчёт о недоставке, письмо не ставится; `error` — сбой, который
    стоит повторить."""
    if mail is None:
        return "skipped"
    if await mail.is_undeliverable(to):
        logger.info("erp_event_mail_undeliverable", template=template)
        return "undeliverable"
    try:
        await mail.send_rendered(template, to, content)
    except ConflictError:
        logger.warning("erp_event_mail_skipped", template=template)
        return "skipped"
    except Exception:
        logger.exception("erp_event_mail_failed", template=template)
        return "error"
    return "queued"


async def record(
    session: AsyncSession,
    *,
    kind: str,
    client_id: int,
    channel: str,
    status: str,
    error: str | None,
    dedupe_key: str,
) -> None:
    """Итог для карточки клиента; повтор того же события строку не дублирует, а обновляет: письмо,
    ждавшее ERP, получает свой итог."""
    notice = await session.scalar(select(ClientNotice).where(ClientNotice.dedupe_key == dedupe_key))
    if notice is not None:
        notice.status, notice.error = status, error
    else:
        session.add(
            ClientNotice(
                kind=kind,
                client_id=client_id,
                channel=channel,
                status=status,
                error=error,
                dedupe_key=dedupe_key,
            )
        )

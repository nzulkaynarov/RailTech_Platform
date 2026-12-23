"""Данные для постов канала команды: карточка из БД, упоминания, ссылки на CRM (SPEC §9.1)."""

from collections.abc import Sequence
from datetime import UTC, datetime
from html import escape
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.platform_links import LinkBase
from app.domain.stages import lead_number
from app.models.auth import User
from app.models.kb import Product
from app.models.leads import Conversation, Lead, Message, TelegramIdentity
from app.models.qualification import Escalation
from app.schemas.settings import AppSettings
from app.services import channel_texts as tx
from app.services import lead_signal
from app.services.channel_card import CardData


def lead_link(links: LinkBase, lead_id: int) -> str:
    return tx.LEAD_LINK.format(
        url=escape(links.lead(lead_id), quote=True), number=lead_number(lead_id)
    )


async def load_card(
    session: AsyncSession, escalation_id: int, cfg: AppSettings, links: LinkBase
) -> tuple[Escalation, CardData] | None:
    escalation = await session.get(Escalation, escalation_id)
    if escalation is None:
        return None
    lead = await session.get(Lead, escalation.lead_id)
    if lead is None:
        return None
    taken_by = await _name(session, escalation.taken_by_user_id)
    stored: dict[str, Any] = dict(lead.qualification or {})
    interest = list(lead.product_interest or [])
    card = CardData(
        lead_id=lead.id,
        display_name=lead.display_name,
        language=lead.language,
        score=lead.score,
        stage=lead.stage,
        need_summary=lead.need_summary,
        product_interest=interest,
        timeline=stored.get("timeline"),
        decision_role=stored.get("decision_role"),
        priority=escalation.priority,
        reason_codes=list(escalation.reason_codes or []),
        reason_text=escalation.reason_text,
        recommendation=escalation.recommendation,
        status=escalation.status,
        taken_by=taken_by,
        taken_at=escalation.taken_at,
        sla_overdue=escalation.sla_notified_at is not None,
        last_lead_message=await _last_lead_text(session, lead.id),
        crm_url=links.lead(lead.id),
        timezone=cfg.business_hours.timezone,
        kb_gap_streak=cfg.escalation.kb_gap_streak,
        created_at=escalation.created_at,
        now=datetime.now(UTC),
        snoozed_until=escalation.snoozed_until,
        snoozed_by=await _name(session, lead.assigned_user_id),
        product_names=await _product_names(session, interest),
        escalation_id=escalation.id,
        phone=await _phone(session, lead.id),
    )
    return escalation, card


async def mentions(session: AsyncSession, duty_user_ids: Sequence[int], lead_id: int) -> str:
    """Кого упомянуть в напоминании о лиде: названные администратором дежурные, а если их нет —
    тот же один ответственный, что получает сигналы о лиде (LEAD-SIGNAL-1), не все менеджеры."""
    ids = list(duty_user_ids)
    if not ids:
        lead = await session.get(Lead, lead_id)
        ids = [] if lead is None else await lead_signal.recipients(session, lead, repeat=True)
    stmt = select(User).where(User.id.in_(ids), User.is_active.is_(True))
    users = (await session.scalars(stmt.order_by(User.id))).all()
    return " ".join(
        f'<a href="tg://user?id={u.tg_user_id}">{escape(u.full_name)}</a>'
        for u in users
        if u.tg_user_id
    )


async def _name(session: AsyncSession, user_id: int | None) -> str | None:
    if user_id is None:
        return None
    user = await session.get(User, user_id)
    return user.full_name if user else None


async def _product_names(session: AsyncSession, keys: Sequence[str]) -> dict[str, str]:
    if not keys:
        return {}
    rows = await session.execute(select(Product.key, Product.name).where(Product.key.in_(keys)))
    return {row.key: row.name for row in rows.all()}


async def _phone(session: AsyncSession, lead_id: int) -> str | None:
    stmt = select(TelegramIdentity.phone_e164).where(
        TelegramIdentity.lead_id == lead_id, TelegramIdentity.phone_e164.is_not(None)
    )
    value: str | None = (await session.scalars(stmt.limit(1))).first()
    return value


async def _last_lead_text(session: AsyncSession, lead_id: int) -> str | None:
    stmt = (
        select(Message.text)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.lead_id == lead_id, Message.role == "lead", Message.text != "")
        .order_by(Message.id.desc())
        .limit(1)
    )
    value: str | None = await session.scalar(stmt)
    return value

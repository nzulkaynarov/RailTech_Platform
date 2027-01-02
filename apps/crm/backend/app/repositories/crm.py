"""Чтение данных для CRM: список лидов с фильтрами, карточка, переписка, входящие."""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, exists, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app import test_scope
from app.domain.company_conversation import CLAIM_KEY, MARK_KEY
from app.domain.lead_sources import normalize_phone_e164
from app.models.auth import User
from app.models.clients import Client, ClientContact
from app.models.kb import Product
from app.models.leads import Conversation, Lead, LeadNote, Message, TelegramIdentity
from app.models.qualification import Escalation
from app.repositories import lead_status, lead_views, lead_visibility

ACTIVE = ("open", "snoozed", "taken")
_waits_for_reply = func.coalesce(
    Lead.last_lead_msg_at > func.coalesce(Lead.last_human_msg_at, Lead.created_at), False
)
PRIORITY_RANK = {"hot": 0, "warm": 1, "info": 2}


@dataclass(frozen=True, slots=True)
class LeadFilter:
    stage: str | None = None
    owner: str | None = None  # "me" | "none" | str(user_id)
    min_score: int | None = None
    language: str | None = None
    q: str | None = None
    created_from: datetime | None = None
    created_to: datetime | None = None
    # CRM-02 (W16-D1-2): статус лида для Платформы (через запятую) и «просроченные» (истёк SLA
    # передачи).
    platform_status: str | None = None
    overdue: bool | None = None
    # Канал лида (`source`: telegram, web, email, phone, referral; через запятую), W16-D1-2b.
    source: str | None = None
    # LID-1: one of `lead_views.VIEWS`; the view decides open/closed itself (spam, test and
    # duplicate stay out of every list but «closed»).
    view: str | None = None


_LEAD_NUMBER = re.compile(r"^[Ll]-?(\d{1,9})$")


def _search(q: str) -> ColumnElement[bool]:
    """Имя и запрос по подстроке; плюс номер лида (`L-2041`) и телефон в любом виде (LH-1: выбор
    «Дубля» ищет так, как человек помнит лида)."""
    pattern = f"%{q}%"
    clauses: list[ColumnElement[bool]] = [
        Lead.display_name.ilike(pattern),
        Lead.need_summary.ilike(pattern),
        Lead.company_name.ilike(pattern),
        Lead.email.ilike(pattern),
        exists().where(Client.id == Lead.client_id, Client.name.ilike(pattern)),
        exists().where(
            Conversation.lead_id == Lead.id,
            Message.conversation_id == Conversation.id,
            Message.text.ilike(pattern),
        ),
    ]
    number = _LEAD_NUMBER.match(q)
    if number:
        clauses.append(Lead.id == int(number.group(1)))
    phone = normalize_phone_e164(q)
    if phone:
        via_identity = exists().where(
            TelegramIdentity.lead_id == Lead.id, TelegramIdentity.phone_e164 == phone
        )
        clauses.append(or_(Lead.phone_e164 == phone, via_identity))
    return or_(*clauses)


def _filtered(f: LeadFilter, me: int) -> Select[Lead]:
    # Спам, тест и дубль (LH-1) в активные списки не попадают.
    stmt = select(Lead).where(Lead.erased_at.is_(None), lead_visibility.working())
    if f.view:
        stmt = stmt.where(lead_views.predicate(f.view, me))
    else:
        stmt = stmt.where(Lead.discarded_kind.is_(None))
    if f.stage:
        stmt = stmt.where(Lead.stage.in_(f.stage.split(",")))
    if f.owner == "me":
        stmt = stmt.where(Lead.assigned_user_id == me)
    elif f.owner == "none":
        stmt = stmt.where(Lead.assigned_user_id.is_(None))
    elif f.owner and f.owner.isdigit():
        stmt = stmt.where(Lead.assigned_user_id == int(f.owner))
    if f.min_score is not None:
        stmt = stmt.where(Lead.score >= f.min_score)
    if f.language:
        stmt = stmt.where(Lead.language == f.language)
    if f.q:
        stmt = stmt.where(_search(f.q.strip()))
    if f.created_from:
        stmt = stmt.where(Lead.created_at >= f.created_from)
    if f.created_to:
        stmt = stmt.where(Lead.created_at < f.created_to)
    if f.platform_status:
        stmt = stmt.where(lead_status.status_in(f.platform_status.split(",")))
    if f.source:
        stmt = stmt.where(Lead.source.in_(f.source.split(",")))
    if f.overdue is not None:
        stmt = stmt.where(lead_status.overdue() if f.overdue else ~lead_status.overdue())
    return stmt


async def list_leads(
    session: AsyncSession,
    f: LeadFilter,
    me: int,
    limit: int,
    offset: int,
    sort: str,
    ascending: bool = False,
) -> tuple[Sequence[Lead], int]:
    stmt = _filtered(f, me)
    total = int(await session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    # Список порядков закрытый: `sort` приходит из запроса (Х-15). Без времени сообщения — в конце.
    last = Lead.last_lead_msg_at
    orders: dict[str, ColumnElement[Any]] = {
        "score": Lead.score.asc() if ascending else Lead.score.desc(),
        "created": Lead.created_at.asc() if ascending else Lead.created_at.desc(),
    }
    if sort == "waiting":  # the shown value of «Ждёт»; who does not wait goes last
        # Per-lead subqueries inflate the estimate and the JIT compiles for seconds a query that
        # runs in tenths of one
        await session.execute(text("SET LOCAL jit = off"))
        since = lead_views.waiting_since_value()
        orders["waiting"] = since.asc().nulls_last() if ascending else since.desc().nulls_last()
    order = orders.get(sort, last.asc().nulls_last() if ascending else last.desc().nulls_last())
    tie = Lead.id.asc() if ascending else Lead.id.desc()
    rows = (await session.scalars(stmt.order_by(order, tie).limit(limit).offset(offset))).all()
    return rows, total


async def active_escalations(
    session: AsyncSession, lead_ids: Sequence[int]
) -> dict[int, Escalation]:
    if not lead_ids:
        return {}
    stmt = (
        select(Escalation)
        .where(Escalation.lead_id.in_(lead_ids), Escalation.status.in_(ACTIVE))
        .order_by(Escalation.id)
    )
    return {e.lead_id: e for e in (await session.scalars(stmt)).all()}


async def user_names(
    session: AsyncSession, leads: Sequence[Lead], extra: Iterable[int | None] = ()
) -> dict[int, str]:
    """Имена владельцев лидов: менеджеру и наблюдателю `/users` недоступен, а «кто ведёт» нужен.
    `extra` — ещё сотрудники (кто передал лида первой линией, D17G-1)."""
    ids = {lead.assigned_user_id for lead in leads if lead.assigned_user_id is not None}
    ids |= {user_id for user_id in extra if user_id is not None}
    if not ids:
        return {}
    rows = await session.execute(select(User.id, User.full_name).where(User.id.in_(ids)))
    return {user_id: name for user_id, name in rows}  # noqa: C416 — Row, не кортеж


async def inbox(session: AsyncSession, me: int) -> tuple[list[Lead], list[Lead], list[Lead]]:
    escalated = (
        await session.scalars(
            select(Lead)
            .join(Escalation, Escalation.lead_id == Lead.id)
            .where(
                Escalation.status.in_(("open", "snoozed")),
                Lead.erased_at.is_(None),
                Lead.discarded_kind.is_(None),
                lead_visibility.working(),
            )
            .order_by(Escalation.created_at)
        )
    ).all()
    mine = (
        await session.scalars(
            select(Lead)
            .where(
                Lead.assigned_user_id == me,
                or_(
                    Lead.owner_mode == "human",
                    # КОНТР-1а: беседа известного контакта: бот отвечает, ведёт ответственный.
                    and_(
                        Lead.owner_mode == "bot",
                        or_(
                            Lead.qualification.has_key(MARK_KEY),
                            Lead.qualification.has_key(CLAIM_KEY),
                        ),
                    ),
                ),
                Lead.erased_at.is_(None),
                Lead.discarded_kind.is_(None),
                lead_visibility.working(),
            )
            # Сначала те, кто ждёт ответа: лид написал после последнего ответа менеджера.
            .order_by(_waits_for_reply.desc(), Lead.last_lead_msg_at.desc().nulls_last())
            .limit(100)
        )
    ).all()
    unassigned = (
        await session.scalars(
            select(Lead)
            .where(
                or_(
                    Lead.owner_mode == "paused",
                    # A web request the bot answers by the link, no manager took it yet.
                    and_(Lead.owner_mode == "bot", Lead.first_response_due_at.is_not(None)),
                ),
                Lead.assigned_user_id.is_(None),
                Lead.erased_at.is_(None),
                Lead.discarded_kind.is_(None),
                lead_visibility.working(),
            )
            .order_by(Lead.last_lead_msg_at.desc().nulls_last())
            .limit(100)
        )
    ).all()
    return list(escalated), list(mine), list(unassigned)


async def messages(
    session: AsyncSession,
    lead_id: int,
    limit: int,
    before_id: int | None,
    *,
    skip_mail_ids: Sequence[int] = (),
) -> list[Message]:
    """`skip_mail_ids`: the subject-only messages of these letters are not the conversation (the
    letter item replaces them). The bot's copy of the site request is skipped when the request
    itself is a message of the conversation."""
    original = (
        select(Message.id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.lead_id == lead_id, Message.meta["site_request"].is_not(None))
        .correlate(None)
    )
    stmt = (
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Conversation.lead_id == lead_id,
            or_(Message.meta["saved_request"].is_(None), ~original.exists()),
        )
    )
    if before_id is not None:
        stmt = stmt.where(Message.id < before_id)
    if skip_mail_ids:
        mail = Message.meta["inbound_mail_id"].as_integer()
        stmt = stmt.where(or_(mail.is_(None), mail.not_in(list(skip_mail_ids))))
    rows = (await session.scalars(stmt.order_by(Message.id.desc()).limit(limit))).all()
    return list(reversed(rows))


async def lead_message(session: AsyncSession, lead_id: int, message_id: int) -> Message | None:
    """Сообщение переписки именно этого лида (чужой id — None, как несуществующий)."""
    stmt = (
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.lead_id == lead_id, Message.id == message_id)
    )
    found: Message | None = (await session.scalars(stmt.limit(1))).first()
    return found


async def reply_by_key(
    session: AsyncSession, lead_id: int, client_message_id: str
) -> Message | None:
    """Ответ менеджера с этим ключом повтора (D1-1: «Повторить» не дублирует); `meta.delivery` —
    `sending` (отправка идёт или её итог неизвестен) или `sent`."""
    stmt = (
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Conversation.lead_id == lead_id,
            Message.role == "manager",
            Message.meta["client_message_id"].astext == client_message_id,
        )
        .order_by(Message.id)
        .limit(1)
    )
    found: Message | None = (await session.scalars(stmt)).first()
    return found


async def last_lead_texts(session: AsyncSession, lead_ids: Sequence[int]) -> dict[int, str]:
    """Последнее непустое сообщение лида — по одному на лида, одним запросом (записка передачи)."""
    if not lead_ids:
        return {}
    latest = (
        select(func.max(Message.id))
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.lead_id.in_(lead_ids), Message.role == "lead", Message.text != "")
        .group_by(Conversation.lead_id)
    )
    stmt = (
        select(Conversation.lead_id, Message.text)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Message.id.in_(latest))
    )
    return {row.lead_id: row.text for row in (await session.execute(stmt)).all()}


async def product_names(session: AsyncSession, keys: Sequence[str]) -> dict[str, str]:
    if not keys:
        return {}
    stmt = select(Product.key, Product.name).where(Product.key.in_(set(keys)))
    return {row.key: row.name for row in (await session.execute(stmt)).all()}


async def notes(session: AsyncSession, lead_id: int) -> Sequence[LeadNote]:
    stmt = select(LeadNote).where(LeadNote.lead_id == lead_id).order_by(LeadNote.id.desc())
    return (await session.scalars(stmt)).all()


async def tg_username(session: AsyncSession, lead_id: int) -> str | None:
    stmt = select(TelegramIdentity.tg_username).where(TelegramIdentity.lead_id == lead_id)
    value: str | None = (await session.scalars(stmt)).first()
    return value


@dataclass(frozen=True, slots=True)
class IdentityFlags:
    """Что есть у лида в Telegram-идентичностях: номер из кнопки «Поделиться» и ник (без ника
    показывать нечего: `reveal` отдаёт именно ник)."""

    phone: bool = False
    telegram: bool = False


async def test_client_ids(session: AsyncSession, leads: Iterable[Lead]) -> frozenset[int]:
    """ТЕСТ-2: клиенты-«Тестовые» среди лидов страницы — для метки в строках.

    Без `?test=all` пусто: таких лидов в выдаче нет."""
    if not test_scope.show_all():
        return frozenset()
    ids = {lead.client_id for lead in leads if lead.client_id is not None}
    if not ids:
        return frozenset()
    found = await session.scalars(
        select(Client.id).where(Client.id.in_(ids), Client.is_test.is_(True))
    )
    return frozenset(found)


async def identity_flags(
    session: AsyncSession, lead_ids: Sequence[int]
) -> dict[int, IdentityFlags]:
    """Одним запросом на страницу: у лида есть ник Telegram и/или номер из бота (PL-1)."""
    if not lead_ids:
        return {}
    stmt = (
        select(
            TelegramIdentity.lead_id,
            func.bool_or(TelegramIdentity.phone_e164.is_not(None)),
            func.bool_or(TelegramIdentity.tg_username.is_not(None)),
        )
        .where(TelegramIdentity.lead_id.in_(lead_ids))
        .group_by(TelegramIdentity.lead_id)
    )
    return {
        lead_id: IdentityFlags(phone=bool(has_phone), telegram=bool(has_nick))
        for lead_id, has_phone, has_nick in (await session.execute(stmt)).all()
    }


async def tg_phone(session: AsyncSession, lead_id: int) -> str | None:
    """Номер, которым лид поделился кнопкой в боте (Q-020), E.164."""
    stmt = select(TelegramIdentity.phone_e164).where(TelegramIdentity.lead_id == lead_id)
    value: str | None = (await session.scalars(stmt)).first()
    return value


async def client_primary_phone(session: AsyncSession, client_id: int | None) -> str | None:
    """Телефон основного контакта клиента лида (Q-011) — рядом с номером из Telegram."""
    if client_id is None:
        return None
    stmt = select(ClientContact.phone_e164).where(
        ClientContact.client_id == client_id, ClientContact.is_primary.is_(True)
    )
    value: str | None = (await session.scalars(stmt)).first()
    return value

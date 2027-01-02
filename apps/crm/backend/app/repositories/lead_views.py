"""One source of lead views (LID-1): the list and the counters use the same SQL predicates.

Views: `waiting` (an open lead whose last incoming message or web request is newer than the last
human reply; a lead the bot is handling does not wait), `mine`, `unassigned`
(a lead the bot handles without a manager is in neither waiting nor unassigned),
`overdue` (waiting and past the first-response deadline or the handoff SLA), `all` (open) and
`closed` (spam/test/duplicate/partner, handed to a partner, lost, won), `team` (LID-4: an open lead
owned by a person of a zone the viewer holds; nobody else has the view). A client conversation
(stage `customer`) stays open: its unanswered messages are real work.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Final, Literal, get_args

from sqlalchemy import ColumnElement, String, and_, case, cast, desc, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.auth import AuditLog
from app.models.inbound_mail import InboundMail
from app.models.leads import Conversation, Lead, Message
from app.models.qualification import StageTransition
from app.repositories import lead_mail, lead_status, lead_team, lead_visibility

LeadView = Literal["waiting", "mine", "unassigned", "overdue", "all", "closed", "team"]
VIEWS: Final[tuple[str, ...]] = get_args(LeadView)
CLOSED_STAGES: Final = ("lost", "won")


def is_closed() -> ColumnElement[bool]:
    return or_(Lead.discarded_kind.is_not(None), Lead.stage.in_(CLOSED_STAGES))


def is_open() -> ColumnElement[bool]:
    return ~is_closed()


def bot_handles() -> ColumnElement[bool]:
    """The bot owns the conversation: it answers by itself, no manager is needed yet. The lead
    becomes «Без менеджера» / «Ждут ответа» when the bot hands over (`owner_mode` leaves `bot`);
    web requests are created paused, so they count at once. A web request the bot answers after
    the client came to Telegram keeps its first-response deadline: no manager took it yet, so it
    stays in the manager views until someone is assigned (WEB-LEAD-TG-BOT)."""
    return and_(
        Lead.owner_mode == "bot",
        Lead.assigned_user_id.is_(None),
        Lead.first_response_due_at.is_(None),
    )


def waits_for_reply() -> ColumnElement[bool]:
    """The lead wrote after the last human reply (or nobody ever replied), and the bot has not
    answered it either."""
    wrote_last = and_(
        Lead.last_lead_msg_at.is_not(None),
        or_(Lead.last_human_msg_at.is_(None), Lead.last_lead_msg_at > Lead.last_human_msg_at),
    )
    bot_answered = and_(
        Lead.owner_mode == "bot",
        Lead.last_bot_msg_at.is_not(None),
        Lead.last_bot_msg_at >= Lead.last_lead_msg_at,
    )
    return and_(wrote_last, ~bot_answered, ~bot_handles())


def _web_deadline_passed() -> ColumnElement[bool]:
    """Web request nobody took, past `first_response_due_at` (`services/web_lead_sla.overdue`)."""
    return and_(
        Lead.first_response_due_at.is_not(None),
        Lead.first_response_due_at <= func.now(),
        Lead.assigned_user_id.is_(None),
    )


def predicate(view: str, me: int) -> ColumnElement[bool]:
    if view == "closed":
        return is_closed()
    if view == "all":
        return is_open()
    if view == "mine":
        return and_(is_open(), Lead.assigned_user_id == me)
    if view == "team":
        return and_(is_open(), Lead.assigned_user_id.in_(lead_team.team_ids(me)))
    if view == "unassigned":
        return and_(is_open(), Lead.assigned_user_id.is_(None), ~bot_handles())
    waiting = and_(is_open(), waits_for_reply())
    if view == "waiting":
        return waiting
    if view == "overdue":
        # A web request past its deadline is overdue even when the bot has answered it: the
        # deadline is the manager's first answer and the reminder is sent either way.
        return or_(and_(waiting, lead_status.overdue()), and_(is_open(), _web_deadline_passed()))
    raise ValueError(f"unknown lead view: {view}")


def came_by_site_form() -> ColumnElement[bool]:
    """The lead was created by the site form, so its first request is the client's first message
    although it is stored only on the card. The audit record of the creation is the one durable
    mark: the source, the consent version and the deadline all change later."""
    return exists().where(
        AuditLog.entity_type == "lead",
        AuditLog.entity_id == cast(Lead.id, String),
        AuditLog.action == "lead.create_web",
    )


def _unanswered_since() -> ColumnElement[datetime]:
    """The moment of the first inbound (message, letter, site request) left without our answer:
    a client who writes again does not become the freshest one. The bot's reply is an answer only
    in a conversation the bot leads and no manager's deadline is running on (`waits_for_reply`)."""
    answered = func.greatest(
        Lead.last_human_msg_at,
        case(
            (
                and_(Lead.owner_mode == "bot", Lead.first_response_due_at.is_(None)),
                Lead.last_bot_msg_at,
            )
        ),
    )

    def after(at: ColumnElement[datetime]) -> ColumnElement[bool]:
        return or_(answered.is_(None), at > answered)

    message = (
        select(func.min(Message.created_at))
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Conversation.lead_id == Lead.id,
            Message.role == "lead",
            # the copy of the site request saved for the bot is not a new inbound
            Message.meta["saved_request"].is_(None),
            after(Message.created_at.expression),
        )
        .correlate(Lead)
        .scalar_subquery()
    )
    letter = (
        select(func.min(InboundMail.received_at))
        .where(
            lead_mail.of_lead(Lead.id),
            InboundMail.status != "spam",
            after(InboundMail.received_at.expression),
        )
        .correlate(Lead)
        .scalar_subquery()
    )
    site = case((and_(came_by_site_form(), after(Lead.created_at.expression)), Lead.created_at))
    return func.coalesce(func.least(message, letter, site), Lead.last_lead_msg_at, Lead.created_at)


def waiting_since_value() -> ColumnElement[datetime | None]:
    """The column «Ждёт»: since when the client waits for our answer, null - does not wait.
    «Waits» is exactly the rule of the «Ждут ответа» and «Просроченные» views. The field of the
    lead row and the sort of the column are this one expression."""
    waits = or_(predicate("waiting", 0), predicate("overdue", 0))
    return case((waits, _unanswered_since()))


async def waiting_since(session: AsyncSession, lead_ids: Sequence[int]) -> dict[int, datetime]:
    """`waiting_since_value` of these leads in one query; a lead that does not wait is absent."""
    if not lead_ids:
        return {}
    value = waiting_since_value()
    stmt = select(Lead.id, value).where(Lead.id.in_(lead_ids), value.is_not(None))
    return {row[0]: row[1] for row in await session.execute(stmt) if row[1] is not None}


async def counts(session: AsyncSession, me: int) -> dict[str, int | None]:
    """All numbers in one query; `team` is `None` for a user who holds no zone (no such view)."""
    columns = [func.count().filter(predicate(view, me)).label(view) for view in VIEWS]
    stmt = select(*columns).where(Lead.erased_at.is_(None), lead_visibility.working())
    row = (await session.execute(stmt)).one()
    result: dict[str, int | None] = {view: int(row._mapping[view]) for view in VIEWS}
    if not await lead_team.holds_zone(session, me):
        result["team"] = None
    return result


HANDED_REASON: Final = "handed to a partner"


async def handed_to_partner(
    session: AsyncSession, company_id: int, limit: int = 50
) -> list[tuple[Lead, datetime]]:
    """Leads closed as «handed to a partner» company (LEAD-CLOSE-2), the latest first, with the
    moment of closing (the stage transition of the hand-over)."""
    closed_at = (
        select(func.max(StageTransition.created_at))
        .where(StageTransition.lead_id == Lead.id, StageTransition.reason == HANDED_REASON)
        .correlate(Lead)
        .scalar_subquery()
    )
    stmt = (
        select(Lead, func.coalesce(closed_at, Lead.updated_at).label("handed_at"))
        .where(
            Lead.discarded_kind == "handed_partner",
            Lead.handed_partner_company_id == company_id,
            Lead.erased_at.is_(None),
            lead_visibility.working(),
        )
        .order_by(desc("handed_at"), Lead.id.desc())
        .limit(limit)
    )
    return [(lead, at) for lead, at in (await session.execute(stmt)).all()]

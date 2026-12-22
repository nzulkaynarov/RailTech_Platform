"""RESP-3b: список «без ответственного» CRM и передача объекта в один шаг.

Без ответственного — объект, чей ответственный отключён, служебная запись или исчез: лид в работе у
человека, клиент,
открытая сделка, письмо «в работе». Видит и передаёт держатель «распоряжаться чужими лидами»
(`crm.leads.override`, по
роли — владелец платформы без набора не в счёте, DECISIONS 2026-12-21). Принять может действующий
сотрудник, ведущий лиды
(`team.works_leads`, одно правило с передачей лида и отключением)."""

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import ColumnElement, and_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.bus import events as bus_events
from app.domain.errors import ForbiddenError, NotFoundError, Reason, ValidationFailedError
from app.models.auth import User
from app.models.clients import Client
from app.models.deals import Deal
from app.models.inbound_mail import InboundMail
from app.models.leads import Lead
from app.repositories import users as users_repo
from app.schemas.unowned import UnownedItem, UnownedKind, UnownedPerson
from app.security import audit
from app.security.audit import Actor
from app.services import team
from app.services.user_handover import proposed_receiver

OVERRIDE: tuple[str, team.Level] = ("crm.leads.override", "full")
LIMIT = 200
CLOSED_STAGES = ("won", "customer", "lost", "unresponsive")


@dataclass(frozen=True, slots=True)
class Listing:
    items: list[UnownedItem]
    total: int
    proposed: dict[str, UnownedPerson]


async def require_holder(session: AsyncSession, user_id: int) -> None:
    if not await team.holds(session, user_id, *OVERRIDE, by_role=True):
        raise ForbiddenError(
            "only a holder of the capability «other people's leads» hands over unowned objects",
            reason=Reason.NOT_LEAD_OWNER,
        )


def _gone(owner_column: InstrumentedAttribute[int | None]) -> ColumnElement[bool]:
    """Ответственный есть, но действовать не может: нет человека, отключён или служебная запись."""
    return and_(
        owner_column.is_not(None),
        ~owner_column.in_(
            select(User.id).where(User.is_active.is_(True), User.is_service.is_(False))
        ),
    )


async def _names(session: AsyncSession, ids: Sequence[int]) -> dict[int, UnownedPerson]:
    if not ids:
        return {}
    rows = await session.execute(select(User.id, User.full_name).where(User.id.in_(set(ids))))
    return {i: UnownedPerson(id=i, name=n) for i, n in rows}


async def list_unowned(session: AsyncSession, who_id: int) -> Listing:
    await require_holder(session, who_id)
    leads = (
        await session.execute(
            select(Lead.id, Lead.display_name, Lead.assigned_user_id)
            .where(
                _gone(Lead.assigned_user_id),
                Lead.owner_mode == "human",
                Lead.erased_at.is_(None),
                Lead.stage.not_in(CLOSED_STAGES),
            )
            .order_by(Lead.id)
            .limit(LIMIT)
        )
    ).all()
    clients = (
        await session.execute(
            select(Client.id, Client.name, Client.owner_user_id)
            .where(_gone(Client.owner_user_id))
            .order_by(Client.id)
            .limit(LIMIT)
        )
    ).all()
    deals = (
        await session.execute(
            select(Deal.id, Deal.title, Deal.owner_user_id)
            .where(_gone(Deal.owner_user_id), Deal.stage == "open")
            .order_by(Deal.id)
            .limit(LIMIT)
        )
    ).all()
    mail = (
        await session.execute(
            select(InboundMail.id, InboundMail.subject, InboundMail.assignee_id)
            .where(
                _gone(InboundMail.assignee_id), InboundMail.status.in_(("in_work", "registering"))
            )
            .order_by(InboundMail.id)
            .limit(LIMIT)
        )
    ).all()
    owners = {r[2] for rows in (leads, clients, deals, mail) for r in rows if r[2] is not None}
    people = await _names(session, sorted(owners))
    items: list[UnownedItem] = []
    for kind, rows in (("lead", leads), ("client", clients), ("deal", deals), ("mail", mail)):
        items += [
            UnownedItem(kind=kind, id=r[0], title=r[1] or "", former=people.get(r[2]))  # type: ignore[arg-type]
            for r in rows
        ]
    proposed: dict[str, UnownedPerson] = {}
    for owner in owners:
        receiver = await proposed_receiver(session, owner)
        if receiver is not None:
            proposed[str(owner)] = (await _names(session, [receiver]))[receiver]
    return Listing(items[:LIMIT], len(items), proposed)


async def hand_over_one(
    session: AsyncSession, actor: Actor, kind: UnownedKind, object_id: int, to_user_id: int
) -> None:
    await require_holder(session, actor.user_id)  # type: ignore[arg-type]
    if not await team.works_leads(session, to_user_id):
        raise ValidationFailedError(
            "choose an active colleague",
            reason=Reason.INACTIVE_COLLEAGUE,
            field="to_user_id",
        )
    if kind == "lead":
        lead = await session.get(Lead, object_id, with_for_update=True)
        if lead is None or not await _is_gone(session, lead.assigned_user_id):
            raise NotFoundError("lead not found or has a responsible person")
        lead.assigned_user_id = to_user_id
        await bus_events.lead_updated(session, lead, actor, ["assigned_user"])
    elif kind == "client":
        client = await session.get(Client, object_id, with_for_update=True)
        if client is None or not await _is_gone(session, client.owner_user_id):
            raise NotFoundError("client not found or has a responsible person")
        client.owner_user_id = to_user_id
        await bus_events.client_updated(session, client, actor, ["owner"])
    elif kind == "deal":
        deal = await session.get(Deal, object_id, with_for_update=True)
        if deal is None or not await _is_gone(session, deal.owner_user_id):
            raise NotFoundError("deal not found or has a responsible person")
        deal.owner_user_id = to_user_id
    else:
        mail = await session.get(InboundMail, object_id, with_for_update=True)
        if mail is None or not await _is_gone(session, mail.assignee_id):
            raise NotFoundError("mail not found or has a responsible person")
        mail.assignee_id = to_user_id
    await audit.record(
        session, actor, "unowned.hand_over", kind, object_id, after={"to_user_id": to_user_id}
    )


async def _is_gone(session: AsyncSession, user_id: int | None) -> bool:
    if user_id is None:
        return False
    user = await users_repo.get(session, user_id)
    return user is None or not user.is_active or user.is_service

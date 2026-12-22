"""RESP-1: facts for the one rule «who may act on a lead» (`domain/lead_acting.py`) and the refusal.

Every lead action calls `require` (or `decide_for` when it only asks); nothing else decides.
A refusal carries `reason`, `who_can` (the owner and the holders of the capability by name) and an
optional `next`, the same generic payload the other systems reuse.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.errors import ForbiddenError, Reason
from app.domain.escalation import HANDED_OVER
from app.domain.lead_acting import Action, Decision, Facts, decide
from app.domain.stages import OwnerMode
from app.models.leads import Lead
from app.models.qualification import Escalation
from app.repositories import users as users_repo
from app.schemas.leads import LeadMyAccess, PersonRefOut
from app.security.principal import Principal
from app.services import lead_close_access, lead_parts, staff_deputy
from app.services import team as team_service
from app.services.escalation import OPEN_STATUSES
from app.services.lead_close_access import CloserAccess

OVERRIDE: tuple[str, team_service.Level] = ("crm.leads.override", "full")
WHO_CAN_LIMIT = 4


async def owner_works(session: AsyncSession, user_id: int) -> bool:
    """An owner who can act as one: works leads, or holds the «other people's leads» capability
    (the Director reads leads but leads some himself — his lead is not free for everybody)."""
    return await team_service.works_leads(session, user_id) or await team_service.holds(
        session, user_id, *OVERRIDE, by_role=True
    )


async def facts_for(session: AsyncSession, lead: Lead, who: Principal) -> Facts:
    owner_id = lead.assigned_user_id
    owner_free = owner_id is None or not await owner_works(session, owner_id)
    is_deputy = owner_id is not None and await staff_deputy.acts_for(
        session, who.user_id, owner_id, owner_may_be_inactive=True
    )
    human = lead.owner_mode == OwnerMode.HUMAN
    claimable = not human
    if claimable and owner_id not in (None, who.user_id):
        escalation = await lead_parts.active_escalation(session, lead.id)
        # A hand-over names one colleague: only he (or his deputy) takes it (D17G-1).
        claimable = not (
            escalation is not None
            and escalation.status in OPEN_STATUSES
            and HANDED_OVER in (escalation.reason_codes or [])
        )
    return Facts(
        user_id=who.user_id,
        owner_id=owner_id,
        owner_free=owner_free,
        is_deputy=is_deputy,
        holds_override=await team_service.holds(session, who.user_id, *OVERRIDE, by_role=True),
        holds_zone=await lead_close_access.holds_lead_zone(session, who.user_id),
        owner_in_zone=await lead_close_access.holds_owner_zone(session, lead, who),
        works_leads=await team_service.works_leads(session, who.user_id),
        claimable=claimable,
        human_led=human and owner_id is not None,
        closed_unowned=lead_close_access.current_owner(lead) is None,
    )


@dataclass(frozen=True, slots=True)
class RowAccess:
    """What a list row offers: each flag is the `decide` answer for the same action."""

    take: bool = False
    hand_over: bool = False
    create_request: bool = False


async def row_access(
    session: AsyncSession,
    leads: Sequence[Lead],
    who: Principal,
    escalations: Mapping[int, Escalation],
) -> dict[int, RowAccess]:
    """«Взять», «Разобрать» and «Создать заявку» of the rows of a list: the same `decide`, with
    the facts about the asker computed once and the facts about each owner cached."""
    works = await team_service.works_leads(session, who.user_id)
    override = await team_service.holds(session, who.user_id, *OVERRIDE, by_role=True)
    owner_free: dict[int | None, bool] = {None: True}
    deputy: dict[int, bool] = {}
    rows: dict[int, RowAccess] = {}
    for lead in leads:
        owner = lead.assigned_user_id
        if owner not in owner_free:
            owner_free[owner] = not await owner_works(session, owner)  # type: ignore[arg-type]
        if owner is not None and owner not in deputy:
            deputy[owner] = await staff_deputy.acts_for(
                session, who.user_id, owner, owner_may_be_inactive=True
            )
        human = lead.owner_mode == OwnerMode.HUMAN
        escalation = escalations.get(lead.id)
        handed = (
            escalation is not None
            and escalation.status in OPEN_STATUSES
            and HANDED_OVER in (escalation.reason_codes or [])
        )
        facts = Facts(
            user_id=who.user_id,
            owner_id=owner,
            owner_free=owner_free[owner],
            is_deputy=owner is not None and deputy[owner],
            holds_override=override,
            works_leads=works,
            claimable=not human and not (handed and owner not in (None, who.user_id)),
            human_led=human and owner is not None,
        )
        rows[lead.id] = RowAccess(
            take=decide(facts, Action.TAKE).allowed and not (human and owner == who.user_id),
            hand_over=decide(facts, Action.HAND_OVER).allowed,
            create_request=decide(facts, Action.CREATE_REQUEST).allowed,
        )
    return rows


async def decide_for(session: AsyncSession, lead: Lead, who: Principal, action: Action) -> Decision:
    return decide(await facts_for(session, lead, who), action)


async def who_can(session: AsyncSession, lead: Lead, who: Principal) -> list[PersonRefOut]:
    """Names to show in a refusal: the owner first, then the holders of the capability."""
    people: list[PersonRefOut] = []
    owner = lead.assigned_user_id
    if owner is not None:
        user = await users_repo.get(session, owner)
        if user is not None and user.is_active and not user.is_service:
            people.append(PersonRefOut(id=user.id, name=user.full_name))
    section, level = OVERRIDE
    for member in await team_service.by_section(session, section, level, skip_service=True):
        if member.id != who.user_id and all(p.id != member.id for p in people):
            people.append(PersonRefOut(id=member.id, name=member.full_name))
    return people[:WHO_CAN_LIMIT]


async def require(session: AsyncSession, lead: Lead, who: Principal, action: Action) -> Decision:
    """The decision, or a 403 `not_lead_owner` that names who can do it."""
    decision = await decide_for(session, lead, who, action)
    if decision.allowed:
        return decision
    people = await who_can(session, lead, who)
    raise ForbiddenError(
        "only the lead owner, a deputy or a holder of the capability can do this",
        reason=Reason.NOT_LEAD_OWNER,
        who_can=[p.model_dump() for p in people],
        assigned_user_name=await lead_parts.user_name(session, lead.assigned_user_id),
    )


async def require_owner(
    session: AsyncSession, lead: Lead, who: Principal, action: Action
) -> int | None:
    """`require`, returning the owner the actor works for (journaled «за кого») or `None`."""
    return (await require(session, lead, who, action)).on_behalf_of


async def creator_as_owner(session: AsyncSession, who: Principal) -> int | None:
    """Who becomes the owner of a lead `who` creates: a person, never a service account — a lead
    made by a service account stays without a manager («Без менеджера»)."""
    user = await users_repo.get(session, who.user_id)
    return None if user is None or user.is_service else who.user_id


async def person_or_none(session: AsyncSession, user_id: int | None) -> int | None:
    """`user_id` when it is a person; a service account (or nobody) gives `None`."""
    if user_id is None:
        return None
    user = await users_repo.get(session, user_id)
    return None if user is None or user.is_service else user_id


def assign_needs_take(lead: Lead, team_hand_over: bool) -> bool:
    """«Передать коллеге» needs a lead a person leads; a zone holder may also hand a paused one."""
    return lead.owner_mode != OwnerMode.HUMAN and not (
        team_hand_over and lead.owner_mode == OwnerMode.PAUSED
    )


def closer_of(decision: Decision) -> CloserAccess:
    return CloserAccess(decision.allowed, on_behalf=decision.on_behalf_of, led_by=decision.led_by)


async def require_closer(session: AsyncSession, lead: Lead, who: Principal) -> CloserAccess:
    """Close or discard: the one rule, with «закрыл … (вёл …)» for a lead led by somebody else."""
    return closer_of(await require(session, lead, who, Action.CLOSE))


async def my_access(session: AsyncSession, lead: Lead, who: Principal) -> LeadMyAccess:
    """What the card may offer (LEAD-CLOSE-PATH, RESP-1): every button and the editor come from the
    same `decide` the server runs on the action; the screen decides nothing itself."""
    facts = await facts_for(session, lead, who)
    allowed = {a: decide(facts, a) for a in Action}
    close = allowed[Action.CLOSE]
    mine = lead.assigned_user_id == who.user_id and lead.owner_mode == OwnerMode.HUMAN
    led_by = close.led_by or close.on_behalf_of
    reply = allowed[Action.REPLY].allowed
    take = allowed[Action.TAKE].allowed and not mine
    return LeadMyAccess(
        close=close.allowed,
        discard=allowed[Action.DISCARD].allowed and lead.discarded_kind is None,
        take=take,
        reply=reply,
        reassign=allowed[Action.ASSIGN].allowed
        and not assign_needs_take(lead, facts.owner_in_zone),
        create_request=allowed[Action.CREATE_REQUEST].allowed,
        edit=allowed[Action.EDIT].allowed,
        hand_over=allowed[Action.HAND_OVER].allowed,
        snooze=allowed[Action.SNOOZE].allowed,
        return_to_bot=allowed[Action.RETURN_TO_BOT].allowed,
        led_by_user_id=led_by,
        led_by_name=await lead_parts.user_name(session, led_by) if led_by is not None else None,
        who_can=[] if reply else await who_can(session, lead, who),
    )

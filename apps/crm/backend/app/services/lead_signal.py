"""LEAD-SIGNAL-1: facts for the order in `domain/lead_signal.py`.

«Who can act on leads» is not decided here: a zone person passes by `team.works_leads` and the
owner of a taken lead by `lead_acting.owner_works` (program RESPONSIBLE).
"""

from dataclasses import dataclass

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain import lead_signal as rules
from app.models.auth import User
from app.models.leads import Lead
from app.repositories import lead_team
from app.repositories import platform_roles as platform_roles_repo
from app.repositories import users as users_repo
from app.services import lead_acting, team

logger = structlog.get_logger(__name__)


def _can_act(user: User) -> bool:
    return rules.can_act(
        is_active=user.is_active, is_service=user.is_service, invited=user.must_change_password
    )


async def _wants(session: AsyncSession, user_id: int) -> bool:
    """A person who can act and has not switched lead signals off."""
    user = await session.get(User, user_id)
    return user is not None and _can_act(user) and user.notify_leads


async def _invited_receiver(session: AsyncSession, user_id: int) -> bool:
    """He would receive the signal, but has not come to the Platform yet."""
    user = await session.get(User, user_id)
    return (
        user is not None
        and user.must_change_password
        and user.notify_leads
        and await team.works_leads(session, user_id)
    )


async def _platform_owner(session: AsyncSession) -> int | None:
    """The fallback of last resort; his «about leads» switch does not lose a client's request."""
    owners = await session.scalars(select(User).where(User.is_platform_owner).order_by(User.id))
    return next((u.id for u in owners if _can_act(u)), None)


async def _settings_keeper(session: AsyncSession) -> int | None:
    """No zone person and no marked owner: one employee who manages the settings (section
    `company.settings`, or the base role `admin` of a record without Platform roles), smallest
    id."""
    holders = {m.id for m in await team.by_section(session, "company.settings", "full")}
    held = await platform_roles_repo.roles_by_user(session)
    base = await users_repo.roles_by_user(session)
    return min(
        (
            u.id
            for u in await users_repo.list_users(session)
            if _can_act(u)
            and (u.id in holders or (not held.get(u.id) and "admin" in base.get(u.id, [])))
        ),
        default=None,
    )


async def _last_resort(session: AsyncSession) -> int | None:
    owner = await _platform_owner(session)
    if owner is not None:
        return owner
    keeper = await _settings_keeper(session)
    logger.warning("lead_signal_no_platform_owner", recipient_user_id=keeper)
    return keeper


@dataclass(frozen=True, slots=True)
class Desk:
    """The route of a new request and who can receive or oversee it."""

    route: rules.Route | None
    receivers: set[int]
    overseers: set[int]
    #: Nobody in the zones can take the request, but somebody named there is only «invited».
    waiting_for_first_sign_in: bool = False


async def desk(session: AsyncSession) -> Desk:
    zones = await lead_team.seats(session)
    receivers: set[int] = set()
    overseers: set[int] = set()
    invited = False
    for seats in zones:
        for user_id in (seats.responsible, seats.deputy):
            if user_id is None:
                continue
            if await _wants(session, user_id) and await team.works_leads(session, user_id):
                receivers.add(user_id)
            elif await _invited_receiver(session, user_id):
                invited = True
        if seats.curator is not None and await _wants(session, seats.curator):
            overseers.add(seats.curator)
    route = rules.pick(zones, receivers, None)
    if route is not None:
        return Desk(route, receivers, overseers)
    return Desk(
        rules.pick([], receivers, await _last_resort(session)),
        receivers,
        overseers,
        waiting_for_first_sign_in=invited,
    )


async def one_responsible(session: AsyncSession, preferred: int | None) -> int | None:
    """One person for a signal about a client: `preferred` while he can act, else the one a new
    request would go to. Never everybody."""
    if preferred is not None:
        user = await session.get(User, preferred)
        if user is not None and _can_act(user):
            return preferred
    route = (await desk(session)).route
    return route.user_id if route is not None else None


async def recipients(
    session: AsyncSession, lead: Lead, *, repeat: bool = False, overdue: bool = False
) -> list[int]:
    """User ids the signal about `lead` goes to."""
    owner = lead.assigned_user_id
    if (
        repeat
        and owner is not None
        and await _wants(session, owner)
        and await lead_acting.owner_works(session, owner)
    ):
        return [owner]
    found = await desk(session)
    if found.route is None:
        logger.warning("lead_signal_nobody", lead_id=lead.id)
        return []
    if overdue:
        return rules.overdue_recipients(found.route, found.receivers, found.overseers)
    return [found.route.user_id]

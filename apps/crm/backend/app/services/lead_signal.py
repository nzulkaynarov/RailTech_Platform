"""LEAD-SIGNAL-1: facts for the order in `domain/lead_signal.py`.

«Who can act on leads» is not decided here: a zone person passes by `team.works_leads` and the
owner of a taken lead by `lead_acting.owner_works` (program RESPONSIBLE).
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain import lead_signal as rules
from app.models.auth import User
from app.models.leads import Lead
from app.repositories import lead_team
from app.services import lead_acting, team


async def _wants(session: AsyncSession, user_id: int) -> bool:
    """Active person (not a service account) who has not switched lead signals off."""
    user = await session.get(User, user_id)
    return user is not None and user.is_active and not user.is_service and user.notify_leads


async def _platform_owner(session: AsyncSession) -> int | None:
    """The fallback of last resort; his «about leads» switch does not lose a client's request."""
    return await session.scalar(
        select(User.id)
        .where(User.is_platform_owner, User.is_active, User.is_service.is_(False))
        .order_by(User.id)
        .limit(1)
    )


async def _zone_facts(
    session: AsyncSession,
) -> tuple[rules.Route | None, set[int], set[int]]:
    """The route of a new request, who can receive and who can oversee."""
    zones = await lead_team.seats(session)
    receivers: set[int] = set()
    overseers: set[int] = set()
    for seats in zones:
        for user_id in (seats.responsible, seats.deputy):
            if (
                user_id is not None
                and await _wants(session, user_id)
                and await team.works_leads(session, user_id)
            ):
                receivers.add(user_id)
        if seats.curator is not None and await _wants(session, seats.curator):
            overseers.add(seats.curator)
    route = rules.pick(zones, receivers, await _platform_owner(session))
    return route, receivers, overseers


async def route_of_new_request(session: AsyncSession) -> rules.Route | None:
    route, _, _ = await _zone_facts(session)
    return route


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
    route, receivers, overseers = await _zone_facts(session)
    if route is None:
        return []
    if overdue:
        return rules.overdue_recipients(route, receivers, overseers)
    return [route.user_id]

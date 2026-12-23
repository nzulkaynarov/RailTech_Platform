"""The team of a zone holder (LID-4): people of the zones the user holds.

A lead zone («first_contact», «sales») is held by its responsible person or deputy (active, inside
its term). The team is every person named in those zones (responsible, deputy, curator) except
the holder. One source for the «Team» lead view, its counter and the hand-over right.
"""

from typing import Final

from sqlalchemy import ColumnElement, Date, Select, and_, exists, func, or_, select, union
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.lead_signal import ZoneSeats
from app.models.responsibility_zones import ResponsibilityZone as Zone

_TZ: Final = "Asia/Tashkent"
# Zones of the lead desk (registry codes): only their holders get the «Team» view and hand-overs.
LEAD_ZONES: Final = ("first_contact", "sales")


def _in_term() -> ColumnElement[bool]:
    today = func.timezone(_TZ, func.now()).cast(Date)
    return and_(
        Zone.is_active.is_(True),
        or_(Zone.valid_from.is_(None), Zone.valid_from <= today),
        or_(Zone.valid_to.is_(None), Zone.valid_to >= today),
    )


def _held(me: int) -> ColumnElement[bool]:
    return and_(
        Zone.code.in_(LEAD_ZONES),
        _in_term(),
        or_(Zone.responsible_user_id == me, Zone.deputy_user_id == me),
    )


def team_ids(me: int) -> Select[tuple[int]]:
    """SQL: ids of the people in the zones `me` holds, without `me`."""
    held = select(Zone.responsible_user_id, Zone.deputy_user_id, Zone.curator_user_id).where(
        _held(me)
    )
    sub = held.subquery()
    people = union(
        select(sub.c.responsible_user_id.label("uid")),
        select(sub.c.deputy_user_id.label("uid")),
        select(sub.c.curator_user_id.label("uid")),
    ).subquery()
    return select(people.c.uid).where(people.c.uid.is_not(None), people.c.uid != me)


async def seats(session: AsyncSession) -> list[ZoneSeats]:
    """People of the lead zones that are in term, in the order of `LEAD_ZONES` (first contact
    before sales)."""
    rows = await session.execute(
        select(
            Zone.code, Zone.responsible_user_id, Zone.deputy_user_id, Zone.curator_user_id
        ).where(Zone.code.in_(LEAD_ZONES), _in_term())
    )
    by_code = {code: ZoneSeats(resp, deputy, curator) for code, resp, deputy, curator in rows}
    return [by_code[code] for code in LEAD_ZONES if code in by_code]


async def holds_zone(session: AsyncSession, me: int) -> bool:
    """The user is responsible or deputy of an active zone: the «Team» view exists for him."""
    return bool(await session.scalar(select(exists().where(_held(me)))))


async def is_team_member(session: AsyncSession, me: int, user_id: int) -> bool:
    """`user_id` is in a zone `me` holds (and is not `me`)."""
    sub = team_ids(me).subquery()
    return bool(await session.scalar(select(exists().where(sub.c.uid == user_id))))

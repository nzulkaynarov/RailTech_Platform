"""LEAD-SIGNAL-1: who gets the signal about a web request. Pure order, one place in code.

A signal about a lead has one responsible person, never «everybody who works leads»:

1. new request (and a repeat one on a lead nobody takes): the responsible of the zone «first
   contact», then its deputy, then the zone «sales» the same way, then the last resort (the
   platform owner; without one, an employee who manages the settings);
2. «nobody took it in time»: the same person and the deputy of that zone; the curator only when
   there is no deputy to tell. Never more than two people.

Everywhere only a person who `can_act` counts.

Unassigned leads stay visible to everyone who works leads (lists, counters): only signals differ.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass


def can_act(*, is_active: bool, is_service: bool, invited: bool) -> bool:
    """One condition for every seat of the order. `invited` — the password is still temporary (the
    Platform shows the employee as «приглашён»): he does not use the Platform yet, and a request
    that only reaches him would settle there."""
    return is_active and not is_service and not invited


@dataclass(frozen=True, slots=True)
class ZoneSeats:
    """The people of one lead zone that is active and inside its term."""

    responsible: int | None = None
    deputy: int | None = None
    curator: int | None = None


@dataclass(frozen=True, slots=True)
class Route:
    """The one person the signal goes to; `seats` is his zone, `None` — the last resort."""

    user_id: int
    seats: ZoneSeats | None = None


def pick(
    zones: Sequence[ZoneSeats], can_receive: Collection[int], last_resort_id: int | None
) -> Route | None:
    """`zones` in the order of priority; `can_receive` — the people able to take the request now
    (act on leads and want the signal). Nobody in any zone — the last resort: a client's request is
    never lost."""
    for seats in zones:
        for user_id in (seats.responsible, seats.deputy):
            if user_id is not None and user_id in can_receive:
                return Route(user_id, seats)
    return None if last_resort_id is None else Route(last_resort_id)


def overdue_recipients(
    route: Route, can_receive: Collection[int], can_oversee: Collection[int]
) -> list[int]:
    """«Nobody took it in time»: the person who got the request and one more — the deputy of his
    zone; only if there is no other deputy able to receive, its curator (`can_oversee` — people who
    can act and want the signal; a curator need not work leads)."""
    seats = route.seats
    if seats is None:
        return [route.user_id]
    if seats.deputy is not None and seats.deputy != route.user_id and seats.deputy in can_receive:
        return [route.user_id, seats.deputy]
    if (
        seats.curator is not None
        and seats.curator != route.user_id
        and seats.curator in can_oversee
    ):
        return [route.user_id, seats.curator]
    return [route.user_id]

"""LEAD-SIGNAL-1: who gets the signal about a web request. Pure order, one place in code.

A signal about a lead has one responsible person, never «everybody who works leads»:

1. new request (and a repeat one on a lead nobody takes): the responsible of the zone «first
   contact», then its deputy, then the zone «sales» the same way, then the platform owner;
2. «nobody took it in time»: the same person, the deputy of that zone and its curator.

Unassigned leads stay visible to everyone who works leads (lists, counters): only signals differ.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ZoneSeats:
    """The people of one lead zone that is active and inside its term."""

    responsible: int | None = None
    deputy: int | None = None
    curator: int | None = None


@dataclass(frozen=True, slots=True)
class Route:
    """The one person the signal goes to; `seats` is his zone, `None` — the platform owner."""

    user_id: int
    seats: ZoneSeats | None = None


def pick(
    zones: Sequence[ZoneSeats], can_receive: Collection[int], owner_id: int | None
) -> Route | None:
    """`zones` in the order of priority; `can_receive` — the people able to take the request now
    (act on leads and want the signal). Nobody in any zone — the platform owner: a client's request
    is never lost."""
    for seats in zones:
        for user_id in (seats.responsible, seats.deputy):
            if user_id is not None and user_id in can_receive:
                return Route(user_id, seats)
    return None if owner_id is None else Route(owner_id)


def overdue_recipients(
    route: Route, can_receive: Collection[int], can_oversee: Collection[int]
) -> list[int]:
    """«Nobody took it in time»: the person who got the request, the deputy of his zone and the
    curator (`can_oversee` — active people who want the signal; a curator need not work leads)."""
    seats = route.seats
    if seats is None:
        return [route.user_id]
    recipients = [route.user_id]
    if seats.deputy is not None and seats.deputy in can_receive:
        recipients.append(seats.deputy)
    if seats.curator is not None and seats.curator in can_oversee:
        recipients.append(seats.curator)
    return list(dict.fromkeys(recipients))

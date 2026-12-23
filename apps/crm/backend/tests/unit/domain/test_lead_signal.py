"""LEAD-SIGNAL-1: the order of the one responsible person, pure rules."""

import pytest

from app.domain.lead_signal import Route, ZoneSeats, overdue_recipients, pick

FIRST = ZoneSeats(responsible=1, deputy=2, curator=5)
SALES = ZoneSeats(responsible=3, deputy=4, curator=6)
OWNER = 9


@pytest.mark.parametrize(
    ("can_receive", "expected"),
    [
        ({1, 2, 3, 4}, Route(1, FIRST)),
        ({2, 3, 4}, Route(2, FIRST)),
        ({3, 4}, Route(3, SALES)),
        ({4}, Route(4, SALES)),
        (set(), Route(OWNER)),
    ],
    ids=["first-contact", "its-deputy", "sales", "sales-deputy", "platform-owner"],
)
def test_order(can_receive: set[int], expected: Route) -> None:
    assert pick([FIRST, SALES], can_receive, OWNER) == expected


def test_empty_zones_and_no_owner_leave_nobody() -> None:
    assert pick([ZoneSeats()], {1}, None) is None


def test_overdue_goes_to_the_person_the_deputy_and_the_curator() -> None:
    assert overdue_recipients(Route(1, FIRST), {1, 2}, {5}) == [1, 2, 5]
    assert overdue_recipients(Route(1, FIRST), {1}, set()) == [1]
    assert overdue_recipients(Route(2, FIRST), {2}, {5}) == [2, 5]
    assert overdue_recipients(Route(OWNER), {1, 2}, {5}) == [OWNER]


def test_overdue_does_not_repeat_one_person_in_two_seats() -> None:
    seats = ZoneSeats(responsible=1, deputy=1, curator=1)
    assert overdue_recipients(Route(1, seats), {1}, {1}) == [1]

"""LEAD-SIGNAL-1: the order of the one responsible person, pure rules."""

from itertools import product

import pytest

from app.domain.lead_signal import Route, ZoneSeats, can_act, overdue_recipients, pick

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


def test_overdue_goes_to_the_person_and_the_deputy_without_the_curator() -> None:
    assert overdue_recipients(Route(1, FIRST), {1, 2}, {5}) == [1, 2]


def test_overdue_goes_to_the_curator_only_when_there_is_no_deputy_to_tell() -> None:
    assert overdue_recipients(Route(1, FIRST), {1}, {5}) == [1, 5]
    assert overdue_recipients(Route(2, FIRST), {2}, {5}) == [2, 5]  # the deputy got it himself
    assert overdue_recipients(Route(1, ZoneSeats(1, None, 5)), {1}, {5}) == [1, 5]
    assert overdue_recipients(Route(1, FIRST), {1}, set()) == [1]
    assert overdue_recipients(Route(OWNER), {1, 2}, {5}) == [OWNER]


def test_overdue_never_reaches_more_than_two_people() -> None:
    people = (None, 1, 2, 3)
    for responsible, deputy, curator in product(people, repeat=3):
        route = pick([ZoneSeats(responsible, deputy, curator)], {1, 2, 3}, OWNER)
        assert route is not None
        recipients = overdue_recipients(route, {1, 2, 3}, {1, 2, 3})
        assert 1 <= len(recipients) <= 2
        assert len(set(recipients)) == len(recipients)


def test_overdue_does_not_repeat_one_person_in_two_seats() -> None:
    seats = ZoneSeats(responsible=1, deputy=1, curator=1)
    assert overdue_recipients(Route(1, seats), {1}, {1}) == [1]


@pytest.mark.parametrize(
    ("is_active", "is_service", "invited", "expected"),
    [
        (True, False, False, True),
        (False, False, False, False),
        (True, True, False, False),
        (True, False, True, False),
    ],
    ids=["working", "disabled", "service", "invited"],
)
def test_who_can_act(is_active: bool, is_service: bool, invited: bool, expected: bool) -> None:
    assert can_act(is_active=is_active, is_service=is_service, invited=invited) is expected

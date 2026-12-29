"""SIGN-DEPUTY-2: the block and the warning name what actually stops the deputy; pure functions, no database."""

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.services.signing_resolve import Gap, Grant, Holder, find_gap, stalls

DAY = date(2026, 10, 20)
FIRST, LAST = date(2026, 10, 19), date(2026, 10, 26)


def _grant(
    user_id: int, limit: str | None = None, currency: str = "UZS", kinds: tuple[str, ...] = ("contract",)
) -> Grant:
    return Grant(
        id=uuid.uuid4(),
        crm_user_id=user_id,
        kinds=kinds,
        limit_amount=None if limit is None else Decimal(limit),
        limit_currency=None if limit is None else currency,
        basis="charter",
        basis_number=None,
        basis_date=None,
        valid_from=date(2026, 1, 1),
        valid_to=None,
    )


def _person(user_id: int, deputy: int | None = None, **changes: Any) -> Holder:
    period = (None, None) if deputy is None else (FIRST, LAST)
    holder = Holder(user_id, f"Person {user_id}", None, True, deputy, *period)
    return replace(holder, **changes)


SIGNER = _person(1, deputy=2)


@pytest.mark.parametrize(
    ("people", "grants", "deputy_id", "cause", "away"),
    [
        ([_person(2)], [], 2, "no_authority", False),
        ([_person(2)], [_grant(2, kinds=("act",))], 2, "no_authority", False),
        ([_person(2)], [_grant(2, "100")], 2, "limit", False),
        ([_person(2)], [_grant(2, "900", "USD")], 2, "currency", False),
        ([_person(2, is_active=False)], [_grant(2)], 2, "deputy_disabled", False),
        ([_person(2)], [_grant(2)], 2, "assigned", False),
        ([_person(2, deputy=1)], [_grant(2)], 2, "deputy_absent", False),  # mutual, he could sign himself
        ([_person(2, deputy=1)], [], 2, "no_authority", True),  # mutual, he could not
        ([_person(2, deputy=1)], [_grant(2, "100")], 2, "limit", True),
        ([_person(2, deputy=3), _person(3)], [_grant(2)], 2, "deputy_absent", False),  # his task goes further
        ([_person(2, deputy=3), _person(3)], [], 3, "no_authority", False),
        ([_person(2, deputy=3), _person(3)], [_grant(3)], 3, "assigned", False),
    ],
)
def test_the_cause_of_a_stall(
    people: list[Holder], grants: list[Grant], deputy_id: int, cause: str, away: bool
) -> None:
    found = stalls(
        kind="contract",
        amount=Decimal(500),
        currency="UZS",
        on_date=DAY,
        grants=[_grant(1), *grants],
        people={p.crm_user_id: p for p in [SIGNER, *people]},
    )

    stall = next(s for s in found if s.signer_id == 1)
    assert (stall.deputy_id, stall.cause, stall.deputy_away) == (deputy_id, cause, away)


def _until(day: int, **changes: Any) -> Grant:
    return replace(_grant(2), valid_to=date(2026, 10, day), **changes)


FROM_23 = replace(_grant(2), valid_from=date(2026, 10, 23))


@pytest.mark.parametrize(
    ("holder", "theirs", "deputy", "expected"),
    [
        (_grant(1), [], _person(2), Gap("no_authority")),
        (_grant(1), [_until(21)], _person(2), Gap("no_authority", partial=True)),
        (_grant(1), [_until(22), FROM_23], _person(2), None),  # two authorities cover the period together
        (_grant(1), [_until(21), FROM_23], _person(2), Gap("no_authority", partial=True)),  # a day is left out
        (_grant(1, "500"), [_grant(2, "100")], _person(2), Gap("limit")),
        (_grant(1), [_grant(2, "100")], _person(2), Gap("limit")),
        (_grant(1, "500"), [_grant(2, "900", "USD")], _person(2), Gap("currency")),
        (_grant(1), [_grant(2)], _person(2, deputy=1), Gap("deputy_absent")),
        (_grant(1), [], _person(2, deputy=1), Gap("no_authority", deputy_away=True)),
        (_grant(1), [_grant(2)], _person(2, is_active=False), Gap("deputy_disabled")),
        (_grant(1, "500"), [_grant(2, "500")], _person(2), None),
        (
            _grant(1),
            [_grant(2)],
            _person(2, deputy=3, deputy_from=date(2026, 11, 1), deputy_to=date(2026, 11, 2)),
            None,
        ),
        (replace(_grant(1), valid_to=date(2026, 10, 1)), [], _person(2), None),  # the holder signs nothing then
    ],
)
def test_the_warning_looks_at_the_period_of_the_replacement(
    holder: Grant, theirs: list[Grant], deputy: Holder, expected: Gap | None
) -> None:
    assert find_gap(1, 2, grants=[holder, *theirs], deputy=deputy, start=FIRST, end=LAST) == expected

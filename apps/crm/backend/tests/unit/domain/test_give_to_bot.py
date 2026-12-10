"""The rule of the signed link of a web request: when the waiting request goes to the bot."""

import pytest

from app.domain.stages import can_give_to_bot


@pytest.mark.parametrize(
    ("owner_mode", "assigned", "escalation", "expected"),
    [
        ("paused", None, False, True),  # nobody took it: the bot answers
        ("paused", 7, False, False),  # taken by assignment
        ("human", None, False, False),  # a manager leads it
        ("human", 7, False, False),
        ("paused", None, True, False),  # an open handoff
        ("bot", None, False, False),  # already the bot's
    ],
)
def test_only_a_request_nobody_took_goes_to_the_bot(
    owner_mode: str, assigned: int | None, escalation: bool, expected: bool
) -> None:
    assert can_give_to_bot(owner_mode, assigned, has_open_escalation=escalation) is expected

"""Лимит автоматических просьб о номере за лид (CHAN-3)."""

import pytest

from app.domain.phone_asks import (
    COUNTER_KEY,
    LINK_ENTRY_KEY,
    asks_done,
    asks_left,
    asks_only_at_handoff,
    counted,
)


@pytest.mark.parametrize(
    ("qualification", "limit", "left"),
    [
        (None, 2, True),
        ({}, 2, True),
        ({COUNTER_KEY: 1}, 2, True),
        ({COUNTER_KEY: 2}, 2, False),
        ({COUNTER_KEY: 7}, 2, False),
        ({COUNTER_KEY: 0}, 0, False),  # настройка 0 — автоматически не просим вовсе
        ({COUNTER_KEY: "x"}, 2, True),  # мусор в JSON не ломает бота
        ({COUNTER_KEY: -3}, 2, True),
    ],
)
def test_asks_left(qualification: dict[str, object] | None, limit: int, left: bool) -> None:
    assert asks_left(qualification, limit) is left


def test_counted_adds_one_and_keeps_the_rest() -> None:
    first = counted({"score": 5})
    assert first == {"score": 5, COUNTER_KEY: 1}
    assert asks_done(counted(first)) == 2


@pytest.mark.parametrize(
    ("reply_to", "qualification", "expected"),
    [
        ("telegram", None, True),
        (None, {LINK_ENTRY_KEY: "2026-12-15T10:00:00+00:00"}, True),
        ("email", {}, False),
        (None, None, False),
    ],
)
def test_asks_only_at_handoff(
    reply_to: str | None, qualification: dict[str, object] | None, expected: bool
) -> None:
    assert asks_only_at_handoff(reply_to, qualification) is expected

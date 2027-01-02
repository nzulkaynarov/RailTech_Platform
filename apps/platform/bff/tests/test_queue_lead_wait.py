"""The age of a lead's task row is the «Ждёт» of the list of leads (LEADS-WAIT-1)."""

from datetime import UTC, datetime
from typing import Any

import pytest

from app.feeds.queue import _lead_row

NOW = datetime(2026, 12, 10, tzinfo=UTC)
FIRST = "2026-12-07T00:00:00Z"
LAST = "2026-12-09T23:55:00Z"


@pytest.mark.parametrize("handed_by", [None, "передал делопроизводитель"])
def test_the_row_is_as_old_as_the_wait_of_the_lead(handed_by: str | None) -> None:
    lead: dict[str, Any] = {
        "id": 7,
        "display_name": "Demo",
        "created_at": "2026-12-01T00:00:00Z",
        "last_lead_msg_at": LAST,
        "waiting_since": FIRST,
        "escalation": {"created_at": LAST},
    }

    row = _lead_row(
        lead,
        "answer_lead",
        role_id="manager",
        why=None,
        due_at=None,
        now=NOW,
        handed_by=handed_by,
    )

    assert row.since == datetime(2026, 12, 7, tzinfo=UTC)
    assert "3 дн. назад" in str(row.item.subtitle)

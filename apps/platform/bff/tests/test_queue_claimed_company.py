"""A lead that only says it is a company's contact is labelled «not confirmed» (SEC-CRM-4)."""

from datetime import UTC, datetime
from typing import Any

from app.feeds.queue import _lead_row


def _reason(**lead: Any) -> str:
    row = _lead_row(
        {"id": 7, "display_name": "Demo", "created_at": "2026-12-01T00:00:00Z", **lead},
        "answer_lead",
        role_id="manager",
        why=None,
        due_at=None,
        now=datetime(2026, 12, 2, tzinfo=UTC),
    )
    return str(row.item.reason)


def test_an_unconfirmed_company_is_named_as_such() -> None:
    reason = _reason(client_id=None, unconfirmed_company="ООО Демо")
    assert reason == "называет себя контактом компании ООО Демо — не подтверждено"


def test_a_confirmed_company_loses_the_label() -> None:
    assert _reason(client_id=3, unconfirmed_company="ООО Демо") == "ваш клиент ждёт ответа"

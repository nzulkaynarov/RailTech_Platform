"""УВ-2: уведомления «действие за вами» лежат во вкладке «Решения»."""

import pytest

from app.feeds.notification_text import localized_title
from app.feeds.notifications import map_erp, tab_of


@pytest.mark.parametrize(
    "code",
    [
        "contract.email_failed",
        "invoice.email_failed",
        "act.email_failed",
        "invitation.email_failed",
        "supplier_order.email_failed",
        "delivery.email_failed",
        "contract.signed_client",
    ],
)
def test_actionable_mail_and_contract_events_are_decisions(code: str) -> None:
    assert tab_of(code) == "decisions"


def test_informational_document_events_stay_with_clients() -> None:
    assert tab_of("invoice.issued") == "clients"
    assert tab_of("integration.pairing_code_issued") == "system"


@pytest.mark.parametrize("language", ["en", "uz"])
@pytest.mark.parametrize(
    "code",
    [
        "contract.email_failed",
        "invoice.email_failed",
        "act.email_failed",
        "invitation.email_failed",
        "supplier_order.email_failed",
        "delivery.email_failed",
    ],
)
def test_mail_failure_titles_are_translated_and_keep_the_number(code: str, language: str) -> None:
    title = localized_title(code, {"number": "N-7", "to": "a@b.c", "reason": "x"}, language)
    assert title is not None
    assert "N-7" in title
    assert localized_title(code, {"number": "N-7"}, "ru") is None


# --- КОЛОКОЛ-1: решение по выполненному проекту действия не ждёт


def _row(event: str, deal_id: int | None) -> dict[str, object]:
    return {
        "id": 7,
        "event_code": event,
        "event_params": {"number": "ACT-1"},
        "title": "Письмо с актом ACT-1 не доставлено",
        "deal": deal_id,
        "is_read": False,
        "created_at": "2027-01-15T07:55:00Z",
    }


@pytest.mark.parametrize(
    ("stage", "complete", "needs_action"),
    [("CONTRACT_SIGNED", False, True), ("CLOSED_WON", True, False), ("CLOSED_LOST", False, False)],
)
def test_mail_failure_on_a_finished_project_is_no_longer_an_action(
    stage: str, complete: bool, needs_action: bool
) -> None:
    deals = {5: {"id": 5, "stage_code": stage, "execution_complete": complete}}
    item = map_erp(_row("act.email_failed", 5), deals)
    assert item is not None
    assert (item.needs_action, item.read) == (needs_action, not needs_action)


def test_information_and_dealless_rows_are_left_as_they_were() -> None:
    deals = {5: {"id": 5, "stage_code": "CLOSED_WON", "execution_complete": True}}
    info = map_erp(_row("invoice.issued", 5), deals)
    orphan = map_erp(_row("act.email_failed", None), deals)
    assert info is not None
    assert (info.needs_action, info.read) == (False, False)
    assert orphan is not None
    assert (orphan.needs_action, orphan.read) == (True, False)

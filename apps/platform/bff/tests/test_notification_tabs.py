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


# --- CLAIM-LATE-2: событие со своим правилом «сделано» шаг проекта не закрывает


def _claim(*, open_work: bool | None, read: bool = False, **extra: object) -> dict[str, object]:
    row = _row("delivery.line_disputed", 5)
    return row | {"open_work": open_work, "is_read": read, "handled_by": []} | extra


DONE_DEALS = {
    5: {"id": 5, "number": "PRJ-5", "stage_code": "CLOSED_WON", "execution_complete": True}
}


def test_a_claim_on_a_completed_project_is_open_work_of_its_holder() -> None:
    item = map_erp(_claim(open_work=True), DONE_DEALS)
    assert item is not None
    assert (item.read, item.needs_action) == (False, True)


def test_a_settled_claim_stays_closed() -> None:
    """ERP помечает строку прочитанной, когда итог записан (`notifications/done.py`)."""
    item = map_erp(_claim(open_work=True, read=True), DONE_DEALS)
    assert item is not None
    assert (item.read, item.needs_action) == (True, False)


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("ru", "PRJ-5 · претензию закрывают: Анна А., Борис Б., Вера В. и ещё 1"),
        ("en", "PRJ-5 · the claim is closed by: Анна А., Борис Б., Вера В. and 1 more"),
        ("uz", "PRJ-5 · eʼtirozni yopadi: Анна А., Борис Б., Вера В. va yana 1"),
    ],
)
def test_the_lead_without_the_right_hears_who_handles_it_and_has_no_task(
    language: str, expected: str
) -> None:
    people = [{"name": n, "assign": False} for n in ("Анна А.", "Борис Б.", "Вера В.", "Глеб Г.")]
    item = map_erp(_claim(open_work=False, handled_by=people), DONE_DEALS, language)
    assert item is not None
    assert (item.read, item.needs_action) == (False, False)
    assert item.subtitle == expected


def test_nobody_holds_the_right_names_who_can_give_it() -> None:
    row = _claim(open_work=False, handled_by=[{"name": "Анна А.", "assign": True}])
    item = map_erp(row, DONE_DEALS)
    assert item is not None
    assert item.subtitle == "PRJ-5 · назначить может: Анна А."


@pytest.mark.parametrize("code", ["act.email_failed", "payment.proof_received"])
def test_rows_without_their_own_rule_stay_closed_on_a_completed_project(code: str) -> None:
    item = map_erp(_row(code, 5) | {"open_work": None, "handled_by": []}, DONE_DEALS)
    assert item is not None
    assert (item.read, item.needs_action) == (True, False)

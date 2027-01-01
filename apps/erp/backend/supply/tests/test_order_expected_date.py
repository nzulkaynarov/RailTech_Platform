"""ORDER-DATE-1: «new expected date» for an order that is sent or confirmed and not fully received.

An overdue order asked to update the date and nothing could: the date was part of the draft. It is a fact that changes
during the order's life — a narrow action with a required reason, a line in the order history, and every reader of the
date follows.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.core import mail
from django.utils import timezone
from inventory.tests.support import api
from portal.services import partner_orders
from supply.models import SupplierOrder
from supply.tasks import notify_overdue_orders

pytestmark = pytest.mark.django_db

STOCK = "/api/v1/stock/"


def day(shift: int):
    return timezone.localdate() + timedelta(days=shift)


def _order(world, *, status="confirmed", expected=-3):
    response = api(world["supply"]).post(
        f"{STOCK}orders/",
        {"supplier_id": world["vendor"].pk, "lines": [{"product_id": world["rail"].pk, "quantity": 2}]},
        format="json",
    )
    order = SupplierOrder.objects.get(pk=response.json()["id"])
    order.status = status
    order.expected_date = day(expected)
    order.save()
    return order


def _change(world, order, *, who="supply", date=None, reason="Supplier called: the plant is late"):
    return api(world[who]).post(
        f"{STOCK}orders/{order.pk}/expected-date/",
        {"expected_date": (date or day(10)).isoformat(), "reason": reason},
        format="json",
    )


@pytest.mark.parametrize("status", ["sent", "confirmed"])
def test_an_open_order_gets_a_new_date_and_keeps_its_status(world, status):
    order = _order(world, status=status)
    response = _change(world, order)
    assert response.status_code == 200, response.json()
    body = response.json()
    assert (body["status"], body["expected_date"]) == (status, day(10).isoformat())
    assert (body["overdue"], body["days_overdue"]) == (False, None)
    assert body["actions"]["reschedule"] is True


def test_a_partly_received_order_can_be_rescheduled(world):
    order = _order(world)
    order.lines.update(received_quantity=1)
    assert _change(world, order).status_code == 200


@pytest.mark.parametrize(
    ("status", "code"),
    [("draft", "TRANSITION_NOT_ALLOWED"), ("received", "ORDER_CLOSED"), ("cancelled", "ORDER_CLOSED")],
)
def test_draft_received_and_cancelled_orders_are_refused(world, status, code):
    order = _order(world, status=status)
    response = _change(world, order)
    assert (response.status_code, response.json()["detail"]) == (409, code)
    order.refresh_from_db()
    assert order.expected_date == day(-3)
    detail = api(world["supply"]).get(f"{STOCK}orders/{order.pk}/").json()
    assert detail["actions"]["reschedule"] is False


@pytest.mark.parametrize("who", ["reader", "shipper", "outsider"])
def test_only_the_supply_right_changes_the_date(world, who):
    order = _order(world)
    assert _change(world, order, who=who).status_code == 403
    order.refresh_from_db()
    assert order.expected_date == day(-3)


def test_a_reader_is_not_offered_the_action(world):
    order = _order(world)
    detail = api(world["reader"]).get(f"{STOCK}orders/{order.pk}/").json()
    assert detail["actions"]["reschedule"] is False


@pytest.mark.parametrize(
    ("shift", "reason", "status_code", "code"),
    [
        (-1, "Late", 409, "EXPECTED_DATE_PAST"),
        (-10, "Late", 409, "EXPECTED_DATE_PAST"),
        (10, "   ", 400, "VALIDATION_FAILED"),
    ],
)
def test_the_new_date_and_the_reason_are_checked(world, shift, reason, status_code, code):
    order = _order(world)
    response = _change(world, order, date=day(shift), reason=reason)
    assert (response.status_code, response.json()["detail"]) == (status_code, code)


def test_the_same_date_is_not_a_change(world):
    order = _order(world, expected=5)
    response = _change(world, order, date=day(5))
    assert (response.status_code, response.json()["detail"]) == (409, "EXPECTED_DATE_UNCHANGED")
    assert not order.log.filter(kind="edited").exists()


def test_the_history_says_old_date_new_date_who_and_why(world):
    order = _order(world)
    body = _change(world, order).json()
    entry = [row for row in body["log"] if row["kind"] == "edited"][-1]
    assert entry["detail"] == (
        f"Ожидаемая дата: {day(-3):%d.%m.%Y} → {day(10):%d.%m.%Y}. Supplier called: the plant is late"
    )
    assert order.log.filter(kind="edited").get().user == world["supply"]


def test_everything_derived_from_the_date_follows(world):
    order = _order(world)
    assert notify_overdue_orders()["sent"] > 0
    assert api(world["supply"]).get(f"{STOCK}overdue/").json()["results"]

    assert _change(world, order).status_code == 200

    assert api(world["supply"]).get(f"{STOCK}overdue/").json()["results"] == []
    assert api(world["supply"]).get(f"{STOCK}orders/", {"overdue": "1"}).json()["results"] == []
    [pending] = api(world["supply"]).get(f"{STOCK}receipts/").json()["pending"]
    assert (pending["expected_date"], pending["overdue"]) == (day(10).isoformat(), False)
    order.refresh_from_db()
    assert order.overdue_notified_at is None, "a new lateness is told again"


def test_the_partners_request_to_move_is_closed_by_the_answer(world):
    order = _order(world, expected=5)
    SupplierOrder.objects.filter(pk=order.pk).update(
        partner_requested_date=day(12), partner_requested_at=timezone.now(), partner_requested_reason="Raw material"
    )
    assert _change(world, order, date=day(12)).status_code == 200
    order.refresh_from_db()
    assert (order.partner_requested_date, order.partner_requested_at, order.partner_requested_reason) == (
        None,
        None,
        "",
    )


def test_the_partner_sees_the_new_date_without_the_reason_and_gets_no_message(world):
    order = _order(world)
    mail.outbox.clear()
    assert _change(world, order).status_code == 200
    seen = partner_orders.get_partner_order(world["vendor"], order.pk)
    assert seen["expected_date"] == day(10)
    assert "plant is late" not in str(seen)
    assert mail.outbox == []


@pytest.mark.parametrize("status", ["sent", "confirmed"])
def test_order_editing_is_not_a_second_door_for_the_date(world, status):
    order = _order(world, status=status)
    url = f"{STOCK}orders/{order.pk}/"
    for value in (day(10).isoformat(), day(-10).isoformat(), None):
        response = api(world["supply"]).patch(url, {"expected_date": value}, format="json")
        assert (response.status_code, response.json()["detail"]) == (409, "EXPECTED_DATE_BY_ACTION")
    order.refresh_from_db()
    assert order.expected_date == day(-3)
    same = api(world["supply"]).patch(url, {"expected_date": day(-3).isoformat(), "note": "n"}, format="json")
    assert same.status_code == 200, same.json()

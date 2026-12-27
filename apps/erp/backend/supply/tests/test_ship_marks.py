"""SHIP-NEXT-1 (programs WAY-OUT and RESPONSIBLE): after the shipment somebody owes the next delivery mark.

* `ship_project` with `status` = `in_transit`, then `delivered`, goes to whoever shipped (and their deputy), else to
  every holder of `fulfillment.manage`; nobody else gets it, the card names whom to wait for.
* A project shipped or delivered before the warehouse rule (no stock shipments at all) is never sent back to order,
  reserve or ship.
* A partial shipment is visible in the card: shipped quantity per line and the trackings of every shipment.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from integration.models import CrmUserMapping
from inventory.models import Reservation
from inventory.tests.support import SHIPPER, api, staff
from inventory.tests.test_stock import _adjust, _reserve
from sales.models import Deal
from supply.tests.test_delivery_next import _card, _covering, _invoice
from supply.tests.test_supply_shortage_tasks import STOCK, _approved, _rows

from crm.constants import FulfillmentStatusCode
from crm.models import FulfillmentStatus

pytestmark = pytest.mark.django_db


def _reserved(world, quantity=10):
    _adjust(world, world["rail"], quantity)
    deal, _quote, (rail,) = _approved(world, [(world["rail"], quantity)])
    _invoice(deal)
    assert _reserve(world, deal, rail, quantity).status_code == 201
    return Deal.objects.get(pk=deal.pk), Reservation.objects.get(quote_item=rail)


def _ship(account, reservation, quantity=10, tracking=""):
    response = api(account).post(
        f"{STOCK}shipments/",
        {
            "deal_id": reservation.deal_id,
            "tracking": tracking,
            "lines": [{"reservation_id": reservation.pk, "quantity": quantity}],
        },
        format="json",
    )
    assert response.status_code == 201, response.content


def _marks(account, *crm_user_ids) -> list[tuple]:
    rows = _covering(account, *crm_user_ids) if crm_user_ids else _rows(account)
    return [(row["number"], row["status"]) for row in rows if row["kind"] == "ship_project" and "status" in row]


def _post_mark(account, deal, action):
    from django.utils import timezone

    response = api(account).post(
        f"/api/v1/crm/projects/{deal.pk}/delivery/",
        {"action": action, "on_date": timezone.localdate().isoformat()},
        format="multipart",
    )
    assert response.status_code == 200, response.content


def test_the_shipper_owes_the_marks_and_nobody_else(world):
    other = staff(world["seller"], "shipper2@demo.test", SHIPPER)
    deal, reservation = _reserved(world)
    _ship(world["shipper"], reservation, tracking="TRK-1")

    assert _marks(world["shipper"]) == [(deal.number, "in_transit")]
    (row,) = [row for row in _rows(world["shipper"], "ship_project")]
    assert row["shipped_by_viewer"] is True and row["note"] == "TRK-1" and row["date"]
    assert _marks(other) == []
    assert _marks(world["supply"]) == [], "a holder of the right who did not ship"
    card = _card(world, deal, "reader")
    assert (card["delivery_wait"], card["delivery_mark"], card["delivery_can_act"]) == ("mark", "in_transit", False)
    assert [person["id"] for person in card["who_can"]["mark_delivery"]] == [world["shipper"].pk]

    _post_mark(world["shipper"], deal, "in_transit")
    assert _marks(world["shipper"]) == [(deal.number, "delivered")]
    assert _card(world, deal)["delivery_mark"] == "delivered"

    _post_mark(world["shipper"], deal, "delivered")
    assert _marks(world["shipper"]) == []
    card = _card(world, deal)
    assert (card["delivery_wait"], card["delivery_mark"]) == (None, None)
    assert card["client_receives"]["change_delivery_term"] is None


def test_the_deputy_of_the_shipper_gets_the_row(world):
    other = staff(world["seller"], "shipper2@demo.test", SHIPPER)
    deal, reservation = _reserved(world)
    _ship(world["shipper"], reservation)
    CrmUserMapping.objects.update_or_create(user=world["shipper"], defaults={"crm_user_id": 701})

    (row,) = [row for row in _covering(other, 701) if row["kind"] == "ship_project"]

    assert (row["number"], row["acting_for"]) == (deal.number, 701)
    assert "shipped_by_viewer" not in row
    assert _marks(other, 999) == []


def test_unknown_shipper_leaves_the_mark_to_every_holder(world):
    other = staff(world["seller"], "shipper2@demo.test", SHIPPER)
    deal, reservation = _reserved(world)
    _ship(world["shipper"], reservation)
    world["shipper"].is_active = False
    world["shipper"].save(update_fields=["is_active"])

    assert _marks(other) == [(deal.number, "in_transit")]


@pytest.mark.parametrize(
    ("code", "wait", "mark"),
    [
        (FulfillmentStatusCode.SHIPPED, "mark", "in_transit"),
        (FulfillmentStatusCode.IN_TRANSIT, "mark", "delivered"),
        (FulfillmentStatusCode.DELIVERED, None, None),
    ],
)
def test_a_project_shipped_before_the_warehouse_is_not_sent_back(world, code, wait, mark):
    deal, _quote, _items = _approved(world, [(world["rail"], 10)])
    fulfillment = Deal.objects.get(pk=deal.pk).fulfillment
    fulfillment.status = FulfillmentStatus.objects.get(code=code)
    fulfillment.save(update_fields=["status"])

    card = _card(world, deal)

    assert (card["delivery_wait"], card["delivery_mark"]) == (wait, mark)
    assert card["missing_items"] == []
    assert _rows(world["supply"], "order_shortage") == []
    if mark:
        # no shipper is known: every holder, and the mark itself is accepted
        assert _marks(world["shipper"]) == [(deal.number, mark)]
        assert mark in _card(world, deal, "shipper")["fulfillment"]["actions"]
        _post_mark(world["shipper"], deal, mark)


def test_partial_shipments_are_visible_in_the_card(world):
    deal, reservation = _reserved(world)
    assert _card(world, deal)["shipment_trackings"] == []

    _ship(world["shipper"], reservation, 4, "TRK-1")
    _ship(world["shipper"], Reservation.objects.get(pk=reservation.pk), 3, "TRK-2")

    card = _card(world, deal)
    assert card["shipment_trackings"] == ["TRK-1", "TRK-2"]
    (line,) = card["delivery_lines"]
    assert (Decimal(line["quantity"]), Decimal(line["shipped_quantity"])) == (10, 7)
    assert card["delivery_wait"] == "shipment"
    assert _marks(world["shipper"]) == [], "no mark is owed until everything has left"


@pytest.mark.parametrize(
    "trackings",
    [("TRK-1", "TRK-2", "TRK-3", "TRK-4"), ("T1", "T1", "T1"), ("T1", "", "")],
    ids=["own-tracks", "one-shared-track", "one-track-of-three"],
)
def test_one_task_per_project_counts_the_shipments_instead_of_naming_one_track(world, trackings):
    deal, reservation = _reserved(world)
    quantities = (3, 3, 2, 2) if len(trackings) == 4 else (4, 3, 3)
    for quantity, tracking in zip(quantities, trackings, strict=True):
        _ship(world["shipper"], Reservation.objects.get(pk=reservation.pk), quantity, tracking)

    (row,) = [row for row in _rows(world["shipper"], "ship_project")]

    assert (row["number"], row["status"]) == (deal.number, "in_transit")
    assert (row["note"], row["shipment_count"]) == (None, len(trackings))

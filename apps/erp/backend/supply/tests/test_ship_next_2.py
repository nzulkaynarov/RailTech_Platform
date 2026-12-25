"""SHIP-NEXT-2 (programs WAY-OUT and RESPONSIBLE): findings of the stand walk of the shipment.

* A delivery mark never rewrites the waybill of an earlier shipment; a line keeps the waybills of its own shipments.
* The card names the first missing thing in the server's order: the contract before the invoice.
* A received order never says «ship» while the server would refuse, and names who issues the invoice.
* A claim or an acceptance is not recorded for goods that have not left.
"""

from __future__ import annotations

import pytest
from inventory.models import Reservation
from inventory.tests.support import api
from sales.models import DeliveryLine, Fulfillment
from supply.tests.test_delivery_next import _card, _received_order
from supply.tests.test_orders import _create, _line, locmem_mail  # noqa: F401
from supply.tests.test_ship_blocked import _draft_invoice, _no_documents
from supply.tests.test_ship_marks import _reserved, _ship
from supply.tests.test_supply_shortage_tasks import _approved

from crm.constants import FulfillmentStatusCode

pytestmark = pytest.mark.django_db

UPDATE_STATUS = "/api/v1/crm/fulfillments/update-status/"


def _mark(account, deal, action, waybill):
    from django.utils import timezone

    response = api(account).post(
        f"/api/v1/crm/projects/{deal.pk}/delivery/",
        {"action": action, "on_date": timezone.localdate().isoformat(), "waybill": waybill},
        format="multipart",
    )
    assert response.status_code == 200, response.content


def _two_shipments(world):
    deal, reservation = _reserved(world)
    _ship(world["shipper"], reservation, 4, "TRK-1")
    _ship(world["shipper"], Reservation.objects.get(pk=reservation.pk), 6, "TRK-2")
    return deal


def test_a_mark_does_not_rewrite_the_waybills_of_the_shipments(world):
    deal = _two_shipments(world)
    assert DeliveryLine.objects.get(deal=deal).tracking == "TRK-1, TRK-2"

    _mark(world["shipper"], deal, "in_transit", "TYPED")
    _mark(world["shipper"], deal, "delivered", "TYPED-AGAIN")

    assert Fulfillment.objects.get(deal=deal).tracking_number == "TRK-2"
    assert DeliveryLine.objects.get(deal=deal).tracking == "TRK-1, TRK-2"


def test_a_waybill_is_written_while_there_is_none_and_kept_after(world):
    deal, reservation = _reserved(world)
    _ship(world["shipper"], reservation)

    _mark(world["shipper"], deal, "in_transit", "W-1")
    _mark(world["shipper"], deal, "delivered", "W-2")

    assert Fulfillment.objects.get(deal=deal).tracking_number == "W-1"
    assert DeliveryLine.objects.get(deal=deal).tracking == "W-1"


def test_a_partial_shipment_gives_the_card_its_carrier(world):
    deal, reservation = _reserved(world)
    response = api(world["shipper"]).post(
        "/api/v1/stock/shipments/",
        {
            "deal_id": deal.pk,
            "tracking": "TRK-1",
            "carrier": "Demo Carrier",
            "lines": [{"reservation_id": reservation.pk, "quantity": 4}],
        },
        format="json",
    )
    assert response.status_code == 201, response.content

    card = _card(world, deal)

    assert card["fulfillment"]["status"] == FulfillmentStatusCode.PENDING
    assert card["fulfillment"]["carrier"] == "Demo Carrier"


def test_the_card_names_the_contract_before_the_invoice(world):
    deal, _quote, _items = _approved(world, [(world["rail"], 3)])
    _no_documents(deal)
    Fulfillment.objects.filter(deal=deal).delete()

    card = _card(world, deal)

    assert (card["delivery_wait"], card["delivery_needs_contract"], card["delivery_can_act"]) == (
        "invoice",
        True,
        False,
    )


def test_received_order_without_an_invoice_names_who_issues_it(world):
    deal, _quote, (rail,) = _approved(world, [(world["rail"], 10)])
    _draft_invoice(deal)

    (hint,) = _received_order(world, deal, rail)["ready_to_ship"]

    from crm.services.projects import invoice_issuers

    assert hint["wait"] == "invoice"
    assert [person["name"] for person in hint["who"]] == [person["name"] for person in invoice_issuers()]


def test_received_order_of_a_project_without_contract_and_invoice_does_not_promise_a_shipment(world):
    deal, _quote, (rail,) = _approved(world, [(world["rail"], 10)])
    _no_documents(deal)

    assert _received_order(world, deal, rail)["ready_to_ship"] == []


@pytest.mark.parametrize("status", [FulfillmentStatusCode.ACCEPTED, FulfillmentStatusCode.DISPUTED])
def test_goods_that_have_not_left_are_neither_accepted_nor_disputed(world, status):
    deal, _quote, _items = _approved(world, [(world["rail"], 3)])
    _no_documents(deal)
    admin = world["supply"]
    admin.is_superuser = True
    admin.save(update_fields=["is_superuser"])

    refused = api(admin).post(UPDATE_STATUS, {"deal_id": deal.pk, "status": status}, format="json")

    assert refused.status_code == 409, refused.content
    assert refused.json()["detail"] == "CONTRACT_NOT_SIGNED"
    fulfillment = Fulfillment.objects.get(deal=deal)
    assert (fulfillment.status.code, fulfillment.shipped_at) == (FulfillmentStatusCode.PENDING, None)


def test_the_client_sees_how_much_has_left_and_every_waybill(world):
    from portal.serializers import DeliveryLineSerializer
    from portal.tests.contract_support import check_response, component
    from sales.services.delivery_lines import shipments_by_item

    deal, reservation = _reserved(world)
    _ship(world["shipper"], reservation, 4, "TRK-1")
    line = DeliveryLine.objects.select_related("deal", "quote_item__product__domain_type").get(deal=deal)

    def seen() -> dict:
        context = {"shipments": shipments_by_item([line.quote_item_id])}
        data = dict(DeliveryLineSerializer(DeliveryLine.objects.get(pk=line.pk), context=context).data)
        assert not check_response(data, component("DeliveryLine"))
        return data

    partial = seen()
    assert (partial["status"], partial["shipped_quantity"], partial["tracking"]) == ("assembling", "4", "TRK-1")

    _ship(world["shipper"], Reservation.objects.get(pk=reservation.pk), 6, "TRK-2")

    full = seen()
    assert (full["status"], full["shipped_quantity"], full["tracking"]) == ("shipped", "10", "TRK-1, TRK-2")
    assert [(row["quantity"], row["tracking"], row["carrier"]) for row in full["shipments"]] == [
        ("4", "TRK-1", None),
        ("6", "TRK-2", None),
    ]

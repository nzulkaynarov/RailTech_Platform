"""SHIP-NEXT-2 (programs WAY-OUT and RESPONSIBLE): findings of the stand walk of the shipment.

* A delivery mark never rewrites the waybill of an earlier shipment; a line keeps the waybills of its own shipments.
* The card names the first missing thing in the server's order: the contract before the invoice.
* A received order never says «ship» while the server would refuse, and names who issues the invoice.
* A claim or an acceptance is not recorded for goods that have not left.
"""

from __future__ import annotations

import pytest
from integration.tests.world import add_act, lookup
from inventory.models import Reservation
from inventory.tests.support import api, staff
from sales.models import Deal, DeliveryLine, DeliveryLineStatus, Fulfillment, QuoteItem
from supply.tests.test_delivery_next import _card, _invoice, _received_order
from supply.tests.test_orders import _create, _line, locmem_mail  # noqa: F401
from supply.tests.test_ship_blocked import _cancel_contract, _draft_invoice, _no_documents
from supply.tests.test_ship_marks import _reserved, _ship
from supply.tests.test_supply_shortage_tasks import _approved

from crm.constants import ActStatusCode, DealStageCode, FulfillmentStatusCode, InvoiceStatusCode
from crm.models import DealStage, InvoiceStatus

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


@pytest.mark.parametrize("invoiced", [False, True])
def test_received_order_before_the_contract_is_signed_says_why_shipping_waits(world, invoiced):
    """WAY-ACCEPT-1: the contract is named first, then the invoice — the order of the refusal itself."""
    deal, _quote, (rail,) = _approved(world, [(world["rail"], 10)])
    _no_documents(deal)
    if invoiced:
        _invoice(deal)

    signer = staff(world["seller"], "signer@demo.test", ["contract.sign"])

    order = _received_order(world, deal, rail)

    assert order["ready_to_ship"] == []
    (hint,) = order["awaiting_contract"]
    assert (hint["number"], hint["is_project"]) == (deal.number, True)
    assert [person["name"] for person in hint["who"]] == [signer.get_full_name() or signer.get_username()]
    card = _card(world, deal)
    assert card["delivery_needs_contract"] is True and card["delivery_can_act"] is False


@pytest.mark.parametrize("stage", [DealStageCode.CALCULATING, DealStageCode.QUOTE_SENT])
def test_received_order_of_a_request_does_not_point_at_a_project_that_does_not_exist(world, stage):
    """WAY-ACCEPT-1: until the quote is accepted there is no project card, so the hint must not lead there."""
    deal, _quote, (rail,) = _approved(world, [(world["rail"], 10)], signed=False)
    _no_documents(deal)
    Deal.objects.filter(pk=deal.pk).update(stage=DealStage.objects.get(code=stage))
    staff(world["seller"], "signer@demo.test", ["contract.sign"])

    order = _received_order(world, deal, rail)

    assert order["ready_to_ship"] == []
    (hint,) = order["awaiting_contract"]
    assert (hint["is_project"], hint["who"]) == (False, [])
    assert api(world["supply"]).get(f"/api/v1/crm/projects/{deal.pk}/").status_code == 404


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


def _superuser(world):
    admin = world["supply"]
    admin.is_superuser = True
    admin.save(update_fields=["is_superuser"])
    return admin


def _set_status(account, deal, status):
    return api(account).post(UPDATE_STATUS, {"deal_id": deal.pk, "status": status}, format="json")


@pytest.mark.parametrize("status", [FulfillmentStatusCode.ACCEPTED, FulfillmentStatusCode.DISPUTED])
def test_reserved_goods_on_the_shelf_are_neither_accepted_nor_disputed(world, status):
    deal, _reservation = _reserved(world)  # signed, invoiced, 10 reserved, nothing shipped

    refused = _set_status(_superuser(world), deal, status)

    assert refused.status_code == 409, refused.content
    assert refused.json()["detail"] == "GOODS_NOT_SHIPPED"
    fulfillment = Fulfillment.objects.get(deal=deal)
    assert (fulfillment.status.code, fulfillment.shipped_at) == (FulfillmentStatusCode.PENDING, None)
    deal.refresh_from_db()
    assert deal.stage.code != DealStageCode.CLOSED_WON


@pytest.mark.parametrize("status", [FulfillmentStatusCode.ACCEPTED, FulfillmentStatusCode.DISPUTED])
@pytest.mark.parametrize("spoil", [_cancel_contract, _draft_invoice])
def test_delivered_goods_are_still_decided_when_a_document_changes_later(world, status, spoil):
    deal = _two_shipments(world)
    _mark(world["shipper"], deal, "delivered", "")
    spoil(deal)

    decided = _set_status(_superuser(world), deal, status)

    assert decided.status_code == 200, decided.content
    assert Fulfillment.objects.get(deal=deal).status.code == status


def test_lines_without_a_catalog_card_are_marked_and_then_accepted(world):
    deal, quote, _items = _approved(world, [(world["rail"], 3)])
    QuoteItem.objects.filter(quote=quote).update(product=None)

    _mark(world["shipper"], deal, "in_transit", "")
    _mark(world["shipper"], deal, "delivered", "")
    accepted = _set_status(_superuser(world), deal, FulfillmentStatusCode.ACCEPTED)

    assert accepted.status_code == 200, accepted.content


def _delivered(world):
    deal = _two_shipments(world)
    _mark(world["shipper"], deal, "delivered", "")
    return deal


def _finish(deal):
    """The project is done: the act is signed and the invoices are paid."""
    deal.invoices.update(status=lookup(InvoiceStatus, InvoiceStatusCode.PAID))
    add_act(deal, ActStatusCode.SIGNED)


def _lose(deal):
    Deal.objects.filter(pk=deal.pk).update(stage=lookup(DealStage, DealStageCode.CLOSED_LOST))


def test_a_delivered_project_waits_for_the_acceptance(world):
    deal = _delivered(world)

    assert _card(world, deal)["delivery_closing"] == "acceptance"


def test_a_done_project_waits_for_nothing(world):
    deal = _delivered(world)
    _finish(deal)

    card = _card(world, deal)

    assert (card["delivery_wait"], card["delivery_closing"]) == (None, None)


def test_a_lost_deal_has_no_project_card_to_wait_on(world):
    deal = _delivered(world)
    _lose(deal)

    assert api(world["supply"]).get(f"/api/v1/crm/projects/{deal.pk}/").status_code == 404


def test_an_open_claim_stays_on_a_done_project(world):
    deal = _delivered(world)
    _finish(deal)
    DeliveryLine.objects.filter(deal=deal).update(status=DeliveryLineStatus.DISPUTED)

    assert _card(world, deal)["delivery_closing"] == "claim"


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


@pytest.mark.parametrize(("held", "expected"), [(10, None), (4, {"reserved": "4", "total": "10"})])
def test_received_order_names_the_part_that_is_in_reserve(world, held, expected):
    """WAY-ACCEPT-2: «waits in reserve» is not said about the whole project when only a part of it is held."""
    deal, _quote, (rail,) = _approved(world, [(world["rail"], 10)])
    _draft_invoice(deal)
    _received_order(world, deal, rail)
    Reservation.objects.filter(deal=deal).update(quantity=held)

    from supply.services.orders import _shipping_hints

    (hint,) = _shipping_hints([deal], world["supply"])["ready_to_ship"]

    part = hint.get("part")
    assert (part and {"reserved": part["reserved"], "total": part["total"]}) == expected


def test_lines_in_different_units_count_positions_held_whole(world):
    deal, _quote, (rail, bolt) = _approved(world, [(world["rail"], 10), (world["bolt"], 5)])
    _draft_invoice(deal)
    _received_order(world, deal, rail)
    type(rail).objects.filter(pk=rail.pk).update(unit="м")
    type(bolt).objects.filter(pk=bolt.pk).update(unit="шт")

    from supply.services.orders import _reserved_part

    assert _reserved_part(deal) == {"reserved": "1", "total": "2", "unit": ""}

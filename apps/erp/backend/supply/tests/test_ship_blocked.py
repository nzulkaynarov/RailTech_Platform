"""SHIP-NEXT-1 (owner's rule): goods leave the warehouse only under a signed contract AND an issued invoice.

The rule is decided at the moment of the action: a fulfillment row that already exists permits nothing. Every entry point
refuses with the reason and the people who can lift it; facts about goods that have already left are still recorded.
"""

from __future__ import annotations

import pytest
from inventory.tests.support import api
from inventory.tests.test_stock import _adjust, _reserve
from sales.models import Deal, Fulfillment
from supply.tests.test_delivery_next import _card, _received_order, _ship_post
from supply.tests.test_orders import _create, _line, locmem_mail  # noqa: F401
from supply.tests.test_ship_marks import _marks, _post_mark, _reserved, _ship
from supply.tests.test_supply_shortage_tasks import STOCK, _approved, _rows

from crm.constants import ContractStatusCode, InvoiceStatusCode
from crm.models import ContractStatus, InvoiceStatus
from crm.tasks import auto_invoice_on_closed_won

pytestmark = pytest.mark.django_db

UPDATE_STATUS = "/api/v1/crm/fulfillments/update-status/"


def _draft_invoice(deal) -> None:
    status, _ = InvoiceStatus.objects.get_or_create(code=InvoiceStatusCode.DRAFT, defaults={"name": "Черновик"})
    deal.invoices.update(status=status)


def _cancel_contract(deal) -> None:
    status, _ = ContractStatus.objects.get_or_create(code=ContractStatusCode.CANCELLED, defaults={"name": "Отменён"})
    deal.contracts.update(status=status)


def _no_documents(deal) -> None:
    deal.invoices.all().delete()
    deal.contracts.all().delete()


def _delivery(account, deal, action="in_transit"):
    from django.utils import timezone

    return api(account).post(
        f"/api/v1/crm/projects/{deal.pk}/delivery/",
        {"action": action, "on_date": timezone.localdate().isoformat()},
        format="multipart",
    )


def _update_status(world, deal):
    return api(world["supply"]).post(UPDATE_STATUS, {"deal_id": deal.pk, "status": "SHIPPED"}, format="json")


#: Что сломано → код отказа и слово причины на карточке и экране склада.
BLOCKS = {
    "draft_invoice": (_draft_invoice, "INVOICE_NOT_ISSUED", "invoice"),
    "no_documents": (_no_documents, "CONTRACT_NOT_SIGNED", "contract"),
    "contract_cancelled": (_cancel_contract, "CONTRACT_NOT_SIGNED", "contract"),
}


def _assert_refused(response, code, deal):
    assert response.status_code == 409, response.content
    body = response.json()
    assert body["detail"] == code, body


@pytest.mark.parametrize("block", BLOCKS)
def test_stock_shipment_is_refused_although_the_fulfillment_exists(world, block):
    deal, reservation = _reserved(world)
    break_it, code, reason = BLOCKS[block]
    break_it(deal)
    assert Fulfillment.objects.filter(deal=deal).exists()

    refused = _ship_post(world, reservation)

    _assert_refused(refused, code, deal)
    assert refused.json()["project"] == deal.number and "who_can" in refused.json()
    listed = api(world["shipper"]).get(f"{STOCK}reservations/?request={deal.number}&deal_id={deal.pk}").json()
    assert listed["ship_blocked"]["reason"] == reason and listed["ship_blocked"]["project"] == deal.number


@pytest.mark.parametrize("block", BLOCKS)
def test_task_and_card_do_not_offer_a_blocked_shipment(world, block):
    deal, _reservation = _reserved(world)
    assert [row["number"] for row in _rows(world["shipper"], "ship_project")] == [deal.number]
    break_it, _code, reason = BLOCKS[block]

    break_it(deal)

    assert _rows(world["shipper"], "ship_project") == []
    card = _card(world, deal, "shipper")
    if reason == "invoice":
        assert card["delivery_wait"] == "invoice"
    else:
        assert card["delivery_needs_contract"] is True and card["delivery_can_act"] is False
    assert card["fulfillment"]["actions"] == []


@pytest.mark.parametrize("block", BLOCKS)
def test_delivery_mark_is_refused_before_the_goods_may_leave(world, block):
    deal, _quote, _items = _approved(world, [(world["rail"], 3)])
    _draft_invoice(deal) if block == "draft_invoice" else BLOCKS[block][0](deal)

    refused = _delivery(world["shipper"], deal)

    _assert_refused(refused, BLOCKS[block][1], deal)
    assert "who_can" in refused.json() and "reason" not in refused.json()


@pytest.mark.parametrize("block", BLOCKS)
def test_manual_status_cannot_ship_past_the_rule(world, block):
    deal, _quote, _items = _approved(world, [(world["rail"], 3)])
    BLOCKS[block][0](deal)

    refused = _update_status(world, deal)

    _assert_refused(refused, BLOCKS[block][1], deal)
    assert Fulfillment.objects.get(deal=deal).shipped_at is None


def test_partly_shipped_project_needs_the_rule_for_the_next_shipment(world):
    deal, reservation = _reserved(world)
    _ship(world["shipper"], reservation, quantity=4)
    _cancel_contract(deal)

    refused = _ship_post(world, reservation)

    _assert_refused(refused, "CONTRACT_NOT_SIGNED", deal)


@pytest.mark.parametrize("block", BLOCKS)
def test_facts_about_goods_already_gone_are_still_recorded(world, block):
    deal, reservation = _reserved(world)
    _ship(world["shipper"], reservation)
    BLOCKS[block][0](deal)

    assert _marks(world["shipper"]) == [(deal.number, "in_transit")]
    _post_mark(world["shipper"], deal, "in_transit")
    _post_mark(world["shipper"], deal, "delivered")

    assert Fulfillment.objects.get(deal=deal).delivered_at is not None


def test_won_deal_without_a_signed_contract_gets_no_fulfillment(world):
    deal, _quote, _items = _approved(world, [(world["rail"], 3)], signed=False)

    result = auto_invoice_on_closed_won(deal.pk)

    assert result["fulfillment"] is False
    assert not Fulfillment.objects.filter(deal=deal).exists()


def test_received_order_does_not_call_an_unsigned_project_to_ship(world):
    deal, _quote, (rail,) = _approved(world, [(world["rail"], 10)])
    _cancel_contract(deal)

    order = _received_order(world, deal, rail)

    assert order["ready_to_ship"] == []
    assert [hint["number"] for hint in order["awaiting_contract"]] == [deal.number], "why it waits"


def test_draft_order_of_a_shipped_project_is_not_a_task(world):
    deal, reservation = _reserved(world)
    _quote = deal.quotes.first()
    draft = _create(world, [_line(world["rail"], 1)]).json()
    from supply.models import SupplierOrder

    SupplierOrder.objects.get(pk=draft["id"]).lines.update(deal=deal, quote_item=_quote.items.first())
    assert [row["number"] for row in _rows(world["supply"], "send_order")] == [draft["number"]]

    _ship(world["shipper"], reservation)

    assert _rows(world["supply"], "send_order") == []
    assert SupplierOrder.objects.filter(pk=draft["id"]).exists()


def test_reservation_of_a_signed_and_invoiced_project_is_not_blocked(world):
    _adjust(world, world["rail"], 2)
    deal, _quote, (rail,) = _approved(world, [(world["rail"], 2)])
    assert _reserve(world, deal, rail, 2).status_code == 201

    listed = api(world["shipper"]).get(f"{STOCK}reservations/?request={deal.number}&deal_id={deal.pk}").json()

    assert listed["ship_blocked"] is None
    assert Deal.objects.get(pk=deal.pk).fulfillment

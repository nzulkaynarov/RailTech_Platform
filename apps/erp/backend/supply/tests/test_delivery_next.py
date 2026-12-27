"""WAY-3 (program WAY-OUT): after the goods are received the next actor is told, and the card says what comes first.

* An issued invoice starts the shipment like the first delivery mark does (DELIVERY-STEP): the `ship_project` row appears
  and the shipment goes through even without a fulfillment.
* The project card names what has to happen before «Доставлено» (`delivery_wait`), the received supplier order says it
  is time to ship (`ready_to_ship`) and who does it.
* The automatic draft order is told to the person who acts on it: the goods assignee, else every `supply.manage` holder.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from integration.models import CrmUserMapping
from inventory.models import Reservation
from inventory.tests.support import api
from inventory.tests.test_stock import _adjust, _reserve
from sales.models import Deal
from supply.models import SupplierOrder
from supply.tests.test_orders import _act, _create, _line, _tomorrow, locmem_mail  # noqa: F401
from supply.tests.test_supply_shortage_tasks import STOCK, _approved, _rows, _task

from crm.constants import ContractStatusCode, FulfillmentStatusCode, InvoiceStatusCode
from crm.models import Contract, ContractStatus, FulfillmentStatus, Invoice, InvoiceStatus
from notifications.models import Notification

pytestmark = pytest.mark.django_db


def _invoice(deal) -> None:
    status, _ = InvoiceStatus.objects.get_or_create(code=InvoiceStatusCode.ISSUED, defaults={"name": "Выставлен"})
    Invoice.objects.create(deal=deal, number=f"INV-T{deal.pk}", status=status, total_incl_vat=Decimal("1000"))


def _sign(deal) -> Contract:
    status, _ = ContractStatus.objects.get_or_create(code=ContractStatusCode.SIGNED, defaults={"name": "Подписан"})
    return Contract.objects.create(deal=deal, quote=deal.quotes.first(), number=f"CT-T{deal.pk}", status=status)


def _card(world, deal, account="supply") -> dict:
    response = api(world[account]).get(f"/api/v1/crm/projects/{deal.pk}/")
    assert response.status_code == 200, response.content
    return response.json()


def _reserved_without_fulfillment(world, quantity=10):
    _adjust(world, world["rail"], quantity)
    deal, _quote, (rail,) = _approved(world, [(world["rail"], quantity)])
    assert _reserve(world, deal, rail, quantity).status_code == 201
    Deal.objects.get(pk=deal.pk).fulfillment.delete()
    deal.invoices.all().delete()
    deal.contracts.all().delete()
    return Deal.objects.get(pk=deal.pk), Reservation.objects.get(quote_item=rail)


def _ship_post(world, reservation):
    return api(world["shipper"]).post(
        f"{STOCK}shipments/",
        {"deal_id": reservation.deal_id, "lines": [{"reservation_id": reservation.pk, "quantity": 10}]},
        format="json",
    )


def test_issued_invoice_starts_the_shipment(world):
    deal, reservation = _reserved_without_fulfillment(world)
    assert _rows(world["shipper"], "ship_project") == []
    assert _ship_post(world, reservation).status_code == 409
    assert _card(world, deal)["delivery_wait"] == "invoice"

    _invoice(deal)

    # счёт есть, договор не подписан: отгружать рано, и отказ называет выход
    assert _rows(world["shipper"], "ship_project") == []
    card = _card(world, deal, "shipper")
    assert (card["delivery_wait"], card["delivery_can_act"], card["delivery_needs_contract"]) == (
        "shipment",
        False,
        True,
    )
    refused = _ship_post(world, reservation)
    assert (refused.status_code, refused.json()["project"]) == (409, deal.number)
    assert "who_can" in refused.json()

    _sign(deal)

    assert [row["number"] for row in _rows(world["shipper"], "ship_project")] == [deal.number]
    assert _card(world, deal)["delivery_wait"] == "shipment"
    assert _ship_post(world, reservation).status_code == 201
    assert Deal.objects.get(pk=deal.pk).fulfillment.shipped_at is not None


def test_card_names_what_comes_before_delivery(world):
    deal, _quote, (rail,) = _approved(world, [(world["rail"], 10)])
    for account in ("supply", "shipper"):
        assert _card(world, deal, account)["delivery_wait"] == "order", "ничего не заказано"

    _adjust(world, world["rail"], 10)
    assert _card(world, deal)["delivery_wait"] == "reserve", "товар на складе, но не в резерве"
    assert _reserve(world, deal, rail, 10).status_code == 201
    assert _card(world, deal)["delivery_wait"] == "shipment"

    assert _ship_post(world, Reservation.objects.get(quote_item=rail)).status_code == 201
    assert _card(world, deal)["delivery_wait"] == "mark"

    status = FulfillmentStatus.objects.get(code=FulfillmentStatusCode.DELIVERED)
    fulfillment = Deal.objects.get(pk=deal.pk).fulfillment
    fulfillment.status = status
    fulfillment.save(update_fields=["status"])
    assert _card(world, deal)["delivery_wait"] is None


def _step(world, deal, account="supply") -> tuple:
    card = _card(world, deal, account)
    return card["delivery_wait"], card["delivery_can_act"], card["delivery_order"]


def test_card_walks_the_order_until_the_goods_are_received(world):
    deal, _quote, (rail,) = _approved(world, [(world["rail"], 10)])
    order = _create(world, [_line(world["rail"], 10)]).json()
    SupplierOrder.objects.get(pk=order["id"]).lines.update(deal=deal, quote_item=rail)
    number = order["number"]

    assert _step(world, deal) == ("send_order", True, number)
    assert _step(world, deal, "shipper") == ("send_order", False, number), "отправляет только снабжение"
    assert _act(world, order["id"], "send").status_code == 200
    assert _step(world, deal) == ("confirm", True, number)
    assert _act(world, order["id"], "confirm", {"expected_date": _tomorrow()}).status_code == 200
    assert _step(world, deal) == ("receipt", True, number)
    assert _step(world, deal, "shipper") == ("receipt", False, number), "принимает только снабжение"


def test_card_gives_the_right_of_every_step(world):
    deal, _quote, (rail,) = _approved(world, [(world["rail"], 10)])
    assert _step(world, deal) == ("order", True, None)
    assert _step(world, deal, "shipper") == ("order", False, None)

    _adjust(world, world["rail"], 10)
    assert _step(world, deal) == ("reserve", True, None)
    assert _step(world, deal, "shipper") == ("reserve", False, None)

    assert _reserve(world, deal, rail, 10).status_code == 201
    assert _step(world, deal, "shipper") == ("shipment", True, None)


def _received_order(world, deal, item, quantity=10) -> dict:
    order = _create(world, [_line(world["rail"], quantity)]).json()
    SupplierOrder.objects.get(pk=order["id"]).lines.update(deal=deal, quote_item=item)
    assert _act(world, order["id"], "send").status_code == 200
    assert _act(world, order["id"], "confirm", {"expected_date": _tomorrow()}).status_code == 200
    line = SupplierOrder.objects.get(pk=order["id"]).lines.get()
    response = _act(world, order["id"], "receipts", {"lines": [{"order_line_id": line.pk, "quantity": quantity}]})
    assert response.status_code == 200, response.content
    url = f"{STOCK}orders/{order['id']}/"
    return api(world["supply"]).get(url).json()


def test_received_order_says_it_is_time_to_ship_and_who_does_it(world):
    deal, _quote, (rail,) = _approved(world, [(world["rail"], 10)])
    before = _create(world, [_line(world["rail"], 1)]).json()
    assert before["ready_to_ship"] == []

    order = _received_order(world, deal, rail)

    (hint,) = order["ready_to_ship"]
    assert hint["number"] == deal.number and hint["wait"] == "shipment" and hint["can_ship"] is True
    assert hint["who"], "кто отгружает — названы"
    assert [row["number"] for row in _rows(world["shipper"], "ship_project")] == [deal.number]

    _task(deal, (601, world["shipper"]))
    order = api(world["supply"]).get(f"{STOCK}orders/{order['id']}/").json()
    assert [person["name"] for person in order["ready_to_ship"][0]["who"]] == ["Shipper"]

    assert _ship_post(world, Reservation.objects.get(quote_item=rail)).status_code == 201
    assert api(world["supply"]).get(f"{STOCK}orders/{order['id']}/").json()["ready_to_ship"] == []


def test_automatic_draft_is_told_to_the_goods_assignee_only(world):
    from supply.services.provision import provision_accepted_quote

    deal, quote, _items = _approved(world, [(world["rail"], 4)])
    _task(deal, (602, world["supply"]))

    provision_accepted_quote(quote)

    (row,) = _rows(world["supply"], "send_order")
    assert row["status"] == "auto" and row["note"] == deal.number
    assert _rows(world["engineer"], "send_order") == [], "назван другой человек"
    told = set(
        Notification.objects.filter(event_code="supply.shortage_without_supplier").values_list("user_id", flat=True)
    )
    assert told == {world["supply"].pk}


def test_automatic_draft_without_assignee_reaches_every_supply_holder(world):
    from supply.services.provision import provision_accepted_quote

    _deal, quote, _items = _approved(world, [(world["rail"], 4)])

    provision_accepted_quote(quote)

    assert len(_rows(world["supply"], "send_order")) == 1 and len(_rows(world["engineer"], "send_order")) == 1
    told = set(
        Notification.objects.filter(event_code="supply.shortage_without_supplier").values_list("user_id", flat=True)
    )
    assert told == {world["supply"].pk, world["engineer"].pk}, "никто не назван — держатели права, не все подряд"


def test_manual_draft_is_not_marked_automatic(world):
    _create(world, [_line(world["rail"], 3)])

    (row,) = _rows(world["supply"], "send_order")

    assert "status" not in row and "note" not in row


def test_author_of_a_project_draft_sees_it_whoever_the_assignee_is(world):
    deal, _quote, (rail,) = _approved(world, [(world["rail"], 3)])
    _task(deal, (603, world["engineer"]))
    order = _create(world, [_line(world["rail"], 3)]).json()
    SupplierOrder.objects.get(pk=order["id"]).lines.update(deal=deal, quote_item=rail)

    assert [row["id"] for row in _rows(world["supply"], "send_order")] == [order["id"]]


def _covering(account, *crm_user_ids) -> list[dict]:
    query = "&".join(f"covering={value}" for value in crm_user_ids)
    response = api(account).get(f"{STOCK}tasks/?{query}")
    assert response.status_code == 200, response.content
    return response.json()["results"]


def test_deputy_sees_the_rows_of_the_absent_assignee(world):
    from supply.services.provision import provision_accepted_quote

    deal, quote, _items = _approved(world, [(world["rail"], 4)])
    CrmUserMapping.objects.update_or_create(user=world["supply"], defaults={"crm_user_id": 604})
    _task(deal, (604, world["supply"]))
    provision_accepted_quote(quote)
    assert _rows(world["engineer"], "send_order") == []

    rows = [row for row in _covering(world["engineer"], 604) if row["kind"] in ("send_order", "order_shortage")]

    assert [(row["kind"], row["acting_for"]) for row in rows] == [("send_order", 604)]
    assert all("acting_for" not in row for row in _rows(world["supply"]))


def test_deputy_sees_the_shipment_of_the_absent_assignee(world):
    deal, _reservation = _reserved_without_fulfillment(world)
    _invoice(deal)
    _sign(deal)
    CrmUserMapping.objects.update_or_create(user=world["shipper"], defaults={"crm_user_id": 605})
    _task(deal, (605, world["shipper"]))
    assert _rows(world["supply"], "ship_project") == []

    (row,) = [row for row in _covering(world["supply"], 605) if row["kind"] == "ship_project"]

    assert row["acting_for"] == 605
    assert [r for r in _covering(world["supply"], 999) if r["kind"] == "ship_project"] == []


def test_free_stock_does_not_hide_the_step_of_an_ordered_line(world):
    deal, _quote, (rail,) = _approved(world, [(world["rail"], 10)])
    order = _create(world, [_line(world["rail"], 10)]).json()
    SupplierOrder.objects.get(pk=order["id"]).lines.update(deal=deal, quote_item=rail)
    assert _act(world, order["id"], "send").status_code == 200
    assert _act(world, order["id"], "confirm", {"expected_date": _tomorrow()}).status_code == 200

    _adjust(world, world["rail"], 1)

    assert _step(world, deal) == ("receipt", True, order["number"])


def test_task_says_reserve_when_free_stock_covers_the_shortage(world):
    deal, _quote, (rail,) = _approved(world, [(world["rail"], 10)])
    (row,) = _rows(world["supply"], "order_shortage")
    assert "status" not in row and _step(world, deal)[0] == "order"

    _adjust(world, world["rail"], 4)

    (row,) = _rows(world["supply"], "order_shortage")
    assert row["status"] == "reserve" and row["note"].endswith(": 4")
    assert _step(world, deal)[0] == "reserve"

    assert _reserve(world, deal, rail, 4).status_code == 201
    (row,) = _rows(world["supply"], "order_shortage")
    assert "status" not in row and row["note"].endswith(": 6"), "остаток заказывают"


def test_covering_with_a_superscript_digit_is_ignored(world):
    response = api(world["supply"]).get(f"{STOCK}tasks/?covering=%C2%B2")

    assert response.status_code == 200, response.content

"""PO-DRAFT-1: a supply officer limited to their own cards works with the cards their documents already hold.

* The automatic draft without a supplier is saved through the screen (supplier, date, the same lines).
* «For the request shortage» takes the cards of the request's calculation lines.
* A card picked by hand stays limited by the scope, and a foreign quote line opens nothing.
* The `NO_SHORTAGE` refusal names the live orders that cover the request.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.db.models import F
from django.utils import timezone
from inventory.tests.support import api, make_deal
from supply.models import SupplierOrder
from supply.services.provision import provision_accepted_quote
from supply.tests.test_orders import _create, _line, locmem_mail  # noqa: F401

from accounts.models import CompanyRole
from catalog.models import Product
from crm.constants import DealStageCode, QuoteStatusCode
from crm.models import DealStage, QuoteStatus

pytestmark = pytest.mark.django_db

STOCK = "/api/v1/stock/"


def _limit(world, who="supply"):
    """Gives the role of `who` the «own cards only» restriction."""
    role = CompanyRole.objects.get(name=f"Роль {who}@demo.test")
    role.permissions = [*role.permissions, "catalog.own_only"]
    role.save(update_fields=["permissions"])


def _draft_without_supplier(world, goods):
    deal, quote, items = make_deal(world, goods, approved=True, signed=True)
    number = provision_accepted_quote(quote)["orders"][0]
    return deal, quote, items, SupplierOrder.objects.get(number=number)


def _save(world, order, **body):
    return api(world["supply"]).patch(f"{STOCK}orders/{order.pk}/", body, format="json")


def _kept(order, **extra):
    """The lines the edit form sends: the id, the card and the quantity of each."""
    return [
        {"id": line.pk, "product_id": line.product_id, "quantity": line.quantity} | extra for line in order.lines.all()
    ]


def _from_deal(world, deal, who="supply"):
    body = {"deal_id": deal.pk, "supplier_id": world["vendor"].pk}
    return api(world[who]).post(f"{STOCK}orders/from-deal/", body, format="json")


def test_limited_supply_saves_the_automatic_draft(world):
    _limit(world)
    _deal, _quote, _items, order = _draft_without_supplier(world, [(world["rail"], 4)])
    assert order.supplier_id is None
    date = (timezone.localdate() + timedelta(days=5)).isoformat()

    response = _save(world, order, supplier_id=world["vendor"].pk, expected_date=date, lines=_kept(order))

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["supplier"]["id"] == world["vendor"].pk and body["expected_date"] == date
    assert [(row["product_id"], row["quantity"]) for row in body["lines"]] == [(world["rail"].pk, 4)]


def test_limited_supply_cannot_add_a_foreign_card_by_hand(world):
    _limit(world)
    _deal, _quote, _items, order = _draft_without_supplier(world, [(world["rail"], 4)])

    added = _save(world, order, lines=[*_kept(order), _line(world["bolt"], 1)])
    assert added.status_code == 400 and added.json() == {"detail": "PRODUCT_NOT_FOUND"}

    swapped = _save(world, order, lines=_kept(order, product_id=world["bolt"].pk))
    assert swapped.status_code == 400 and swapped.json() == {"detail": "PRODUCT_NOT_FOUND"}

    created = _create(world, [_line(world["rail"], 1)])
    assert created.status_code == 400 and created.json() == {"detail": "PRODUCT_NOT_FOUND"}
    assert [line.product_id for line in order.lines.all()] == [world["rail"].pk]


def test_limited_supply_orders_the_request_shortage(world):
    _limit(world)
    deal, _quote, _items = make_deal(world, [(world["rail"], 3)], approved=True, signed=True)

    response = _from_deal(world, deal)

    assert response.status_code == 201, response.json()
    assert [(row["product_id"], row["quantity"]) for row in response.json()["lines"]] == [(world["rail"].pk, 3)]


def test_a_foreign_quote_line_opens_no_card(world):
    """A quote line lifts the scope only for the card it holds, in the current quote of an open request."""
    _limit(world)
    deal, quote, (rail,) = make_deal(world, [(world["rail"], 3)], approved=True, signed=True)

    def attempt(item, product):
        return _create(world, [_line(product, 1, deal_id=item.quote.deal_id, quote_item_id=item.pk)])

    other = attempt(rail, world["bolt"])
    assert other.json() == {"detail": "PRODUCT_NOT_FOUND"}, "the line holds another card"

    lost, _lost_quote, (lost_item,) = make_deal(world, [(world["bolt"], 2)])
    lost.stage = DealStage.objects.get(code=DealStageCode.CLOSED_LOST)
    lost.save(update_fields=["stage"])
    assert attempt(lost_item, world["bolt"]).json() == {"detail": "PRODUCT_NOT_FOUND"}, "a lost request"

    newer = quote.__class__.objects.create(
        deal=deal,
        version=2,
        prepared_by=world["supply"],
        status=QuoteStatus.objects.get(code=QuoteStatusCode.DRAFT),
        seller_company=world["seller"],
    )
    assert newer.pk and attempt(rail, world["rail"]).json() == {"detail": "PRODUCT_NOT_FOUND"}, "an old version"


def test_a_service_line_of_a_quote_stays_refused(world):
    _limit(world)
    _deal, _quote, (item,) = make_deal(world, [(world["mounting"], 1)], approved=True)

    response = _create(world, [_line(world["mounting"], 1, deal_id=item.quote.deal_id, quote_item_id=item.pk)])

    assert response.status_code == 400
    assert response.json() == {"detail": "PRODUCT_NOT_FOUND"}


# ── NO_SHORTAGE names the orders ───────────────────────────────────────────────────────────────────────────────────


def test_no_shortage_names_the_live_orders_of_the_request(world):
    deal, _quote, _items = make_deal(world, [(world["rail"], 3), (world["bolt"], 2)], approved=True, signed=True)
    number = _from_deal(world, deal).json()["number"]
    # an order of another request is not named
    other, _other_quote, _ = make_deal(world, [(Product.objects.create(name="Накладка Р65"), 1)], approved=True)
    assert _from_deal(world, other).status_code == 201

    response = _from_deal(world, deal)

    assert response.status_code == 409
    assert response.json() == {"detail": "NO_SHORTAGE", "orders": [{"number": number, "status": "draft"}]}


def _covered_deal_with_a_second_order(world):
    """A request fully covered by one draft, and a second order linked to its rail line."""
    deal, _quote, (rail, _bolt) = make_deal(world, [(world["rail"], 3), (world["bolt"], 2)], approved=True, signed=True)
    covering = _from_deal(world, deal).json()["number"]
    line = _line(world["rail"], 1, deal_id=deal.pk, quote_item_id=rail.pk)
    second = SupplierOrder.objects.get(pk=_create(world, [line]).json()["id"])
    return deal, covering, second


def test_no_shortage_does_not_name_a_cancelled_order(world):
    deal, covering, second = _covered_deal_with_a_second_order(world)
    SupplierOrder.objects.filter(pk=second.pk).update(status="cancelled")

    response = _from_deal(world, deal)

    assert response.json() == {"detail": "NO_SHORTAGE", "orders": [{"number": covering, "status": "draft"}]}


def test_no_shortage_does_not_name_an_order_whose_line_is_received(world):
    """The order is still live (other goods are on the way), but nothing of this request is coming by it."""
    deal, covering, second = _covered_deal_with_a_second_order(world)
    SupplierOrder.objects.filter(pk=second.pk).update(status="confirmed")
    second.lines.update(received_quantity=F("quantity"))

    response = _from_deal(world, deal)

    assert response.json() == {"detail": "NO_SHORTAGE", "orders": [{"number": covering, "status": "draft"}]}


def test_no_shortage_without_orders_stays_plain_and_without_rights_names_nothing(world):
    deal, _quote, _items = make_deal(world, [(world["rail"], 3)], approved=True, signed=True)
    assert _from_deal(world, deal).status_code == 201

    for who in ("reader", "shipper", "outsider"):
        refused = _from_deal(world, deal, who)
        assert refused.status_code == 403, who
        assert "orders" not in refused.json(), who

    empty, _empty_quote, _ = make_deal(world, [(world["mounting"], 1)], approved=True)
    assert _from_deal(world, empty).json() == {"detail": "NO_SHORTAGE"}


# ── the same class: a line's own card sent back ─────────────────────────────────────────────────────────────────────


def test_a_quote_line_keeps_its_own_card_when_sent_back(world):
    from crm.services.calculation import CalcError, _product
    from crm.services.quotes.bulk import reassign_quote_item_product

    _limit(world)
    _deal, _quote, (rail,) = make_deal(world, [(world["rail"], 3)])

    assert _product(world["rail"].pk, world["supply"], current_id=rail.product_id) == world["rail"]
    with pytest.raises(CalcError, match="PRODUCT_NOT_FOUND"):
        _product(world["bolt"].pk, world["supply"], current_id=rail.product_id)

    same, error = reassign_quote_item_product(rail.pk, world["supply"], world["rail"].pk)
    assert error is None and same.product_id == world["rail"].pk
    assert reassign_quote_item_product(rail.pk, world["supply"], world["bolt"].pk) == (None, "PRODUCT_NOT_FOUND")

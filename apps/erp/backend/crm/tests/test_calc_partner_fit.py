"""ЦЕНА-П: автовыбор цены партнёра берёт только цену, подходящую строке; причина неподходящей — в списке «Другая цена»."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.utils import timezone

from catalog.models import StockStatus, SupplierOffer
from crm.models import Quote
from crm.services import calc_partner_price as cpp
from crm.tests.test_calc import _api, _url
from crm.tests.test_calc import world as calc_world  # noqa: F401
from crm.tests.test_calc_partner_price import _add, prices  # noqa: F401  (мир с тремя ценами: B — самая дешёвая)
from master_data.models import DeliveryBasis

pytestmark = pytest.mark.django_db

TODAY = timezone.localdate()


def _offer(**over):
    base = {
        "valid_from": None,
        "valid_until": None,
        "min_order_qty": 1,
        "stock_quantity": 0,
        "stock_status_id": None,
        "stock_status": None,
        "delivery_basis_id": None,
    }
    return SimpleNamespace(**{**base, **over})


def _status(code):
    return SimpleNamespace(code=code)


# ── fit_reason: по условию ────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("offer", "need", "reason"),
    [
        (_offer(valid_from=TODAY + timedelta(days=1)), None, cpp.FUTURE_START),
        (_offer(valid_from=TODAY), None, None),
        (
            _offer(valid_until=TODAY + timedelta(days=5)),
            cpp.LineNeed(quote_valid_until=TODAY + timedelta(days=6)),
            cpp.EXPIRES_BEFORE_QUOTE,
        ),
        (
            _offer(valid_until=TODAY + timedelta(days=6)),
            cpp.LineNeed(quote_valid_until=TODAY + timedelta(days=6)),
            None,
        ),
        (_offer(valid_until=TODAY), cpp.LineNeed(), None),
        (_offer(min_order_qty=10), cpp.LineNeed(quantity=Decimal("9")), cpp.BELOW_MOQ),
        (_offer(min_order_qty=10), cpp.LineNeed(quantity=Decimal("10")), None),
        (
            _offer(stock_status_id=1, stock_status=_status("IN_STOCK"), stock_quantity=5),
            cpp.LineNeed(quantity=Decimal("6")),
            cpp.NOT_ENOUGH_STOCK,
        ),
        (
            _offer(stock_status_id=1, stock_status=_status("IN_STOCK"), stock_quantity=5),
            cpp.LineNeed(quantity=Decimal("5")),
            None,
        ),
        (
            _offer(stock_status_id=1, stock_status=_status("IN_STOCK"), stock_quantity=0),
            cpp.LineNeed(quantity=Decimal("50")),
            None,
        ),
        (
            _offer(stock_status_id=1, stock_status=_status("OUT_OF_STOCK")),
            cpp.LineNeed(quantity=Decimal("1")),
            cpp.NOT_ENOUGH_STOCK,
        ),
        (
            _offer(stock_status_id=1, stock_status=_status("ON_ORDER"), stock_quantity=1),
            cpp.LineNeed(quantity=Decimal("50")),
            None,
        ),
        (_offer(delivery_basis_id=1), cpp.LineNeed(basis_id=2), cpp.BASIS_MISMATCH),
        (_offer(delivery_basis_id=2), cpp.LineNeed(basis_id=2), None),
        (_offer(delivery_basis_id=None), cpp.LineNeed(basis_id=2), None),
    ],
)
def test_fit_reason_per_condition(offer, need, reason):
    assert cpp.fit_reason(offer, need, today=TODAY) == reason


# ── автовыбор и список строки ─────────────────────────────────────────────────────────────────────────────────────


def _cheapest(prices):  # noqa: F811
    return SupplierOffer.objects.get(supplier=prices["b"])


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"valid_from": TODAY + timedelta(days=3)}, "FUTURE_START"),
        ({"min_order_qty": 50}, "BELOW_MOQ"),
        ({"valid_until": TODAY + timedelta(days=2)}, "EXPIRES_BEFORE_QUOTE"),
        ({"stock_quantity": 1, "stock_status": "IN_STOCK"}, "NOT_ENOUGH_STOCK"),
        ({"delivery_basis": "DAP"}, "BASIS_MISMATCH"),
    ],
)
def test_auto_pick_skips_non_fitting_offer_and_list_returns_the_reason(prices, change, reason):  # noqa: F811
    offer = _cheapest(prices)
    change = dict(change)
    if "stock_status" in change:
        change["stock_status"] = StockStatus.objects.get_or_create(code=change["stock_status"], defaults={"name": "x"})[
            0
        ]
    if "delivery_basis" in change:
        change["delivery_basis"] = DeliveryBasis.objects.get_or_create(
            code=change["delivery_basis"], defaults={"name": "x"}
        )[0]
    for field, value in change.items():
        setattr(offer, field, value)
    offer.save()
    _api(prices["supply"]).post(_url(prices, "start/"))
    quote = Quote.objects.get(deal=prices["deal"])
    quote.valid_until = TODAY + timedelta(days=20)
    if reason == "BASIS_MISMATCH":
        quote.delivery_basis = DeliveryBasis.objects.get_or_create(code="FCA", defaults={"name": "y"})[0]
    quote.save()

    line = _add(prices, product_id=prices["product"].pk, quantity=2)

    assert line["partner_price"]["source"]["supplier"] == "ООО Партнёр 1", "взята подходящая, не самая дешёвая"
    by_supplier = {o["supplier"]: o["fit_reason"] for o in line["partner_price"]["options"]}
    assert by_supplier == {"ООО Партнёр 2": reason, "ООО Партнёр 1": None}


def test_nothing_fits_means_no_purchase_and_request_price(prices):  # noqa: F811
    SupplierOffer.objects.filter(supplier=prices["a"]).delete()
    SupplierOffer.objects.filter(supplier=prices["b"]).update(min_order_qty=100)
    line = _add(prices, product_id=prices["product"].pk, quantity=2)
    part = line["partner_price"]
    assert line["purchase_price"] == "0.00" and part["source"] is None and part["can_request"] is True
    assert [o["fit_reason"] for o in part["options"]] == ["BELOW_MOQ"]


def test_person_can_still_pick_a_non_fitting_offer(prices):  # noqa: F811
    SupplierOffer.objects.filter(supplier=prices["b"]).update(min_order_qty=100)
    line = _add(prices, product_id=prices["product"].pk, quantity=2)
    other = next(o for o in line["partner_price"]["options"] if o["fit_reason"] == "BELOW_MOQ")
    response = _api(prices["supply"]).patch(
        _url(prices, f"lines/{line['id']}/"), {"offer_id": other["offer_id"]}, format="json"
    )
    assert response.status_code == 200, response.json()

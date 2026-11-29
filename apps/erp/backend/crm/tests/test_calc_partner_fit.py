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


def _day(offset):
    return timezone.localdate() + timedelta(days=offset)


def _stock(code, qty=0):
    return {"stock_status_id": 1, "stock_status": _status(code), "stock_quantity": qty}


@pytest.mark.parametrize(
    ("offer", "need", "reason"),
    [
        ({"valid_from": 1}, {}, cpp.FUTURE_START),
        ({"valid_from": 0}, {}, None),
        ({"valid_until": 5}, {"quote_valid_until": 6}, cpp.EXPIRES_BEFORE_QUOTE),
        ({"valid_until": 6}, {"quote_valid_until": 6}, None),
        ({"valid_until": 0}, {}, None),
        ({"min_order_qty": 10}, {"quantity": Decimal("9")}, cpp.BELOW_MOQ),
        ({"min_order_qty": 10}, {"quantity": Decimal("10")}, None),
        (_stock("IN_STOCK", 5), {"quantity": Decimal("6")}, cpp.NOT_ENOUGH_STOCK),
        (_stock("IN_STOCK", 5), {"quantity": Decimal("5")}, None),
        (_stock("IN_STOCK", 0), {"quantity": Decimal("50")}, None),
        (_stock("OUT_OF_STOCK"), {"quantity": Decimal("1")}, cpp.NOT_ENOUGH_STOCK),
        (_stock("ON_ORDER", 1), {"quantity": Decimal("50")}, None),
        ({"delivery_basis_id": 1}, {"basis_id": 2}, cpp.BASIS_MISMATCH),
        ({"delivery_basis_id": 2}, {"basis_id": 2}, None),
        ({"delivery_basis_id": None}, {"basis_id": 2}, None),
    ],
)
def test_fit_reason_per_condition(offer, need, reason):
    """Даты в параметрах — сдвиги в днях от сегодняшнего дня компании, считаются в теле (часы не читаются при сборе)."""
    offer = {k: _day(v) if k.startswith("valid_") else v for k, v in offer.items()}
    need = {k: _day(v) if k == "quote_valid_until" else v for k, v in need.items()}
    assert cpp.fit_reason(_offer(**offer), cpp.LineNeed(**need) if need else None, today=_day(0)) == reason


# ── автовыбор и список строки ─────────────────────────────────────────────────────────────────────────────────────


def _cheapest(prices):  # noqa: F811
    return SupplierOffer.objects.get(supplier=prices["b"])


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"valid_from": 3}, "FUTURE_START"),
        ({"min_order_qty": 50}, "BELOW_MOQ"),
        ({"valid_until": 2}, "EXPIRES_BEFORE_QUOTE"),
        ({"stock_quantity": 1, "stock_status": "IN_STOCK"}, "NOT_ENOUGH_STOCK"),
        ({"delivery_basis": "DAP"}, "BASIS_MISMATCH"),
    ],
)
def test_auto_pick_skips_non_fitting_offer_and_list_returns_the_reason(prices, change, reason):  # noqa: F811
    offer = _cheapest(prices)
    change = {k: _day(v) if k.startswith("valid_") else v for k, v in change.items()}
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
    quote.valid_until = _day(20)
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


def test_line_supplier_follows_the_same_fit_rule(prices):  # noqa: F811
    """Колонка «Поставщик · срок», срок строки и черновик заказа берут поставщика тем же правилом `fit_reason`:
    неподходящая цена (партия больше количества) поставщиком строки не становится."""
    from crm.models import QuoteItem
    from crm.services.calculation import line_supplier_offer

    SupplierOffer.objects.filter(supplier=prices["a"]).delete()
    SupplierOffer.objects.filter(supplier=prices["b"]).update(min_order_qty=100)
    line = _add(prices, product_id=prices["product"].pk, quantity=2)
    assert line["partner_price"]["source"] is None and line["partner_price"]["can_request"] is True
    assert line["supplier"] is None, "единственная цена не подходит: поставщика у строки нет"
    assert line_supplier_offer(QuoteItem.objects.get(pk=line["id"])) is None

    SupplierOffer.objects.filter(supplier=prices["b"]).update(min_order_qty=1)
    again = _add(prices, product_id=prices["product"].pk, quantity=2)
    assert again["supplier"]["name"] == "ООО Партнёр 2"

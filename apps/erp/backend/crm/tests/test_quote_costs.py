"""РАСЧ-3 (2): модель расходов — умолчания, деление по количеству и по весу, точность долей, заслон отправленного КП,
скрытие от клиента, отказ процента «в цену» и права. Эталонный расчёт макета — `test_quote_costs_golden.py`."""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIRequestFactory

from accounts.models import Company
from crm.models import Quote
from crm.serializers import QuoteChargeSerializer, QuoteItemSerializer
from crm.services.quotes.costs import split_exactly
from crm.services.quotes.pricing import compute_quote_economics, margin_price
from crm.tests.test_calc import _api
from crm.tests.test_calc import world as calc_world  # noqa: F401
from crm.tests.test_calc_partner_price import prices  # noqa: F401
from crm.tests.test_cost_margin_redaction_rbac import _seller_member
from crm.tests.test_quote_costs_golden import add_charge, build_quote

pytestmark = pytest.mark.django_db
D = Decimal
CHARGES = "/api/v1/crm/quote-charges/"


def _fresh(items):
    for item in items:
        item.refresh_from_db()
    return items


def test_defaults_reproduce_todays_numbers(prices):  # noqa: F811
    quote, items = build_quote(prices)
    delivery = add_charge(quote, "DELIVERY", "3500000", cost_amount=D("3000000"))
    assert (delivery.placement, delivery.stage, delivery.per, delivery.allocation) == (
        "line",
        "selling",
        "batch",
        "value",
    )
    _fresh(items)
    assert [i.allocated_cost for i in items] == [D(0)] * 4 and all(i.full_cost == i.landed_cost for i in items)
    assert items[0].final_price_excl_vat == margin_price(items[0].landed_cost, D(20), D(0), D(1000), D(1))
    quote.refresh_from_db()
    assert quote.charges_total == D("3500000.00")
    eco = compute_quote_economics(quote)
    assert eco["charge_cost_total"] == eco["selling_expenses"] == D("3000000.00") and eco["in_price_selling_cost"] == 0


def test_split_by_quantity(prices):  # noqa: F811
    quote, items = build_quote(prices)
    charge = add_charge(quote, "FREIGHT", "1100000", placement="in_price", stage="selling", allocation="quantity")
    _fresh(items)
    # 14 штук, но шкаф с ручной ценой тоже берёт долю: цена его не меняется, себестоимость растёт
    assert all(abs(i.allocated_cost - D("78571.4286")) < D("0.01") for i in items)
    assert abs(sum(i.allocated_cost * i.quantity for i in items) - D("1100000")) < D("0.01")
    assert items[2].final_price_excl_vat == D("28400000.00")
    charge.refresh_from_db()
    assert charge.allocation_applied == "quantity"


def test_split_by_weight_and_fallback_to_value(prices):  # noqa: F811
    quote, items = build_quote(prices)
    for position, item in enumerate(items, start=1):
        item.unit_weight_kg = D(position)
        item.save()
    charge = add_charge(quote, "FREIGHT", "1100000", placement="in_price", stage="selling", allocation="weight")
    _fresh(items)
    # вес строки × количество: 2, 6, 3, 32 → 43
    shares = [i.allocated_cost * i.quantity for i in items]
    assert sum(shares) == pytest.approx(D("1100000"), abs=D("0.01"))
    assert shares[3] > shares[1] > shares[2] > shares[0]
    charge.refresh_from_db()
    assert charge.allocation_applied == "weight"
    # у одной строки веса нет — делим по стоимости, и ответ это говорит
    items[1].unit_weight_kg = None
    items[1].save()
    charge.refresh_from_db()
    assert charge.allocation_applied == "value"


@pytest.mark.parametrize(
    ("total", "bases"),
    [("100", [1, 1, 1]), ("0.05", [1, 1, 1]), ("14520000", [145200000, 24200000]), ("1", [3, 3, 3, 1]), ("7", [1])],
)
def test_shares_sum_exactly(total, bases):
    shares = split_exactly(D(total), [D(b) for b in bases])
    assert sum(shares) == D(total) and all(s == s.quantize(D("0.01")) for s in shares)


def test_no_eligible_lines_and_zero_quantity(prices):  # noqa: F811
    quote, items = build_quote(prices)
    # импорт делится только между ввозимыми: оставим одни сумовые строки
    for item in (items[1], items[3]):
        item.delete()
    charge = add_charge(quote, "FREIGHT", "1000000", placement="in_price", stage="import")
    items = _fresh([i for i in items if i.pk])
    assert [i.allocated_cost for i in items] == [D(0), D(0)]
    charge.refresh_from_db()
    assert charge.allocation_applied == ""
    # строка с нулевым количеством доли не получает и пересчёт не падает
    items[0].quantity = 0
    items[0].save()
    add_charge(quote, "COMMISSION", "100000", placement="in_price", stage="selling")
    _fresh(items)
    assert items[0].allocated_cost == 0 and items[1].allocated_cost == D("100000")


def test_sent_quote_is_not_repriced(prices):  # noqa: F811
    quote, items = build_quote(prices)
    before = [i.final_price_excl_vat for i in _fresh(items)]
    Quote.objects.filter(pk=quote.pk).update(frozen_at=timezone.now())
    add_charge(quote, "COMMISSION", "50000000", placement="in_price", stage="selling")
    assert [i.final_price_excl_vat for i in _fresh(items)] == before


def test_in_price_cost_is_invisible_to_the_client(prices):  # noqa: F811
    quote, items = build_quote(prices)
    charge = add_charge(quote, "FREIGHT", "1000000", placement="in_price", stage="import")
    _fresh(items)
    outsider = _seller_member(Company.objects.get(pk=prices["seller"].pk), "nocost@s.test", perms=[])
    request = APIRequestFactory().get("/")
    request.user = outsider
    row = QuoteItemSerializer(items[1], context={"request": request}).data
    for field in ("allocated_cost", "full_cost", "unit_weight_kg", "landed_cost"):
        assert field not in row
    data = QuoteChargeSerializer(charge, context={"request": request}).data
    for field in ("placement", "stage", "per", "allocation", "allocation_applied", "item", "amount", "cost_amount"):
        assert field not in data
    quote.refresh_from_db()
    assert quote.charges_total == 0 and quote.total_incl_vat == (quote.subtotal_excl_vat * D("1.12")).quantize(
        D("0.01")
    )


def test_api_writes_the_new_fields_refuses_percent_and_checks_rights(prices):  # noqa: F811
    quote, items = build_quote(prices)
    body = {
        "quote": quote.pk,
        "charge_type": "FREIGHT",
        "amount": "1000000",
        "placement": "in_price",
        "stage": "import",
    }
    from crm.tests.test_quote_costs_golden import _charge_type

    _charge_type("FREIGHT")
    denied = _api(prices["accountant"]).post(CHARGES, body, format="json")
    assert denied.status_code == 403
    percent = _api(prices["supply"]).post(CHARGES, {**body, "rate_percent": "5"}, format="json")
    assert percent.status_code == 400 and "IN_PRICE_PERCENT_NOT_SUPPORTED" in str(percent.json())
    ok = _api(prices["supply"]).post(CHARGES, body, format="json")
    assert ok.status_code == 201, ok.json()
    assert ok.json()["placement"] == "in_price" and ok.json()["allocation_applied"] == "value"
    _fresh(items)
    assert items[1].allocated_cost + items[3].allocated_cost > 0
    # правка и удаление пересчитывают цену тем же путём
    patched = _api(prices["supply"]).patch(f"{CHARGES}{ok.json()['id']}/", {"allocation": "quantity"}, format="json")
    assert patched.status_code == 200 and patched.json()["allocation_applied"] == "quantity"
    assert _api(prices["supply"]).delete(f"{CHARGES}{ok.json()['id']}/").status_code == 204
    assert [i.allocated_cost for i in _fresh(items)] == [D(0)] * 4

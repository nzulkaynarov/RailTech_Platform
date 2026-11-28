"""РАСЧ-3 (2): эталонный расчёт КП с расходами «в цене» — макет, доски 111–112 (постоянный образец).

КП в сумах, курс USD 12 100, целевая маржа 20 %, округление вверх до 1 000, НДС 12 %. Четыре строки, расходы импорта и
реализации «в цене» и одна строка-доставка в КП. Числа ниже — из утверждённого макета; менять их нельзя без решения владельца.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from core.models import ExchangeRate
from crm.models import CalcLine, CalcPriceBasis, ChargeType, Quote, QuoteCharge, QuoteItem
from crm.services.quotes.pricing import compute_quote_economics
from crm.tests.test_calc import _api, _url
from crm.tests.test_calc import world as calc_world  # noqa: F401
from crm.tests.test_calc_partner_price import prices  # noqa: F401

pytestmark = pytest.mark.django_db
D = Decimal


def _charge_type(code):
    return ChargeType.objects.get_or_create(code=code, defaults={"name": code})[0]


def build_quote(world, *, weights=False):
    """Эталонное КП: четыре строки макета; расходы добавляет вызывающий."""
    row = world["seller"].settings
    row.target_margin_percent, row.price_rounding_step = D("20"), D("1000")
    row.save()
    ExchangeRate.objects.filter(currency=world["usd"]).update(rate_to_uzs=D("12100"))
    _api(world["supply"]).post(_url(world, "start/"))
    quote = Quote.objects.get(deal=world["deal"])
    quote.vat_rate, quote.quote_currency = D("12"), world["uzs"]
    quote.save()
    spec = [
        ("Насос", 2, "31500000", world["uzs"], "0", None),
        ("Кабель", 3, "4000", world["usd"], "200", None),
        ("Шкаф", 1, "27800000", world["uzs"], "0", D("28400000")),
        ("Вентиль", 8, "250", world["usd"], "25", None),
    ]
    items = []
    for position, (name, qty, base, currency, duty, fixed) in enumerate(spec, start=1):
        item = QuoteItem.objects.create(
            quote=quote,
            position=position,
            imported_raw_name=name,
            quantity=qty,
            frozen_base_price=D(base),
            frozen_currency=currency,
            customs_duty=D(duty),
            client_price_fixed=fixed,
            unit_weight_kg=D(position) if weights else None,
        )
        CalcLine.objects.create(item=item, price_basis=CalcPriceBasis.MARGIN)
        items.append(item)
    return quote, items


def add_charge(quote, code, amount, **fields):
    return QuoteCharge.objects.create(quote=quote, charge_type=_charge_type(code), amount=D(amount), **fields)


def golden(prices):  # noqa: F811
    quote, items = build_quote(prices)
    cable = items[1]
    add_charge(quote, "CERT", "300000", placement="in_price", stage="import", per="unit", item=cable)
    add_charge(quote, "FREIGHT", "14520000", placement="in_price", stage="import")
    add_charge(quote, "BROKER", "2420000", placement="in_price", stage="import")
    add_charge(quote, "COMMISSION", "2877200", placement="in_price", stage="selling")
    add_charge(quote, "DELIVERY", "3500000", cost_amount=D("3000000"))
    quote = Quote.objects.get(pk=quote.pk)
    for item in items:
        item.refresh_from_db()
    return quote, items


def test_golden_unit_costs_and_prices(prices):  # noqa: F811
    _, items = golden(prices)
    assert [i.full_cost for i in items] == [D("31815000"), D("56519600"), D("28078000"), D("3666300")]
    assert [i.final_price_excl_vat for i in items] == [D("39769000"), D("70650000"), D("28400000"), D("4583000")]


def test_golden_totals(prices):  # noqa: F811
    quote, _ = golden(prices)
    assert quote.subtotal_excl_vat == D("356552000.00")
    assert quote.subtotal_excl_vat + quote.charges_total == D("360052000.00")
    assert quote.vat_amount == D("43206240.00")
    assert quote.total_incl_vat == D("403258240.00")


def test_golden_economics(prices):  # noqa: F811
    quote, _ = golden(prices)
    eco = compute_quote_economics(quote)
    assert eco["total_landed_cost"] == D("287720000.00")
    assert eco["in_price_selling_cost"] == D("2877200.00") and eco["charge_cost_total"] == D("3000000.00")
    assert eco["selling_expenses"] == D("5877200.00")
    assert eco["operating_profit"] == D("66454800.00")
    assert (eco["operating_profit"] / (quote.subtotal_excl_vat + quote.charges_total) * 100).quantize(D("0.1")) == D(
        "18.5"
    )
    assert eco["below_cost"] is False


def test_golden_calc_sheet_totals_use_full_cost(prices):  # noqa: F811
    """Одна точка расчёта: итоги листа считают маржу от полной себестоимости, как строки."""
    quote, items = golden(prices)
    body = _api(prices["supply"]).get(_url(prices)).json()
    totals = body["totals"]
    assert totals["purchase"] == "290597200.00"  # завоз 287 720 000 + комиссия «в цене» 2 877 200
    assert totals["margin_pct"] == "18.5"  # как в экономике КП (шкаф с фиксированной ценой тянет вниз)


def test_duplicate_keeps_charge_bound_to_its_line(prices):  # noqa: F811
    from crm.services import duplicate_quote

    quote, items = golden(prices)
    copy = duplicate_quote(quote.pk, quote.prepared_by or prices["supply"])
    copy_items = list(copy.items.order_by("position"))
    cert = copy.charges.get(charge_type__code="CERT")
    assert cert.item_id == copy_items[1].pk
    assert [i.full_cost for i in copy_items] == [D("31815000"), D("56519600"), D("28078000"), D("3666300")]
    assert copy.charges.exclude(charge_type__code="CERT").filter(item__isnull=False).count() == 0

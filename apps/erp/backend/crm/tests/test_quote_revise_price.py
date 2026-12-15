"""QUOTE-REVISE-PRICE: версия 2 после «Отозвать и исправить» (и «Исправить» до отправки) стартует с теми же ценами, что у
версии 1, включая введённые вручную; пересчёт — только когда сотрудник что-то меняет."""

from __future__ import annotations

from decimal import Decimal

import pytest

from crm.models import CalcLine, Quote, QuoteItem
from crm.tests.test_calc import _api, _started, _url, world  # noqa: F401 — фикстура world
from crm.tests.test_quote_lifecycle_d26g import _decide
from crm.tests.test_quote_withdraw_revise import _sent, _withdraw

pytestmark = pytest.mark.django_db


def _prices(quote):
    """Что клиент видит в строках: количество, единица, цена без НДС, как цена поставлена."""
    rows = []
    for item in quote.items.order_by("position", "id"):
        calc = CalcLine.objects.filter(item=item).first()
        rows.append(
            (
                item.quantity,
                item.unit,
                item.final_price_excl_vat,
                item.client_price_fixed,
                calc.price_basis if calc else None,
                calc.margin_percent if calc else None,
            )
        )
    return rows


def _set_manual_price(world, goods_id, price="14000"):  # noqa: F811
    response = _api(world["supply"]).patch(
        _url(world, f"lines/{goods_id}/"),
        {"purchase_price": "10000", "client_price": price},
        format="json",
    )
    assert response.status_code == 200, response.json()


def test_withdraw_keeps_manual_prices_units_and_quantities(world):  # noqa: F811
    quote, _goods_id, _raw = _sent(world, link=False)
    before = _prices(quote)
    assert any(row[2] for row in before)
    assert _withdraw(world).status_code == 200
    v2 = Quote.objects.get(deal=world["deal"], version=2)
    assert _prices(v2) == before, "версия 2 стартует с теми же ценами, единицами и количествами"
    assert v2.total_incl_vat == quote.total_incl_vat and v2.subtotal_excl_vat == quote.subtotal_excl_vat


@pytest.mark.parametrize(
    "line_edit",
    [{"client_price": "14000"}, {"margin_pct": "28.57"}, {"markup_pct": "40"}],
    ids=["manual_price", "line_margin", "line_markup"],
)
def test_price_set_on_the_line_survives_withdraw_exactly(world, line_edit):  # noqa: F811
    """Цена 14000 при закупке 10000: введена рукой, получена от маржи строки (28,6 %) или от наценки — версия 2 стартует
    с тем же числом, а не с ценой от маржи по умолчанию (12 000)."""
    goods_id, service_id = _started(world)
    response = _api(world["supply"]).patch(
        _url(world, f"lines/{goods_id}/"),
        {"purchase_price": "10000", **line_edit},
        format="json",
    )
    assert response.status_code == 200, response.json()
    _api(world["engineer"]).patch(
        _url(world, f"lines/{service_id}/"),
        {"crew_rate": "1500000", "crew_days": "3", "client_price": "5400000"},
        format="json",
    )
    assert _api(world["supply"]).post(_url(world, f"lines/{goods_id}/visa/")).status_code == 200
    assert _api(world["engineer"]).post(_url(world, f"lines/{service_id}/visa/")).status_code == 200
    assert _api(world["supply"]).post(_url(world, "ready/")).status_code == 200
    quote = Quote.objects.get(deal=world["deal"])
    assert _decide(quote, "approve", quote.version) == "applied"
    from crm.models import Deal
    from crm.services.quotes._shared import _set_quote_status

    quote.refresh_from_db()
    _set_quote_status(quote, "SENT")
    Deal.objects.filter(pk=world["deal"].pk).update(stage=type(world["deal"].stage).objects.get(code="QUOTE_SENT"))
    before = _prices(quote)
    sent_price = QuoteItem.objects.get(pk=goods_id).final_price_excl_vat
    assert sent_price > Decimal("10000"), before

    assert _withdraw(world).status_code == 200
    v2 = Quote.objects.get(deal=world["deal"], version=2)
    assert _prices(v2) == before, "версия 2 стартует ровно с теми же ценами"
    # и после открытия расчёта (любой пересчёт при чтении/правке другой строки) цена не уходит
    sheet = _api(world["supply"]).get(_url(world, ""))
    goods_v2 = v2.items.order_by("position", "id").first()
    line = next(row for row in sheet.json()["lines"] if row["id"] == goods_v2.pk)
    assert Decimal(line["client_price"]) == sent_price

"""РАСЧ-3 (3): порог маржи проверяется по марже сделки после всех расходов (решение владельца 2026-11-28).

Эталон — КП из `test_quote_costs_golden`: маржа строк 19,3 %, маржа сделки 18,5 % (операционная прибыль / выручка со
статьями). Порог ставим между двумя числами, чтобы правило нельзя было подменить прежним (по строкам).
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from crm.models import ActivityLog, Quote
from crm.services.quotes import compute_quote_economics
from crm.services.quotes.lifecycle_audit import log_below_floor_send
from crm.services.quotes.lifecycle_gates import assert_send_economics
from crm.services.quotes.pricing import deal_margin_display
from crm.tests.test_calc import _api, _url
from crm.tests.test_calc import world as calc_world  # noqa: F401
from crm.tests.test_calc_partner_price import prices  # noqa: F401
from crm.tests.test_quote_costs_golden import add_charge, build_quote, golden

pytestmark = pytest.mark.django_db
D = Decimal


def _floor(world, value):
    row = world["seller"].settings
    row.min_margin_percent = D(value)
    row.save()


def test_golden_deal_margin_is_18_5_and_not_below_15(prices):  # noqa: F811
    quote, _ = golden(prices)
    eco = compute_quote_economics(quote)
    assert eco["deal_margin_percent"] == D("18.5")
    assert eco["gross_margin_percent"] == D("19.3")  # маржа строк — как было
    assert eco["min_margin_percent"] == D("15")
    assert eco["below_floor"] is False


def test_line_margin_above_floor_deal_margin_below_asks_for_justification(prices):  # noqa: F811
    quote, _ = golden(prices)
    _floor(prices, "19")  # строки 19,3 ≥ 19, сделка 18,46 < 19
    eco = compute_quote_economics(quote)
    assert eco["gross_margin_percent"] >= D("19") > eco["deal_margin_percent"]
    assert eco["below_floor"] is True
    with pytest.raises(ValueError, match="BELOW_FLOOR_JUSTIFICATION_REQUIRED"):
        assert_send_economics(quote, eco, "")
    assert_send_economics(quote, eco, "Стратегический клиент")  # с обоснованием уходит


def test_line_margin_below_floor_deal_margin_above_passes(prices):  # noqa: F811
    quote, _ = golden(prices)
    add_charge(quote, "SERVICE", "40000000", cost_amount=D("0"))  # выручка без расхода тянет сделку вверх
    quote = Quote.objects.get(pk=quote.pk)
    eco = compute_quote_economics(quote)
    assert eco["deal_margin_percent"] > eco["gross_margin_percent"]
    _floor(prices, str(eco["gross_margin_percent"] + D("0.5")))
    eco = compute_quote_economics(quote)
    assert eco["gross_margin_percent"] < eco["min_margin_percent"] <= eco["deal_margin_percent"]
    assert eco["below_floor"] is False
    assert_send_economics(quote, eco, "")


def test_quote_without_charges_has_deal_margin_of_lines(prices):  # noqa: F811
    quote, _ = build_quote(prices)
    eco = compute_quote_economics(Quote.objects.get(pk=quote.pk))
    assert eco["deal_margin_percent"] == eco["gross_margin_percent"]


def test_zero_revenue_is_never_below_floor(prices):  # noqa: F811
    quote, _ = build_quote(prices)
    quote.subtotal_excl_vat = D("0")
    quote.charges_total = D("0")
    eco = compute_quote_economics(quote)
    assert eco["below_floor"] is False
    assert eco["deal_margin_percent"] == D("0")


def test_below_floor_event_records_deal_margin(prices):  # noqa: F811
    quote, _ = golden(prices)
    _floor(prices, "19")
    eco = compute_quote_economics(quote)
    log_below_floor_send(quote, prices["supply"], "Тендер", eco)
    event = ActivityLog.objects.get(event_code="quote.sent_below_floor", entity_id=quote.id)
    assert event.event_params["margin_percent"] == "18.5"
    assert event.event_params["margin_basis"] == "deal"  # старые события без признака читаются как маржа строк
    assert event.event_params["floor_percent"].startswith("19")


def test_display_never_rounds_below_floor_up_to_the_floor():
    assert deal_margin_display(D("14.96"), D("15")) == D("14.96")
    assert deal_margin_display(D("14.999"), D("15")) == D("14.99")
    assert deal_margin_display(D("15.04"), D("15")) == D("15.0")
    assert deal_margin_display(D("18.457"), D("15")) == D("18.5")


def test_calc_sheet_total_follows_deal_margin(prices):  # noqa: F811
    golden(prices)
    totals = _api(prices["supply"]).get(_url(prices)).json()["totals"]
    assert totals["margin_pct"] == "18.5"
    assert totals["deal_margin_pct"] == "18.5"
    assert totals["margin_below"] is False


def test_calc_sheet_total_below_floor_by_deal_and_never_shown_as_the_floor(prices):  # noqa: F811
    golden(prices)
    from crm.services import calc_tasks

    task = calc_tasks.latest_task(prices["deal"].pk)
    task.min_margin_pct = D("18.48")  # порог итога — из резолюции
    task.save(update_fields=["min_margin_pct"])
    # маржа строк итога 18,5 ≥ 18,48, сделка 18,457 < 18,48
    totals = _api(prices["supply"]).get(_url(prices)).json()["totals"]
    assert totals["margin_below"] is True
    assert totals["deal_margin_pct"] == "18.45"  # а не «18.5» рядом с порогом 18.5


def test_ready_event_carries_deal_margin_after_all_costs(prices):  # noqa: F811
    from django.utils import timezone

    from crm.services.eds_quote_approval import build_ready_payload

    quote, _ = golden(prices)
    payload = build_ready_payload(quote, ready_at=timezone.now())
    assert payload["margin_basis"] == "deal"
    assert payload["margin_pct"] == "18.45"  # операционная прибыль / (строки + статьи), вниз до сотых
    assert payload["margin_amount"] == "66454800.00"
    assert payload["cost"] == "293597200.00"  # 287 720 000 + расходы реализации 5 877 200

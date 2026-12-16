"""QUOTE-V2-CLIENT: один срок поставки на КП — решает `quote_line_lead_time` / `effective_quote_lead_time`; PDF, публичная
страница и портал читают его же. Правило: срок строки, введённый человеком, > срок КП, введённый человеком, > срок
строки из каталога/поставщика > нет срока."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sales.models import CalcLine

from crm.models import Deal, Quote, QuoteItem
from crm.services.documents.projection import client_optional_items, client_projection_items
from crm.services.quotes.pricing import effective_quote_lead_time, quote_line_lead_time


def _item(lead=0, manual=None):
    calc = None if manual is None else SimpleNamespace(lead_manual=manual)
    return SimpleNamespace(lead_time_days=lead, calc=calc)


def _quote(override=None):
    return SimpleNamespace(delivery_lead_time_days=override)


@pytest.mark.parametrize(
    ("item", "override", "expected"),
    [
        (_item(7), 12, 12),  # срок КП, введённый вручную, важнее срока из каталога
        (_item(7), None, 7),  # срока КП нет — собственный срок строки
        (_item(0), 12, 12),  # у строки срока нет — печатается срок КП
        (_item(0), None, 0),  # нигде нет — «В наличии» решает показ
        (_item(5, manual=True), 12, 5),  # срок, вписанный в строку руками, важнее срока КП
        (_item(7, manual=False), 12, 12),  # строка не помечена «вписано человеком» — срок КП
        (_item(7), 0, 7),  # 0 у КП — метка «срок уточняется», не срок
    ],
)
def test_line_lead_time_rule(item, override, expected):
    assert quote_line_lead_time(item, _quote(override)) == expected


@pytest.mark.django_db
def test_every_surface_reads_the_same_term():
    """Срок КП 12 введён руками, у позиции из каталога 7: PDF/публичная страница (проекция), срок КП и строки —
    одно число; строка с собственным сроком от руки остаётся при нём."""
    deal = Deal.objects.create(title="Срок")
    quote = Quote.objects.create(deal=deal, version=1, delivery_lead_time_days=12)
    QuoteItem.objects.create(
        quote=quote, display_type="ITEM", imported_raw_name="А", quantity=1, lead_time_days=7, position=1
    )
    manual = QuoteItem.objects.create(
        quote=quote, display_type="ITEM", imported_raw_name="Б", quantity=1, lead_time_days=5, position=2
    )
    CalcLine.objects.create(item=manual, lead_manual=True)
    QuoteItem.objects.create(
        quote=quote,
        display_type="ITEM",
        imported_raw_name="В",
        quantity=1,
        lead_time_days=3,
        is_optional=True,
        position=3,
    )
    quote.refresh_from_db()

    rows = {row["imported_raw_name"]: row["lead_time_days"] for row in client_projection_items(quote)}
    assert rows == {"А": 12, "Б": 5}
    assert [row["lead_time_days"] for row in client_optional_items(quote)] == [12]
    assert quote.effective_delivery_lead_time_days == effective_quote_lead_time(quote) == 12

    Quote.objects.filter(pk=quote.pk).update(delivery_lead_time_days=None)
    quote.refresh_from_db()
    rows = {row["imported_raw_name"]: row["lead_time_days"] for row in client_projection_items(quote)}
    assert rows == {"А": 7, "Б": 5}
    assert (
        quote.effective_delivery_lead_time_days == 7
    ), "без срока КП — самый долгий из обязательных строк (опциональная не в счёт)"

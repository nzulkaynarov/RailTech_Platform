"""QUOTE-V2-CLIENT: один срок поставки на КП — решает `quote_line_lead_time` / `effective_quote_lead_time`; PDF, публичная
страница и портал читают его же. Правило: срок строки, введённый человеком, > срок КП, введённый человеком, > срок
строки из каталога/поставщика > срок КП в целом (строка без срока не пустая, если срок есть у КП) > нет срока.
Срок КП в целом — больший из срока КП руками и сроков строк: шапка и строки не расходятся."""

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
        (_item(0), None, 0),  # нигде нет — «В наличии» / «уточняется» решает показ
        (_item(5, manual=True), 12, 5),  # срок, вписанный в строку руками, важнее срока КП
        (_item(7, manual=False), 12, 12),  # строка не помечена «вписано человеком» — срок КП
        (_item(7), 0, 7),  # 0 у КП — метка «срок уточняется», не срок
    ],
)
def test_line_lead_time_rule(item, override, expected):
    assert quote_line_lead_time(item, _quote(override), header=override or 0) == expected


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


def _quote_with_lines(*terms, override=None, note=""):
    deal = Deal.objects.create(title="Срок")
    quote = Quote.objects.create(deal=deal, version=1, delivery_lead_time_days=override, delivery_note=note)
    for position, days in enumerate(terms, start=1):
        QuoteItem.objects.create(
            quote=quote,
            display_type="ITEM",
            imported_raw_name=f"Поз{position}",
            quantity=1,
            lead_time_days=days,
            position=position,
        )
    quote.refresh_from_db()
    return quote


def _surfaces(quote):
    """Срок и «уточняется» по каждой строке с каждой поверхности: проекция (PDF, письмо, публичная страница) и портал."""
    from portal.projections import quote_lines

    rows = [row for row in client_projection_items(quote) if row["display_type"] == "ITEM"]
    projection = [(row["lead_time_days"], row["lead_pending"]) for row in rows]
    portal = [
        (line["lead_time_days"] or 0, line["lead_pending"]) for line in quote_lines(quote) if line["kind"] == "item"
    ]
    return projection, portal


@pytest.mark.django_db
def test_probe_line_without_a_term_takes_the_quote_term_on_every_surface():
    """Находка ревью: срока КП руками нет, строки 30 и 0 дней — у обеих «до 30 дн.», и шапка 30: PDF, публичная
    страница, портал и письмо читают одну проекцию, расхождения нет."""
    quote = _quote_with_lines(30, 0)
    projection, portal = _surfaces(quote)
    assert projection == portal == [(30, False), (30, False)]
    assert quote.effective_delivery_lead_time_days == 30


@pytest.mark.django_db
def test_header_is_the_slowest_line_and_a_line_term_set_by_hand_is_not_hidden_by_it():
    """Срок КП 12 руками, строка с руками вписанным 40: шапка 40 (больший), строки 12 и 40 — не расходятся."""
    quote = _quote_with_lines(7, 40, override=12)
    CalcLine.objects.create(item=quote.items.get(position=2), lead_manual=True)
    quote.refresh_from_db()
    projection, portal = _surfaces(quote)
    assert projection == portal == [(12, False), (40, False)]
    assert quote.effective_delivery_lead_time_days == 40


@pytest.mark.django_db
def test_pending_line_is_exposed_to_the_portal_like_the_pdf_says_it():
    """«Срок уточняется»: срока нет ни у строки, ни у КП, у КП метка — PDF печатает «уточняется», портал отдаёт тот же признак."""
    from crm.services.calculation import LEAD_PENDING_NOTE

    quote = _quote_with_lines(0, 0, override=0, note=LEAD_PENDING_NOTE)
    projection, portal = _surfaces(quote)
    assert projection == portal == [(0, True), (0, True)]
    assert quote.effective_delivery_lead_time_days == 0


@pytest.mark.django_db
def test_mixed_pending_line_stays_pending_and_the_contract_names_no_term():
    """Находка ревью, обычный путь «Расчёт готов»: у строки А срок поставщика 30, у строки Б срока нет → у КП срок 0 и
    пометка «уточняется». Б остаётся «уточняется» (срок А она не наследует), у КП срока нет, договор — «в сроки,
    согласованные Сторонами», а не «в срок до 30 календарных дней»."""
    from crm.services.calculation import LEAD_PENDING_NOTE
    from crm.services.document_blocks import _contract_delivery_terms

    quote = _quote_with_lines(30, 0, override=0, note=LEAD_PENDING_NOTE)
    projection, portal = _surfaces(quote)
    assert projection == portal == [(30, False), (0, True)]
    assert quote.effective_delivery_lead_time_days == 0
    assert _contract_delivery_terms(quote) == "в сроки, согласованные Сторонами"


@pytest.mark.django_db
def test_pending_mark_without_a_pending_line_does_not_hide_the_terms():
    """Пометка осталась, а строк без срока нет (все со сроками): срок КП — самый долгий, как обычно."""
    from crm.services.calculation import LEAD_PENDING_NOTE

    quote = _quote_with_lines(30, 12, override=0, note=LEAD_PENDING_NOTE)
    projection, _portal = _surfaces(quote)
    assert projection == [(30, False), (12, False)]
    assert quote.effective_delivery_lead_time_days == 30

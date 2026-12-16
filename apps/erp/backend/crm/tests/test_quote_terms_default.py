"""QUOTE-TERMS-DEFAULT: условия КП (оплата, «действует до») берутся из настроек компании при создании и новой версии КП,
а срок строки, введённый человеком, доходит из расчёта до строк КП и PDF."""

from __future__ import annotations

from datetime import timedelta
from io import BytesIO

import pytest
from django.utils import timezone

from accounts.models import CompanySettings
from crm.models import Quote, QuoteItem
from crm.services.quotes.duplicate import duplicate_quote
from crm.tests.test_calc import _api, _started, _url, world  # noqa: F401 — фикстура world
from crm.tests.test_quote_lifecycle_d26g import _decide, _ready  # noqa: F401
from crm.tests.test_quote_withdraw_revise import _sent, _withdraw  # noqa: F401

pytestmark = pytest.mark.django_db

TERMS = "50% предоплата, остаток при отгрузке"


def _settings(world, **fields):  # noqa: F811
    CompanySettings.objects.update_or_create(company=world["seller"], defaults=fields)


def _today_plus(days: int):
    return timezone.localdate() + timedelta(days=days)


def test_new_quote_takes_payment_terms_and_validity_from_company_settings(world):  # noqa: F811
    _settings(world, default_payment_terms=TERMS, default_offer_validity_days=14)
    _started(world)
    quote = Quote.objects.get(deal=world["deal"])
    assert quote.payment_terms == TERMS
    assert quote.valid_until == _today_plus(14)


def test_company_without_defaults_leaves_the_terms_empty_not_invented(world):  # noqa: F811
    _started(world)
    quote = Quote.objects.get(deal=world["deal"])
    assert quote.payment_terms == "" and quote.valid_until is None


def test_revision_keeps_manual_terms(world):  # noqa: F811
    _settings(world, default_payment_terms=TERMS, default_offer_validity_days=14)
    _started(world)
    source = Quote.objects.get(deal=world["deal"])
    Quote.objects.filter(pk=source.pk).update(payment_terms="100% предоплата", valid_until=_today_plus(60))
    copy = duplicate_quote(source.pk, world["supply"], carry_calc=True)
    assert copy.payment_terms == "100% предоплата"
    assert copy.valid_until == _today_plus(60)


def test_revision_fills_empty_terms_and_renews_an_expired_validity(world):  # noqa: F811
    _started(world)  # настроек ещё не было: у КП условий нет
    source = Quote.objects.get(deal=world["deal"])
    assert source.payment_terms == "" and source.valid_until is None
    _settings(world, default_payment_terms=TERMS, default_offer_validity_days=14)
    copy = duplicate_quote(source.pk, world["supply"], carry_calc=True)
    assert copy.payment_terms == TERMS and copy.valid_until == _today_plus(14)

    Quote.objects.filter(pk=source.pk).update(valid_until=_today_plus(-3))
    again = duplicate_quote(source.pk, world["supply"], carry_calc=True)
    assert again.valid_until == _today_plus(14), "истёкший срок не переносится в новую версию"


def _manual_lead_equal_to_own_stock_lead(world):  # noqa: F811
    """Своё предложение: срок «со склада» 7 дней, остатка не хватает, поставщиков нет; снабженец вписал те же 7 дней."""
    from catalog.models import SupplierOffer

    SupplierOffer.objects.filter(product=world["rail"]).exclude(supplier=world["seller"]).delete()
    SupplierOffer.objects.filter(product=world["rail"], supplier=world["seller"]).update(
        in_stock_lead_time_days=7, stock_quantity=1
    )
    goods_id, service_id = _started(world)
    response = _api(world["supply"]).patch(
        _url(world, f"lines/{goods_id}/"),
        {"purchase_price": "90000000", "client_price": "99000000", "lead_days": 7},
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
    ready = _api(world["supply"]).post(_url(world, "ready/"))
    assert ready.status_code == 200, ready.json()
    return goods_id


def test_manual_line_lead_time_survives_ready_even_when_it_equals_the_stock_lead(world):  # noqa: F811
    goods_id = _manual_lead_equal_to_own_stock_lead(world)
    assert QuoteItem.objects.get(pk=goods_id).lead_time_days == 7


def test_manual_line_lead_time_is_in_the_client_rows_and_the_pdf(world):  # noqa: F811
    from pypdf import PdfReader

    from crm.services.documents import (
        client_optional_items,
        client_projection_items,
        document_brand_context,
        quote_document_extras,
    )
    from crm.services.documents.rt_documents import quote_pdf

    _manual_lead_equal_to_own_stock_lead(world)
    quote = Quote.objects.get(deal=world["deal"])
    rows = [row for row in client_projection_items(quote) if row["display_type"] == "ITEM"]
    assert any(row["lead_time_days"] == 7 for row in rows)
    seller = quote.seller_company
    pdf = quote_pdf(
        quote,
        items=client_projection_items(quote),
        optional_items=client_optional_items(quote),
        extras=quote_document_extras(quote, seller),
        brand=document_brand_context(seller),
        draft=True,
    )
    text = " ".join(" ".join(page.extract_text().split()) for page in PdfReader(BytesIO(pdf)).pages)
    assert "до 7 дн" in text, text[-900:]


def test_withdraw_and_fix_fills_the_terms_but_keeps_v1_prices_vat_and_margin(world):  # noqa: F811
    """Версия 2 после «Отозвать и исправить» начинается с тех же цен: НДС и наценка v1 не следуют за сменой настроек
    (QUOTE-REVISE-PRICE); условия оплаты и «действует до» — из настроек."""
    from decimal import Decimal

    quote, _goods, _raw = _sent(world)
    Quote.objects.filter(pk=quote.pk).update(
        vat_rate=Decimal("12"), margin_percent=Decimal("0"), payment_terms="", valid_until=None
    )
    _settings(
        world,
        default_payment_terms=TERMS,
        default_offer_validity_days=14,
        default_vat_rate=Decimal("15"),
        default_margin_percent=Decimal("20"),
    )

    assert _withdraw(world).status_code == 200
    v2 = Quote.objects.get(deal=world["deal"], version=2)

    assert v2.payment_terms == TERMS and v2.valid_until == _today_plus(14)
    assert v2.vat_rate == Decimal("12"), "НДС версии 2 ушёл за настройками"
    assert v2.margin_percent == Decimal("0"), "наценка версии 2 ушла за настройками"


def test_resubmit_after_the_director_returned_it_fills_empty_terms_and_an_expired_validity(world):  # noqa: F811
    """Повторная отправка после возврата — та же строка КП с версией +1, копии нет: условия берутся из настроек, пустые
    или истёкшие; цены не трогаются."""
    from decimal import Decimal

    _ready(world)
    quote = Quote.objects.get(deal=world["deal"])
    Quote.objects.filter(pk=quote.pk).update(
        payment_terms="", valid_until=_today_plus(-5), vat_rate=Decimal("12"), margin_percent=Decimal("0")
    )
    assert _decide(quote, "return", 1, "Пересчитать") == "applied"
    _settings(
        world,
        default_payment_terms=TERMS,
        default_offer_validity_days=14,
        default_vat_rate=Decimal("15"),
        default_margin_percent=Decimal("20"),
    )

    response = _api(world["supply"]).post(_url(world, "ready/"))
    assert response.status_code == 200, response.json()
    quote.refresh_from_db()

    assert quote.version == 2
    assert quote.payment_terms == TERMS and quote.valid_until == _today_plus(14)
    assert quote.vat_rate == Decimal("12") and quote.margin_percent == Decimal("0")


def test_resubmit_keeps_manual_terms_and_a_future_validity(world):  # noqa: F811
    _ready(world)
    quote = Quote.objects.get(deal=world["deal"])
    Quote.objects.filter(pk=quote.pk).update(payment_terms="100% предоплата", valid_until=_today_plus(60))
    assert _decide(quote, "return", 1, "Пересчитать") == "applied"
    _settings(world, default_payment_terms=TERMS, default_offer_validity_days=14)

    assert _api(world["supply"]).post(_url(world, "ready/")).status_code == 200
    quote.refresh_from_db()

    assert quote.payment_terms == "100% предоплата" and quote.valid_until == _today_plus(60)

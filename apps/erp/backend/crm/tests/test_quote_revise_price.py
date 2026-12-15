"""QUOTE-REVISE-PRICE: версия 2 после «Отозвать и исправить» (и «Исправить» до отправки) стартует с теми же ценами, что у
версии 1, включая введённые вручную; пересчёт — только когда сотрудник что-то меняет."""

from __future__ import annotations

import datetime
from decimal import Decimal

import pytest
from django.db import models
from django.utils import timezone
from sales.tests.helpers_fx import set_rate

from crm.models import CalcLine, Deal, DealStage, Quote, QuoteItem
from crm.services.quotes._shared import _set_quote_status
from crm.services.quotes.duplicate import duplicate_quote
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


# ── поле за полем: всё, что список переносит, действительно доходит до версии 2 ──────────────────────────────────────


# Что обязана нести версия +1. Списки заданы здесь, а не берутся из `duplicate.py`: убрать поле из кода — значит
# получить красный тест по нему, а не молча уменьшить набор случаев.
CARRIED_QUOTE = (
    "quote_currency_id",
    "cost_currency_default_id",
    "vat_rate",
    "tax_country_id",
    "margin_percent",
    "delivery_basis_id",
    "delivery_lead_time_days",
    "delivery_note",
    "valid_until",
    "payment_terms",
    "notes",
)
CARRIED_FX = ("fx_manual", "fx_manual_meta")
CARRIED_ITEM = (
    "display_type",
    "is_optional",
    "position",
    "product_id",
    "offer_id",
    "imported_raw_name",
    "name_canonical",
    "quantity",
    "unit",
    "unit_code",
    "mpn",
    "gost_drawing",
    "hs_code",
    "note",
    "assigned_at",
    "frozen_base_price",
    "frozen_currency_id",
    "logistics_cost",
    "customs_duty",
    "margin_percent",
    "discount_percent",
    "lead_time_days",
    "client_price_fixed",
    "unit_weight_kg",
)
CARRIED_CALC = (
    "kind",
    "crew_rate",
    "crew_days",
    "price_basis",
    "margin_percent",
    "partner_priced",
    "partner_chosen",
    "lead_manual",
)


def _other_value(instance, name):
    """Значение поля, отличное от текущего: по типу поля (внешний ключ — другая запись той же таблицы)."""
    field = instance._meta.get_field(name)
    current = getattr(instance, name)
    if isinstance(field, models.ForeignKey):
        other = field.related_model.objects.exclude(pk=current).order_by("pk").first()
        assert other is not None, f"нет второй записи для {name}: добавьте её в тест"
        return other.pk
    if field.choices:
        return next(value for value, _label in field.choices if value != current)
    if isinstance(field, models.BooleanField):
        return not current
    if isinstance(field, models.JSONField):
        return {"USD": "13000"} if name == "fx_manual" else {"USD": {"reason": "договор"}}
    if isinstance(field, models.DateTimeField):
        return timezone.now() - datetime.timedelta(days=3)
    if isinstance(field, models.DateField):
        return timezone.localdate() + datetime.timedelta(days=21)
    if isinstance(field, models.DecimalField):
        return Decimal("12.34")
    if isinstance(field, models.IntegerField):
        return 7
    return f"v1-{name}"[: field.max_length or 40]


def _draft_with_lines(world):  # noqa: F811
    _started(world)
    return Quote.objects.get(deal=world["deal"])


@pytest.mark.parametrize("name", CARRIED_QUOTE)
def test_every_carried_quote_field_reaches_the_new_version(world, name):  # noqa: F811
    source = _draft_with_lines(world)
    value = _other_value(source, name)
    Quote.objects.filter(pk=source.pk).update(**{name: value})
    copy = duplicate_quote(source.pk, world["supply"], carry_calc=True)
    assert getattr(copy, name) == getattr(Quote.objects.get(pk=source.pk), name), name


@pytest.mark.parametrize("name", CARRIED_FX)
def test_contract_fx_is_carried_only_by_the_revise_path(world, name):  # noqa: F811
    source = _draft_with_lines(world)
    value = _other_value(source, name)
    Quote.objects.filter(pk=source.pk).update(**{name: value})
    carried = duplicate_quote(source.pk, world["supply"], carry_calc=True)
    assert getattr(carried, name) == value, name
    plain = duplicate_quote(source.pk, world["supply"])
    assert getattr(plain, name) != value, "обычное «Дублировать» договорный курс не наследует"


#: Столбцы, которые пересчёт строит заново (в списке переносятся, но значение задаёт расчёт, а не ввод).
_RECOMPUTED = {"logistics_cost"}


@pytest.mark.parametrize("name", [n for n in CARRIED_ITEM if n not in _RECOMPUTED])
def test_every_carried_item_field_reaches_the_new_version(world, name):  # noqa: F811
    source = _draft_with_lines(world)
    item = source.items.order_by("id").first()
    value = _other_value(item, name)
    QuoteItem.objects.filter(pk=item.pk).update(**{name: value})
    item.refresh_from_db()
    copy = duplicate_quote(source.pk, world["supply"], carry_calc=True)
    # строки копии заводятся в порядке исходных; сравниваем значения поля по всей КП, а не «первую строку»
    assert sorted(map(str, copy.items.values_list(name, flat=True))) == sorted(
        map(str, source.items.values_list(name, flat=True))
    ), name


@pytest.mark.parametrize("name", CARRIED_CALC)
def test_every_carried_calc_field_reaches_the_new_version(world, name):  # noqa: F811
    source = _draft_with_lines(world)
    item = source.items.order_by("id").first()
    line = CalcLine.objects.get(item=item)
    value = _other_value(line, name)
    CalcLine.objects.filter(pk=line.pk).update(**{name: value})
    line.refresh_from_db()
    copy = duplicate_quote(source.pk, world["supply"], carry_calc=True)
    copied = CalcLine.objects.get(item=copy.items.get(product_id=item.product_id))
    assert getattr(copied, name) == getattr(line, name), name


def test_plain_duplicate_does_not_copy_calc_lines(world):  # noqa: F811
    """Обычное «Дублировать» строк расчёта не создаёт: расчёт — отдельный процесс заявки."""
    source = _draft_with_lines(world)
    copy = duplicate_quote(source.pk, world["supply"])
    assert not CalcLine.objects.filter(item__quote=copy).exists()


# ── сквозные случаи: условия КП, договорный курс и ручной срок переживают отзыв → правку ───────────────────────────────


def _sent_with(world, goods_edit, *, quote_edit=None):  # noqa: F811
    """КП отправлено клиенту; `goods_edit` — правка строки товара, `quote_edit` — поля КП (условия, договорный курс)."""
    from crm.services import QuoteCalculationService

    goods_id, service_id = _started(world)
    assert _api(world["supply"]).patch(_url(world, f"lines/{goods_id}/"), goods_edit, format="json").status_code == 200
    assert (
        _api(world["engineer"])
        .patch(
            _url(world, f"lines/{service_id}/"),
            {"crew_rate": "1500000", "crew_days": "3", "client_price": "5400000"},
            format="json",
        )
        .status_code
        == 200
    )
    quote = Quote.objects.get(deal=world["deal"])
    if quote_edit:
        Quote.objects.filter(pk=quote.pk).update(**quote_edit)
        QuoteCalculationService.recalculate_quote(quote.pk)
    assert _api(world["supply"]).post(_url(world, f"lines/{goods_id}/visa/")).status_code == 200
    assert _api(world["engineer"]).post(_url(world, f"lines/{service_id}/visa/")).status_code == 200
    assert _api(world["supply"]).post(_url(world, "ready/")).status_code == 200
    quote.refresh_from_db()
    assert _decide(quote, "approve", quote.version) == "applied"
    quote.refresh_from_db()
    _set_quote_status(quote, "SENT")
    Deal.objects.filter(pk=world["deal"].pk).update(stage=DealStage.objects.get(code="QUOTE_SENT"))
    return quote


def _v2_after_withdraw(world):  # noqa: F811
    assert _withdraw(world).status_code == 200
    return Quote.objects.get(deal=world["deal"], version=2)


def test_terms_of_the_quote_survive_withdraw(world):  # noqa: F811
    terms = {
        "payment_terms": "30% предоплата, 70% по отгрузке",
        "valid_until": (timezone.localdate() + datetime.timedelta(days=20)).isoformat(),
        "delivery_days": 33,
        "delivery_note": "под заказ",
    }
    sent = _sent_with(world, {"purchase_price": "10000", "margin_pct": "28.57"})
    assert _api(world["supply"]).patch(_url(world, "terms/"), terms, format="json").status_code in (200, 409)
    Quote.objects.filter(pk=sent.pk).update(
        payment_terms=terms["payment_terms"],
        valid_until=terms["valid_until"],
        delivery_lead_time_days=33,
        delivery_note="под заказ",
    )
    sent.refresh_from_db()
    v2 = _v2_after_withdraw(world)
    for field in ("payment_terms", "valid_until", "delivery_lead_time_days", "delivery_note"):
        assert getattr(v2, field) == getattr(sent, field), field
    assert v2.payment_terms == "30% предоплата, 70% по отгрузке"


def test_contract_rate_keeps_the_price_of_a_usd_line_after_withdraw(world):  # noqa: F811
    """Договорный курс 13 000 против курса ЦБ 12 000: цена строки «от маржи» не падает на 17 000 после отзыва."""
    set_rate("USD", "12000")
    sent = _sent_with(
        world,
        {"purchase_price": "1", "purchase_currency": "USD", "margin_pct": "28.57"},
        quote_edit={"fx_manual": {"USD": "13000"}, "fx_manual_meta": {"USD": {"reason": "договор"}}},
    )
    before = _prices(sent)
    v2 = _v2_after_withdraw(world)
    assert _prices(v2) == before
    assert v2.fx_manual == {"USD": "13000"} and v2.fx_manual_meta == {"USD": {"reason": "договор"}}


def test_cbu_rate_drift_is_taken_fresh_by_the_new_version(world):  # noqa: F811
    """Решено (DECISIONS 2026-10-14, M1-ERP-08): новая версия КП — свежий курс ЦБ; цена «от маржи» едет с курсом."""
    set_rate("USD", "12000")
    sent = _sent_with(world, {"purchase_price": "1", "purchase_currency": "USD", "margin_pct": "28.57"})
    before = _prices(sent)
    set_rate("USD", "12600")
    v2 = _v2_after_withdraw(world)
    assert _prices(v2) != before


def test_manual_lead_time_keeps_its_protection_after_withdraw(world):  # noqa: F811
    _sent_with(world, {"purchase_price": "10000", "margin_pct": "28.57", "lead_days": 17})
    sent_line = (
        CalcLine.objects.filter(item__quote__deal=world["deal"], item__quote__version=1).order_by("item_id").first()
    )
    assert sent_line.lead_manual is True
    sent_lead = sent_line.item.lead_time_days
    v2 = _v2_after_withdraw(world)
    line = CalcLine.objects.filter(item__quote=v2).order_by("item_id").first()
    assert line.lead_manual is True and line.item.lead_time_days == sent_lead

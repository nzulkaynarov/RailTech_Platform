"""CATALOG-INTL-1: a price is written only when it is clear which column is the price of one unit."""

from decimal import Decimal
from itertools import permutations

import pytest

from sourcing.catalog_import import run_catalog_import
from sourcing.price_columns import resolve_columns
from sourcing.price_headers import NOT_UNIT, OTHER, QUANTITY, UNIT, classify, price_choice
from sourcing.tests.test_catalog_import_intl import _xlsx, seller, world  # noqa: F401

CLASSES = {
    UNIT: [
        "Цена",
        "Narx",
        "Price",
        "Unit Price",
        "Price per unit",
        "Price per pc",
        "Price/pcs",
        "Price each",
        "Price (USD)",
        "Price, sum",
        "Цена, сум",
        "Цена, руб.",
        "Цена с НДС",
        "Цена без НДС",
        "Цена за ед.",
        "Цена ед.",
        "Цена за единицу",
        "Цена за ед. изм.",
        "Цена за шт",
        "Цена за 1 шт",
        "Цена на 01.12.2026",
        "Цена на 01/12",
        "1 dona uchun narx",
        "Birlik narxi",
        "Rate",
        "Rate (USD)",
        "Unit cost",
    ],
    NOT_UNIT: [
        "Цена итого",
        "Стоимость всего",
        "Общая стоимость",
        "Сумма",
        "Сумма с НДС",
        "Total Price",
        "Total",
        "Amount",
        "Extended price",
        "Jami narx",
        "Summa",
        "Цена доставки",
        "Стоимость доставки",
        "Стоимость перевозки",
        "Delivery price",
        "Freight cost total",
        "Shipping price",
        "Yetkazib berish narxi",
        "Old price",
        "Previous price",
        "Старая цена",
        "Eski narx",
    ],
    QUANTITY: [
        "Цена за тыс. шт",
        "цена за тысячу",
        "цена, руб./тыс. шт",
        "Price per thousand",
        "Price per hundred",
        "Price per dozen",
        "Price per pack of 100",
        "Price per box",
        "Цена за упаковку 100 шт",
        "Цена за пачку",
        "Цена за коробку",
        "Цена за сотню",
        "Цена за дюжину",
        "цена (1000 шт)",
        "price (per100)",
        "price per 1'000",
        "Price for 1000",
        "Price per 1,000 pcs",
        "1000 dona uchun narx",
        "ming dona narxi",
    ],
    OTHER: [
        "Цена дилерская",
        "Price FOB Shanghai",
        "FOB price",
        "Price list",
        "Стоимость",
        "Price (incl. delivery)",
        "Price incl. freight",
        "Цена с доставкой",
        "Цена с учетом доставки",
    ],
}


@pytest.mark.parametrize(
    ("header", "kind"), [(header, kind) for kind, headers in CLASSES.items() for header in headers]
)
def test_class_of_a_header(header, kind):
    assert classify([header.lower()]) == {header.lower(): kind}


@pytest.mark.parametrize(
    "header",
    ["Price unit", "Price currency", "Единица цены", "Валюта цены", "Narx birligi", "Price valid until", "GST Rate"]
    + ["Delivery (weeks)", "Срок поставки", "Total qty", "Всего, шт", "Вес"],
)
def test_columns_that_hold_no_price(header):
    assert classify([header.lower(), "price"]).get(header.lower()) not in (UNIT, OTHER, QUANTITY, NOT_UNIT)


#: money columns → the chosen price column, or None when nothing may be written as a price
FILES = [
    (["Цена итого", "Цена доставки"], None),
    (["Стоимость всего", "Стоимость доставки"], None),
    (["Total Price"], None),
    (["Total Price", "Old price"], None),
    (["Total Price", "Price unit"], None),
    (["Total Price", "Price list"], "Price list"),
    (["Цена за ед.", "Цена итого", "Ед. изм."], "Цена за ед."),
    (["Цена ед.", "Цена итого", "Ед. изм."], "Цена ед."),
    (["Цена за единицу", "Ед. изм."], "Цена за единицу"),
    (["Кол-во", "Цена за ед.", "Стоимость"], "Цена за ед."),
    (["Общая стоимость", "Цена"], "Цена"),
    (["Unit Price", "Price"], "Price"),
    (["Unit Price", "Price list"], "Unit Price"),
    (["Цена дилерская"], "Цена дилерская"),
    (["FOB price", "Total Price"], "FOB price"),
    (["Цена дилерская", "Price FOB Shanghai"], None),
    (["Цена с НДС", "Цена без НДС"], None),
    (["Цена с НДС", "Цена без НДС", "Цена"], "Цена"),
    (["Unit Price (USD)", "Unit Price (EUR)"], None),
    (["Цена, сум", "Price USD"], None),
    (["Цена дилерская", "Цена за 100 шт"], None),
    (["Цена за 100 шт"], "Цена за 100 шт"),
    (["Цена за тысячу", "Total Price"], "Цена за тысячу"),
    (["Стоимость", "Сумма"], "Стоимость"),
]


@pytest.mark.parametrize(("columns", "chosen"), FILES, ids=lambda value: str(value))
def test_the_chosen_column_does_not_depend_on_the_order(columns, chosen):
    for order in permutations(columns):
        headers = ["наименование", *(column.lower() for column in order)]
        expected = chosen.lower() if chosen else None
        assert price_choice(headers)[0] == expected, order
        assert resolve_columns(headers)["price"] == expected, order
        if "Ед. изм." in columns:
            assert resolve_columns(headers)["uom"] == "ед. изм.", order


def test_the_columns_in_doubt_are_named():
    assert price_choice(["цена дилерская", "price fob"])[1] == ["цена дилерская", "price fob"]
    assert price_choice(["цена итого", "цена доставки"])[1] == ["цена итого", "цена доставки"]


def _offers():
    from catalog.models import SupplierOffer

    return [offer.base_price for offer in SupplierOffer.objects.all()]


def test_a_total_and_a_delivery_price_write_no_price(world, seller):  # noqa: F811
    columns = ["Наименование", "Цена итого", "Цена доставки"]
    result = run_catalog_import(_xlsx([["Вентиль", 9500, 300]], columns), seller.id)

    assert (result["created"], result["skipped"], _offers()) == (1, 0, [])
    assert result["warnings"] == [{"row": 2, "message": "PRICE_COLUMN_UNCLEAR:Цена итого, Цена доставки"}]


@pytest.mark.parametrize("header", ["Цена за тыс. шт", "price (per100)", "price per 1'000"])
def test_a_price_of_many_units_is_refused(world, seller, header):  # noqa: F811
    result = run_catalog_import(_xlsx([["Шайба", 950]], ["Наименование", header]), seller.id)

    assert result["skipped"] == 1 and "PRICE_PER_QUANTITY" in str(result["errors"])
    assert _offers() == []


def test_the_unit_price_is_written_whatever_stands_beside_it(world, seller):  # noqa: F811
    columns = ["Наименование", "Стоимость всего", "Ед. изм.", "Цена за ед."]
    result = run_catalog_import(_xlsx([["Вентиль", 9500, "шт", 950]], columns), seller.id)

    assert _offers() == [Decimal("950")], result["errors"]

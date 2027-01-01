"""CATALOG-INTL-1: the «Импорт» window shows, edits and writes the same values of a supplier's own headers."""

from decimal import Decimal
from io import BytesIO

import pandas as pd
import pytest
from ai.services.price_list import _rows_from_template_xlsx
from ai.services.review import canonical_values, problems_of
from ai.tests.test_import_review import _clean_cache, _lookups, admin, client, make_draft, supplier, url  # noqa: F401

from catalog.models import SupplierOffer
from master_data.models import Currency
from sourcing.price_rows import template_rows

pytestmark = pytest.mark.django_db

HEADERS = ["S.No", "Item Description", "Make", "Part No.", "UOM", "Unit Price (USD)", "Delivery (weeks)"]
RECORDS = [
    [1, "Gate valve", "ACME", "GV-1", "nos", 1540.5, 4],
    [2, "Ball valve", "ACME", "BV-2", "nos", "1,250.00", 4],
    [3, "Check valve", "ACME", "CV-3", "nos", "1,250", 4],
]


def _rows():
    buffer = BytesIO()
    pd.DataFrame(RECORDS, columns=HEADERS).to_excel(buffer, index=False)
    return _rows_from_template_xlsx(buffer.getvalue())


def test_the_file_is_read_under_the_template_headers():
    first = _rows()[0]
    assert first["Наименование"] == "Gate valve" and first["Цена"] == 1540.5 and first["Валюта"] == "USD"
    assert first["Артикул производителя"] == "GV-1" and first["Срок поставки"] == "4 weeks"
    assert "Unit Price (USD)" not in first and "Item Description" not in first
    assert canonical_values(first) == first


def test_the_window_marks_prices_as_the_write_does():
    values = [canonical_values(row) for row in _rows()]
    assert [problems_of("price_list", row) for row in values] == [[], [], ["price_invalid"]]
    assert problems_of("price_list", {"Наименование": "x", "Цена": "USD 12.5"}) == []
    assert problems_of("price_list", {"Наименование": "x", "Цена": "1.255"}) == ["price_invalid"]


def test_an_edited_value_wins_over_the_column_of_the_file():
    stored = {"Item Description": "Gate valve", "Unit Price (USD)": "10", "Цена": "999"}
    assert canonical_values(stored)["Цена"] == "999"
    assert canonical_values(stored)["Наименование"] == "Gate valve"


def test_price_per_quantity_reaches_the_window_as_not_a_price():
    row = template_rows([{"Name": "Washer", "Price per 100 pcs": 12}])[0]
    assert problems_of("price_list", row) == ["price_invalid"]


@pytest.mark.parametrize("key", ["Quantity", "Количество", "Сумма"])
def test_columns_nobody_reads_stay_in_the_row(key):
    assert template_rows([{"Наименование": "x", key: 2}])[0][key] == 2


def test_edited_row_keeps_the_other_rows_and_writes_what_is_shown(client, supplier):  # noqa: F811
    Currency.objects.get_or_create(code="USD", defaults={"name": "USD"})
    make_draft(
        *({"origin": "document", "values": values} for values in _rows()[:2]),
        {
            "origin": "document",
            "values": {**_rows()[2], "Цена": "30"},
        },
    )
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")
    shown = client.get(url("review/")).json()["rows"]
    assert [row["values"]["Наименование"] for row in shown] == ["Gate valve", "Ball valve", "Check valve"]

    client.patch(url(f"rows/{shown[0]['id']}/"), {"values": {"Цена": "999"}}, format="json")
    report = client.post(url("apply/")).json()

    offers = SupplierOffer.objects.order_by("product__manufacturer_part_number")
    assert [offer.base_price for offer in offers] == [Decimal("1250.00"), Decimal("30"), Decimal("999")], report


def test_columns_are_decided_once_for_a_file_not_once_for_a_row(monkeypatch):
    from sourcing import price_rows

    calls = []
    real = price_rows.resolve_columns
    monkeypatch.setattr(price_rows, "resolve_columns", lambda *args: calls.append(args) or real(*args))
    price_rows._plan.cache_clear()

    for number in range(300):
        stored = {"Наименование": "Реле", "Цена": number + 1, "№": number, "Вес": 2, "DN": 50, "Item": number}
        assert problems_of("price_list", stored) == []

    assert len(calls) < 30, len(calls)


def test_an_unclear_price_keeps_its_columns_and_takes_the_typed_one(client, supplier):  # noqa: F811
    values = template_rows([{"Наименование": "Вентиль", "Цена дилерская": 900, "Price FOB": 800}])[0]
    assert (values["Цена дилерская"], values["Price FOB"], values.get("Цена")) == (900, 800, None)
    make_draft({"origin": "document", "values": values})
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")

    shown = client.get(url("review/")).json()["rows"][0]
    client.patch(url(f"rows/{shown['id']}/"), {"values": {"Цена": "950"}}, format="json")
    report = client.post(url("apply/")).json()

    assert [offer.base_price for offer in SupplierOffer.objects.all()] == [Decimal("950")], report


def test_the_remark_about_the_column_lasts_until_the_price_is_typed(client, supplier):  # noqa: F811
    values = template_rows([{"Наименование": "Вентиль", "Цена дилерская": 900}])[0]
    assert (values["Цена"], values["__price_from"]) == (900, "Цена дилерская")
    assert canonical_values(values) == values
    make_draft({"origin": "document", "values": values})
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")

    shown = client.get(url("review/")).json()["rows"][0]
    edited = client.patch(url(f"rows/{shown['id']}/"), {"values": {"Цена": "950"}}, format="json").json()

    assert "__price_from" not in edited["values"]

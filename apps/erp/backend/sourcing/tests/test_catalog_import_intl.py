"""CATALOG-INTL-1: a supplier's own English price list loads, and the template speaks ru / uz / en."""

from decimal import Decimal
from io import BytesIO

import pandas as pd
import pytest
from openpyxl import load_workbook

from sourcing.catalog_import import run_catalog_import
from sourcing.price_columns import FIELDS, LANGUAGES, TEMPLATE_HEADERS, resolve_columns
from sourcing.price_values import header_currencies, lead_text, parse_price, parse_quantity, price_per_quantity
from sourcing.views_templates import build_template_response

SUPPLIER_LAYOUT = [
    "S.No",
    "Item Description",
    "Make",
    "Part No.",
    "HSN Code",
    "UOM",
    "Unit Price (USD)",
    "Delivery (weeks)",
    "MOQ",
]


def _xlsx(records, columns=None):
    buffer = BytesIO()
    pd.DataFrame(records, columns=columns).to_excel(buffer, index=False)
    return buffer.getvalue()


def _resolved(headers, values=None):
    columns = [header.lower().strip() for header in headers]
    resolved = resolve_columns(columns, None if values is None else lambda column: values.get(column, []))
    return {logical: column for logical, column in resolved.items() if column}


@pytest.fixture
def world(db):
    from catalog.models import Category, DomainType, ProductStatus, StockStatus
    from master_data.models import Currency, UnitOfMeasure

    for code in ("UZS", "USD", "EUR"):
        Currency.objects.get_or_create(code=code, defaults={"name": code})
    for code, name in (("IN_STOCK", "В наличии"), ("ON_ORDER", "Под заказ")):
        StockStatus.objects.get_or_create(code=code, defaults={"name": name})
    ProductStatus.objects.get_or_create(code="DRAFT", defaults={"name": "Черновик"})
    for code, name in (("H87", "шт."), ("SET", "компл."), ("KGM", "кг"), ("MTR", "м"), ("LTR", "л"), ("TNE", "т")):
        UnitOfMeasure.objects.get_or_create(code=code, defaults={"name": name})
    goods, _ = DomainType.objects.get_or_create(code="GENERAL_GOODS", defaults={"name": "Общие товары"})
    category, _ = Category.objects.get_or_create(
        name="Крепёж", defaults={"name_en": "Fasteners", "name_uz": "Mahkamlagiçlar"}
    )
    return {"goods": goods, "category": category}


@pytest.fixture
def seller(company_factory):
    return company_factory(name="Seller", inn="111111111")


# ── headers ──────────────────────────────────────────────────────────────────────────────


def test_usual_supplier_layout_resolves():
    assert _resolved(SUPPLIER_LAYOUT) == {
        "name": "item description",
        "brand": "make",
        "mpn": "part no.",
        "hs_code": "hsn code",
        "uom": "uom",
        "price": "unit price (usd)",
        "lead": "delivery (weeks)",
        "moq": "moq",
    }


@pytest.mark.parametrize("language", LANGUAGES)
def test_template_headers_of_every_language_map_field_to_field(language):
    headers = [header.lower() for header in TEMPLATE_HEADERS[language]]
    assert _resolved(headers) == dict(zip(FIELDS, headers))


def test_item_description_is_a_description_when_a_name_column_exists():
    resolved = _resolved(["Name", "Item Description", "Price"])
    assert resolved["name"] == "name" and resolved["description"] == "item description"


@pytest.mark.parametrize("header", ["Item", "Product", "Description of Goods", "Item Description (detailed)"])
def test_goods_headers_name_the_row_without_a_name_column(header):
    resolved = _resolved([header, "Unit Price"])
    assert resolved["name"] == header.lower() and "description" not in resolved


def test_item_column_of_numbers_is_a_counter_not_a_name():
    resolved = _resolved(["Item", "Description"], {"item": ["1", "2"], "description": ["Valve", "Pipe"]})
    assert resolved["name"] == "description" and "description" not in resolved


@pytest.mark.parametrize(
    ("headers", "field", "column"),
    [
        (["Name", "P/N"], "mpn", "p/n"),
        (["Name", "Part Number"], "mpn", "part number"),
        (["Name", "Supplier Part No"], "supplier_sku", "supplier part no"),
        (["Name", "HS"], "hs_code", "hs"),
        (["Name", "Rate"], "price", "rate"),
        (["Name", "Price per Unit"], "price", "price per unit"),
        (["Name", "Price", "Unit Price"], "price", "price"),
        (["Name", "Lead Time"], "lead", "lead time"),
        (["Name", "Brand Name"], "brand", "brand name"),
    ],
)
def test_english_headers(headers, field, column):
    assert _resolved(headers)[field] == column


@pytest.mark.parametrize("header", ["Qty", "Quantity", "Amount"])
def test_quantities_and_totals_are_not_the_price(header):
    assert "price" not in _resolved(["Name", header])


def test_unit_price_is_not_the_unit():
    resolved = _resolved(["Name", "Unit Price", "Unit"])
    assert resolved["price"] == "unit price" and resolved["uom"] == "unit"


# ── numbers and currency ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "value", "currency"),
    [
        ("1,250.00", "1250.00", None),
        ("1 250,50", "1250.50", None),
        ("1.250,50", "1250.50", None),
        ("1,250,000", "1250000", None),
        ("1.250.000", "1250000", None),
        ("12,5", "12.5", None),
        ("150.50", "150.50", None),
        ("1.12", "1.12", None),
        ("1.2500", "1.2500", None),
        ("USD 12.5", "12.5", "USD"),
        ("12.5 USD", "12.5", "USD"),
        ("$12.50", "12.50", "USD"),
        ("€ 1,250.00", "1250.00", "EUR"),
        ("12 500 сум", "12500", "UZS"),
    ],
)
def test_price_cell(text, value, currency):
    assert parse_price(text) == (Decimal(value), currency)


@pytest.mark.parametrize(
    "text",
    [
        "1,250",
        "1.250",
        "1.255",
        "0,500",
        "€1.255",
        "1.255 EUR",
        "150.000",
        "1,25,000",
        "1.250,000.5",
        "12.50.1",
        "¥100",
        "12 per box",
        "abc",
        "USD",
    ],
)
def test_price_cell_that_can_be_read_two_ways_is_refused(text):
    with pytest.raises(ValueError, match="PRICE_NOT_A_NUMBER"):
        parse_price(text)


def test_header_currency_and_small_cells():
    assert header_currencies("unit price (usd)") == {"USD"}
    assert header_currencies("цена, сум") == {"UZS"}
    assert header_currencies("price per unit") == set()
    assert lead_text("delivery (weeks)", "4") == "4 weeks"
    assert lead_text("delivery (weeks)", "4 days") == "4 days"
    assert lead_text("срок поставки", "4") == "4"


# ── the file itself ──────────────────────────────────────────────────────────────────────


def test_supplier_file_loads(world, seller):
    from catalog.models import Product, SupplierOffer

    record = [1, "Gate valve DN50", "ACME", "GV-50", "84818030", "nos", "1,250.00", "4", "1,000"]
    result = run_catalog_import(_xlsx([record], SUPPLIER_LAYOUT), supplier_company_id=seller.id)

    assert (result["created"], result["skipped"], result["offers_created"]) == (1, 0, 1), result["errors"]
    card = Product.objects.get(manufacturer_part_number="GV-50")
    assert (card.name, card.brand.name, card.uom.code, card.description) == ("Gate valve DN50", "ACME", "H87", "")
    offer = SupplierOffer.objects.get(product=card)
    assert (offer.base_price, offer.currency.code, offer.min_order_qty) == (Decimal("1250.00"), "USD", 1000)
    assert offer.delivery_lead_time == "4 weeks" and offer.order_lead_time_days == 28


@pytest.mark.parametrize(
    ("cells", "currency"),
    [
        ({"Unit Price (USD)": "10"}, "USD"),
        ({"Unit Price (USD)": "10", "Currency": "EUR"}, "EUR"),
        ({"Price": "EUR 10"}, "EUR"),
    ],
)
def test_currency_of_a_row(world, seller, cells, currency):
    from catalog.models import SupplierOffer

    result = run_catalog_import(_xlsx([{"Name": "Valve", **cells}]), supplier_company_id=seller.id)

    assert result["skipped"] == 0, result["errors"]
    assert SupplierOffer.objects.get(supplier=seller).currency.code == currency


@pytest.mark.parametrize("cells", [{"Unit Price (USD)": "EUR 10"}, {"Price": "USD 10", "Currency": "EUR"}])
def test_two_different_currencies_are_an_error(world, seller, cells):
    result = run_catalog_import(_xlsx([{"Name": "Valve", **cells}]), supplier_company_id=seller.id)

    assert result["errors"] == [{"row": 2, "message": "UNKNOWN_CURRENCY:EUR/USD"}]


@pytest.mark.parametrize(
    ("word", "code"),
    [
        ("Ex-stock", "IN_STOCK"),
        ("in stock", "IN_STOCK"),
        ("Available", "IN_STOCK"),
        ("On order", "ON_ORDER"),
        ("Made to order", "ON_ORDER"),
        ("Omborda bor", "IN_STOCK"),
    ],
)
def test_stock_words(world, seller, word, code):
    from catalog.models import SupplierOffer

    run_catalog_import(_xlsx([{"Name": "Valve", "Price": "10", "Availability": word}]), supplier_company_id=seller.id)

    assert SupplierOffer.objects.get(supplier=seller).stock_status.code == code


def test_an_employee_upload_still_stops_on_an_unknown_stock_word(world, seller):
    row = {"Name": "Valve", "Price": "10", "Availability": "Soon"}
    result = run_catalog_import(_xlsx([row]), supplier_company_id=seller.id)

    assert result["skipped"] == 1
    assert result["errors"] == [{"row": 2, "message": "UNKNOWN_STOCK_STATUS:SOON"}]


@pytest.mark.parametrize(
    ("word", "code"),
    [
        ("nos", "H87"),
        ("Pcs", "H87"),
        ("EA", "H87"),
        ("each", "H87"),
        ("set", "SET"),
        ("kgs", "KGM"),
        ("mtr", "MTR"),
        ("Litre", "LTR"),
        ("t", "TNE"),
    ],
)
def test_unit_words(world, seller, word, code):
    from catalog.models import Product

    run_catalog_import(_xlsx([{"Name": "Valve", "UOM": word}]), supplier_company_id=seller.id)

    assert Product.objects.get(name="Valve").uom.code == code


@pytest.mark.parametrize("written", ["Fasteners", "mahkamlagiçlar", "Крепёж"])
def test_category_is_matched_in_three_languages(world, seller, written):
    from catalog.models import Product

    result = run_catalog_import(_xlsx([{"Name": "Bolt", "Category": written}]), supplier_company_id=seller.id)

    assert result["skipped"] == 0
    assert Product.objects.get(name="Bolt").category_id == world["category"].id


# ── template ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("language", LANGUAGES)
def test_template_of_each_language_imports_as_is(world, seller, language):
    from catalog.models import Product, SupplierOffer

    content = build_template_response(language).content
    sheet = load_workbook(BytesIO(content)).worksheets[0]
    assert [cell.value for cell in sheet[1]] == list(TEMPLATE_HEADERS[language])

    result = run_catalog_import(content, supplier_company_id=seller.id)

    assert (result["created"], result["skipped"], result["warning_count"]) == (1, 0, 0), result
    card = Product.objects.get(manufacturer_part_number="AC-50")
    assert (card.category_id, card.domain_type_id, card.uom.code) == (world["category"].id, world["goods"].id, "H87")
    assert SupplierOffer.objects.get(product=card).base_price == Decimal("150.50")


def test_every_unit_name_printed_in_the_template_is_read_back(world):
    from core.seeds.uom import seed_uom
    from core.units import unit_resolver
    from master_data.models import UnitOfMeasure
    from sourcing.price_names import UNIT_NAMES

    seed_uom()
    resolve = unit_resolver()
    for names in UNIT_NAMES.values():
        for code, name in names.items():
            if UnitOfMeasure.objects.filter(code=code).exists():
                assert resolve(name) and resolve(name)[0] == code, (name, code)


@pytest.mark.parametrize(("header", "sheet"), [("uz", "Tovarlar"), ("en-US,en;q=0.9", "Products"), (None, "Товары")])
def test_employee_gets_the_template_in_the_interface_language(db, client, header, sheet):
    from rest_framework.test import APIClient

    from accounts.models import CustomUser

    user = CustomUser.objects.create_user(email="clerk@staff.example", username="clerk", password="x")
    api = APIClient()
    api.force_authenticate(user)
    headers = {"HTTP_ACCEPT_LANGUAGE": header} if header else {}
    response = api.get("/api/v1/sourcing/catalog-template/", **headers)

    assert load_workbook(BytesIO(response.content)).sheetnames[0] == sheet


# ── a column the old parser chose stays chosen ───────────────────────────────────────────

#: The aliases as they were before CATALOG-INTL-1, frozen: plain substrings, each column claimed once, in this order.
OLD_ALIASES = {
    "category": ["категор", "category"],
    "name": ["name", "наименование", "товар", "название", "изделие"],
    "mpn": ["артикул производителя", "mpn", "part number", "part_no", "заводской", "номер детали"],
    "gost": ["гост", "gost", "чертеж", "drawing"],
    "supplier_sku": ["артикул поставщика", "supplier sku", "ваш артикул", "артикул продавца", "артикул"],
    "brand": ["бренд", "brand", "производитель", "manufacturer", "марка"],
    "description": ["описание", "desc", "примечание"],
    "uom": ["ед", "изм", "uom", "unit"],
    "price": ["цена", "price", "стоимость"],
    "currency": ["валюта", "currency"],
    "stock": ["наличие", "склад", "stock"],
    "lead": ["срок", "lead", "поставк"],
    "moq": ["мин", "moq", "минимальн"],
    "hs_code": ["тн вэд", "тнвэд", "тн-вэд", "hs code", "hs_code", "hs-code", "hscode"],
    "domain_type": ["направление", "домен", "domain"],
}

HEADER_ROWS = [
    list(TEMPLATE_HEADERS["ru"]),
    ["Наименование", "Производитель", "DN", "PN", "Цена"],
    ["Наименование", "Производитель", "PN", "Part No.", "Цена"],
    ["Наименование", "Артикул", "Ед. изм.", "Цена, сум", "Количество", "Сумма"],
    ["Наименование товара", "Артикул производителя", "Ставка НДС", "Цена без НДС", "Срок поставки", "Склад"],
    ["Name", "GST Rate", "Price (USD)"],
    ["Name", "Flow Rate", "Price (USD)"],
    ["Name", "VAT rate", "Цена"],
    ["Name", "Price (incl. delivery)"],
    ["Name", "Price incl. freight"],
    ["Product name (supplier)", "Price"],
    ["Product Name / Brand", "Price"],
    ["Name", "Total Amount", "Price"],
    ["Name", "Stock No.", "Price"],
    ["Name", "Delivery terms", "Price"],
    ["Name", "Brand", "Part number", "Unit", "Price", "Currency", "Lead time", "MOQ"],
]


def _old(columns):
    resolved, claimed = {}, set()
    for logical, aliases in OLD_ALIASES.items():
        found = next((c for c in columns if c not in claimed and any(alias in c for alias in aliases)), None)
        if found is not None:
            resolved[logical] = found
            claimed.add(found)
    return resolved


@pytest.mark.parametrize("headers", HEADER_ROWS, ids=lambda headers: " | ".join(headers)[:60])
def test_a_column_the_old_parser_chose_is_kept(headers):
    old = _old([header.lower() for header in headers])
    assert {logical: _resolved(headers).get(logical) for logical in old} == old


@pytest.mark.parametrize(
    ("headers", "price"),
    [
        (["Item Description", "GST Rate", "Price (USD)"], "price (usd)"),
        (["Name", "Flow Rate", "Price (USD)"], "price (usd)"),
        (["Name", "VAT rate", "Цена"], "цена"),
        (["Name", "Price (USD)", "Rate"], "price (usd)"),
        (["Name", "Rate (USD)"], "rate (usd)"),
        (["Name", "Price (incl. delivery)"], "price (incl. delivery)"),
        (["Item", "Price incl. freight"], "price incl. freight"),
        (["Item", "Delivery price", "Unit Price"], "unit price"),
        (["Item", "Delivery price", "Price"], "price"),
        (["Item", "Delivery price", "Price (USD)"], "price (usd)"),
        (["Item Description", "Rate", "Price (USD)"], "price (usd)"),
        (["Name", "Unit", "Qty", "Total Price", "Unit Price"], "unit price"),
        (["Name", "Unit", "Qty", "Unit Price", "Total Price"], "unit price"),
        (["Name", "Total Price", "Price"], "price"),
        (["Наименование", "Стоимость всего", "Цена"], "цена"),
        (["Наименование", "Сумма", "Цена"], "цена"),
        (["Наименование", "Цена итого", "Цена"], "цена"),
        (["Name", "Summa narx", "Narx"], "narx"),
        (["Name", "Price per 1000", "Unit Price"], "unit price"),
        (["Name", "Price per 1,000 pcs", "Price"], "price"),
        (["Name", "Total Price"], "total price"),
        (["Name", "Цена, сум", "Price USD"], "цена, сум"),
    ],
)
def test_price_column(headers, price):
    assert _resolved(headers)["price"] == price


@pytest.mark.parametrize(
    "header", ["GST Rate", "VAT rate", "Tax Rate", "Flow Rate", "Discount Rate", "Exchange Rate", "Rate of Tax"]
)
def test_a_rate_of_something_else_is_never_the_price(header):
    assert "price" not in _resolved(["Item", header])


def test_nominal_pressure_is_not_a_part_number(world, seller):
    from catalog.models import Product

    columns = ["Наименование", "Производитель", "DN", "PN", "Цена"]
    records = [[f"Задвижка DN{dn}", "ACME", dn, 16, price] for dn, price in ((50, 100), (80, 200), (100, 300))]
    result = run_catalog_import(_xlsx(records, columns), supplier_company_id=seller.id)

    assert (result["created"], result["updated"]) == (3, 0), result["errors"]
    assert not Product.objects.filter(manufacturer_part_number="16").exists()
    assert "mpn" not in _resolved(["Name", "DN", "PN"])
    assert _resolved(["Name", "PN", "Part No."])["mpn"] == "part no."


def test_description_names_the_goods_beside_an_item_number():
    resolved = _resolved(["Item No.", "Description", "Unit Price"], {"item no.": ["1"], "description": ["Valve"]})
    assert (resolved["name"], resolved["price"]) == ("description", "unit price")


@pytest.mark.parametrize(
    ("headers", "field", "column"),
    [
        (["Supplier Name", "Item Description"], "name", "item description"),
        (["Brand Name", "Item Description"], "name", "item description"),
        (["Item No.", "Description", "Brand Name"], "name", "description"),
        (["Item No.", "Description", "Brand Name"], "brand", "brand name"),
    ],
)
def test_a_supplier_or_brand_header_is_not_the_goods(headers, field, column):
    assert _resolved(headers)[field] == column


# one test per rule that only fills an empty field
@pytest.mark.parametrize(
    ("headers", "field"),
    [
        (["Vendor Product"], "name"),
        (["Item", "Stock No."], "uom"),
    ],
)
def test_rules_leave_these_alone(headers, field):
    assert field not in _resolved(headers)


def test_excluded_headers():
    assert "stock" not in _resolved(["Item", "Availability stock code"])
    assert _resolved(["Item", "Availability"])["stock"] == "availability"
    assert "lead" not in _resolved(["Item", "Delivery terms"])
    assert "lead" not in _resolved(["Item", "Delivery address"])
    assert _resolved(["Item", "Delivery"])["lead"] == "delivery"
    assert "name" not in _resolved(["Brand", "Category", "Price"])
    assert _resolved(["Item", "Min order qty"])["moq"] == "min order qty"


@pytest.mark.parametrize(
    ("text", "value"),
    [("1,25,000.00", None), ("12,50,000", None), ("1,250,000.00", "1250000.00"), ("1.250.000,50", "1250000.50")],
)
def test_groups_of_three(text, value):
    if value is None:
        with pytest.raises(ValueError, match="PRICE_NOT_A_NUMBER"):
            parse_price(text)
    else:
        assert parse_price(text)[0] == Decimal(value)


def test_currencies_that_cannot_be_taken():
    with pytest.raises(ValueError, match="UNKNOWN_CURRENCY:EUR/USD"):
        parse_price("$ 10 EUR")
    assert header_currencies("price usd/eur") == {"USD", "EUR"}
    with pytest.raises(ValueError, match="PRICE_NOT_A_NUMBER"):
        parse_price("10 XAU")
    assert parse_price("10 XAU", ["XAU"]) == (Decimal("10"), "XAU")


def test_a_numeric_cell_is_not_ambiguous(world, seller):
    from catalog.models import SupplierOffer

    columns = ["Name", "Part number", "Price", "Currency"]
    records = [["Pipe", "A-1", 1.255, "USD"], ["Pipe", "A-2", "1.255", "USD"]]
    result = run_catalog_import(_xlsx(records, columns), supplier_company_id=seller.id)

    assert (result["offers_created"], result["skipped"]) == (1, 1)
    assert "PRICE_NOT_A_NUMBER:1.255" in str(result["errors"])
    assert SupplierOffer.objects.get().base_price == Decimal("1.26")


def test_two_currencies_in_a_header_refuse_the_row(world, seller):
    result = run_catalog_import(_xlsx([["Pipe", "10"]], ["Name", "Price USD/EUR"]), supplier_company_id=seller.id)
    assert "UNKNOWN_CURRENCY:EUR/USD" in str(result["errors"])


def test_price_per_hundred_is_not_a_unit_price(world, seller):
    result = run_catalog_import(_xlsx([["Washer", 12]], ["Name", "Price per 100 pcs"]), supplier_company_id=seller.id)
    assert result["skipped"] == 1 and "PRICE_PER_QUANTITY:100" in str(result["errors"])


@pytest.mark.parametrize(
    ("text", "moq"), [("10", 10), ("10.0", 10), ("10 pcs", 10), ("1,000", 1000), ("1.000", None), ("2 boxes", None)]
)
def test_minimum_order(text, moq):
    assert parse_quantity(text) == moq


def test_unread_minimum_order_is_said(world, seller):
    result = run_catalog_import(
        _xlsx([["Washer", "10", "1.000"]], ["Name", "Price", "MOQ"]), supplier_company_id=seller.id
    )
    assert "MOQ_NOT_READ:1.000" in str(result["warnings"])


def test_a_price_like_column_that_is_not_a_unit_price_is_said(world, seller):
    result = run_catalog_import(_xlsx([["Pipe", "100"]], ["Item", "Total Amount"]), supplier_company_id=seller.id)

    assert result["offers_created"] == 0
    assert result["warnings"] == [{"row": 2, "message": "NO_PRICE"}]


@pytest.mark.parametrize(
    ("header", "number"),
    [
        ("price per 100 pcs", "100"),
        ("price per 1,000 pcs", "1000"),
        ("price per 1.000", "1000"),
        ("цена за 100 шт", "100"),
        ("цена за 1000", "1000"),
        ("цена за 1 000 шт", "1000"),
        ("цена за 1\u00a0000 шт", "1000"),
        ("price/1 000", "1000"),
        ("цена за 1 шт", None),
        ("цена на 01/12/2026", None),
        ("цена на 01/12", None),
        ("цена на 31.12.2026", None),
        ("цена от 01.01.2027", None),
        ("цена за 01.01.2027", None),
        ("price per unit", None),
    ],
)
def test_quantity_a_price_is_given_for(header, number):
    assert price_per_quantity(header) == number


def test_a_price_dated_in_the_header_is_written(world, seller):
    result = run_catalog_import(_xlsx([["Труба", "10"]], ["Наименование", "Цена на 01/12/2026"]), seller.id)
    assert (result["offers_created"], result["errors"]) == (1, [])


def test_a_price_of_a_thousand_is_not_written_as_the_price_of_one(world, seller):
    result = run_catalog_import(_xlsx([["Шайба", 950]], ["Наименование", "Цена за 1 000 шт"]), seller.id)
    assert result["offers_created"] == 0 and "PRICE_PER_QUANTITY:1000" in str(result["errors"])


def test_the_unit_price_is_written_beside_a_total(world, seller):
    from catalog.models import SupplierOffer

    columns = ["Name", "Unit", "Qty", "Total Price", "Unit Price"]
    run_catalog_import(_xlsx([["Valve", "pcs", 10, 9500, 950]], columns), seller.id)
    assert SupplierOffer.objects.get().base_price == Decimal("950")


@pytest.mark.parametrize(("columns", "cells"), [(["Name", "Price"], "INR 10"), (["Name", "Price (INR)"], "10")])
def test_a_currency_the_directory_does_not_hold_is_not_replaced(world, seller, columns, cells):
    from catalog.models import SupplierOffer

    result = run_catalog_import(_xlsx([["Pipe", cells]], columns), seller.id)

    assert "UNKNOWN_CURRENCY:INR" in str(result["errors"])
    assert not SupplierOffer.objects.exists()


def test_an_employee_without_the_header_gets_the_saved_language(db):
    from rest_framework.test import APIClient

    from accounts.models import CustomUser

    user = CustomUser.objects.create_user(email="uz@staff.example", username="uz", password="x")
    user.preferences = {"language": "uz"}
    user.save(update_fields=["preferences"])
    api = APIClient()
    api.force_authenticate(user)
    response = api.get("/api/v1/sourcing/catalog-template/")

    assert load_workbook(BytesIO(response.content)).sheetnames[0] == "Tovarlar"

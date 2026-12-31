"""CATALOG-INTL-1: a supplier's own English price list loads, and the template speaks ru / uz / en."""

from decimal import Decimal
from io import BytesIO

import pandas as pd
import pytest
from openpyxl import load_workbook

from sourcing.catalog_import import run_catalog_import
from sourcing.price_columns import FIELDS, LANGUAGES, TEMPLATE_HEADERS, resolve_columns
from sourcing.price_values import header_currencies, lead_text, parse_price, parse_quantity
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
        (["Name", "Price", "Unit Price"], "price", "unit price"),
        (["Name", "Lead Time"], "lead", "lead time"),
        (["Name", "Brand Name"], "brand", "brand name"),
    ],
)
def test_english_headers(headers, field, column):
    assert _resolved(headers)[field] == column


@pytest.mark.parametrize("header", ["Qty", "Quantity", "Total Price", "Amount"])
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
        ("1.125", "1.125", None),
        ("0,500", "0.500", None),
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
    ["1,250", "1.250", "150.000", "1,25,000", "1.250,000.5", "12.50.1", "¥100", "12 per box", "abc", "USD"],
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
    assert parse_quantity("1,000", 1) == 1000 and parse_quantity("10", 1) == 10 and parse_quantity("x", 1) == 1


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


def test_unknown_stock_word_keeps_the_row_and_the_earlier_status(world, seller):
    from catalog.models import SupplierOffer

    row = {"Name": "Valve", "Manufacturer part number": "V-1", "Brand": "ACME", "Price": "10"}
    run_catalog_import(_xlsx([{**row, "Availability": "In stock"}]), supplier_company_id=seller.id)
    result = run_catalog_import(_xlsx([{**row, "Availability": "Soon"}]), supplier_company_id=seller.id)

    assert result["skipped"] == 0
    assert result["warnings"] == [{"row": 2, "message": "UNKNOWN_STOCK_STATUS:SOON"}]
    assert SupplierOffer.objects.get(supplier=seller).stock_status.code == "IN_STOCK"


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

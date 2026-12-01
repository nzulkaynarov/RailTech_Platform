"""ИМП-1в: загрузка прайса передаёт настоящее начало и автора карточкам и ценам."""

from io import BytesIO

import pandas as pd
import pytest

from catalog.models import Product, SupplierOffer
from core.models import FieldOrigin
from sourcing.catalog_import import run_catalog_import

pytestmark = pytest.mark.django_db

IMPORT_ID = "6f1d0c52-3a5e-4c0b-9a39-5b2f7c1d8e10"


@pytest.fixture(autouse=True)
def _lookups():
    from catalog.models import ProductStatus, StockStatus
    from master_data.models import Currency, UnitOfMeasure

    Currency.objects.get_or_create(code="UZS", defaults={"name": "Сум", "symbol": "сўм"})
    StockStatus.objects.get_or_create(code="IN_STOCK", defaults={"name": "В наличии"})
    ProductStatus.objects.get_or_create(code="DRAFT", defaults={"name": "Черновик"})
    UnitOfMeasure.objects.get_or_create(code="PCS", defaults={"name": "шт"})


def _xlsx(price):
    buffer = BytesIO()
    pd.DataFrame(
        [
            {
                "Наименование": "Реле",
                "Бренд": "Siemens",
                "Артикул производителя": "S-9",
                "Цена": price,
                "Валюта": "UZS",
            }
        ]
    ).to_excel(buffer, index=False)
    return buffer.getvalue()


def test_registered_import_gives_kind_import_with_import_id(company_factory, user_factory):
    supplier = company_factory(name="Seller", inn="700000001")
    actor = user_factory(email="a@example.com", username="a")

    run_catalog_import(_xlsx("10"), supplier_company_id=supplier.id, actor_id=actor.pk, import_id=IMPORT_ID)

    product = Product.objects.get(manufacturer_part_number="S-9")
    offer = SupplierOffer.objects.get(product=product, supplier=supplier)
    for record in (product, offer):
        assert (record.origin_kind, record.origin_ref) == ("import", {"import_id": IMPORT_ID})
        assert (record.author_kind, record.author_ref) == ("employee", str(actor.pk))
    row = FieldOrigin.objects.get(record_type="catalog.supplieroffer", record_id=str(offer.pk), field="base_price")
    assert row.how == "document" and row.origin_kind == "import" and row.value == "10.00"


def test_second_upload_appends_the_changed_price_and_keeps_the_first_beginning(company_factory, user_factory):
    supplier = company_factory(name="Seller", inn="700000002")
    actor = user_factory(email="b@example.com", username="b")
    run_catalog_import(_xlsx("10"), supplier_company_id=supplier.id, actor_id=actor.pk, import_id=IMPORT_ID)
    run_catalog_import(_xlsx("12"), supplier_company_id=supplier.id, actor_id=actor.pk)

    offer = SupplierOffer.objects.get(supplier=supplier)
    assert offer.origin_kind == "import"  # начало цены — первая загрузка
    rows = FieldOrigin.objects.filter(record_type="catalog.supplieroffer", record_id=str(offer.pk), field="base_price")
    assert [(r.previous_value, r.value, r.origin_kind) for r in rows] == [
        (None, "10.00", "import"),
        ("10.00", "12.00", "manual"),  # прежняя кнопка «Загрузить прайс» — без номера импорта, автор — сотрудник
    ]


def test_upload_without_a_person_is_a_system_rule(company_factory):
    supplier = company_factory(name="Seller", inn="700000003")
    run_catalog_import(_xlsx("10"), supplier_company_id=supplier.id)
    offer = SupplierOffer.objects.get(supplier=supplier)
    assert (offer.author_kind, offer.author_ref) == ("system_rule", "price_import")


def test_dry_run_saves_nothing(company_factory):
    supplier = company_factory(name="Seller", inn="700000004")
    run_catalog_import(_xlsx("10"), supplier_company_id=supplier.id, dry_run=True)
    assert not Product.objects.exists() and not FieldOrigin.objects.exists()

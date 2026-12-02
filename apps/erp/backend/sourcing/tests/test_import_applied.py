"""ИМП-1б-2 (ADR-0034 §4 п. 3): применение импорта реестра пишет записи с началом `import` и публикует
`erp.import.applied` в той же транзакции; без номера импорта — как прежде, без события."""

from io import BytesIO

import pandas as pd
import pytest
from integration.bus import get_bus
from integration.tests import bus_support
from rt_bus.django.models import Outbox

from catalog.models import Product, SupplierOffer
from crm.tests.test_calc import _api, _url, world  # noqa: F401  # фикстура мира расчёта
from sourcing.catalog_import import run_catalog_import

pytestmark = pytest.mark.django_db

IMPORT_ID = "6f1d0c52-3a5e-4c0b-9a39-5b2f7c1d8e10"
APPLIED = "uz.railtech.erp.import.applied.v1"


@pytest.fixture(autouse=True)
def _lookups():
    from catalog.models import ProductStatus, StockStatus
    from master_data.models import Currency, UnitOfMeasure

    Currency.objects.get_or_create(code="UZS", defaults={"name": "Сум", "symbol": "сўм"})
    StockStatus.objects.get_or_create(code="IN_STOCK", defaults={"name": "В наличии"})
    ProductStatus.objects.get_or_create(code="DRAFT", defaults={"name": "Черновик"})
    UnitOfMeasure.objects.get_or_create(code="PCS", defaults={"name": "шт"})


def _xlsx(*mpns, price="10"):
    buffer = BytesIO()
    pd.DataFrame(
        [
            {
                "Наименование": f"Реле {mpn}",
                "Бренд": "Siemens",
                "Артикул производителя": mpn,
                "Цена": price,
                "Валюта": "UZS",
            }
            for mpn in mpns
        ]
    ).to_excel(buffer, index=False)
    return buffer.getvalue()


def _events():
    return [e for e in bus_support.published() if e["type"] == APPLIED]


def test_apply_publishes_one_event_with_cards_and_prices_and_import_provenance(company_factory, user_factory):
    supplier = company_factory(name="Seller", inn="710000001")
    actor = user_factory(email="a1@example.com", username="a1")

    run_catalog_import(_xlsx("S-1", "S-2"), supplier_company_id=supplier.id, actor_id=actor.pk, import_id=IMPORT_ID)

    [event] = _events()
    bus_support.assert_matches_contract(event)
    data = event["data"]
    assert data["import_id"] == IMPORT_ID and data["type_code"] == "price_list"
    assert data["totals"] == [
        {"kind": "catalog_item", "created": 2, "updated": 0},
        {"kind": "supplier_price", "created": 2, "updated": 0},
    ]
    product = Product.objects.get(manufacturer_part_number="S-1")
    offer = SupplierOffer.objects.get(product=product, supplier=supplier)
    assert {
        "kind": "catalog_item",
        "id": str(product.pk),
        "label": "Реле S-1, S-1",
        "parent_ref": None,
        "action": "created",
    } in data["records"]
    assert {
        "kind": "supplier_price",
        "id": str(offer.pk),
        "label": "Реле S-1, S-1",
        "parent_ref": str(product.pk),
        "action": "created",
    } in data["records"]
    for record in (product, offer):  # записи из события — те, что получили начало «import» с этим номером
        assert (record.origin_kind, record.origin_ref) == ("import", {"import_id": IMPORT_ID})


def test_second_apply_of_the_same_price_reports_updates_not_creations(company_factory, user_factory):
    supplier = company_factory(name="Seller", inn="710000002")
    actor = user_factory(email="a2@example.com", username="a2")
    run_catalog_import(_xlsx("S-3"), supplier_company_id=supplier.id, actor_id=actor.pk, import_id=IMPORT_ID)
    run_catalog_import(
        _xlsx("S-3", price="12"), supplier_company_id=supplier.id, actor_id=actor.pk, import_id=IMPORT_ID
    )

    second = _events()[1]["data"]
    assert second["totals"] == [
        {"kind": "catalog_item", "created": 0, "updated": 1},
        {"kind": "supplier_price", "created": 0, "updated": 1},
    ]


def test_a_card_listed_twice_in_the_file_is_one_record(company_factory, user_factory):
    supplier = company_factory(name="Seller", inn="710000003")
    actor = user_factory(email="a3@example.com", username="a3")
    run_catalog_import(_xlsx("S-4", "S-4"), supplier_company_id=supplier.id, actor_id=actor.pk, import_id=IMPORT_ID)
    data = _events()[0]["data"]
    assert [r["kind"] for r in data["records"]].count("catalog_item") == 1
    assert data["totals"][0] == {"kind": "catalog_item", "created": 1, "updated": 0}


def test_the_list_is_capped_per_kind_but_the_totals_stay_full(company_factory, user_factory, monkeypatch):
    from ai.services import import_applied

    monkeypatch.setattr(import_applied, "MAX_RECORDS_PER_KIND", 2)
    supplier = company_factory(name="Seller", inn="710000004")
    actor = user_factory(email="a4@example.com", username="a4")
    run_catalog_import(
        _xlsx("S-5", "S-6", "S-7"), supplier_company_id=supplier.id, actor_id=actor.pk, import_id=IMPORT_ID
    )
    data = _events()[0]["data"]
    assert len(data["records"]) == 4  # по две записи каждого вида
    assert data["totals"][0]["created"] == 3 and data["totals"][1]["created"] == 3


def test_no_import_id_and_check_only_publish_nothing(company_factory, user_factory):
    supplier = company_factory(name="Seller", inn="710000005")
    actor = user_factory(email="a5@example.com", username="a5")
    run_catalog_import(_xlsx("S-8"), supplier_company_id=supplier.id, actor_id=actor.pk)  # прежний путь без EDS
    run_catalog_import(
        _xlsx("S-9"), supplier_company_id=supplier.id, actor_id=actor.pk, import_id=IMPORT_ID, dry_run=True
    )
    assert _events() == []
    assert not Product.objects.filter(manufacturer_part_number="S-9").exists()


def test_event_and_records_are_one_transaction(company_factory, user_factory, monkeypatch):
    supplier = company_factory(name="Seller", inn="710000006")
    actor = user_factory(email="a6@example.com", username="a6")

    def boom(*_args, **_kwargs):
        raise RuntimeError("bus down")

    monkeypatch.setattr(get_bus(), "publish", boom)
    with pytest.raises(RuntimeError, match="bus down"):
        run_catalog_import(_xlsx("S-10"), supplier_company_id=supplier.id, actor_id=actor.pk, import_id=IMPORT_ID)
    assert not Product.objects.filter(manufacturer_part_number="S-10").exists(), "записи откатились вместе с событием"
    assert not SupplierOffer.objects.filter(supplier=supplier).exists()
    assert not Outbox.objects.filter(type=APPLIED).exists()


def test_request_lines_added_from_an_import_publish_applied_with_the_deal_number(world):  # noqa: F811
    supply = _api(world["supply"])
    assert supply.post(_url(world, "start/")).status_code == 200
    response = supply.post(
        _url(world, "lines/"),
        {
            "lines": [{"name": "Стрелочный перевод", "quantity": 2}, {"name": "Подкладка", "quantity": 5}],
            "import_id": IMPORT_ID,
        },
        format="json",
    )
    assert response.status_code == 201, response.json()
    [event] = _events()
    bus_support.assert_matches_contract(event)
    data = event["data"]
    assert data["import_id"] == IMPORT_ID and data["type_code"] == "request"
    assert data["totals"] == [{"kind": "request_line", "created": 2, "updated": 0}]
    assert [r["label"] for r in data["records"]] == ["Стрелочный перевод", "Подкладка"]
    assert {r["parent_ref"] for r in data["records"]} == {world["deal"].number}


def test_request_lines_without_import_id_publish_nothing(world):  # noqa: F811
    supply = _api(world["supply"])
    assert supply.post(_url(world, "start/")).status_code == 200
    response = supply.post(_url(world, "lines/"), {"lines": [{"name": "Болт", "quantity": 1}]}, format="json")
    assert response.status_code == 201
    assert _events() == []

"""ИМП-1б-2 (ADR-0034 §4 п. 3): применение импорта реестра пишет записи с началом `import` и публикует
`erp.import.applied` в той же транзакции; без номера импорта — как прежде, без события."""

from io import BytesIO

import pandas as pd
import pytest
from integration.bus import get_bus
from integration.models import CrmUserMapping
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
    CrmUserMapping.objects.create(user=actor, crm_user_id=4711)

    run_catalog_import(_xlsx("S-1", "S-2"), supplier_company_id=supplier.id, actor_id=actor.pk, import_id=IMPORT_ID)

    [event] = _events()
    bus_support.assert_matches_contract(event)
    data = event["data"]
    assert data["import_id"] == IMPORT_ID and data["type_code"] == "price_list"
    assert data["author_ref"] == 4711, "автор — CRM-идентификатор того, кто применил"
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


def test_applier_without_a_crm_mapping_publishes_a_null_author_that_eds_rejects(company_factory, user_factory):
    supplier = company_factory(name="Seller", inn="710000007")
    actor = user_factory(email="a7@example.com", username="a7")
    run_catalog_import(_xlsx("S-11"), supplier_company_id=supplier.id, actor_id=actor.pk, import_id=IMPORT_ID)
    [event] = _events()
    bus_support.assert_matches_contract(event)
    assert event["data"]["author_ref"] is None


def _parsed():
    return [e["data"] for e in bus_support.published() if e["type"] == "uz.railtech.erp.import.parsed.v1"]


def _check(content: bytes, supplier, actor, **extra):
    import base64

    from sourcing.tasks import process_catalog_import

    return process_catalog_import(
        base64.b64encode(content).decode(),
        supplier.id,
        True,
        actor_id=actor.pk,
        import_id=IMPORT_ID,
        **extra,
    )


def test_price_check_reports_the_read_to_the_registry_with_the_author(company_factory, user_factory):
    supplier = company_factory(name="Seller", inn="710000008")
    actor = user_factory(email="a8@example.com", username="a8")
    CrmUserMapping.objects.create(user=actor, crm_user_id=4712)
    _check(_xlsx("S-12"), supplier, actor)
    [event] = [e for e in bus_support.published() if e["type"] == "uz.railtech.erp.import.parsed.v1"]
    bus_support.assert_matches_contract(event)
    data = event["data"]
    assert (data["import_id"], data["author_ref"], data["state"], data["reason"]) == (
        IMPORT_ID,
        4712,
        "awaiting_review",
        None,
    )


def test_price_check_that_erp_could_not_read_reports_unreadable_with_the_reason(company_factory, user_factory):
    supplier = company_factory(name="Seller", inn="710000009")
    actor = user_factory(email="a9@example.com", username="a9")
    CrmUserMapping.objects.create(user=actor, crm_user_id=4713)
    buffer = BytesIO()
    pd.DataFrame([{"Цвет": "красный", "Вес": "3"}]).to_excel(buffer, index=False)
    result = _check(buffer.getvalue(), supplier, actor)
    assert result == {"status": "error", "message": "NAME_COLUMN_NOT_FOUND"}
    [event] = [e for e in bus_support.published() if e["type"] == "uz.railtech.erp.import.parsed.v1"]
    bus_support.assert_matches_contract(event)
    data = event["data"]
    assert (data["state"], data["reason"], data["author_ref"]) == ("unreadable", "name_column_not_found", 4713)


def test_price_check_without_registry_import_publishes_no_read_result(company_factory, user_factory):
    import base64

    from sourcing.tasks import process_catalog_import

    supplier = company_factory(name="Seller", inn="710000010")
    actor = user_factory(email="a10@example.com", username="a10")
    process_catalog_import(base64.b64encode(_xlsx("S-13")).decode(), supplier.id, True, actor_id=actor.pk)
    assert _parsed() == []


def test_ai_job_wrapper_reports_failures_and_exceptions_but_not_the_apply_step(user_factory):
    from sourcing.tasks_ai import _reporting_legacy_read

    actor = user_factory(email="a11@example.com", username="a11")
    CrmUserMapping.objects.create(user=actor, crm_user_id=4714)
    base = {"import_id": IMPORT_ID, "actor_id": actor.pk}

    failing = _reporting_legacy_read(lambda payload: {"status": "error", "message": "AI_EXTRACT_FAILED"}, reads=bool)
    failing(base | {"dry_run": True})
    [data] = _parsed()
    assert (data["state"], data["reason"], data["author_ref"]) == ("unreadable", "ai_extract_failed", 4714)

    def crash(payload):
        raise RuntimeError("model down")

    with pytest.raises(RuntimeError):
        _reporting_legacy_read(crash, reads=bool)(base | {"dry_run": True})
    assert [d["reason"] for d in _parsed()] == ["ai_extract_failed", "read_failed"]

    apply_step = _reporting_legacy_read(
        lambda payload: {"status": "error", "message": "ROWS_TOKEN_EXPIRED"}, reads=lambda p: False
    )
    apply_step(base | {"dry_run": False, "rows_token": "t"})
    assert len(_parsed()) == 2, "«Применить» итога чтения не публикует"


def test_price_check_of_a_damaged_file_reports_unreadable_and_does_not_retry(company_factory, user_factory):
    supplier = company_factory(name="Seller", inn="710000011")
    actor = user_factory(email="a12@example.com", username="a12")
    CrmUserMapping.objects.create(user=actor, crm_user_id=4715)
    result = _check(b"PK\x03\x04 not a workbook", supplier, actor)
    assert result == {"status": "error", "message": "READ_FAILED"}
    [data] = _parsed()
    assert (data["state"], data["reason"], data["author_ref"]) == ("unreadable", "read_failed", 4715)


def test_price_check_that_crashed_after_retries_reports_unreadable(user_factory):
    from sourcing.tasks import process_catalog_import

    actor = user_factory(email="a13@example.com", username="a13")
    CrmUserMapping.objects.create(user=actor, crm_user_id=4716)
    process_catalog_import.on_failure(
        RuntimeError("boom"), "t1", ("", 1, True), {"import_id": IMPORT_ID, "actor_id": actor.pk}, None
    )
    [data] = _parsed()
    assert (data["state"], data["reason"], data["author_ref"]) == ("unreadable", "read_failed", 4716)
    # «Применить» файл не читает: сбой применения реестру не сообщается.
    process_catalog_import.on_failure(
        RuntimeError("boom"), "t2", ("", 1, False), {"import_id": IMPORT_ID, "actor_id": actor.pk}, None
    )
    assert len(_parsed()) == 1

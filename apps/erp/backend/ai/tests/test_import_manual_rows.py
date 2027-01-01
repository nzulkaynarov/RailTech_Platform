"""«Ввести строки вручную»: импорт «Не прочитан» открывается пустой таблицей выбранного типа (ADR-0034 §3, ИМП-2)."""

from __future__ import annotations

import pytest
from ai.models import ImportDraft
from ai.services import imports, review
from ai.services.recognition import STATE_UNREADABLE, Recognition
from ai.tests.test_import_recognition import IMPORT_ID, PARSED, parsed_events, registered
from integration.tests import bus_support
from parties.models import CompanyType
from rest_framework.test import APIClient

from core.tests.rights import grant_all_rights


@pytest.fixture
def unreadable(monkeypatch):
    monkeypatch.setattr(imports, "enqueue_parse", lambda _id: None)
    imports.apply_registered(registered(type_hint="price_list"))
    assert imports.finish(IMPORT_ID, Recognition(STATE_UNREADABLE, "price_list", [], "no_rows"))
    return ImportDraft.objects.get(import_id=IMPORT_ID)


@pytest.mark.django_db
def test_unreadable_import_opens_as_an_empty_review_and_takes_manual_rows(unreadable):
    before = len(parsed_events())
    view = review.start_manual(IMPORT_ID, "price_list")
    assert (view["state"], view["editable"], view["rows"], view["reason"]) == (
        "awaiting_review",
        True,
        [],
        None,
    )
    assert view["type"]["code"] == "price_list"
    event = parsed_events()[-1]
    assert len(parsed_events()) == before + 1
    bus_support.assert_matches_contract(event)
    assert (event["type"], event["data"]["state"], event["data"]["reason"]) == (
        PARSED,
        "awaiting_review",
        None,
    )
    row = review.add_row(IMPORT_ID, {"name": "Болт М8", "price": "12"})
    assert row["origin"] == "manual"
    assert review.read(review.load(IMPORT_ID))["counts"]["rows"] == 1


@pytest.mark.django_db
def test_second_call_does_not_publish_again_and_bad_type_is_refused(unreadable):
    review.start_manual(IMPORT_ID, "price_list")
    count = len(parsed_events())
    review.start_manual(IMPORT_ID, "price_list")
    assert len(parsed_events()) == count
    with pytest.raises(review.ReviewError) as bad:
        review.start_manual(IMPORT_ID, "nonsense")
    assert bad.value.code == "type_invalid"


@pytest.mark.django_db
def test_cancelled_import_is_not_reopened_by_hand(unreadable):
    ImportDraft.objects.filter(import_id=IMPORT_ID).update(state=ImportDraft.STATE_CANCELLED)
    with pytest.raises(review.ReviewError) as closed:
        review.start_manual(IMPORT_ID, "price_list")
    assert closed.value.code == "import_closed"
    assert ImportDraft.objects.get(import_id=IMPORT_ID).state == ImportDraft.STATE_CANCELLED


# ── применение ручных строк — как у прочитанных (прайс: нужен поставщик; заявка: клиент и единицы) ──────────────────────


@pytest.fixture(autouse=True)
def _lookups():
    from catalog.models import ProductStatus, StockStatus
    from crm.models import DealStage
    from master_data.models import Currency, UnitOfMeasure

    Currency.objects.get_or_create(code="UZS", defaults={"name": "Сум", "symbol": "сўм"})
    StockStatus.objects.get_or_create(code="IN_STOCK", defaults={"name": "В наличии"})
    ProductStatus.objects.get_or_create(code="DRAFT", defaults={"name": "Черновик"})
    UnitOfMeasure.objects.get_or_create(code="PCS", defaults={"name": "шт"})
    UnitOfMeasure.objects.get_or_create(code="H87", defaults={"name": "шт", "name_en": "pcs", "name_uz": "dona"})
    DealStage.objects.get_or_create(code="DRAFT", defaults={"name": "Черновик"})


@pytest.fixture
def api(user_factory):
    client = APIClient()
    client.force_authenticate(
        grant_all_rights(user_factory(email="boss@example.com", username="boss", is_superuser=True))
    )
    return client


def url(suffix: str) -> str:
    return f"/api/v1/ai/imports/{IMPORT_ID}/{suffix}"


def open_by_hand(api, kind: str) -> None:
    assert api.post(url("manual/"), {"type_code": kind}, format="json").status_code == 200


@pytest.mark.django_db
def test_manual_price_rows_apply_only_with_a_supplier(unreadable, api, company_factory):
    from catalog.models import Product, SupplierOffer

    open_by_hand(api, "price_list")
    row = api.post(url("rows/"), {"values": {"Наименование": "Реле"}}, format="json").json()
    edited = api.patch(
        url(f"rows/{row['id']}/"),
        {
            "values": {
                "Бренд": "Siemens",
                "Артикул производителя": "S-1",
                "Цена": "10",
                "Валюта": "UZS",
            }
        },
        format="json",
    )
    assert edited.status_code == 200, edited.content

    refused = api.post(url("apply/"))
    assert (refused.status_code, refused.json()["detail"]) == (422, "SUPPLIER_REQUIRED")
    assert not Product.objects.exists()

    supplier = company_factory(name="Plant", inn="720000001")
    supplier.types.add(CompanyType.objects.get_or_create(code="MANUFACTURER", defaults={"name": "Изготовитель"})[0])
    api.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")
    applied = api.post(url("apply/"))

    assert applied.status_code == 200 and applied.json()["state"] == "applied", applied.content
    card = Product.objects.get()
    assert (card.manufacturer_part_number, card.brand.name) == ("S-1", "Siemens")
    assert card.origin_ref == {"import_id": str(IMPORT_ID)} and SupplierOffer.objects.count() == 1
    assert ImportDraft.objects.get(import_id=IMPORT_ID).state == ImportDraft.STATE_APPLIED


@pytest.mark.django_db
def test_manual_request_rows_apply_only_with_a_client_and_units(monkeypatch, api, company_factory):
    from portal.models import PortalRequestLine

    from crm.models import Deal

    monkeypatch.setattr(imports, "enqueue_parse", lambda _id: None)
    imports.apply_registered(registered(type_hint="request"))
    imports.finish(IMPORT_ID, Recognition(STATE_UNREADABLE, "request", [], "no_rows"))
    open_by_hand(api, "request")
    row = api.post(
        url("rows/"),
        {"values": {"name": "Подшипник 6205", "quantity": "10"}},
        format="json",
    ).json()

    no_client = api.post(url("apply/"))
    assert (no_client.status_code, no_client.json()["detail"]) == (
        422,
        "counterparty_required",
    )

    client_company = company_factory(name="Рельсы Тест", inn="123456789")
    assert (
        api.put(
            url("header/"),
            {"company_id": client_company.pk, "contact_id": None},
            format="json",
        ).status_code
        == 200
    )
    no_unit = api.post(url("apply/"))
    assert (no_unit.status_code, no_unit.json()["detail"]) == (422, "unit_required")
    assert not Deal.objects.exists()

    assert api.patch(url(f"rows/{row['id']}/"), {"values": {"unit_code": "H87"}}, format="json").status_code == 200
    applied = api.post(url("apply/"))

    assert applied.status_code == 200, applied.content
    deal = Deal.objects.get()
    assert deal.company_id == client_company.pk
    assert [(line.text, line.unit_code) for line in PortalRequestLine.objects.filter(deal=deal)] == [
        ("Подшипник 6205", "H87")
    ]


# ── изготовитель и артикул в окне проверки (класс 4) ──────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_review_row_shows_maker_and_article_under_the_file_own_headers_and_exists_compares_the_same_values(
    unreadable, api
):
    """Файл пришёл со своими заголовками («Производитель», «Артикул производителя»): окно отдаёт значения под заголовками
    шаблона, а «Уже есть» сверяет те же значения, что видит человек."""
    from catalog.models import Manufacturer, Product

    brand = Manufacturer.objects.create(name="Siemens")
    card = Product.objects.create(name="Реле Siemens", brand=brand, manufacturer_part_number="S-1")
    open_by_hand(api, "price_list")
    ImportDraft.objects.get(import_id=IMPORT_ID).rows.create(
        position=1,
        data={
            "origin": "document",
            "values": {
                "Наименование": "Реле",
                "Производитель": "siemens",
                "Артикул производителя": "s-1",
            },
        },
    )

    from ai.services import review

    review.fill_matches(IMPORT_ID)  # подбор считается фоном, окно его читает
    (item,) = api.get(url("review/")).json()["rows"]

    assert (item["values"]["Бренд"], item["values"]["Артикул производителя"]) == (
        "siemens",
        "s-1",
    )
    assert "Производитель" not in item["values"]
    assert item["match"]["status"] == "exists" and item["match"]["product"]["id"] == card.pk


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("brand_header", "mpn_header"),
    [("Brand", "MPN"), ("Производитель", "Part Number"), ("Бренд", "Артикул производителя")],
)
def test_maker_and_article_edited_in_the_window_land_in_the_card_as_shown(
    unreadable, api, company_factory, brand_header, mpn_header
):
    """Правка изготовителя и артикула в окне при заголовках файла (`MPN`, `Brand` …): карточка получает то, что показывало
    окно, а не значение из столбца файла."""
    from catalog.models import Product

    open_by_hand(api, "price_list")
    ImportDraft.objects.get(import_id=IMPORT_ID).rows.create(
        position=1,
        data={
            "origin": "document",
            "values": {
                "Наименование": "Реле",
                brand_header: "Old",
                mpn_header: "S-1",
                "Цена": "10",
                "Валюта": "UZS",
            },
        },
    )
    (item,) = api.get(url("review/")).json()["rows"]
    edited = api.patch(
        url(f"rows/{item['id']}/"),
        {"values": {"Бренд": "Siemens", "Артикул производителя": "S-2"}},
        format="json",
    )
    assert edited.status_code == 200, edited.content
    (shown,) = api.get(url("review/")).json()["rows"]
    assert (shown["values"]["Бренд"], shown["values"]["Артикул производителя"]) == ("Siemens", "S-2")

    supplier = company_factory(name="Plant", inn="720000002")
    supplier.types.add(CompanyType.objects.get_or_create(code="MANUFACTURER", defaults={"name": "Изготовитель"})[0])
    api.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")
    applied = api.post(url("apply/"))

    assert applied.status_code == 200, applied.content
    card = Product.objects.get()
    assert (card.manufacturer_part_number, card.brand.name) == ("S-2", "Siemens")

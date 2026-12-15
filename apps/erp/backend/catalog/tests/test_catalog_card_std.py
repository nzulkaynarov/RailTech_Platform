"""CATALOG-CARD-STD: бренд «из поля» без дубля и виды документов товара как справочник «Настройки · Справочники»."""

import pytest
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from catalog.models import DocumentKind, Manufacturer, TechDocument
from catalog.tests.desk_world import build_world
from master_data.tests.test_lookup_delete_and_archive import operator  # noqa: F401

pytestmark = pytest.mark.django_db

DICT = "/api/v1/dictionaries/document-kinds"
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


@pytest.fixture(autouse=True)
def _cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def world():
    return build_world()


def _api(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _kind(api, code="quality-cert", **extra):
    body = {"code": code, "name": {"ru": "Сертификат качества изготовителя"}, "attrs": {}, **extra}
    return api.post(DICT, body, format="json")


# --- бренд -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("again", ["demo brand", "  DEMO   Brand ", "DemoBrand", "Demo\tBrand"])
def test_brand_twin_ignores_case_and_spaces_and_names_the_existing_one(world, again):
    api = world["clients"]["supply"]
    first = api.post("/api/v1/catalog/manufacturers/", {"name": "Demo Brand"}, format="json")
    assert first.status_code == 201
    twin = api.post("/api/v1/catalog/manufacturers/", {"name": again}, format="json")
    assert twin.status_code == 400
    body = twin.json()
    assert body["detail"] == "MANUFACTURER_EXISTS"
    first_id = int(first.json()["id"])
    assert body["existing_id"] == first_id
    assert body["existing"] == {"id": first_id, "name": "Demo Brand"}
    assert Manufacturer.objects.filter(name__icontains="brand").count() == 1


def test_brand_twin_includes_a_hidden_brand(world):
    api = world["clients"]["supply"]
    hidden = Manufacturer.objects.create(name="Hidden Maker", is_active=False)
    twin = api.post("/api/v1/catalog/manufacturers/", {"name": "hidden maker"}, format="json")
    assert twin.status_code == 400 and twin.json()["existing_id"] == hidden.pk


def test_creating_a_brand_needs_catalog_manage(world):
    """«Добавить» в выборе бренда — та же запись и те же права, что у раздела изготовителей."""
    body = {"name": "Nobody Brand", "country": None}
    assert world["clients"]["manager"].post("/api/v1/catalog/manufacturers/", body, format="json").status_code == 403
    assert not Manufacturer.objects.filter(name="Nobody Brand").exists()
    assert world["clients"]["supply"].post("/api/v1/catalog/manufacturers/", body, format="json").status_code == 201


# --- виды документов товара --------------------------------------------------------------------------------------


def test_catalog_lists_document_kinds_with_flags(operator):  # noqa: F811
    kinds = {d["kind"]: d for d in _api(operator).get("/api/v1/dictionaries").json()["items"]}
    kind = kinds["document-kinds"]
    assert kind["codes"] == "given" and kind["no_delete"] is False
    assert [a["key"] for a in kind["attrs"]] == ["has_validity", "client_visible_default"]


def test_add_change_hide_restore_and_order_a_kind(operator):  # noqa: F811
    api = _api(operator)
    created = _kind(
        api,
        name={
            "ru": "Сертификат качества изготовителя",
            "uz": "Ishlab çiqaruvçi sifat sertifikati",
            "en": "Quality certificate",
        },
        attrs={"has_validity": True, "client_visible_default": True},
    )
    assert created.status_code == 201, created.content
    row = DocumentKind.objects.get(code="quality-cert")
    assert (row.name_uz, row.name_en, row.has_validity, row.client_visible_default) == (
        "Ishlab çiqaruvçi sifat sertifikati",
        "Quality certificate",
        True,
        True,
    )
    changed = api.patch(f"{DICT}/quality-cert", {"name": {"en": "Manufacturer quality certificate"}}, format="json")
    assert changed.status_code == 200 and changed.json()["name"]["en"] == "Manufacturer quality certificate"
    assert api.patch(f"{DICT}/quality-cert", {"active": False}, format="json").json()["active"] is False
    assert "quality-cert" not in [r["code"] for r in api.get(DICT).json()["items"]]
    assert api.patch(f"{DICT}/quality-cert", {"active": True}, format="json").json()["active"] is True

    codes = [r["code"] for r in api.get(DICT, {"include_hidden": "1"}).json()["items"]]
    assert codes[-1] == "quality-cert"
    swapped = [codes[-1], *codes[:-1]]
    assert api.put(f"{DICT}/order", {"codes": swapped}, format="json").status_code == 200
    assert DocumentKind.objects.order_by("sort_order", "id").first().code == "quality-cert"


@pytest.mark.parametrize("code", ["Quality", "has space", "x" * 33, "кириллица", ""])
def test_kind_code_is_latin_lowercase(operator, code):  # noqa: F811
    refused = _kind(_api(operator), code=code)
    assert refused.status_code == 422 and refused.json()["details"]["fields"] == {
        "code": refused.json()["details"]["fields"]["code"]
    }
    assert not DocumentKind.objects.filter(code=code).exists()


def test_kind_code_is_immutable(operator):  # noqa: F811
    api = _api(operator)
    assert _kind(api).status_code == 201
    api.patch(f"{DICT}/quality-cert", {"code": "renamed", "name": {"ru": "Другое имя"}}, format="json")
    assert DocumentKind.objects.filter(code="quality-cert").exists()
    assert not DocumentKind.objects.filter(code="renamed").exists()
    assert _kind(api).status_code == 409  # тот же код второй раз


def test_russian_name_is_required_and_not_repeated(operator):  # noqa: F811
    api = _api(operator)
    assert api.post(DICT, {"code": "empty-name", "name": {"uz": "x"}}, format="json").status_code == 422
    assert _kind(api).status_code == 201
    twin = _kind(api, code="quality-cert-2", name={"ru": " сертификат  КАЧЕСТВА изготовителя"})
    assert twin.status_code == 409 and twin.json()["details"]["reason"] == "name_taken"


def test_an_unused_kind_is_deleted_a_used_one_is_not(operator):  # noqa: F811
    api = _api(operator)
    assert _kind(api).status_code == 201
    TechDocument.objects.create(
        kind="quality-cert", title="Паспорт", file=SimpleUploadedFile("a.pdf", PDF), original_name="a.pdf"
    )
    refused = api.delete(f"{DICT}/quality-cert")
    assert refused.status_code == 409 and refused.json()["details"]["reason"] == "value_in_use"
    assert DocumentKind.objects.filter(code="quality-cert").exists()
    TechDocument.objects.all().delete()
    assert api.delete(f"{DICT}/quality-cert").status_code == 204
    assert not DocumentKind.objects.filter(code="quality-cert").exists()


def test_a_hidden_kind_is_offered_nowhere_but_stays_on_old_documents(world, operator):  # noqa: F811
    api = _api(operator)
    assert _kind(api, attrs={"has_validity": True}).status_code == 201
    desk = world["clients"]["manager"]
    listed = desk.get("/api/v1/catalog/document-kinds/").json()["results"]
    row = next(k for k in listed if k["code"] == "quality-cert")
    assert row["name_uz"] == "" and row["name_en"] == "" and row["has_validity"] is True
    api.patch(f"{DICT}/quality-cert", {"active": False}, format="json")
    assert "quality-cert" not in [k["code"] for k in desk.get("/api/v1/catalog/document-kinds/").json()["results"]]
    DocumentKind.objects.filter(code="quality-cert").update(is_active=False)
    from catalog.desk import tech_docs

    assert tech_docs.kind_names()["quality-cert"] == "Сертификат качества изготовителя"


def test_writing_the_dictionary_needs_settings_edit(world):
    refused = world["clients"]["manager"].post(DICT, {"code": "blocked", "name": {"ru": "Не пройдёт"}}, format="json")
    assert refused.status_code == 403
    assert not DocumentKind.objects.filter(code="blocked").exists()

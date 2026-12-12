"""Справочник должностей (DM-POSITIONS-1, PTY-15): права, выключение, неизменяемость кода, чтение для CRM."""

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from core.models import StaffPosition
from master_data.tests.test_lookup_delete_and_archive import operator  # noqa: F401

BASE = "/api/v1/dictionaries/staff-positions"


@pytest.fixture(autouse=True)
def _cache():
    cache.clear()
    yield
    cache.clear()


def _api(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _create(api, code="engineer", ru="Инженер", **names):
    return api.post(BASE, {"code": code, "name": {"ru": ru, **names}}, format="json")


@pytest.mark.django_db
def test_writes_need_settings_edit_but_any_employee_reads(operator):  # noqa: F811
    from accounts.models import CustomUser

    plain = CustomUser.objects.create_user(email="plain.pos@test.uz", username="plain_pos", password="Probe1234!")
    assert _create(_api(operator)).status_code == 201
    api = _api(plain)
    assert api.get(BASE).status_code == 200
    assert _create(api, "other", "Другая").status_code == 403
    assert api.patch(f"{BASE}/engineer", {"active": False}, format="json").status_code == 403
    assert api.delete(f"{BASE}/engineer").status_code == 403


@pytest.mark.django_db
def test_create_needs_ru_name_and_latin_code_and_has_three_languages(operator):  # noqa: F811
    api = _api(operator)
    assert _create(api, "engineer", "").status_code == 422
    assert _create(api, "Инженер", "Инженер").status_code == 422
    assert _create(api, "Eng Lead", "Инженер").status_code == 422
    made = _create(api, "chief-engineer", "Главный инженер", uz="Bosh muhandis", en="Chief engineer")
    assert made.status_code == 201, made.content
    assert made.json()["name"] == {"ru": "Главный инженер", "uz": "Bosh muhandis", "en": "Chief engineer"}
    assert _create(api, "chief-engineer", "Дубль").status_code == 409


@pytest.mark.django_db
def test_same_russian_name_is_not_created_twice_even_with_case_spaces_and_yo(operator):  # noqa: F811
    api = _api(operator)
    assert _create(api, "chief", "Чёрный  Инженер").status_code == 201
    for variant in ("чёрный инженер", " ЧЕРНЫЙ ИНЖЕНЕР ", "Черный инженер"):
        dup = _create(api, "other_code", variant)
        assert dup.status_code == 409, variant
        assert dup.json()["details"]["reason"] == "name_taken"
        assert dup.json()["details"]["code"] == "chief"
    api.patch(f"{BASE}/chief", {"active": False}, format="json")
    assert _create(api, "other_code", "Чёрный инженер").status_code == 409  # выключенная тоже занимает название
    assert StaffPosition.objects.count() == 1
    assert _create(api, "other_code", "Чёрный инженер-стажёр").status_code == 201


@pytest.mark.django_db
def test_code_never_changes_after_creation(operator):  # noqa: F811
    api = _api(operator)
    _create(api, "engineer", "Инженер")
    changed = api.patch(f"{BASE}/engineer", {"code": "renamed", "name": {"ru": "Старший инженер"}}, format="json")
    assert changed.status_code == 200
    assert changed.json()["code"] == "engineer"
    assert StaffPosition.objects.get(code="engineer").name == "Старший инженер"
    assert not StaffPosition.objects.filter(code="renamed").exists()


@pytest.mark.django_db
def test_disabled_position_is_hidden_from_new_choices_but_kept_for_reading(operator):  # noqa: F811
    api = _api(operator)
    _create(api, "engineer", "Инженер")
    _create(api, "driver", "Водитель")
    assert api.patch(f"{BASE}/driver", {"active": False}, format="json").status_code == 200
    assert [r["code"] for r in api.get(BASE).json()["items"]] == ["engineer"]
    assert {r["code"] for r in api.get(BASE, {"include_hidden": "true"}).json()["items"]} == {"engineer", "driver"}


@pytest.mark.django_db
def test_catalog_says_positions_are_not_deletable(operator):  # noqa: F811
    api = _api(operator)
    kinds = {k["kind"]: k for k in api.get("/api/v1/dictionaries").json()["items"]}
    assert kinds["staff-positions"]["no_delete"] is True
    assert kinds["currencies"]["no_delete"] is False


@pytest.mark.django_db
def test_position_is_never_deleted_only_hidden(operator):  # noqa: F811
    api = _api(operator)
    _create(api, "engineer", "Инженер")
    gone = api.delete(f"{BASE}/engineer")
    assert gone.status_code == 409 and gone.json()["details"]["reason"] == "value_in_use"
    assert StaffPosition.objects.filter(code="engineer").exists()


@pytest.mark.django_db
def test_no_seed_values_in_code_or_migrations():
    assert StaffPosition.objects.count() == 0

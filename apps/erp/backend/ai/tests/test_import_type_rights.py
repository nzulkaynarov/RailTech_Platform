"""IMPORT-DICT-1, раунд 2: право на импорт определяется типом — целевым при смене типа и текущим типом черновика в базе
при каждом действии и записи. Тип чужого права не открывает (справочник → заявка, прайс → заявка)."""

from __future__ import annotations

import uuid

import pytest
from ai import views_imports
from ai.models import ImportDraft, ImportDraftRow
from integration.models import CrmUserMapping
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

AUTHOR_REF = 5


def holder(monkeypatch, user, *codes: str):
    """Сотрудник бэк-офиса с ровно этими правами (остальные — нет)."""

    def has(who, perm):
        wanted = perm if isinstance(perm, (tuple, list, set, frozenset)) else (perm,)
        return who == user and any(code in codes for code in wanted)

    monkeypatch.setattr(views_imports, "staff_has_permission", has)


def api(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def draft_of(type_code: str, *, author: bool = True, user=None) -> uuid.UUID:
    import_id = uuid.uuid4()
    draft = ImportDraft.objects.create(
        import_id=import_id,
        number="IMP-2026-0200",
        state=ImportDraft.STATE_REVIEW,
        type_hint=type_code,
        proposed_type_code=type_code,
        file_name="f.xlsx",
        file_sha256="d" * 64,
        source_kind="platform",
        author_kind="employee",
        author_ref=AUTHOR_REF,
        rows_count=1,
        header={"dictionary_kind": "countries"} if type_code == "dictionary" else {},
    )
    ImportDraftRow.objects.create(draft=draft, position=1, data={"values": {"code": "QX", "name_ru": "Х"}})
    if author and user is not None:
        CrmUserMapping.objects.create(user=user, crm_user_id=AUTHOR_REF)
    return import_id


@pytest.fixture
def staff(user_factory):
    return user_factory(email="staff@example.com", username="staff")


def test_settings_edit_alone_cannot_turn_a_dictionary_import_into_a_request(staff, monkeypatch):
    import_id = draft_of("dictionary", user=staff)
    holder(monkeypatch, staff, "settings.edit")
    response = api(staff).put(f"/api/v1/ai/imports/{import_id}/type/", {"type_code": "request"}, format="json")
    assert response.status_code == 403
    assert ImportDraft.objects.get(import_id=import_id).type_code in ("", None)


def test_manual_entry_checks_the_target_type_too(staff, monkeypatch):
    import_id = draft_of("dictionary", user=staff)
    holder(monkeypatch, staff, "settings.edit")
    response = api(staff).post(f"/api/v1/ai/imports/{import_id}/manual/", {"type_code": "request"}, format="json")
    assert response.status_code == 403


def test_a_type_already_swapped_in_the_database_is_refused_at_check_and_apply(staff, monkeypatch):
    import_id = draft_of("dictionary", user=staff)
    ImportDraft.objects.filter(import_id=import_id).update(type_code="request")
    holder(monkeypatch, staff, "settings.edit")
    client = api(staff)
    assert client.post(f"/api/v1/ai/imports/{import_id}/apply/").status_code == 403
    assert client.post(f"/api/v1/ai/imports/{import_id}/jobs/", {"kind": "check"}, format="json").status_code == 403
    assert client.get(f"/api/v1/ai/imports/{import_id}/review/").status_code == 403
    assert ImportDraft.objects.get(import_id=import_id).state == ImportDraft.STATE_REVIEW


def test_price_list_to_request_needs_the_request_right(staff, monkeypatch):
    import_id = draft_of("price_list", user=staff)
    holder(monkeypatch, staff, "supply.manage")
    response = api(staff).put(f"/api/v1/ai/imports/{import_id}/type/", {"type_code": "request"}, format="json")
    assert response.status_code == 403


def test_request_to_dictionary_needs_settings_edit(staff, monkeypatch):
    import_id = draft_of("request", user=staff)
    holder(monkeypatch, staff, "quote.build")
    response = api(staff).put(f"/api/v1/ai/imports/{import_id}/type/", {"type_code": "dictionary"}, format="json")
    assert response.status_code == 403


def test_the_holder_of_both_rights_changes_the_type(staff, monkeypatch):
    import_id = draft_of("dictionary", user=staff)
    holder(monkeypatch, staff, "settings.edit", "quote.build")
    response = api(staff).put(f"/api/v1/ai/imports/{import_id}/type/", {"type_code": "request"}, format="json")
    assert response.status_code == 200
    assert ImportDraft.objects.get(import_id=import_id).type_code == "request"


def test_the_author_of_a_dictionary_import_without_settings_edit_is_refused(staff, monkeypatch):
    import_id = draft_of("dictionary", user=staff)
    assert review_is_author(staff, import_id)
    holder(monkeypatch, staff)  # ни одного права бэк-офиса
    client = api(staff)
    assert client.get(f"/api/v1/ai/imports/{import_id}/review/").status_code == 403
    assert client.post(f"/api/v1/ai/imports/{import_id}/jobs/", {"kind": "check"}, format="json").status_code == 403
    assert client.post(f"/api/v1/ai/imports/{import_id}/apply/").status_code == 403


def review_is_author(user, import_id) -> bool:
    from ai.services import review

    return review.is_author(user, review.load(import_id))

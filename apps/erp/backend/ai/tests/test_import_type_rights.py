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


# --- прайс: текущий тип проверяется на каждое действие, меняющее данные ---------------------------------------------


def applied_price(user, *, author=True) -> uuid.UUID:
    import_id = draft_of("price_list", user=user, author=author)
    ImportDraft.objects.filter(import_id=import_id).update(
        state=ImportDraft.STATE_APPLIED, type_code="price_list", result={"created": 1}
    )
    return import_id


def test_author_without_supply_rights_cannot_cancel_an_applied_price_list(staff, monkeypatch):
    from ai.services import review

    import_id = applied_price(staff)
    holder(monkeypatch, staff)  # ни одного права бэк-офиса: только авторство
    monkeypatch.setattr(
        review, "cancel", lambda *a, **k: pytest.fail("отмена применённого прайса не должна дойти до записи")
    )
    response = api(staff).post(f"/api/v1/ai/imports/{import_id}/cancel/")
    assert response.status_code == 403
    assert ImportDraft.objects.get(import_id=import_id).state == ImportDraft.STATE_APPLIED


def test_author_can_cancel_his_own_price_list_that_was_not_applied_yet(staff, monkeypatch):
    import_id = draft_of("price_list", user=staff)
    holder(monkeypatch, staff)
    response = api(staff).post(f"/api/v1/ai/imports/{import_id}/cancel/")
    assert response.status_code == 200, response.text
    assert ImportDraft.objects.get(import_id=import_id).state == ImportDraft.STATE_CANCELLED


def test_the_supply_holder_is_not_blocked_on_cancelling_an_applied_price_list(staff, monkeypatch):
    import_id = applied_price(staff, author=False)
    holder(monkeypatch, staff, "supply.manage")
    monkeypatch.setattr(views_imports, "can_view_supplier_prices", lambda user: True)
    response = api(staff).post(f"/api/v1/ai/imports/{import_id}/cancel/")
    assert response.status_code != 403, response.text


def test_applying_a_price_list_needs_supply_rights_even_for_the_author(staff, monkeypatch):
    import_id = draft_of("price_list", user=staff)
    holder(monkeypatch, staff)
    monkeypatch.setattr(views_imports, "can_view_supplier_prices", lambda user: True)
    client = api(staff)
    assert client.post(f"/api/v1/ai/imports/{import_id}/apply/").status_code == 403
    assert client.post(f"/api/v1/ai/imports/{import_id}/jobs/", {"kind": "apply"}, format="json").status_code == 403


# --- фоновая запись: тип и право проверяются в момент начала работы ---------------------------------------------------


def test_job_is_queued_with_the_type_it_was_started_for(staff, monkeypatch):
    from ai import tasks

    import_id = draft_of("dictionary", user=staff)
    holder(monkeypatch, staff, "settings.edit")
    sent = {}
    monkeypatch.setattr(tasks.run_import_job, "apply_async", lambda args, task_id: sent.update(args=args))
    response = api(staff).post(f"/api/v1/ai/imports/{import_id}/jobs/", {"kind": "check"}, format="json")
    assert response.status_code == 202, response.text
    assert sent["args"][-1] == "dictionary"


def test_job_refuses_to_write_when_the_type_changed_before_it_started(staff, monkeypatch):
    from ai.services import import_jobs

    import_id = draft_of("dictionary", user=staff)
    ImportDraft.objects.filter(import_id=import_id).update(type_code="request")
    holder(monkeypatch, staff, "settings.edit", "quote.build")
    result = import_jobs.run("apply", import_id, staff, expected_type="dictionary")
    assert result == {"status": "error", "kind": "apply", "message": "type_changed"}
    assert ImportDraft.objects.get(import_id=import_id).state == ImportDraft.STATE_REVIEW


def test_job_refuses_when_the_starter_lost_the_right_for_the_current_type(staff, monkeypatch):
    from ai.services import import_jobs

    import_id = draft_of("dictionary", user=staff)
    holder(monkeypatch, staff)  # право `settings.edit` к началу работы пропало
    result = import_jobs.run("apply", import_id, staff, expected_type="dictionary")
    assert result["message"] == "ROLE_NOT_PERMITTED"
    assert ImportDraft.objects.get(import_id=import_id).state == ImportDraft.STATE_REVIEW


def test_cancel_rechecks_the_right_under_the_lock_not_only_at_the_gate(staff):
    """Состояние «применён» может появиться между проверкой у входа и блокировкой: право на отмену прайса проверяется
    на перечитанном под блокировкой черновике (мутация: убрать проверку в `review.cancel` — тест краснеет)."""
    from ai.services import review

    import_id = applied_price(staff)
    with pytest.raises(review.ReviewError) as caught:
        review.cancel(import_id, staff, may_cancel_applied=False)
    assert caught.value.code == "ROLE_NOT_PERMITTED"
    assert ImportDraft.objects.get(import_id=import_id).state == ImportDraft.STATE_APPLIED


def test_cancel_race_gate_sees_review_but_the_database_is_already_applied(staff, monkeypatch):
    """Гонка: ворота видят «Ждёт проверки» (загрузка до блокировки), а к отмене запись уже прошла, `apply_in_progress`
    сбоит и молчит. Автор без `supply.manage` всё равно получает 403 и данные целы (мутация: view передаёт
    `may_cancel_applied=True` — тест краснеет)."""
    from ai.services import review

    import_id = draft_of("price_list", user=staff)
    holder(monkeypatch, staff)
    real_load = review.load

    def stale_load(requested):
        draft = real_load(requested)
        ImportDraft.objects.filter(import_id=requested).update(state=ImportDraft.STATE_APPLIED, result={"created": 1})
        return draft  # объект ещё в состоянии «ждёт проверки», как его видели ворота

    monkeypatch.setattr(review, "load", stale_load)
    response = api(staff).post(f"/api/v1/ai/imports/{import_id}/cancel/")
    assert response.status_code == 403, response.text
    assert ImportDraft.objects.get(import_id=import_id).state == ImportDraft.STATE_APPLIED

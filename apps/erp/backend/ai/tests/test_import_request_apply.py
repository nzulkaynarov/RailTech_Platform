"""ИМП-2В (ADR-0034 §3, ADR-0028): «Создать заявку» из импорта типа «заявка» — компания и человек выбираются из записей,
единицы сверяются со справочником, строки идут в строки заявки, наружу ничего не уходит."""

from __future__ import annotations

import uuid

import pytest
from ai.models import ImportDraft, ImportDraftRow
from ai.services import review
from integration.tests import bus_support
from parties.models import Contact
from portal.models import PortalRequestLine
from rest_framework.test import APIClient

from crm.models import Deal

pytestmark = pytest.mark.django_db

IMPORT_ID = uuid.UUID("7c1e9a42-3b5d-4f08-9d26-1e8a4b6c0f35")


@pytest.fixture(autouse=True)
def _lookups():
    from crm.models import DealStage
    from master_data.models import UnitOfMeasure

    UnitOfMeasure.objects.get_or_create(code="H87", defaults={"name": "шт", "name_en": "pcs", "name_uz": "dona"})
    DealStage.objects.get_or_create(code="DRAFT", defaults={"name": "Черновик"})


@pytest.fixture
def admin(user_factory):
    return user_factory(email="boss@example.com", username="boss", is_superuser=True)


@pytest.fixture
def api(admin):
    client = APIClient()
    client.force_authenticate(admin)
    return client


@pytest.fixture
def client_company(company_factory):
    return company_factory(name="Рельсы Тест", inn="123456789", email="office@rails.example")


def header(company_id=None, *, state="matched", with_person=True):
    fields = {"summary": {"value": "Нужны подшипники и кабель", "origin": "proposed"}}
    if with_person:
        fields["contact_name"] = {"value": "Иван Петров", "origin": "document"}
        fields["contact_position"] = {"value": "Снабженец", "origin": "document"}
        fields["contact_phone"] = {"value": "+998901112233", "origin": "document"}
    return {
        "fields": fields,
        "emails": ["ivan@rails.example"],
        "party": {
            "state": state,
            "company_id": company_id if state == "matched" else None,
            "candidates": (
                [{"company_id": company_id, "name": "Рельсы Тест", "inn": "123456789", "reason": "tax_id"}]
                if company_id
                else []
            ),
            "facts": {},
        },
    }


def make_draft(rows, recognized):
    draft = ImportDraft.objects.create(
        import_id=IMPORT_ID,
        number="IMP-2026-0011",
        state=ImportDraft.STATE_REVIEW,
        proposed_type_code="request",
        file_name="letter.pdf",
        file_sha256="b" * 64,
        source_kind="platform",
        author_kind="employee",
        author_ref=5,
        rows_count=len(rows),
        recognized_header=recognized,
    )
    for position, values in enumerate(rows, start=1):
        ImportDraftRow.objects.create(draft=draft, position=position, data={"origin": "document", "values": values})
    return draft


def url(suffix=""):
    return f"/api/v1/ai/imports/{IMPORT_ID}/{suffix}"


ROWS = [
    {"name": "Подшипник 6205", "quantity": 10, "unit": "шт.", "mpn": "6205"},
    {"name": "Кабель ВВГ", "quantity": "5", "unit": "бухта"},
]


def test_review_proposes_the_matched_company_and_marks_unknown_units(api, client_company):
    make_draft(ROWS, header(client_company.pk))

    body = api.get(url("review/")).json()

    assert body["request"]["company"] == {
        "id": client_company.pk,
        "name": "Рельсы Тест",
        "inn": "123456789",
        "source": "matched",
    }
    assert body["request"]["contact"]["source"] == "from_letter"
    assert body["request"]["contact"]["name"] == "Иван Петров"
    assert body["rows"][0]["unit"] == {"code": "H87", "label": "шт."}
    assert body["rows"][0]["problems"] == []
    assert body["rows"][1]["unit"] is None and body["rows"][1]["problems"] == ["unit_unknown"]
    assert body["can_apply"] is True


def test_no_company_means_nothing_to_apply_and_a_clear_refusal(api, client_company):
    make_draft(ROWS, header(client_company.pk, state="ambiguous"))

    body = api.get(url("review/")).json()
    assert body["request"]["company"] is None and body["can_apply"] is False

    response = api.post(url("apply/"))
    assert response.status_code == 422 and response.json()["detail"] == "company_required"
    assert Deal.objects.count() == 0


def test_apply_creates_the_request_with_lines_units_and_the_person_from_the_letter(api, client_company):
    make_draft(ROWS, header(client_company.pk))
    api.put(url("header/"), {"company_id": client_company.pk, "contact_id": None}, format="json")
    bus_support.reset()

    response = api.post(url("apply/"))

    assert response.status_code == 200, response.content
    result = response.json()["result"]
    deal = Deal.objects.get(pk=result["request"]["id"])
    assert deal.company_id == client_company.pk and result["created"] == 2
    lines = list(PortalRequestLine.objects.filter(deal=deal).order_by("sort_order"))
    assert [(line.text, str(line.quantity), line.unit) for line in lines] == [
        ("Подшипник 6205", "10.000", "шт."),
        ("Кабель ВВГ", "5.000", "бухта"),  # единицы нет в справочнике: текст как написан
    ]
    person = Contact.objects.get(company=client_company)
    assert (person.name, person.position, person.email) == ("Иван Петров", "Снабженец", "ivan@rails.example")
    assert deal.contact_id == person.pk and result["contact_created"] is True
    assert ImportDraft.objects.get(import_id=IMPORT_ID).state == ImportDraft.STATE_APPLIED


def test_apply_sends_nothing_outward_and_repeat_creates_no_second_request(api, client_company):
    from integration.models import CrmClientMapping

    # клиент известен CRM: `request.created` дошёл бы до бота, и тот ответил бы клиенту «Заявка принята»
    CrmClientMapping.objects.create(crm_client_id=1001, company=client_company)
    make_draft(ROWS, header(client_company.pk))
    bus_support.reset()

    first = api.post(url("apply/")).json()["result"]
    second = api.post(url("apply/")).json()["result"]

    assert first == second and Deal.objects.count() == 1
    assert "request.created" not in bus_support.types()  # бот ответил бы клиенту «Заявка принята»
    assert bus_support.types().count("import.applied") == 1


def test_known_person_is_reused_not_duplicated(api, client_company):
    existing = Contact.objects.create(company=client_company, name="иван петров", email="other@rails.example")
    make_draft(ROWS, header(client_company.pk))

    result = api.post(url("apply/")).json()["result"]

    assert Contact.objects.filter(company=client_company).count() == 1
    assert Deal.objects.get(pk=result["request"]["id"]).contact_id == existing.pk
    assert result["contact_created"] is False


def test_contact_must_belong_to_the_chosen_company(api, client_company, company_factory):
    stranger = Contact.objects.create(company=company_factory(name="Другая", inn="987654321"), name="Чужой")
    make_draft(ROWS, header(client_company.pk))

    response = api.put(url("header/"), {"company_id": client_company.pk, "contact_id": stranger.pk}, format="json")

    assert response.status_code == 404 and response.json()["detail"] == "contact_not_found"


def test_applied_request_import_cannot_be_cancelled(api, client_company):
    make_draft(ROWS, header(client_company.pk))
    api.post(url("apply/"))

    response = api.post(url("cancel/"))

    assert response.status_code == 409 and response.json()["detail"] == "cancel_not_supported"
    assert Deal.objects.count() == 1
    assert review.load(IMPORT_ID).state == ImportDraft.STATE_APPLIED

"""ИМП-2В (ADR-0034 §3, ADR-0028): «Создать заявку» из импорта типа «заявка» — компания выбирается человеком, человек
ищется по почте и телефону, единица строки — код справочника, срок принимается человеком, у заявки и строк есть начало
«импорт», клиенту ничего не уходит."""

from __future__ import annotations

import uuid
from datetime import date
from unittest.mock import patch

import pytest
from ai.models import ImportDraft, ImportDraftRow
from ai.services import request_apply, review
from integration.tests import bus_support
from parties.models import Contact
from portal.models import PortalRequestLine
from rest_framework.test import APIClient

from core.tests.rights import grant_all_rights
from crm.models import Deal

pytestmark = pytest.mark.django_db

IMPORT_ID = uuid.UUID("7c1e9a42-3b5d-4f08-9d26-1e8a4b6c0f35")


@pytest.fixture(autouse=True)
def _lookups():
    from crm.models import DealStage
    from master_data.models import UnitOfMeasure

    UnitOfMeasure.objects.get_or_create(code="H87", defaults={"name": "шт", "name_en": "pcs", "name_uz": "dona"})
    UnitOfMeasure.objects.get_or_create(code="XBE", defaults={"name": "бухта", "name_en": "coil", "name_uz": "bukhta"})
    DealStage.objects.get_or_create(code="DRAFT", defaults={"name": "Черновик"})


@pytest.fixture
def admin(user_factory):
    return grant_all_rights(user_factory(email="boss@example.com", username="boss", is_superuser=True))


@pytest.fixture
def api(admin):
    client = APIClient()
    client.force_authenticate(admin)
    return client


@pytest.fixture
def client_company(company_factory):
    return company_factory(name="Рельсы Тест", inn="123456789", email="office@rails.example")


def header(company_id=None, *, state="matched", with_person=True, emails=("ivan@rails.example",), extra=None):
    fields = {"summary": {"value": "Нужны подшипники и кабель", "origin": "proposed"}}
    if with_person:
        fields["contact_name"] = {"value": "Иван Петров", "origin": "document"}
        fields["contact_position"] = {"value": "Снабженец", "origin": "document"}
        fields["contact_phone"] = {"value": "+998901112233", "origin": "document"}
    fields.update(extra or {})
    return {
        "fields": fields,
        "emails": list(emails),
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
ONE_ROW = [ROWS[0]]


def _admin_of(admin, own, without=()):
    """The acting superuser works in the company the test calls its own, with a role there."""
    from accounts.models import CompanyMember

    CompanyMember.objects.filter(user=admin).delete()
    grant_all_rights(admin, own, without=without)


def choose(api, company, **extra):
    response = api.put(url("header/"), {"company_id": company.pk, "contact_id": None, **extra}, format="json")
    assert response.status_code == 200, response.content


def test_matched_company_is_shown_first_but_never_chosen_for_the_person(api, client_company):
    make_draft(ROWS, header(client_company.pk))

    body = api.get(url("review/")).json()

    assert body["request"]["company"] is None  # единственный кандидат по налоговому номеру — тоже не выбор
    assert body["request"]["candidates"] == [
        {"company_id": client_company.pk, "name": "Рельсы Тест", "inn": "123456789", "reason": "tax_id"}
    ]
    assert body["can_apply"] is False
    assert api.post(url("apply/")).status_code == 422
    assert Deal.objects.count() == 0


def test_apply_without_the_choice_is_refused_even_for_a_reliable_match(api, client_company):
    make_draft(ONE_ROW, header(client_company.pk))

    response = api.post(url("apply/"))

    assert response.status_code == 422 and response.json()["detail"] == "counterparty_required"
    assert Deal.objects.count() == 0
    assert review.load(IMPORT_ID).state == ImportDraft.STATE_REVIEW


def test_chosen_company_opens_the_apply_and_no_candidate_state_is_refused_too(api, client_company):
    make_draft(ONE_ROW, header(client_company.pk, state="ambiguous"))
    assert api.get(url("review/")).json()["can_apply"] is False
    assert api.post(url("apply/")).json()["detail"] == "counterparty_required"

    choose(api, client_company)

    body = api.get(url("review/")).json()
    assert body["request"]["company"]["source"] == "chosen" and body["can_apply"] is True


def test_unit_is_a_dictionary_code_the_person_picks_and_an_unknown_one_blocks_the_apply(api, client_company):
    rows = [
        {"name": "Подшипник 6205", "quantity": 10, "unit": "шт."},
        {"name": "Кабель ВВГ", "quantity": 5, "unit": "рулон"},
    ]
    draft = make_draft(rows, header(client_company.pk))
    choose(api, client_company)

    body = api.get(url("review/")).json()
    assert body["rows"][0]["unit"] == {"code": "H87", "label": "шт."} and body["rows"][0]["problems"] == []
    assert body["rows"][1]["unit"] is None and body["rows"][1]["problems"] == ["unit_unknown"]
    assert {"code": "XBE", "label": "бухта"} in body["request"]["units"]
    assert body["can_apply"] is False

    refused = api.post(url("apply/"))
    assert refused.status_code == 422 and refused.json()["detail"] == "unit_required"
    assert Deal.objects.count() == 0 and PortalRequestLine.objects.count() == 0

    second = draft.rows.get(position=2)
    edited = api.patch(url(f"rows/{second.id}/"), {"values": {"unit_code": "XBE"}}, format="json")
    assert edited.status_code == 200, edited.content
    assert edited.json()["unit"] == {"code": "XBE", "label": "бухта"} and edited.json()["problems"] == []
    assert api.get(url("review/")).json()["can_apply"] is True


def test_a_row_without_any_unit_text_also_needs_a_code(api, client_company):
    make_draft([{"name": "Услуга монтажа", "quantity": 1}], header(client_company.pk))
    choose(api, client_company)

    assert api.get(url("review/")).json()["rows"][0]["problems"] == ["unit_unknown"]
    assert api.post(url("apply/")).json()["detail"] == "unit_required"


def test_apply_creates_the_request_with_lines_unit_codes_and_the_person_from_the_letter(api, client_company):
    draft = make_draft(ROWS, header(client_company.pk))
    choose(api, client_company)
    bus_support.reset()

    response = api.post(url("apply/"))

    assert response.status_code == 200, response.content
    result = response.json()["result"]
    deal = Deal.objects.get(pk=result["request"]["id"])
    assert deal.company_id == client_company.pk and result["created"] == 2
    lines = list(PortalRequestLine.objects.filter(deal=deal).order_by("sort_order"))
    assert [(line.text, str(line.quantity), line.unit, line.unit_code) for line in lines] == [
        ("Подшипник 6205", "10.000", "шт.", "H87"),
        ("Кабель ВВГ", "5.000", "бухта", "XBE"),
    ]
    person = Contact.objects.get(company=client_company)
    assert (person.name, person.position, person.email) == ("Иван Петров", "Снабженец", "ivan@rails.example")
    assert deal.contact_id == person.pk and result["contact_created"] is True
    assert ImportDraft.objects.get(import_id=IMPORT_ID).state == ImportDraft.STATE_APPLIED
    # начало: у заявки и у каждой строки — импорт, строка разбора
    assert deal.origin_kind == "import" and deal.origin_ref["import_id"] == str(IMPORT_ID)
    assert [(line.origin_kind, line.origin_ref) for line in lines] == [
        ("import", {"import_id": str(IMPORT_ID), "row": position}) for position in (1, 2)
    ]
    assert draft.rows.count() == 2


def test_needed_by_goes_into_the_request_only_when_the_person_accepted_it(api, client_company):
    make_draft(
        ONE_ROW, header(client_company.pk, extra={"document_due": {"value": "2026-12-22", "origin": "proposed"}})
    )
    choose(api, client_company)
    request = api.get(url("review/")).json()["request"]
    assert request["needed_by"] is None and request["needed_by_proposed"] == "2026-12-22"

    skipped = api.post(url("apply/")).json()["result"]
    assert Deal.objects.get(pk=skipped["request"]["id"]).needed_by is None


def test_accepted_needed_by_and_the_document_date_reach_the_request(api, client_company):
    make_draft(
        ONE_ROW,
        header(
            client_company.pk,
            extra={
                "document_due": {"value": "2026-12-22", "origin": "proposed"},
                "sender_ref_date": {"value": "2026-12-01", "origin": "document"},
            },
        ),
    )
    choose(api, client_company)
    api.put(url("header/"), {"needed_by": "2026-12-22"}, format="json")  # срок принимается отдельным действием

    request = api.get(url("review/")).json()["request"]
    assert request["company"]["id"] == client_company.pk  # правка срока не сбрасывает выбор компании
    assert request["needed_by"] == "2026-12-22" and request["needed_by_proposed"] is None

    deal = Deal.objects.get(pk=api.post(url("apply/")).json()["result"]["request"]["id"])
    assert deal.needed_by == date(2026, 12, 22) and deal.requested_on == date(2026, 12, 1)


@pytest.mark.parametrize(("ref_date", "expected"), [(None, 1), ("2019-03-04", 0)])
def test_an_imported_request_signals_its_lead_once_unless_it_is_historical(
    api, admin, client_company, user_factory, django_capture_on_commit_callbacks, ref_date, expected
):
    """STAFF-SIGNAL-2: the client's manager hears of a request a colleague entered from a document; a historical record
    of work done outside the Platform signals nobody."""
    from integration.models import CrmClientMapping, CrmUserMapping

    from accounts.models import CompanyMember, WorkspaceRole
    from accounts.testing import make_own_company
    from notifications.models import Notification

    manager = user_factory(email="manager@own.example", username="manager")
    role, _ = WorkspaceRole.objects.get_or_create(code="OWNER", defaults={"name": "Owner", "sort_order": 10})
    own = make_own_company(client_company.__class__.objects.create(name="Own Co", inn="3100000001"))
    CompanyMember.objects.create(user=manager, company=own, role=role, is_active=True)
    _admin_of(admin, own)
    CrmUserMapping.objects.create(crm_user_id=101, user=manager)
    CrmClientMapping.objects.create(crm_client_id=55, company=client_company, owner_crm_user_id=101)
    extra = {"sender_ref_date": {"value": ref_date, "origin": "document"}} if ref_date else None
    make_draft(ONE_ROW, header(client_company.pk, extra=extra))
    choose(api, client_company)

    with patch("notifications.tasks.send_transactional_email") as mail:
        with django_capture_on_commit_callbacks(execute=True):
            assert api.post(url("apply/")).status_code == 200

    rows = Notification.objects.filter(event_code="rfq.new")
    assert [row.user_id for row in rows] == [manager.pk] * expected
    sent = [c.kwargs["to"] for c in mail.delay.call_args_list if c.args[0] == "new_rfq_seller"]
    assert sent == [[manager.email]] * expected


def test_a_document_of_past_years_is_recorded_without_starting_the_calculation(api, client_company, monkeypatch):
    started = []
    monkeypatch.setattr(request_apply, "_start_calculation", lambda deal, user: started.append(deal.pk))
    make_draft(
        ONE_ROW, header(client_company.pk, extra={"sender_ref_date": {"value": "2025-03-10", "origin": "document"}})
    )
    choose(api, client_company)

    result = api.post(url("apply/")).json()["result"]

    deal = Deal.objects.get(pk=result["request"]["id"])
    assert result["historical"] is True and started == []
    assert deal.requested_on == date(2025, 3, 10)


def test_a_fresh_document_starts_the_calculation(api, client_company, monkeypatch):
    started = []
    monkeypatch.setattr(request_apply, "_start_calculation", lambda deal, user: started.append(deal.pk))
    make_draft(ONE_ROW, header(client_company.pk))
    choose(api, client_company)

    api.post(url("apply/"))

    assert len(started) == 1


def test_apply_announces_the_request_as_staff_made_and_repeat_creates_no_second_one(api, client_company):
    from integration.models import CrmClientMapping

    CrmClientMapping.objects.create(crm_client_id=1001, company=client_company)
    make_draft(ROWS, header(client_company.pk))
    choose(api, client_company)
    bus_support.reset()

    first = api.post(url("apply/")).json()["result"]
    second = api.post(url("apply/")).json()["result"]

    assert first == second and Deal.objects.count() == 1
    # заявка доходит до CRM и директора, но бот CRM клиенту «Заявка принята» не пишет
    created = bus_support.only("request.created")
    bus_support.assert_matches_contract(created)
    assert created["data"]["payload"]["source"] == "erp"  # источник «erp»: CRM клиенту «Заявка принята» не пишет
    assert bus_support.types().count("import.applied") == 1


def test_a_historical_document_publishes_no_request_event(api, client_company):
    from integration.models import CrmClientMapping

    CrmClientMapping.objects.create(crm_client_id=1001, company=client_company)
    make_draft(
        ONE_ROW, header(client_company.pk, extra={"sender_ref_date": {"value": "2025-03-10", "origin": "document"}})
    )
    choose(api, client_company)
    bus_support.reset()

    api.post(url("apply/"))

    assert "request.created" not in bus_support.types()


def test_without_resolution_setting_the_request_goes_straight_to_the_responsible_calculation(
    api, admin, client_company, settings
):
    """Резолюция не нужна: заявка из импорта получает задание расчёта, письма директору нет. Ответственный — администратор,
    исполнителем зоны по роли он не становится (RESP-CALC): зоны свободны, их ведут держатели права зоны."""
    from integration.models import CrmClientMapping, CrmUserMapping
    from parties.models import CompanySettings

    from accounts.models import Company
    from accounts.testing import make_own_company
    from crm.models import CalcTask, DealStage

    own = Company.objects.create(name="Своя", inn="500000009")
    make_own_company(own)
    settings.OWN_COMPANY_ID = own.pk
    CompanySettings.objects.update_or_create(company=own, defaults={"request_resolution": "never"})
    _admin_of(admin, own, without=("quote.visa_goods", "quote.visa_services"))
    DealStage.objects.get_or_create(code="CALCULATING", defaults={"name": "Расчёт"})
    CrmUserMapping.objects.create(crm_user_id=101, user=admin)
    CrmClientMapping.objects.create(crm_client_id=1001, company=client_company)
    make_draft(ROWS, header(client_company.pk))
    choose(api, client_company)
    bus_support.reset()

    result = api.post(url("apply/")).json()["result"]

    payload = bus_support.only("request.created")["data"]["payload"]
    assert payload["resolution_required"] is False
    task = CalcTask.objects.get(deal_id=result["request"]["id"])
    assert task.eds_letter_id is None and not task.assignees.exists()


def test_with_resolution_required_the_request_waits_for_the_letter_not_in_silence(api, client_company):
    from integration.models import CrmClientMapping

    from crm.models import CalcTask

    CrmClientMapping.objects.create(crm_client_id=1001, company=client_company)
    make_draft(ROWS, header(client_company.pk))
    choose(api, client_company)
    bus_support.reset()

    api.post(url("apply/"))

    payload = bus_support.only("request.created")["data"]["payload"]
    assert payload.get("resolution_required", True) is True  # EDS заведёт письмо директору
    assert not CalcTask.objects.exists()


def test_default_setting_the_request_is_in_the_register_and_its_card_shows_the_lines(api, client_company):
    """По умолчанию резолюция нужна: задания расчёта ещё нет, но заявка уже в «Заявках», а карточка показывает строки."""
    from integration.models import CrmClientMapping

    CrmClientMapping.objects.create(crm_client_id=1001, company=client_company)
    make_draft(ROWS, header(client_company.pk))
    choose(api, client_company)
    result = api.post(url("apply/")).json()["result"]["request"]

    listed = api.get("/api/v1/calc/tasks/", {"state": "open"}).json()["results"]
    row = next(r for r in listed if r["deal"]["id"] == result["id"])
    assert row["deal"]["number"] == result["number"] and row["waiting"] is True and row["lines"] == 2

    card = api.get(f"/api/v1/calc/{result['id']}/request/").json()
    assert card["has_task"] is False
    assert [i["text"] for i in card["request"]["items"]] == ["Подшипник 6205", "Кабель ВВГ"]
    assert [i["unit"] for i in card["request"]["items"]] == ["шт.", "бухта"]


def test_historical_request_is_a_closed_record_in_the_register_with_its_lines(api, client_company):
    make_draft(
        ROWS, header(client_company.pk, extra={"sender_ref_date": {"value": "2025-03-10", "origin": "document"}})
    )
    choose(api, client_company)
    result = api.post(url("apply/")).json()["result"]["request"]

    opened = api.get("/api/v1/calc/tasks/", {"state": "open"}).json()["results"]
    closed = api.get("/api/v1/calc/tasks/", {"state": "closed"}).json()["results"]

    assert result["id"] not in [r["deal"]["id"] for r in opened]
    assert result["id"] in [r["deal"]["id"] for r in closed]
    assert api.get(f"/api/v1/calc/{result['id']}/request/").json()["request"]["items"][0]["text"] == "Подшипник 6205"


def test_company_without_crm_client_and_resolution_required_is_told_not_left_in_silence(api, admin, client_company):
    """Нет сопоставления с клиентом CRM: события нет, расчёт не встал — заявка в «Заявках» и уведомление внёсшему."""
    from notifications.models import Notification

    make_draft(ROWS, header(client_company.pk))
    choose(api, client_company)
    bus_support.reset()

    result = api.post(url("apply/")).json()["result"]["request"]

    assert "request.created" not in bus_support.types()
    note = Notification.objects.get(user=admin, event_code=request_apply.UNROUTED_NOTIFY_EVENT)
    assert note.deal_id == result["id"]
    listed = api.get("/api/v1/calc/tasks/", {"state": "all"}).json()["results"]
    assert result["id"] in [r["deal"]["id"] for r in listed]


def test_unmapped_company_is_asked_of_crm_and_the_request_goes_out_as_staff_made_after_the_answer(
    api, admin, client_company
):
    """IMP-2E: заявка ждёт клиента CRM не молча — ERP просит CRM, а ответ выпускает `request.created` с источником `erp`."""
    from integration.models import CrmClientMapping, DeferredRequestEvent, PartnerCrmLink
    from integration.services import partner_client

    from notifications.models import Notification

    make_draft(ROWS, header(client_company.pk))
    choose(api, client_company)
    bus_support.reset()

    result = api.post(url("apply/")).json()["result"]["request"]

    assert "request.created" not in bus_support.types()
    asked = bus_support.only("partner.client_requested")
    bus_support.assert_matches_contract(asked)
    assert asked["data"]["erp_company_id"] == client_company.pk
    assert [c["email"] for c in asked["data"]["contacts"]] == ["ivan@rails.example"]
    assert DeferredRequestEvent.objects.get(deal_id=result["id"]).published_at is None
    note = Notification.objects.get(user=admin, event_code=request_apply.UNROUTED_NOTIFY_EVENT)
    assert "запросили" in note.message

    contact = Contact.objects.get(company=client_company, email="ivan@rails.example")
    outcome = partner_client.apply_client_resolved(
        {
            "erp_company_id": client_company.pk,
            "status": "linked",
            "crm_client_id": 77,
            "contacts": [{"erp_contact_id": contact.pk, "crm_contact_id": 901}],
            "actor": {"type": "system"},
        }
    )

    assert outcome.applied
    assert CrmClientMapping.objects.filter(company=client_company, crm_client_id=77).exists()
    assert not PartnerCrmLink.objects.filter(company=client_company).exists()
    created = bus_support.only("request.created")
    bus_support.assert_matches_contract(created)
    assert created["data"]["payload"]["source"] == "erp"
    assert created["data"]["payload"]["erp_request_id"] == result["id"]
    assert DeferredRequestEvent.objects.get(deal_id=result["id"]).published_at is not None

    again = partner_client.apply_client_resolved(
        {"erp_company_id": client_company.pk, "status": "linked", "crm_client_id": 77, "actor": {"type": "system"}}
    )
    assert again.applied
    assert len(bus_support.published("request.created")) == 1


def test_second_import_request_for_the_same_unmapped_company_asks_crm_once_and_both_are_released(api, client_company):
    from integration.models import DeferredRequestEvent
    from integration.services import partner_client

    make_draft(ROWS, header(client_company.pk))
    choose(api, client_company)
    first = api.post(url("apply/")).json()["result"]["request"]
    bus_support.reset()
    ImportDraft.objects.all().delete()
    make_draft(ONE_ROW, header(client_company.pk))
    choose(api, client_company)
    second = api.post(url("apply/")).json()["result"]["request"]

    assert "partner.client_requested" not in bus_support.types()
    assert DeferredRequestEvent.objects.filter(deal_id__in=[first["id"], second["id"]]).count() == 2
    partner_client.apply_client_resolved(
        {"erp_company_id": client_company.pk, "status": "linked", "crm_client_id": 77, "actor": {"type": "system"}}
    )
    released = bus_support.published("request.created")
    assert sorted(e["data"]["payload"]["erp_request_id"] for e in released) == sorted([first["id"], second["id"]])


def test_unmapped_company_without_a_contact_email_cannot_be_asked_and_the_note_says_so(api, admin, client_company):
    from integration.models import DeferredRequestEvent

    from notifications.models import Notification

    make_draft(ROWS, header(client_company.pk, emails=()))
    choose(api, client_company)
    bus_support.reset()

    result = api.post(url("apply/")).json()["result"]["request"]

    assert "partner.client_requested" not in bus_support.types()
    assert DeferredRequestEvent.objects.filter(deal_id=result["id"]).exists()
    note = Notification.objects.get(user=admin, event_code=request_apply.UNROUTED_NOTIFY_EVENT)
    assert "нет контакта с e-mail" in note.message


def _card_and_row(api, deal_id):
    row = next(
        r for r in api.get("/api/v1/calc/tasks/", {"state": "open"}).json()["results"] if r["deal"]["id"] == deal_id
    )
    card = api.get(f"/api/v1/calc/{deal_id}/request/").json()
    return row, card


def _apply_one(api, company):
    ImportDraft.objects.all().delete()
    make_draft(ONE_ROW, header(company.pk))
    choose(api, company)
    return api.post(url("apply/")).json()["result"]["request"]


def test_registry_and_card_say_the_client_is_being_created_not_awaiting_resolution(api, client_company):
    """IMP-2E (приёмка №18): пока CRM не ответила, строка и карточка называют настоящую причину ожидания."""
    make_draft(ROWS, header(client_company.pk))
    choose(api, client_company)
    result = api.post(url("apply/")).json()["result"]["request"]

    row, card = _card_and_row(api, result["id"])

    assert row["crm_wait"] == "requested"
    assert card["crm_wait"] == "requested"
    assert bus_support.only("partner.client_requested")["data"]["reason"] == "request"


def test_conflict_answer_tells_the_one_who_entered_the_request_without_partner_wording(api, admin, client_company):
    from integration.models import PartnerCrmLink
    from integration.services import partner_client

    from notifications.models import Notification

    make_draft(ROWS, header(client_company.pk))
    choose(api, client_company)
    result = api.post(url("apply/")).json()["result"]["request"]

    outcome = partner_client.apply_client_resolved(
        {
            "erp_company_id": client_company.pk,
            "status": "conflict",
            "crm_client_id": 77,
            "conflict_erp_company_id": 999,
            "actor": {"type": "system"},
        }
    )

    assert outcome.applied
    assert PartnerCrmLink.objects.get(company=client_company).status == "conflict"
    note = Notification.objects.get(user=admin, event_code="partner.crm_request_conflict")
    assert "партнёр" not in f"{note.title} {note.message}".lower()
    assert "пригласите" not in note.message.lower()
    assert "внесите заявку из импорта ещё раз" in note.message
    row, card = _card_and_row(api, result["id"])
    assert (row["crm_wait"], card["crm_wait"]) == ("conflict", "conflict")
    # повтор того же ответа не задваивает уведомление
    partner_client.apply_client_resolved(
        {"erp_company_id": client_company.pk, "status": "conflict", "crm_client_id": 77, "actor": {"type": "system"}}
    )
    assert Notification.objects.filter(user=admin, event_code="partner.crm_request_conflict").count() == 1


def test_rejection_of_the_answer_by_erp_is_a_conflict_for_the_author_too(api, admin, client_company, company_factory):
    from integration.models import CrmClientMapping
    from integration.services import partner_client

    from notifications.models import Notification

    CrmClientMapping.objects.create(crm_client_id=77, company=company_factory(name="Другая", inn="555000111"))
    make_draft(ROWS, header(client_company.pk))
    choose(api, client_company)
    result = api.post(url("apply/")).json()["result"]["request"]
    bus_support.reset()

    outcome = partner_client.apply_client_resolved(
        {"erp_company_id": client_company.pk, "status": "linked", "crm_client_id": 77, "actor": {"type": "system"}}
    )

    assert outcome.applied
    assert bus_support.only("partner.client_rejected")["data"]["reason"] == "client_mapped_to_other_company"
    assert Notification.objects.filter(user=admin, event_code="partner.crm_request_conflict").count() == 1
    row, _ = _card_and_row(api, result["id"])
    assert row["crm_wait"] == "conflict"


def test_next_import_request_after_a_conflict_asks_crm_again_not_a_false_promise(api, admin, client_company):
    """Конфликт обычной компании: «запросили, уйдёт само» было бы ложью — новая заявка спрашивает CRM заново (ИНН могли
    исправить), и ответ выпускает обе заявки."""
    from integration.models import PartnerCrmLink
    from integration.services import partner_client

    from notifications.models import Notification

    first = _apply_one(api, client_company)
    partner_client.apply_client_resolved(
        {"erp_company_id": client_company.pk, "status": "conflict", "crm_client_id": 77, "actor": {"type": "system"}}
    )
    bus_support.reset()

    second = _apply_one(api, client_company)

    assert bus_support.only("partner.client_requested")["data"]["reason"] == "request"
    assert PartnerCrmLink.objects.get(company=client_company).status == "requested"
    note = Notification.objects.filter(user=admin, event_code=request_apply.UNROUTED_NOTIFY_EVENT).latest("id")
    assert "запросили" in note.message
    partner_client.apply_client_resolved(
        {"erp_company_id": client_company.pk, "status": "linked", "crm_client_id": 78, "actor": {"type": "system"}}
    )
    released = bus_support.published("request.created")
    assert sorted(e["data"]["payload"]["erp_request_id"] for e in released) == sorted([first["id"], second["id"]])


def test_held_link_is_not_reported_as_requested_and_sends_nothing(api, admin, client_company):
    from integration.models import PartnerCrmLink, PartnerCrmStatus

    from notifications.models import Notification

    PartnerCrmLink.objects.create(company=client_company, status=PartnerCrmStatus.HELD, crm_client_id=5)
    bus_support.reset()

    result = _apply_one(api, client_company)

    assert "partner.client_requested" not in bus_support.types()
    note = Notification.objects.get(user=admin, event_code=request_apply.UNROUTED_NOTIFY_EVENT)
    assert "запросили" not in note.message
    assert "Пригласить ещё раз" in note.message
    row, card = _card_and_row(api, result["id"])
    assert (row["crm_wait"], card["crm_wait"]) == ("held", "held")


def test_waiting_for_resolution_has_no_crm_wait(api, client_company):
    """Клиент CRM есть, резолюции ждёт письмо директору: признак ожидания CRM не ставится."""
    from integration.models import CrmClientMapping, DeferredRequestEvent

    CrmClientMapping.objects.create(crm_client_id=77, company=client_company)
    make_draft(ROWS, header(client_company.pk))
    choose(api, client_company)
    result = api.post(url("apply/")).json()["result"]["request"]

    assert not DeferredRequestEvent.objects.filter(deal_id=result["id"]).exists()
    row, card = _card_and_row(api, result["id"])
    assert (row["crm_wait"], card["crm_wait"]) == (None, None)


def test_company_without_crm_client_but_no_resolution_needed_starts_the_calculation_and_stays_quiet(
    api, admin, client_company, settings
):
    from integration.models import CrmUserMapping
    from parties.models import CompanySettings

    from accounts.models import Company
    from accounts.testing import make_own_company
    from crm.models import CalcTask, DealStage
    from notifications.models import Notification

    own = Company.objects.create(name="Своя", inn="500000009")
    make_own_company(own)
    settings.OWN_COMPANY_ID = own.pk
    CompanySettings.objects.update_or_create(company=own, defaults={"request_resolution": "never"})
    _admin_of(admin, own)
    DealStage.objects.get_or_create(code="CALCULATING", defaults={"name": "Расчёт"})
    CrmUserMapping.objects.create(crm_user_id=101, user=admin)
    make_draft(ROWS, header(client_company.pk))
    choose(api, client_company)

    result = api.post(url("apply/")).json()["result"]["request"]

    assert CalcTask.objects.filter(deal_id=result["id"]).exists()
    assert not Notification.objects.filter(event_code=request_apply.UNROUTED_NOTIFY_EVENT).exists()


def test_proposed_rows_not_yet_accepted_close_the_apply_until_the_person_accepts_them(api, client_company):
    make_draft(ROWS, header(client_company.pk))
    choose(api, client_company)
    second = ImportDraftRow.objects.get(draft__import_id=IMPORT_ID, position=2)
    second.data = {**second.data, "origin": "proposed"}
    second.save()

    body = api.get(url("review/")).json()
    refused = api.post(url("apply/"))

    assert body["can_apply"] is False and body["counts"]["proposed"] == 1
    assert refused.status_code == 422 and refused.json()["detail"] == "proposals_unaccepted"
    assert Deal.objects.count() == 0

    api.post(url("accept/"), {"row_ids": None}, format="json")

    assert api.get(url("review/")).json()["can_apply"] is True
    assert api.post(url("apply/")).status_code == 200
    assert PortalRequestLine.objects.count() == 2


def test_applied_event_names_the_draft_author_not_the_one_who_applies_it(api, client_company):
    """EDS принимает итог только от автора импорта; черновик автора 5 применяет администратор без привязки к CRM."""
    make_draft(ROWS, header(client_company.pk))
    choose(api, client_company)
    bus_support.reset()

    assert api.post(url("apply/")).status_code == 200

    events = [e for e in bus_support.published() if e["type"] == "uz.railtech.erp.import.applied.v1"]
    assert [e["data"]["author_ref"] for e in events] == [5]


def applied_contact(api, company):
    result = api.post(url("apply/")).json()["result"]
    return Deal.objects.get(pk=result["request"]["id"]).contact_id, result


def test_known_person_is_matched_by_the_single_email_not_duplicated(api, client_company):
    existing = Contact.objects.create(company=client_company, name="Петров И.", email="IVAN@rails.example")
    make_draft(ONE_ROW, header(client_company.pk))
    choose(api, client_company)

    contact_id, result = applied_contact(api, client_company)

    assert contact_id == existing.pk and result["contact_created"] is False
    assert Contact.objects.filter(company=client_company).count() == 1


def test_known_person_is_matched_by_phone_when_the_name_is_written_differently(api, client_company):
    existing = Contact.objects.create(company=client_company, name="Петров И.", phone="90 111-22-33")
    # два адреса в письме — почту человека назвать нельзя, остаётся телефон из подписи
    make_draft(ONE_ROW, header(client_company.pk, emails=("a@rails.example", "b@rails.example")))
    choose(api, client_company)

    contact_id, result = applied_contact(api, client_company)

    assert contact_id == existing.pk and result["contact_created"] is False
    assert Contact.objects.filter(company=client_company).count() == 1


def test_a_namesake_with_other_channels_is_a_different_person_and_only_a_hint(api, client_company):
    namesake = Contact.objects.create(company=client_company, name="иван петров", email="other@rails.example")
    make_draft(ONE_ROW, header(client_company.pk))
    choose(api, client_company)

    request = api.get(url("review/")).json()["request"]
    assert request["contact"]["source"] == "from_letter" and request["contact_hint"]["id"] == namesake.pk

    contact_id, result = applied_contact(api, client_company)

    assert contact_id != namesake.pk and result["contact_created"] is True
    assert Contact.objects.filter(company=client_company).count() == 2


def test_two_addresses_and_no_phone_never_create_a_contact_without_a_channel(api, client_company):
    make_draft(
        ONE_ROW,
        header(
            client_company.pk,
            emails=("a@rails.example", "b@rails.example"),
            extra={"contact_phone": {"value": "", "origin": "document"}},
        ),
    )
    choose(api, client_company)

    contact_id, result = applied_contact(api, client_company)

    assert contact_id is None and result["contact_created"] is False
    assert not Contact.objects.filter(company=client_company).exists()


def test_contact_must_belong_to_the_chosen_company(api, client_company, company_factory):
    stranger = Contact.objects.create(company=company_factory(name="Другая", inn="987654321"), name="Чужой")
    make_draft(ROWS, header(client_company.pk))

    response = api.put(url("header/"), {"company_id": client_company.pk, "contact_id": stranger.pk}, format="json")

    assert response.status_code == 404 and response.json()["detail"] == "contact_not_found"


def test_applied_request_import_cannot_be_cancelled(api, client_company):
    make_draft(ONE_ROW, header(client_company.pk))
    choose(api, client_company)
    api.post(url("apply/"))

    response = api.post(url("cancel/"))

    assert response.status_code == 409 and response.json()["detail"] == "cancel_not_supported"
    assert Deal.objects.count() == 1
    assert review.load(IMPORT_ID).state == ImportDraft.STATE_APPLIED


def test_request_apply_needs_no_supplier_and_the_read_only_header_names_the_client(api, client_company):
    """Прайсу нужен поставщик, заявке — нет (`SUPPLIER_REQUIRED` — только путь прайса); выбранный клиент приходит
    ссылкой с названием, как поставщик, — окно только для просмотра показывает его и после перезагрузки."""
    draft = make_draft(ONE_ROW, header(client_company.pk))
    assert not (draft.header or {}).get("supplier_company_id")
    choose(api, client_company)

    response = api.post(url("apply/"))

    assert response.status_code == 200, response.content
    assert response.json()["state"] == ImportDraft.STATE_APPLIED
    body = api.get(url("review/")).json()
    assert body["header"]["company_id"] == client_company.pk and body["header"]["company_name"] == "Рельсы Тест"
    assert body["request"]["company"]["name"] == "Рельсы Тест"

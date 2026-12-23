"""Правка контакта сотрудником из CRM (PTY-16, срез 3): только изменённые поля, пометка правки человеком, гашение
того, что ушло на прежний адрес."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from django.core import mail
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from integration.models import CrmContactMapping, IntegrationIdempotencyKey
from integration.services import crm_projections as projections
from integration.tests.test_crm_projections import contact_data, deleted_data
from integration.tests.world import make_company
from parties.models import Company, Contact
from parties.persons import PERSON_UPSERTED
from portal.models import MagicLinkToken, PortalSession
from portal.services.magic_link import request_magic_link
from portal.tests.conftest import make_portal_session
from rest_framework.test import APIClient
from rt_bus.django.models import Outbox

pytestmark = pytest.mark.django_db

TOKEN = "integration-test-token-" + "x" * 20


@pytest.fixture
def client(settings):
    settings.SERVICE_TOKEN_CRM_TO_ERP = [TOKEN]
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {TOKEN}")
    return api


@pytest.fixture
def company():
    return Company.objects.create(name="Правка Тест", inn="771100229")


def put(client, company, crm_contact_id, body, key=None):
    return client.put(
        f"/api/integration/v1/companies/{company.pk}/contacts/{crm_contact_id}",
        body,
        format="json",
        HTTP_IDEMPOTENCY_KEY=key or str(uuid.uuid4()),
    )


def mapped(company, crm_contact_id=900, **fields):
    fields.setdefault("name", "Анна")
    contact = Contact.objects.create(company=company, **fields)
    CrmContactMapping.objects.create(crm_contact_id=crm_contact_id, contact=contact)
    return contact


def published() -> list[dict]:
    return [row.envelope for row in Outbox.objects.filter(type=PERSON_UPSERTED).order_by("created_at", "id")]


def last_links():
    return published()[-1]["data"]["links"]


def test_only_the_changed_fields_move_and_they_are_marked_as_edited_by_a_person(client, company):
    contact = mapped(company, name="Имя из ERP", email="anna@example.test", position="Закупки")

    response = put(client, company, 900, {"name": "Имя из CRM", "changes": {"position": "Директор"}})

    assert response.status_code == 200, response.content
    contact.refresh_from_db()
    assert (contact.name, contact.email, contact.position) == ("Имя из ERP", "anna@example.test", "Директор")
    assert last_links()[0]["edited"] == ["position"]


def test_clearing_is_an_edit_and_a_snapshot_of_the_machine_is_not_marked(client, company):
    contact = mapped(company, phone="+998901234567")
    put(client, company, 900, {"name": "Анна", "changes": {"phone": ""}})
    contact.refresh_from_db()
    assert contact.phone == "" and last_links()[0]["edited"] == ["phone"]

    contact.position = "Без автора"  # правка без названного человека (правило системы)
    contact.save()
    assert "edited" not in last_links()[0]


def test_an_unmapped_contact_with_the_same_email_is_taken_else_one_is_created(client, company):
    bare = Contact.objects.create(company=company, name="Борис", email="boris@example.test")

    assert put(client, company, 901, {"name": "Борис", "changes": {"email": "boris@example.test"}}).status_code == 200
    assert CrmContactMapping.objects.get(crm_contact_id=901).contact_id == bare.pk

    assert put(client, company, 902, {"name": "Вера", "changes": {"position": "Юрист"}}).status_code == 200
    created = CrmContactMapping.objects.get(crm_contact_id=902).contact
    assert (created.name, created.position, created.can_act) == ("Вера", "Юрист", False)
    assert last_links()[0]["crm_contact_id"] == 902


def test_a_busy_address_is_refused_and_nothing_changes(client, company):
    mapped(company, 900, email="anna@example.test")
    Contact.objects.create(company=company, name="Борис", email="boris@example.test")

    response = put(client, company, 900, {"name": "Анна", "changes": {"email": "boris@example.test"}})

    assert (response.status_code, response.json()["detail"]) == (409, "CONTACT_EXISTS")
    assert CrmContactMapping.objects.get(crm_contact_id=900).contact.email == "anna@example.test"


def test_after_the_email_changed_nothing_goes_to_and_nothing_works_from_the_old_address(
    client, company, django_capture_on_commit_callbacks
):
    contact = mapped(company, email="old@example.test")
    live = MagicLinkToken.objects.create(
        contact=contact,
        token_hash="a" * 64,
        purpose=MagicLinkToken.PURPOSE_INVITE,
        expires_at=timezone.now() + timedelta(hours=1),
    )

    put(client, company, 900, {"name": "Анна", "changes": {"email": "new@example.test"}})

    live.refresh_from_db()
    assert live.used_at is not None
    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        request_magic_link("old@example.test")
    assert not [m for m in mail.outbox if "old@example.test" in m.to]


def test_the_same_key_gives_the_same_answer_once(client, company):
    mapped(company)
    key = str(uuid.uuid4())
    body = {"name": "Анна", "changes": {"position": "Директор"}}
    first = put(client, company, 900, body, key)
    events = len(published())

    assert put(client, company, 900, body, key).json() == first.json()
    assert len(published()) == events


def test_an_erased_field_does_not_come_back_with_a_late_snapshot(client):
    """Стёр → поздний снимок прежних значений → событие самой правки (вторая половина — в тестах CRM)."""
    company = make_company(name="Правка Снимок", crm_client_id=42, inn="771100230")
    before = timezone.now() - timedelta(minutes=5)
    values = {"full_name": "Анна", "email": "old@example.test", "phone_e164": "+998901234567"}
    contact = mapped(company, 58, email=values["email"], phone=values["phone_e164"])

    assert put(client, company, 58, {"name": "Анна", "changes": {"email": ""}}).status_code == 200
    late = projections.apply_contact_snapshot(contact_data(at=before, **values))

    contact.refresh_from_db()
    assert late.status == projections.SKIPPED_STALE and contact.email == ""
    assert last_links()[0]["edited"] == ["email"] and not last_links()[0]["email"]

    after = timezone.now() + timedelta(seconds=1)
    own = projections.apply_contact_snapshot(contact_data(at=after, **{**values, "email": None}))
    contact.refresh_from_db()
    assert own.applied and (contact.email, contact.phone) == ("", values["phone_e164"])


def test_a_contact_of_another_company_is_refused_and_untouched(client, company):
    other = Company.objects.create(name="Чужая", inn="771100231")
    contact = mapped(other, 900, position="Закупки")

    response = put(client, company, 900, {"name": "Анна", "changes": {"position": "Директор"}})

    assert (response.status_code, response.json()["detail"]) == (409, "CONTACT_IN_OTHER_COMPANY")
    contact.refresh_from_db()
    assert contact.position == "Закупки" and contact.company_id == other.pk
    assert not Contact.objects.filter(company=company).exists()


def test_an_unmapped_contact_is_found_by_the_previous_address(client, company):
    old = Contact.objects.create(company=company, name="Борис", email="old@example.test")
    live = MagicLinkToken.objects.create(
        contact=old,
        token_hash="b" * 64,
        purpose=MagicLinkToken.PURPOSE_INVITE,
        expires_at=timezone.now() + timedelta(hours=1),
    )

    body = {"name": "Борис", "previous_email": "Old@example.test", "changes": {"email": "new@example.test"}}
    assert put(client, company, 901, body).status_code == 200

    assert [(c.pk, c.email) for c in Contact.objects.filter(company=company)] == [(old.pk, "new@example.test")]
    live.refresh_from_db()
    assert live.used_at is not None


def test_the_first_mapping_sends_a_newer_snapshot_that_keeps_the_marks(client, company):
    put(client, company, 902, {"name": "Вера", "changes": {"position": "Юрист", "email": "v@example.test"}})

    moments = [envelope["data"]["person"]["updated_at"] for envelope in published()]
    assert len(moments) > 1 and moments[-1] > max(moments[:-1])
    assert last_links()[0]["edited"] == ["email", "position"]


def test_a_new_address_ends_cabinet_sessions_and_acceptance_codes(client, company):
    from integration.tests.world import add_quote, make_deal
    from sales.models.acceptance import QuoteAcceptanceCode

    from crm.constants import QuoteStatusCode

    buyer = make_company(name="Коды", crm_client_id=43, inn="771100232")
    contact = mapped(buyer, 903, email="old@example.test")
    make_portal_session(contact, buyer, "email")
    quote = add_quote(make_deal(buyer), 1, QuoteStatusCode.APPROVED, "1000")
    code = {"quote": quote, "contact": contact, "email": contact.email, "expires_at": timezone.now() + timedelta(1)}
    used = QuoteAcceptanceCode.objects.create(code_hash="d" * 64, consumed_at=timezone.now(), **code)
    live = QuoteAcceptanceCode.objects.create(code_hash="e" * 64, **code)

    put(client, buyer, 903, {"name": "Анна", "changes": {"position": "Директор"}})
    assert PortalSession.objects.filter(contact=contact).exists(), "без смены адреса сессия остаётся"
    put(client, buyer, 903, {"name": "Анна", "changes": {"email": "new@example.test"}})

    assert not PortalSession.objects.filter(contact=contact).exists()
    assert list(QuoteAcceptanceCode.objects.filter(pk__in=[used.pk, live.pk])) == [used]


def test_the_stored_answer_carries_no_personal_data(client, company):
    contact = mapped(company, email="anna@example.test", phone="+998901234567")

    put(client, company, 900, {"name": "Анна", "changes": {"position": "Директор"}})

    assert [key.response_body for key in IntegrationIdempotencyKey.objects.all()] == [{"erp_contact_id": contact.pk}]


def test_the_links_of_a_company_are_read_in_a_constant_number_of_queries(client, company):
    def queries() -> int:
        with CaptureQueriesContext(connection) as seen:
            assert client.get(f"/api/integration/v1/companies/{company.pk}/contacts").status_code == 200
        return len(seen)

    mapped(company, 900)
    one = queries()
    for number in range(901, 911):
        mapped(company, number)
    assert queries() == one


def test_the_old_contact_put_only_fills_the_empty(client, company):
    contact = mapped(company, email="anna@example.test")
    body = {
        "crm_contact_id": 900,
        "name": "Другое",
        "email": "other@example.test",
        "phone": "+998901112233",
        "language": "ru",
        "telegram_user_id": None,
        "is_primary": False,
        "preferred_channel": "email",
    }

    assert client.put("/api/integration/v1/contacts/900", body, format="json").status_code == 200

    contact.refresh_from_db()
    assert (contact.name, contact.email, contact.phone) == ("Анна", "anna@example.test", "+998901112233")


def test_an_erasure_never_outweighs_a_deletion_made_before_it(client):
    """CRM прочитала контакт, удалили его там, и только потом до ERP дошло стирание: удаление всё равно применяется."""
    company = make_company(name="Правка Удаление", crm_client_id=44, inn="771100233")
    contact = mapped(company, 59, phone="+998901234567")
    make_portal_session(contact, company, "telegram")
    deleted_at = timezone.now() - timedelta(seconds=30)

    assert put(client, company, 59, {"name": "Анна", "changes": {"phone": ""}}).status_code == 200
    outcome = projections.apply_contact_deleted(
        {**deleted_data(59, 44), "deleted_at": deleted_at.isoformat().replace("+00:00", "Z")}
    )

    contact.refresh_from_db()
    assert outcome.applied and contact.is_archived
    assert not PortalSession.objects.filter(contact=contact).exists()

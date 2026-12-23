"""Правка контакта сотрудником из CRM (PTY-16, срез 3): только изменённые поля, пометка правки человеком, гашение
того, что ушло на прежний адрес."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from django.core import mail
from django.utils import timezone
from parties.models import Company, Contact
from parties.persons import PERSON_UPSERTED
from portal.models import MagicLinkToken
from portal.services.magic_link import request_magic_link
from rest_framework.test import APIClient

from integration.models import CrmContactMapping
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

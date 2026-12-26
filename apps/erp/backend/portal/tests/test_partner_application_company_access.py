"""SEC-ERP-1: access to a company's Cabinet is given by that company, not by a partner application.

A company that already has people is not opened to an applicant: no new contact, no invitation, no changed address.
A new partner company and a matched company without people are onboarded as before.
"""

import datetime

import pytest
from django.core import mail
from parties.models import Company, Contact, PartnerApplication, PartnerApplicationStatus
from portal.tests.conftest import LOCMEM_BACKEND
from portal.tests.test_partner_application_gate import DESK, agreed_app, make_app, post

from catalog.tests.desk_world import build_world

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _locmem_mail(settings):
    settings.EMAIL_BACKEND = LOCMEM_BACKEND
    settings.CABINET_URL = "http://cabinet.localhost"
    mail.outbox.clear()


@pytest.fixture
def supply():
    return build_world()["clients"]["supply"]


@pytest.fixture
def working():
    """A company that already works in the Cabinet: it has an administrator."""
    company = Company.objects.create(name="ООО Действующая", inn="7700000002", is_active=True)
    Contact.objects.create(
        company=company, name="Анна Админова", email="admin@working.example", can_act=True, is_admin=True
    )
    return company


def assert_refused(response, company):
    assert response.status_code == 400, response.content
    assert response.json() == {"detail": "COMPANY_HAS_CABINET", "who_can": [{"name": "Анна Админова"}]}
    assert Contact.objects.filter(company=company).count() == 1
    assert mail.outbox == []


class TestUnrelatedWorkingCompanyIsRefused:
    def test_send_contract(self, supply, working):
        app = make_app()

        assert_refused(post(supply, app, "send-contract", {"company_id": working.pk}), working)

        app.refresh_from_db()
        assert app.company_id is None and app.status == PartnerApplicationStatus.SUBMITTED

    def test_approve(self, supply, working):
        app = make_app(status=PartnerApplicationStatus.CONTRACT_SENT)
        body = {"company_id": working.pk, "contract_number": "D-1", "override_reason": "signed on paper"}

        assert_refused(post(supply, app, "approve", body), working)

        assert PartnerApplication.objects.get(pk=app.pk).company_id is None

    def test_from_archive(self, supply, working):
        app = make_app()
        body = {"company_id": working.pk, "signed_on": str(datetime.date(2026, 1, 15))}

        response = supply.post(f"{DESK}/{app.pk}/from-archive/", body, format="multipart")

        assert_refused(response, working)
        assert PartnerApplication.objects.get(pk=app.pk).status == PartnerApplicationStatus.SUBMITTED


class TestMatchedCompanyWithPeople:
    """The staff member confirms the match: the contract goes on, access stays with the company's administrator."""

    def test_new_address_gets_no_contact_and_no_invitation(self, supply, working):
        app = make_app(inn=working.inn, email="new@applicant.example")

        response = post(supply, app, "send-contract", {"company_id": working.pk})

        assert response.status_code == 200, response.content
        app.refresh_from_db()
        assert app.company_id == working.pk and app.applicant_contact_id is None
        assert Contact.objects.filter(company=working).count() == 1
        assert mail.outbox == []

        approved = post(supply, app, "approve", {"contract_number": "D-1", "override_reason": "signed on paper"})

        assert approved.status_code == 200, approved.content
        assert Contact.objects.filter(company=working).count() == 1
        assert mail.outbox == []

    def test_late_invitation_is_refused(self, supply, working):
        app = make_app(inn=working.inn, email="new@applicant.example")
        assert post(supply, app, "send-contract", {"company_id": working.pk}).status_code == 200

        assert_refused(post(supply, app, "invite", {"email": "new@applicant.example"}), working)

    def test_phone_match_does_not_move_the_address_of_an_existing_person(self, supply, working):
        person = Contact.objects.get(company=working)
        person.phone = "+998901112233"
        person.save(update_fields=["phone"])
        app = make_app(inn=working.inn, email="new@applicant.example", phone="+998901112233")
        assert post(supply, app, "send-contract", {"company_id": working.pk}).status_code == 200
        assert mail.outbox == []

        response = post(supply, app, "invite", {"email": "new@applicant.example"})

        assert_refused(response, working)
        person.refresh_from_db()
        assert person.email == "admin@working.example"

    def test_person_of_the_company_is_invited_as_before(self, supply, working):
        app = make_app(inn=working.inn, email="admin@working.example")

        response = post(supply, app, "send-contract", {"company_id": working.pk})

        assert response.status_code == 200, response.content
        assert [m.to for m in mail.outbox] == [["admin@working.example"]]
        assert Contact.objects.filter(company=working).count() == 1


class TestOnboardingKeepsWorking:
    def test_new_partner_company_gets_its_first_administrator(self, supply):
        app = make_app()

        assert post(supply, app, "send-contract").status_code == 200

        app.refresh_from_db()
        contact = app.applicant_contact
        assert contact.is_admin and contact.can_act and contact.company_id == app.company_id
        assert [m.to for m in mail.outbox] == [["candidate@applicant.example"]]
        assert post(supply, app, "invite", {"email": "other@applicant.example"}).status_code == 200

    def test_matched_company_without_people(self, supply):
        company = Company.objects.create(name="ООО Новая", inn="7700000003", is_active=True)
        app = make_app(inn=company.inn)

        assert post(supply, app, "send-contract", {"company_id": company.pk}).status_code == 200

        contact = Contact.objects.get(company=company)
        assert contact.is_admin and contact.can_act
        assert len(mail.outbox) == 1

    def test_chosen_company_without_people(self, supply):
        company = Company.objects.create(name="ООО Новая", is_active=True)
        app = agreed_app(company)
        app.company = None
        app.save(update_fields=["company"])

        response = post(supply, app, "approve", {"contract_number": "D-1", "company_id": company.pk})

        assert response.status_code == 200, response.content
        assert Contact.objects.get(company=company).is_admin

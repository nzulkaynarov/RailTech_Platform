"""SEC-ERP-1: access to a company's Cabinet is given by that company, not by a partner application.

A company that already has people is not opened to an applicant: no new contact, no invitation, no changed address.
A new partner company and a matched company without people are onboarded as before.
"""

import datetime

import pytest
from django.core import mail
from django.utils import timezone
from documents.models import DocumentTemplate, DocumentTemplateKind, GeneratedDocument, GeneratedDocumentStatus
from integration.services.request_deal import create_request_deal
from integration.services.stages import initial_fsm_stage
from parties.models import Company, CompanyType, Contact, PartnerApplication, PartnerApplicationStatus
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


class TestCardSaysWhoGivesAccess:
    """The send and approve windows promise a letter only when one goes out."""

    def flag(self, supply, app):
        return supply.get(f"{DESK}/{app.pk}/").json()["company_gives_access"]

    def test_matched_company_with_people(self, supply, working):
        app = make_app(inn=working.inn, email="new@applicant.example")

        assert self.flag(supply, app) is True
        assert post(supply, app, "send-contract", {"company_id": working.pk}).status_code == 200
        assert self.flag(supply, app) is True
        assert [item["company_gives_access"] for item in supply.get(f"{DESK}/").json()["items"]] == [True]

    def test_person_of_the_company(self, supply, working):
        assert self.flag(supply, make_app(inn=working.inn, email="admin@working.example")) is False

    def test_new_company(self, supply):
        app = make_app()

        assert self.flag(supply, app) is False
        assert post(supply, app, "send-contract").status_code == 200
        assert self.flag(supply, app) is False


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


class TestSignedInApplicant:
    """An applicant who already signed in is the company's own person."""

    def onboarded(self, supply):
        app = make_app()
        assert post(supply, app, "send-contract").status_code == 200
        app.refresh_from_db()
        Contact.objects.filter(pk=app.applicant_contact_id).update(last_login_at=timezone.now())
        mail.outbox.clear()
        return app

    def test_address_is_not_changed(self, supply):
        app = self.onboarded(supply)

        response = post(supply, app, "invite", {"email": "other@applicant.example"})

        assert response.status_code == 400, response.content
        assert response.json()["detail"] == "COMPANY_HAS_CABINET"
        assert Contact.objects.get(pk=app.applicant_contact_id).email == "candidate@applicant.example"
        assert mail.outbox == []

    def test_same_address_is_invited_again(self, supply):
        app = self.onboarded(supply)

        assert post(supply, app, "invite", {"email": "candidate@applicant.example"}).status_code == 200
        assert [m.to for m in mail.outbox] == [["candidate@applicant.example"]]


def client_with_history(history, inn="7700000004"):
    """A client company with records of its own and nobody who works in it."""
    company = Company.objects.create(name="ООО С историей", inn=inn, is_active=True)
    deal = create_request_deal(
        company=company, summary="Прежняя заявка", contact=None, manager=None, stage=initial_fsm_stage()
    )
    if history == "document":
        status, _ = GeneratedDocumentStatus.objects.get_or_create(code="DRAFT", defaults={"name": "Черновик"})
        kind, _ = DocumentTemplateKind.objects.get_or_create(code="contract", defaults={"name": "Договор"})
        template = DocumentTemplate.objects.create(name="Договор", kind=kind)
        GeneratedDocument.objects.create(company=company, template=template, status=status, number="D-OLD-1")
        deal.delete()
    elif history == "archived_person":
        Contact.objects.create(
            company=company,
            name="Бывший",
            email="former@working.example",
            is_admin=True,
            archived_at=timezone.now(),
        )
    return company


def assert_needs_card(response, company, people=0):
    assert response.status_code == 400, response.content
    assert response.json() == {"detail": "COMPANY_ACCESS_BY_CARD"}
    assert Contact.objects.filter(company=company).count() == people
    assert mail.outbox == []


class TestWorkingCompanyWithNobody:
    @pytest.mark.parametrize(("history", "people"), [("request", 0), ("document", 0), ("archived_person", 1)])
    def test_chosen_company_is_not_opened(self, supply, history, people):
        company = client_with_history(history)

        response = post(supply, make_app(), "send-contract", {"company_id": company.pk})

        assert_needs_card(response, company, people)

    def test_matched_company_is_not_opened(self, supply):
        company = client_with_history("request")
        app = make_app(inn=company.inn)

        assert_needs_card(post(supply, app, "send-contract", {"company_id": company.pk}), company)

        app.refresh_from_db()
        assert app.company_id is None

    def test_approve(self, supply):
        company = client_with_history("request")
        app = make_app(status=PartnerApplicationStatus.CONTRACT_SENT)
        body = {"company_id": company.pk, "contract_number": "D-1", "override_reason": "signed on paper"}

        assert_needs_card(post(supply, app, "approve", body), company)

    def test_nobody_who_can_sign_in_is_not_named(self, supply):
        company = Company.objects.create(name="ООО Без входа", is_active=True)
        Contact.objects.create(company=company, name="Только телефон", phone="+998900000000", is_admin=True)

        response = post(supply, make_app(), "send-contract", {"company_id": company.pk})

        assert_needs_card(response, company, people=1)

    def test_client_without_records_is_onboarded(self, supply):
        company = Company.objects.create(name="ООО Новый клиент", is_active=True)
        client_type, _ = CompanyType.objects.get_or_create(code="CLIENT", defaults={"name": "Клиент"})
        company.types.add(client_type)

        assert post(supply, make_app(), "send-contract", {"company_id": company.pk}).status_code == 200
        assert Contact.objects.get(company=company).is_admin

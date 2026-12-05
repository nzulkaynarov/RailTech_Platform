# flake8: noqa: F811
"""ПАРТНЁР-ЗАМЕЧАНИЯ: замечания партнёра к договору и его новый счёт сотрудник вносит «со слов» (письмо, звонок, бумага).

Защиты, без которых тесты краснеют (мутационная проверка в PR): проверка атрибуции (`on_behalf.clean`), статус
«договор у кандидата», очистка признака при замечаниях из Кабинета, подтверждение счёта бухгалтером (счёт не действует
до решения) и один активный запрос на компанию.
"""

import datetime

import pytest
from django.utils import timezone
from integration.models import CrmClientMapping
from parties.models import Company, CompanyBankAccount, Contact
from portal.models import BankDetailsChangeRequest, PortalNotice
from portal.tests.test_bank_change import NEW_ACC, NEWER_ACC
from portal.tests.test_partner_contract_pd1 import (  # noqa: F401
    DESK,
    PORTAL,
    _locmem_mail,
    director,
    make_app,
    post,
    session_client,
    set_default,
    supply,
    template,
    upload,
    world,
)

from accounts.services.bank_accounts import set_uzs_account
from notifications.models import Notification

pytestmark = pytest.mark.django_db

ORGS = "/api/v1/parties/organizations"
CHANGES = "/api/v1/finance/bank-changes"
DOCX = b"PK\x03\x04" + b"\x00" * 64


def yesterday() -> str:
    return (timezone.localdate() - datetime.timedelta(days=1)).isoformat()


def who(**patch) -> dict:
    """Атрибуция записи «со слов»: считается в теле теста — часы при сборе тестов не читаем."""
    return {"source": "email", "person": "Ли Вэй", "occurred_on": yesterday(), **patch}


def _sent(world, supply):
    set_default(world, template(world))
    app = make_app()
    post(supply, app, "prepare-contract", {"language": "ru"})
    assert post(supply, app, "send-contract").status_code == 200
    app.refresh_from_db()
    return app


class TestRemarksByStaff:
    def test_staff_records_remarks_with_source_and_the_responsible_are_told(self, world, supply):
        app = _sent(world, supply)

        response = post(supply, app, "remarks", {**who(), "notes": "Срок оплаты 60 дней"})

        assert response.status_code == 200, response.content
        card = response.json()
        assert card["candidate_returned_at"] is not None
        assert card["remarks_by_staff"]["source"] == "email"
        assert card["remarks_by_staff"]["person"] == "Ли Вэй"
        assert card["remarks_by_staff"]["occurred_on"] == yesterday()
        assert card["remarks_by_staff"]["recorded_by"]
        app.refresh_from_db()
        assert app.candidate_notes == "Срок оплаты 60 дней" and app.status == "contract_sent"
        note = Notification.objects.get(event_code="partner_contract.remarks", user=world["users"]["director"])
        assert "записал сотрудник" in note.message and "Ли Вэй" in note.message

    def test_own_edition_file_goes_to_our_approval(self, world, supply):
        app = _sent(world, supply)
        docx = upload("his.docx", DOCX, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")

        response = post(supply, app, "remarks", {**who(), "notes": "Наша редакция", "file": docx}, format="multipart")

        assert response.status_code == 200, response.content
        app.refresh_from_db()
        assert app.contract_approval == "requested" and app.candidate_file
        assert response.json()["remarks_by_staff"]["source"] == "email"

    @pytest.mark.parametrize(
        "patch",
        [
            {"source": "cabinet"},
            {"source": ""},
            {"person": "  "},
            {"occurred_on": "tomorrow"},
        ],
    )
    def test_attribution_is_required(self, world, supply, patch):
        app = _sent(world, supply)
        if patch.get("occurred_on") == "tomorrow":
            patch = {"occurred_on": (timezone.localdate() + datetime.timedelta(days=1)).isoformat()}

        response = post(supply, app, "remarks", {**who(), "notes": "Правки", **patch})

        assert response.status_code in (400, 422)
        app.refresh_from_db()
        assert app.candidate_returned_at is None and app.remarks_source == ""

    def test_nothing_to_record_without_notes_and_file(self, world, supply):
        app = _sent(world, supply)

        response = post(supply, app, "remarks", {**who(), "notes": ""})

        assert response.status_code == 400 and response.json()["detail"] == "RETURN_NOTE_REQUIRED"

    def test_only_while_the_contract_is_with_the_candidate(self, world, supply):
        app = make_app()  # заявка ещё не отправлена

        response = post(supply, app, "remarks", {**who(), "notes": "Правки"})

        assert response.status_code == 409 and response.json()["detail"] == "NOT_IN_CONTRACT_SENT_STATUS"

    def test_his_earlier_edition_waiting_for_us_blocks_a_second_record(self, world, supply):
        app = _sent(world, supply)
        docx = upload("his.docx", DOCX, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        assert (
            post(supply, app, "remarks", {**who(), "notes": "A", "file": docx}, format="multipart").status_code == 200
        )

        response = post(supply, app, "remarks", {**who(), "notes": "B"})

        assert response.status_code == 409 and response.json()["detail"] == "AWAITING_OUR_APPROVAL"

    def test_staff_without_supply_right_cannot_record(self, world, supply):
        app = _sent(world, supply)

        response = post(world["clients"]["accountant"], app, "remarks", {**who(), "notes": "Правки"})

        assert response.status_code == 403
        app.refresh_from_db()
        assert app.candidate_returned_at is None

    def test_remarks_from_the_cabinet_clear_the_staff_mark(self, world, supply):
        app = _sent(world, supply)
        assert post(supply, app, "remarks", {**who(), "notes": "Со слов"}).status_code == 200
        candidate = session_client(app.applicant_contact, app.company)

        assert candidate.post(f"{PORTAL}/return", {"notes": "Сам написал"}, format="json").status_code == 200

        card = supply.get(f"{DESK}/{app.pk}/").json()
        assert card["remarks_by_staff"] is None and card["candidate_returned_at"] is not None


class TestRemarksByStaffInPackage:
    """ОСН-1: по умолчанию договор — пакет из нескольких документов; замечание и редакция относятся к названному."""

    def _package(self, world, supply):
        from portal.tests.test_partner_package_osn1 import sent

        app, _candidate = sent(world, supply)
        return app

    def test_own_edition_is_attached_to_the_named_document_of_the_package(self, world, supply):
        app = self._package(world, supply)
        nda = app.package_documents.get(base_role="nda")
        docx = upload("his.docx", DOCX, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")

        response = post(
            supply,
            app,
            "remarks",
            {**who(), "notes": "Наша редакция NDA", "document": str(nda.pk), "file": docx},
            format="multipart",
        )

        assert response.status_code == 200, response.content
        nda.refresh_from_db()
        app.refresh_from_db()
        assert nda.candidate_file and nda.candidate_remark == "Наша редакция NDA"
        assert not app.package_documents.get(base_role="partnership").candidate_remark
        assert app.contract_approval == "requested"

    def test_remark_without_a_named_document_is_refused_and_nothing_is_bound_to_the_first(self, world, supply):
        app = self._package(world, supply)

        response = post(supply, app, "remarks", {**who(), "notes": "Срок 60 дней"})

        assert response.status_code == 400 and response.json()["detail"] == "RETURN_DOCUMENT_REQUIRED"
        app.refresh_from_db()
        assert app.candidate_returned_at is None
        assert not any(r.candidate_remark for r in app.package_documents.all())


@pytest.fixture
def partner(world):
    company = Company.objects.create(name="Партнёр без кабинета", inn="300000555")
    CrmClientMapping.objects.create(company=company, crm_client_id=77)
    set_uzs_account(company, "20208000123456789001", "00440", bank_name="АКИБ Ипотека Банк")
    return company


def _on_behalf(client, company, account=NEW_ACC, **extra):
    return client.post(f"{ORGS}/{company.pk}/bank-account-on-behalf/", {**who(), **account, **extra}, format="json")


class TestBankAccountByStaff:
    def test_account_waits_for_the_accountant_and_is_not_in_force_before(self, world, supply, partner):
        before = list(CompanyBankAccount.objects.filter(company=partner).values_list("account", flat=True))

        response = _on_behalf(supply, partner, comment="Прислали письмом")

        assert response.status_code == 201, response.content
        row = response.json()
        assert row["status"] == "pending" and row["on_behalf"]["source"] == "email"
        assert row["on_behalf"]["person"] == "Ли Вэй" and row["on_behalf"]["comment"] == "Прислали письмом"
        assert list(CompanyBankAccount.objects.filter(company=partner).values_list("account", flat=True)) == before
        item = BankDetailsChangeRequest.objects.get(company=partner)
        assert item.recorded_by.email == world["users"]["supply"].email and item.requested_by_contact is None
        accountant = world["clients"]["accountant"]
        queue = accountant.get(f"{CHANGES}/?status=pending").json()
        assert queue["pending_count"] == 1 and queue["items"][0]["on_behalf"]["person"] == "Ли Вэй"

        approved = accountant.post(f"{CHANGES}/{item.pk}/approve/")

        assert approved.status_code == 200, approved.content
        assert CompanyBankAccount.objects.get(company=partner, is_default=True).account == NEW_ACC["account"]

    def test_partner_contacts_get_no_notice_and_the_accountant_is_told(
        self, world, supply, partner, django_capture_on_commit_callbacks
    ):
        Contact.objects.create(company=partner, name="Адм", email="a@p.example", is_admin=True, can_act=True)

        with django_capture_on_commit_callbacks(execute=True):
            assert _on_behalf(supply, partner).status_code == 201

        assert not PortalNotice.objects.filter(company=partner).exists()
        assert Notification.objects.filter(event_code="portal.bank_change_requested").exists()

    def test_one_active_request_per_company(self, world, supply, partner):
        assert _on_behalf(supply, partner).status_code == 201

        again = _on_behalf(supply, partner, NEWER_ACC)

        assert again.status_code == 409 and again.json()["detail"] == "BANK_CHANGE_ALREADY_PENDING"
        assert BankDetailsChangeRequest.objects.filter(company=partner).count() == 1

    def test_rejected_by_the_accountant_leaves_the_account_as_it_was(self, world, supply, partner):
        item_id = _on_behalf(supply, partner).json()["id"]

        rejected = world["clients"]["accountant"].post(
            f"{CHANGES}/{item_id}/reject/", {"reason": "Не совпало с письмом"}, format="json"
        )

        assert rejected.status_code == 200
        assert not CompanyBankAccount.objects.filter(company=partner, account=NEW_ACC["account"]).exists()

    def test_wrong_account_is_refused_with_field_errors_and_nothing_is_stored(self, world, supply, partner):
        response = _on_behalf(supply, partner, {**NEW_ACC, "account": "123"})

        assert response.status_code == 400 and "account" in response.json()
        assert not BankDetailsChangeRequest.objects.exists()

    @pytest.mark.parametrize("patch", [{"source": "cabinet"}, {"person": ""}, {"occurred_on": "2999-01-01"}])
    def test_attribution_is_required(self, world, supply, partner, patch):
        response = _on_behalf(supply, partner, **patch)

        assert response.status_code in (400, 422)
        assert not BankDetailsChangeRequest.objects.exists()

    def test_only_supply_may_record_and_an_archived_company_refuses(self, world, supply, partner):
        assert _on_behalf(world["clients"]["accountant"], partner).status_code == 403
        partner.is_active = False
        partner.save()

        response = _on_behalf(supply, partner)

        assert response.status_code == 409 and response.json()["detail"] == "COMPANY_ARCHIVED"

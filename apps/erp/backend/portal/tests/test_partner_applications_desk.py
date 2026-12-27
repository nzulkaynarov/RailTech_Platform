"""Тесты очереди заявок кандидатов в партнёры и договорного шлюза (PART-ONBOARD-2).

`/api/v1/catalog/partner-applications/` и реквизиты договора в `/api/v1/catalog/supplier-access/`.
"""

import pytest
from django.core import mail
from django.utils import timezone
from parties.models import (
    Company,
    CompanyRelationship,
    Contact,
    PartnerApplication,
    PartnerApplicationSource,
    PartnerApplicationStatus,
    PartnerKind,
    RelationshipRole,
    RelationshipStatus,
)
from portal.tests.conftest import LOCMEM_BACKEND
from portal.tests.partner_contract_helpers import prepare, with_scan

from catalog.tests.desk_world import build_world

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _locmem_mail(settings):
    settings.EMAIL_BACKEND = LOCMEM_BACKEND
    settings.CABINET_URL = "http://cabinet.localhost"
    mail.outbox.clear()


@pytest.fixture
def world():
    return build_world()


def _make_app(**kwargs) -> PartnerApplication:
    defaults = {
        "source": PartnerApplicationSource.PUBLIC,
        "company_name": "ООО Завод Металл",
        "inn": "7701234567",
        "contact_name": "Иван Металлов",
        "email": "metal@example.com",
        "phone": "+998901234567",
        "language": "ru",
        "kind": PartnerKind.MANUFACTURER,
        "categories_description": "Рельсы, стрелочные переводы, крепеж",
        "status": PartnerApplicationStatus.SUBMITTED,
    }
    defaults.update(kwargs)
    app = prepare(PartnerApplication.objects.create(**defaults))  # ПД-1: договор подготовлен
    if app.status == PartnerApplicationStatus.CANDIDATE_AGREED:
        with_scan(app)
    return app


class TestPartnerApplicationsRead:
    def test_staff_can_list_and_count_pending(self, world):
        _make_app(status=PartnerApplicationStatus.SUBMITTED)
        _make_app(status=PartnerApplicationStatus.SUBMITTED, company_name="Второй", inn="7709999999")
        _make_app(status=PartnerApplicationStatus.CONTRACT_SENT, company_name="Третий", inn="7708888888")
        _make_app(status=PartnerApplicationStatus.CANDIDATE_AGREED, company_name="Четвёртый", inn="7707777777")

        client = world["clients"]["supply"]
        response = client.get("/api/v1/catalog/partner-applications/")
        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 4
        assert data["pending_count"] == 3

    def test_status_filter(self, world):
        _make_app(status=PartnerApplicationStatus.SUBMITTED)
        _make_app(status=PartnerApplicationStatus.CONTRACT_SENT, company_name="Второй", inn="7709999999")

        client = world["clients"]["manager"]
        response = client.get("/api/v1/catalog/partner-applications/?status=contract_sent")
        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 1
        assert data["items"][0]["status"] == "contract_sent"
        assert data["pending_count"] == 1  # подана — ждёт снабжение; «договор отправлен» ждёт кандидата

    def test_retrieve_detail_with_matching_company(self, world):
        company = world["supplier"]
        app = _make_app(inn=company.inn or "999888777")
        if not company.inn:
            company.inn = "999888777"
            company.save()
            app.inn = "999888777"
            app.save()

        client = world["clients"]["supply"]
        response = client.get(f"/api/v1/catalog/partner-applications/{app.pk}/")
        assert response.status_code == 200
        data = response.json()
        assert data["id"] == app.pk
        assert data["matching_company_id"] == company.pk
        assert data["matching_company_name"] == company.name


class TestPartnerApplicationsAccessControl:
    def test_anonymous_is_401(self):
        from rest_framework.test import APIClient

        assert APIClient().get("/api/v1/catalog/partner-applications/").status_code == 401

    @pytest.mark.parametrize("who", ["manager", "accountant", "viewer"])
    def test_mutations_require_supply_manage(self, world, who):
        app = _make_app()
        client = world["clients"][who]

        for method, suffix, body in (
            ("post", "send-contract/", {"contract_number": "D-1"}),
            ("post", "approve/", {"contract_number": "D-1"}),
            ("post", "reject/", {"rejected_reason": "Не наш профиль"}),
        ):
            resp = getattr(client, method)(
                f"/api/v1/catalog/partner-applications/{app.pk}/{suffix}", body, format="json"
            )
            assert resp.status_code == 403, (who, suffix)


class TestSendContract:
    def test_supply_can_send_contract(self, world):
        app = _make_app(contract_number="DOG-2026-001", contract_date="2026-11-06")  # номер и дата — при подготовке
        client = world["clients"]["supply"]
        resp = client.post(f"/api/v1/catalog/partner-applications/{app.pk}/send-contract/", {}, format="json")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "contract_sent"
        assert data["contract_number"] == "DOG-2026-001"
        assert data["contract_date"] == "2026-11-06"
        assert data["reviewed_by"] is not None
        assert data["has_contract_pdf"] is True
        assert data["contract_draft_sent_at"] is not None

        app.refresh_from_db()
        assert app.status == PartnerApplicationStatus.CONTRACT_SENT
        assert app.contract_number == "DOG-2026-001"
        assert app.contract_file
        assert app.contract_draft_sent_at is not None


class TestRejectApplication:
    def test_reject_requires_reason(self, world):
        app = _make_app()
        client = world["clients"]["supply"]
        resp = client.post(f"/api/v1/catalog/partner-applications/{app.pk}/reject/", {}, format="json")
        assert resp.status_code == 400

    def test_reject_sets_status_and_reason(self, world):
        app = _make_app()
        client = world["clients"]["supply"]
        resp = client.post(
            f"/api/v1/catalog/partner-applications/{app.pk}/reject/",
            {"rejected_reason": "Несоответствие номенклатуры профилю платформы"},
            format="json",
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "rejected"
        assert data["rejected_reason"] == "Несоответствие номенклатуры профилю платформы"

        app.refresh_from_db()
        assert app.status == PartnerApplicationStatus.REJECTED


class TestApproveApplicationClientCabinet:
    def test_approve_client_cabinet_activates_partner_relationship(self, world):
        client_company = Company.objects.create(name="Клиент ООО", inn="1234567890", is_active=True)
        contact = Contact.objects.create(company=client_company, name="Заявитель", email="client@example.com")
        app = _make_app(
            source=PartnerApplicationSource.CLIENT_CABINET,
            company=client_company,
            applicant_contact=contact,
            company_name=client_company.name,
            inn=client_company.inn,
            status=PartnerApplicationStatus.CANDIDATE_AGREED,
            candidate_agreed_at=timezone.now(),
        )

        client = world["clients"]["supply"]
        resp = client.post(
            f"/api/v1/catalog/partner-applications/{app.pk}/approve/",
            {"contract_number": "PRT-CLIENT-01", "contract_date": "2026-11-06"},
            format="json",
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "approved"
        assert data["contract_number"] == "PRT-CLIENT-01"
        assert data["has_contract_pdf"] is True

        app.refresh_from_db()
        assert app.status == PartnerApplicationStatus.APPROVED
        assert app.contract_file

        rel = CompanyRelationship.objects.get(company=client_company, role=RelationshipRole.PARTNER)
        assert rel.status == RelationshipStatus.ACTIVE
        assert rel.contract_number == "PRT-CLIENT-01"
        assert str(rel.contract_date) == "2026-11-06"
        assert "my_products" in rel.modules


class TestApproveApplicationPublic:
    def test_approve_public_creates_company_and_invites_partner(self, world):
        app = _make_app(
            source=PartnerApplicationSource.PUBLIC,
            company_name="Новый Завод Стрелка",
            inn="5001234567",
            contact_name="Петр Стрелочник",
            email="strelka@example.com",
            phone="+998901112233",
            kind=PartnerKind.MANUFACTURER,
            status=PartnerApplicationStatus.CANDIDATE_AGREED,
            candidate_agreed_at=timezone.now(),
        )

        client = world["clients"]["supply"]
        resp = client.post(
            f"/api/v1/catalog/partner-applications/{app.pk}/approve/",
            {"contract_number": "DOG-MANUF-99", "contract_date": "2026-11-06"},
            format="json",
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "approved"
        assert data["has_contract_pdf"] is True

        app.refresh_from_db()
        assert app.status == PartnerApplicationStatus.APPROVED
        assert app.contract_file
        assert app.company is not None
        assert app.company.name == "Новый Завод Стрелка"
        assert app.company.inn == "5001234567"

        # Проверяем созданный контакт и отправку приглашения
        created_contact = Contact.objects.get(company=app.company, email="strelka@example.com")
        assert created_contact.name == "Петр Стрелочник"
        assert len(mail.outbox) == 1
        assert "strelka@example.com" in mail.outbox[0].to

        # Проверяем отношение
        rel = CompanyRelationship.objects.get(company=app.company, role=RelationshipRole.PARTNER)
        assert rel.status == RelationshipStatus.INVITED
        assert rel.contract_number == "DOG-MANUF-99"
        assert str(rel.contract_date) == "2026-11-06"
        assert rel.kind == PartnerKind.MANUFACTURER


class TestSupplierAccessContractFields:
    def test_contract_fields_in_supplier_access(self, world):
        supplier = world["supplier"]
        rel = CompanyRelationship.objects.create(
            company=supplier,
            role=RelationshipRole.PARTNER,
            status=RelationshipStatus.ACTIVE,
            contract_number="SUPP-CT-101",
            contract_date="2026-10-15",
        )

        client = world["clients"]["supply"]
        resp = client.get(f"/api/v1/catalog/supplier-access/{supplier.pk}/")
        assert resp.status_code == 200
        data = resp.json()
        assert data["relationship"]["contract_number"] == "SUPP-CT-101"
        assert data["relationship"]["contract_date"] == "2026-10-15"

        # Проверяем PATCH relationship с обновлением договора
        patch_resp = client.patch(
            f"/api/v1/catalog/supplier-access/{supplier.pk}/relationship/",
            {"contract_number": "SUPP-CT-202", "contract_date": "2026-11-01"},
            format="json",
        )
        assert patch_resp.status_code == 200
        patch_data = patch_resp.json()
        assert patch_data["relationship"]["contract_number"] == "SUPP-CT-202"
        assert patch_data["relationship"]["contract_date"] == "2026-11-01"

        rel.refresh_from_db()
        assert rel.contract_number == "SUPP-CT-202"
        assert str(rel.contract_date) == "2026-11-01"


class TestCreateFromLetter:
    """План 1.9: «Передать в работу» — снабжение заводит заявку кандидата по входящему письму."""

    BODY = {
        "company_name": "ООО Демо Колёса",
        "inn": "301234500",
        "categories_description": "Колёсные пары, буксы",
        "contact_name": "Анвар Колёсов",
        "email": "Wheels@Example.com",
        "source_ref": "ВХ-112/26",
    }

    def test_supply_creates_an_application_without_consent(self, world):
        resp = world["clients"]["supply"].post("/api/v1/catalog/partner-applications/", self.BODY, format="json")
        assert resp.status_code == 201, resp.content
        data = resp.json()
        assert (data["source"], data["source_ref"], data["status"]) == ("letter", "ВХ-112/26", "submitted")
        assert data["email"] == "wheels@example.com"
        app = PartnerApplication.objects.get(pk=data["id"])
        assert app.consent is False and app.kind == "supplier" and app.country.code == "UZ"
        listed = world["clients"]["supply"].get("/api/v1/catalog/partner-applications/").json()
        assert [i["source_ref"] for i in listed["items"]] == ["ВХ-112/26"]

    def test_without_supply_manage_it_is_refused_and_input_is_checked(self, world):
        refused = world["clients"]["manager"].post("/api/v1/catalog/partner-applications/", self.BODY, format="json")
        assert refused.status_code == 403
        bad = world["clients"]["supply"].post(
            "/api/v1/catalog/partner-applications/", {**self.BODY, "email": "нет"}, format="json"
        )
        assert bad.status_code == 400
        assert PartnerApplication.objects.count() == 0


class TestLeadApplicationFullPath:
    """ЛП-1: заявка из карточки лида CRM проходит тот же договорный шлюз, что внешний вход: договор → приглашение
    кандидата по почте → согласие → одобрение."""

    def test_lead_to_send_contract_invites_candidate_then_approve(self, world, settings):
        import uuid

        from rest_framework.test import APIClient

        settings.SERVICE_TOKEN_CRM_TO_ERP = ["lead-path-token"]
        service = APIClient()
        service.credentials(HTTP_AUTHORIZATION="Bearer lead-path-token")
        created = service.post(
            "/api/integration/v1/partner-applications",
            {
                "crm_lead_id": 41,
                "lead_number": "L-0041",
                "company_name": "ООО Лид Партнёр",
                "country": "UZ",
                "inn": "301234599",
                "categories_description": "Крепёж",
                "contact_name": "Олим Лидов",
                "email": "Olim@Partner-Lead.example",
                "phone": "+998901110000",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        )
        assert created.status_code == 201, created.content
        app = PartnerApplication.objects.get(pk=created.json()["erp_application_id"])
        assert (app.source, app.consent) == (PartnerApplicationSource.LEAD, False)

        supply = world["clients"]["supply"]
        listed = supply.get("/api/v1/catalog/partner-applications/").json()["items"][0]
        # перечень `source` в контракте не растёт: лид — «письмо» с признаком, номер лида — в `source_ref`
        assert (listed["source"], listed["from_lead"], listed["source_ref"]) == ("letter", True, "L-0041")
        # ПД-1: без подготовленного договора отправлять нечего
        blocked = supply.post(f"/api/v1/catalog/partner-applications/{app.pk}/send-contract/", {}, format="json")
        assert blocked.json()["detail"] == "CONTRACT_NOT_PREPARED"
        prepare(app)
        app.contract_number, app.contract_date = "DOG-LEAD-1", "2026-11-25"
        app.save()
        sent = supply.post(f"/api/v1/catalog/partner-applications/{app.pk}/send-contract/", {}, format="json")
        assert sent.status_code == 200, sent.content
        app.refresh_from_db()
        # кандидат приглашён по почте и может прочитать договор: контакт заведён, отношение — «приглашён»
        assert app.status == PartnerApplicationStatus.CONTRACT_SENT
        assert app.applicant_contact is not None
        assert app.applicant_contact.email == "olim@partner-lead.example"
        assert [m.to for m in mail.outbox] == [["olim@partner-lead.example"]]
        rel = CompanyRelationship.objects.get(company=app.company, role=RelationshipRole.PARTNER)
        assert rel.status == RelationshipStatus.INVITED

        app.status = PartnerApplicationStatus.CANDIDATE_AGREED
        app.candidate_agreed_at = timezone.now()
        app.save()
        with_scan(app)
        approved = supply.post(
            f"/api/v1/catalog/partner-applications/{app.pk}/approve/",
            {"contract_number": "DOG-LEAD-1", "contract_date": "2026-11-25"},
            format="json",
        )
        assert approved.status_code == 200, approved.content
        app.refresh_from_db()
        assert app.status == PartnerApplicationStatus.APPROVED
        assert app.company.name == "ООО Лид Партнёр"

    def test_empty_email_does_not_match_a_contact_without_email(self, world):
        from portal.desk.service_partner_applications import _applicant_contact

        company = world["supplier"]
        stranger = Contact.objects.create(company=company, name="Без почты", email="")
        app = _make_app(source=PartnerApplicationSource.LEAD, email="", contact_name="Новый")
        contact = _applicant_contact(app, company, world["users"]["supply"] if "users" in world else None)
        # the company has a person of its own: nobody is added and the one without an address is not taken
        assert contact is None
        assert list(Contact.objects.filter(company=company, name__in=["Без почты", "Новый"])) == [stranger]

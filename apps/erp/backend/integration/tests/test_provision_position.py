"""SIGN-POS (программа RESPONSIBLE): должность сотрудника ведёт CRM и приходит провижинингом; документы и письма печатают
её на языке документа по справочнику `StaffPosition`; нет должности — одно имя, слов по умолчанию нет."""

import uuid
from types import SimpleNamespace

import pytest
from rest_framework.test import APIClient

from accounts.models import Company, CompanyType, CustomUser, WorkspaceRole
from accounts.services.staff_position import position_of
from core.models import StaffPosition
from crm.services import request_executor
from crm.services.documents import rt_documents

pytestmark = pytest.mark.django_db

SERVICE_TOKEN = "test-crm-to-erp-token"
EMAIL = "sign-pos@own.test"
UNSIGNED_QUOTE = SimpleNamespace(signatory_name="", signatory_position="")


@pytest.fixture(autouse=True)
def own_company(settings):
    settings.SERVICE_TOKEN_CRM_TO_ERP = [SERVICE_TOKEN]
    WorkspaceRole.objects.get_or_create(code="MEMBER", defaults={"name": "Member", "sort_order": 10})
    company = Company.objects.create(name="Own Co", inn="OWN-SIGNPOS")
    company.types.add(CompanyType.objects.get_or_create(code="SUPPLIER", defaults={"name": "Supplier"})[0])
    settings.OWN_COMPANY_ID = company.pk


@pytest.fixture
def client():
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {SERVICE_TOKEN}")
    return api


@pytest.fixture
def positions():
    StaffPosition.objects.create(
        code="sales_manager", name="Менеджер по продажам", name_uz="Sotuv menejeri", name_en="Sales manager"
    )
    StaffPosition.objects.create(code="only_ru", name="Бухгалтер")


def _provision(client, **extra):
    body = {
        "crm_user_id": 7001,
        "email": EMAIL,
        "name": "Мария Стенд",
        "role": "backoffice",
        "permissions": ["quote.build"],
        **extra,
    }
    response = client.post(
        "/api/integration/v1/users/provision", body, format="json", HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4())
    )
    assert response.status_code in (200, 201), response.content
    return CustomUser.objects.get(email=EMAIL)


@pytest.mark.parametrize(
    ("lang", "expected"),
    [("ru", "Менеджер по продажам"), ("uz", "Sotuv menejeri"), ("en", "Sales manager")],
)
def test_position_is_printed_in_the_language_of_the_document(client, positions, lang, expected):
    user = _provision(client, position_code="sales_manager", position="Менеджер по продажам")
    assert user.position == "Менеджер по продажам"  # копия русского названия
    assert position_of(user, lang) == expected
    assert rt_documents.quote_signer(UNSIGNED_QUOTE, None, lang, executor=user) == (expected, "Мария Стенд")


def test_missing_translation_falls_back_to_russian(client, positions):
    user = _provision(client, position_code="only_ru", position="Бухгалтер")
    assert position_of(user, "uz") == position_of(user, "en") == "Бухгалтер"


def test_no_position_prints_the_name_only_and_no_default_words(client, positions):
    user = _provision(client, position_code=None, position="")
    for lang in ("ru", "uz", "en"):
        assert position_of(user, lang) == ""
        assert rt_documents.quote_signer(UNSIGNED_QUOTE, None, lang, executor=user) == ("", "Мария Стенд")


def test_text_without_a_code_is_printed_as_is(client, positions):
    user = _provision(client, position_code=None, position="Старший специалист")
    assert position_of(user, "en") == "Старший специалист"


def test_letter_signature_uses_the_letter_language(client, positions):
    user = _provision(client, position_code="sales_manager", position="Менеджер по продажам")
    deal = SimpleNamespace(manager=user, assigned_to=None)
    assert request_executor.signature_of(deal, "uz")["executor_position"] == "Sotuv menejeri"
    assert request_executor.signature_of(deal, "en")["executor_position"] == "Sales manager"
    assert request_executor.signature_of(deal)["executor_position"] == "Менеджер по продажам"


def test_old_crm_without_the_fields_keeps_the_previous_position(client, positions):
    _provision(client, position_code="sales_manager", position="Менеджер по продажам")
    user = _provision(client)  # поля не пришли
    assert user.position == "Менеджер по продажам"
    assert position_of(user, "en") == "Sales manager"


def test_position_cleared_in_crm_is_cleared_here(client, positions):
    _provision(client, position_code="sales_manager", position="Менеджер по продажам")
    user = _provision(client, position_code=None, position="")
    assert user.position == "" and position_of(user, "en") == ""


def test_position_of_a_crm_employee_is_not_edited_in_erp(client, positions):
    user = _provision(client, position_code="sales_manager", position="Менеджер по продажам")
    api = APIClient()
    api.force_authenticate(user=user)
    api.patch("/api/v1/accounts/users/update-me/", {"position": "Директор"}, format="json")
    user.refresh_from_db()
    assert user.position == "Менеджер по продажам"


def test_own_erp_user_without_crm_mapping_keeps_the_text(positions):
    user = CustomUser.objects.create_user(email="solo@own.test", username="solo", password="x", position="Директор")
    assert position_of(user, "uz") == "Директор"


def test_superuser_cannot_rewrite_the_position_of_a_crm_employee_through_the_admin_api(client, positions):
    employee = _provision(client, position_code="sales_manager", position="Менеджер по продажам")
    admin = CustomUser.objects.create_superuser(email="root@own.test", username="root", password="x")
    api = APIClient()
    api.force_authenticate(user=admin)
    response = api.patch(f"/api/v1/accounts/users/{employee.pk}/", {"position": "Директор"}, format="json")
    assert response.status_code == 200, response.content
    employee.refresh_from_db()
    assert employee.position == "Менеджер по продажам"
    assert response.data["position"] == "Менеджер по продажам"


def test_people_in_the_access_hint_are_named_by_position_of(client, positions):
    from crm.services import zone_access

    user = _provision(client, position_code="sales_manager", position="Менеджер по продажам")
    assert zone_access.people([user])[0]["position"] == "Менеджер по продажам"

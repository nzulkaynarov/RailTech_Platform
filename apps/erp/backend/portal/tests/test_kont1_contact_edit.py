"""КОНТ-1: правка e-mail, телефона и должности контакта клиента в карточке — право, журнал, занятый адрес, маска, владелец CRM."""

import pytest
from integration.models import CrmClientMapping, CrmContactMapping
from parties.models import Company, CompanyRelationship, CompanyType, Contact

from catalog.tests.desk_world import build_world
from crm.models import ActivityLog

pytestmark = pytest.mark.django_db

PEOPLE = "/api/v1/parties/people/"


@pytest.fixture
def world():
    world = build_world()
    client = Company.objects.create(name="ООО Клиент Юг", inn="300000555")
    client.types.add(CompanyType.objects.get_or_create(code="CLIENT", defaults={"name": "Клиент"})[0])
    world["company"] = client
    world["anvar"] = Contact.objects.create(company=client, name="Анвар Клиентов", position="Инженер")
    world["malika"] = Contact.objects.create(company=client, name="Малика Рахимова", email="malika@south.example.uz")
    partner = Company.objects.create(name="ООО Изготовитель", inn="300000666")
    CompanyRelationship.objects.create(company=partner, role="partner")
    world["partner_person"] = Contact.objects.create(company=partner, name="Бахром Партнёров")
    return world


def patch(world, contact, body, who="supply"):
    return world["clients"][who].patch(f"{PEOPLE}{contact.pk}/", body, format="json")


def test_edit_sets_email_phone_position_and_audits_without_values(world):
    ok = patch(
        world, world["anvar"], {"email": " Anvar@South.Example.uz ", "phone": "+998901112233", "position": "Директор"}
    )
    assert ok.status_code == 200, ok.content
    assert ok.json() == {
        "id": world["anvar"].pk,
        "position": "Директор",
        "is_primary": False,
        "has_email": True,
        "has_phone": True,
    }
    world["anvar"].refresh_from_db()
    assert (world["anvar"].email, world["anvar"].phone, world["anvar"].position) == (
        "anvar@south.example.uz",
        "+998901112233",
        "Директор",
    )
    log = ActivityLog.objects.get(event_code="admin.company.contact_details_changed")
    assert "anvar@south.example.uz" not in str(log.__dict__), "адрес в журнале скрыт"
    patch(world, world["anvar"], {"email": "anvar@south.example.uz"})
    assert (
        ActivityLog.objects.filter(event_code="admin.company.contact_details_changed").count() == 1
    ), "повтор без записи"


def test_permission_is_server_side(world):
    assert patch(world, world["anvar"], {"email": "a@b.example.uz"}, who="manager").status_code == 403
    world["anvar"].refresh_from_db()
    assert world["anvar"].email == ""


def test_used_email_is_refused_truthfully(world):
    refused = patch(world, world["anvar"], {"email": "MALIKA@south.example.uz"})
    assert refused.status_code == 409 and refused.json()["detail"] == "CONTACT_EXISTS"
    world["anvar"].refresh_from_db()
    assert world["anvar"].email == ""
    assert (
        patch(world, world["malika"], {"email": "malika@south.example.uz"}).status_code == 200
    ), "свой же адрес — не занят"


def test_invalid_email_is_refused(world):
    refused = patch(world, world["anvar"], {"email": "not-an-email"})
    assert refused.status_code == 400 and refused.json()["detail"] == "INVALID_EMAIL"


def test_only_client_contacts_are_editable(world):
    assert patch(world, world["partner_person"], {"email": "p@b.example.uz"}).status_code == 404


def test_crm_owned_contact_is_not_written_here(world):
    CrmClientMapping.objects.create(crm_client_id=77, company=world["company"])
    CrmContactMapping.objects.create(crm_contact_id=501, contact=world["anvar"])
    refused = patch(world, world["anvar"], {"email": "a@b.example.uz"})
    assert refused.status_code == 409
    assert refused.json() == {"detail": "CONTACT_OWNED_BY_CRM", "crm_contact_id": 501, "crm_client_id": 77}
    world["anvar"].refresh_from_db()
    assert world["anvar"].email == ""


def _crm_owned(world):
    CrmClientMapping.objects.create(crm_client_id=77, company=world["company"])
    CrmContactMapping.objects.create(crm_contact_id=501, contact=world["anvar"])


def test_crm_owned_contact_gets_the_same_email_checks(world):
    """Проверки идут раньше отказа «ведёт CRM»: CRM не знает ни о Кабинете, ни о других компаниях ERP."""
    _crm_owned(world)
    other = Company.objects.create(name="ООО Соседи", inn="300000888")
    other.types.add(CompanyType.objects.get_or_create(code="CLIENT", defaults={"name": "Клиент"})[0])
    Contact.objects.create(company=other, name="Босс", email="boss@other.example.uz")
    ambiguous = patch(world, world["anvar"], {"email": "Boss@other.example.uz"})
    assert ambiguous.status_code == 409 and ambiguous.json()["detail"] == "CONTACT_EMAIL_AMBIGUOUS"
    taken = patch(world, world["anvar"], {"email": "malika@south.example.uz"})
    assert taken.status_code == 409 and taken.json()["detail"] == "CONTACT_EXISTS"
    bad = patch(world, world["anvar"], {"email": "not-an-email"})
    assert bad.status_code == 400 and bad.json()["detail"] == "INVALID_EMAIL"
    assert patch(world, world["anvar"], {"email": "free@south.example.uz"}).json()["detail"] == "CONTACT_OWNED_BY_CRM"


def test_lists_keep_contacts_masked(world):
    patch(world, world["anvar"], {"email": "anvar@south.example.uz"})
    row = next(r for r in world["clients"]["supply"].get(PEOPLE).json()["results"] if r["id"] == world["anvar"].pk)
    assert row["has_email"] is True and "email" not in row and "phone" not in row


def test_people_label_of_client_only_organization_is_client(world):
    """«Организация» в типах (адресат писем) не делает клиента партнёром: подпись — по ролям компании."""
    world["company"].types.add(
        CompanyType.objects.get_or_create(code="ORGANIZATION", defaults={"name": "Организация"})[0]
    )
    rows = {r["name"]: r for r in world["clients"]["supply"].get(PEOPLE).json()["results"]}
    assert rows["Анвар Клиентов"]["roles"] == ["client"] and rows["Анвар Клиентов"]["kind"] == "client"
    assert rows["Бахром Партнёров"]["roles"] == ["partner"]


def test_primary_mark_is_single_and_audited(world):
    """«Главный» контакт компании один: отметка новому снимает её у прежнего; запись в журнал."""
    world["malika"].is_primary = True
    world["malika"].save(update_fields=["is_primary"])

    ok = patch(world, world["anvar"], {"is_primary": True})

    assert ok.status_code == 200, ok.content
    assert ok.json()["is_primary"] is True
    world["anvar"].refresh_from_db()
    world["malika"].refresh_from_db()
    assert world["anvar"].is_primary is True and world["malika"].is_primary is False
    assert ActivityLog.objects.filter(event_code="admin.company.contact_primary_changed").count() == 1
    again = patch(world, world["anvar"], {"is_primary": True})
    assert again.status_code == 200
    assert (
        ActivityLog.objects.filter(event_code="admin.company.contact_primary_changed").count() == 1
    ), "повтор без записи"

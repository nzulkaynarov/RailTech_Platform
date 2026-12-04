"""FR-11 (пункт 0.11): `/api/v1/parties/people/` — люди клиентов и партнёров для «Органайзер · Люди» Платформы.

Клиенты — книга своей компании (тип CLIENT, связь с клиентом CRM или сделка), партнёры — поставщики и компании с отношением «партнёр»;
своя компания и чужие клиенты не входят. Мир — `catalog.tests.desk_world`.
"""

import pytest
from parties.models import Company, CompanyRelationship, CompanyType, Contact
from parties.people import set_contact_name

from catalog.tests.desk_world import build_world

pytestmark = pytest.mark.django_db

URL = "/api/v1/parties/people/"


@pytest.fixture
def world():
    world = build_world()
    client = Company.objects.create(name="ООО Клиент Юг", inn="300000555")
    client.types.add(CompanyType.objects.get_or_create(code="CLIENT", defaults={"name": "Клиент"})[0])
    Contact.objects.create(company=client, name="Анвар Клиентов", position="Главный инженер")
    Contact.objects.create(company=world["supplier"], name="Дильшод Поставщиков", email="d@north.example.uz")
    partner = Company.objects.create(name="ООО Изготовитель", inn="300000666")
    CompanyRelationship.objects.create(company=partner, role="partner")
    Contact.objects.create(company=partner, name="Бахром Партнёров")
    Contact.objects.create(company=world["own"], name="Свой Сотрудников")
    stranger = Company.objects.create(name="ООО Чужой", inn="300000999")
    Contact.objects.create(company=stranger, name="Чужой Контакт")
    world["client_company"] = client
    return world


def names(body):
    return [row["name"] for row in body["results"]]


def test_clients_and_partners_without_own_and_strangers(world):
    response = world["clients"]["supply"].get(URL)
    assert response.status_code == 200, response.content
    body = response.json()
    assert names(body) == ["Анвар Клиентов", "Бахром Партнёров", "Дильшод Поставщиков"]
    anvar = body["results"][0]
    assert anvar == {
        "id": anvar["id"],
        "name": "Анвар Клиентов",
        "position": "Главный инженер",
        "has_email": False,
        "has_phone": False,
        "is_primary": False,
        "company": {"id": world["client_company"].pk, "name": "ООО Клиент Юг"},
        "kind": "client",
        "roles": ["client"],
        "photo_version": None,
    }
    assert {row["name"]: row["kind"] for row in body["results"]}["Дильшод Поставщиков"] == "partner"


def test_filter_by_kind_and_search(world):
    client = world["clients"]["supply"]
    assert names(client.get(URL, {"kind": "client"}).json()) == ["Анвар Клиентов"]
    assert names(client.get(URL, {"kind": "partner"}).json()) == ["Бахром Партнёров", "Дильшод Поставщиков"]
    assert names(client.get(URL, {"q": "изготовитель"}).json()) == ["Бахром Партнёров"]
    assert names(client.get(URL, {"q": "инженер"}).json()) == ["Анвар Клиентов"]
    # неизвестный вид — как без фильтра
    assert len(client.get(URL, {"kind": "own"}).json()["results"]) == 3


def test_every_staff_role_reads(world):
    for who, client in world["clients"].items():
        assert client.get(URL).status_code == 200, who


def test_anonymous_is_401():
    from rest_framework.test import APIClient

    assert APIClient().get(URL).status_code == 401


def test_contacts_of_one_person_within_the_same_bounds(world):
    client = world["clients"]["supply"]
    people = client.get(URL).json()["results"]
    dilshod = next(row for row in people if row["name"] == "Дильшод Поставщиков")
    assert (dilshod["has_email"], dilshod["has_phone"]) == (True, False)
    assert "email" not in dilshod  # массовой выгрузки контактов нет
    one = client.get(f"{URL}{dilshod['id']}/")
    assert one.status_code == 200
    assert one.json() == {
        "id": dilshod["id"],
        "name": "Дильшод Поставщиков",
        "phone": None,
        "email": "d@north.example.uz",
    }
    stranger = Contact.objects.get(name="Чужой Контакт")
    assert client.get(f"{URL}{stranger.pk}/").status_code == 404


def test_archived_contact_is_not_a_person(world):
    """Контакт, удалённый в CRM, архивируется в ERP (`archive_contact`): в «Люди» его нет — ни в списке, ни по id."""
    from django.utils import timezone

    client = world["clients"]["supply"]
    anvar = Contact.objects.get(name="Анвар Клиентов")
    assert "Анвар Клиентов" in names(client.get(URL).json())
    assert client.get(f"{URL}{anvar.pk}/").status_code == 200

    anvar.archived_at = timezone.now()
    anvar.save(update_fields=["archived_at"])

    assert "Анвар Клиентов" not in names(client.get(URL).json())
    assert "Анвар Клиентов" not in names(client.get(URL, {"q": "Анвар"}).json())
    assert client.get(f"{URL}{anvar.pk}/").status_code == 404
    assert client.get(f"{URL}{anvar.pk}/photo/").status_code == 404


# --- «Ш»: адресат письма из контрагентов — `/api/v1/parties/organizations/` -------------------------------------------

ORGS = "/api/v1/parties/organizations/"


def test_organizations_in_the_same_bounds_with_letter_details(world):
    client = world["clients"]["supply"]
    world["client_company"].email = "office@yug.example.uz"
    world["client_company"].save(update_fields=["email"])
    set_contact_name(world["client_company"], "Анвар Клиентов")
    response = client.get(ORGS)
    assert response.status_code == 200, response.content
    rows = {row["name"]: row for row in response.json()["results"]}
    assert world["own"].name not in rows
    assert "ООО Чужой" not in rows
    assert rows["ООО Клиент Юг"] == {
        "id": world["client_company"].pk,
        "name": "ООО Клиент Юг",
        "inn": "300000555",
        "email": "office@yug.example.uz",
        "contact_person": "Анвар Клиентов",
        "kind": "client",
        "roles": {"client": True, "supplier": False, "manufacturer": False, "partner": False, "organization": False},
        "country": None,
        "crm_client_id": None,
        "logo_version": None,
        "partner_hint": None,
    }
    assert rows["ООО Изготовитель"]["kind"] == "partner"
    assert rows["ООО Изготовитель"]["email"] is None


def test_organizations_search_by_name_and_inn(world):
    client = world["clients"]["supply"]
    by_name = [row["name"] for row in client.get(ORGS, {"q": "изготов"}).json()["results"]]
    assert by_name == ["ООО Изготовитель"]
    by_inn = [row["name"] for row in client.get(ORGS, {"q": "0005"}).json()["results"]]
    assert by_inn == ["ООО Клиент Юг"]
    assert client.get(ORGS, {"q": "Чужой"}).json()["results"] == []


def test_organizations_need_a_session():
    from rest_framework.test import APIClient

    assert APIClient().get(ORGS).status_code == 401


def _staff_with(world, label, *codes):
    from catalog.tests.desk_world import client_for, make_staff

    user = make_staff(world["own"], "viewer", permissions=list(codes), label=label)
    return client_for(user)


def test_people_read_right_opens_people(world):
    """Право `people.read` открывает экран «Люди»; чтение областей заявок и каталога им не выдаётся."""
    lead_worker = _staff_with(world, "leads-only", "people.read")
    page = lead_worker.get(URL)
    assert page.status_code == 200, page.content
    person = next(row for row in page.json()["results"] if row["name"] == "Анвар Клиентов")
    assert lead_worker.get(f"{URL}{person['id']}/").status_code == 200
    assert lead_worker.get("/api/v1/crm/projects/").status_code in (403, 404)


def test_people_are_closed_without_the_area_or_people_right(world):
    outsider = _staff_with(world, "no-area", "catalog.read")
    assert outsider.get(URL).status_code == 403
    person = Contact.objects.get(name="Анвар Клиентов")
    assert outsider.get(f"{URL}{person.pk}/").status_code == 403

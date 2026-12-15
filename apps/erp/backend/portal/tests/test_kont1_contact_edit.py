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


@pytest.fixture
def light_world():
    """Мир для тестов на настоящих соединениях: без справочников каталога, которые сброс базы после такого теста
    уничтожает для следующих тестов (`build_world` берёт их из миграций)."""
    from catalog.tests.desk_world import client_for, make_own_company, make_staff

    own = make_own_company(Company.objects.create(name="Своя компания", inn="300000001"))
    supply = make_staff(own, "supply")
    client = Company.objects.create(name="ООО Клиент Юг", inn="300000555")
    client.types.add(CompanyType.objects.get_or_create(code="CLIENT", defaults={"name": "Клиент"})[0])
    return {
        "company": client,
        "anvar": Contact.objects.create(company=client, name="Анвар Клиентов", position="Инженер"),
        "malika": Contact.objects.create(company=client, name="Малика Рахимова", email="malika@south.example.uz"),
        "clients": {"supply": client_for(supply)},
    }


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


@pytest.mark.django_db(transaction=True)
def test_two_parallel_primary_marks_leave_one_primary(light_world):
    world = light_world
    """Гонка на настоящих соединениях: две отметки «главного» у разных контактов одной компании идут одновременно.
    Строка компании заблокирована, вторая ждёт первую и снимает её отметку; без блокировки обе проходят и главных
    двое (мутация: краснеет)."""
    import threading
    from contextlib import contextmanager

    from django.db import connections
    from parties import persons

    real = persons.edited_by
    state = {"armed": True}

    def second() -> None:
        try:
            patch(world, world["malika"], {"is_primary": True})
        finally:
            connections.close_all()

    @contextmanager
    def slow(actor):
        with real(actor):
            if state.pop("armed", False):
                thread = threading.Thread(target=second)
                state["thread"] = thread
                thread.start()
                thread.join(timeout=2)  # без блокировки вторая успевает целиком; с блокировкой ждёт первую
            yield

    persons.edited_by = slow
    try:
        first = patch(world, world["anvar"], {"is_primary": True})
        state["thread"].join(timeout=20)
    finally:
        persons.edited_by = real
    assert first.status_code == 200, first.content
    primaries = Contact.objects.filter(company=world["company"], is_primary=True)
    assert primaries.count() == 1, [c.name for c in primaries]


def test_primary_held_by_a_crm_contact_is_refused_until_crm_demotes_it(world):
    """Смешанная компания: прежний главный — контакт CRM. ERP не снимает ему отметку сам: 409 со списком до записи;
    когда BFF снял её в CRM и назвал номер, ERP отмечает нового, и снимок CRM прежнего не возвращает."""
    CrmClientMapping.objects.create(crm_client_id=77, company=world["company"])
    CrmContactMapping.objects.create(crm_contact_id=502, contact=world["malika"])
    world["malika"].is_primary = True
    world["malika"].save(update_fields=["is_primary"])

    refused = patch(world, world["anvar"], {"is_primary": True})

    assert refused.status_code == 409
    assert refused.json() == {"detail": "PRIMARY_HELD_BY_CRM", "crm_client_id": 77, "crm_contact_ids": [502]}
    world["anvar"].refresh_from_db()
    world["malika"].refresh_from_db()
    assert world["anvar"].is_primary is False and world["malika"].is_primary is True, "до записи — ничего не менялось"

    wrong = patch(world, world["anvar"], {"is_primary": True, "crm_demoted": [999]})
    assert wrong.status_code == 409
    extra = patch(world, world["anvar"], {"is_primary": True, "crm_demoted": [502, 999]})
    assert extra.status_code == 409, "лишний номер — не наш запрос: список должен совпадать точно"

    done = patch(world, world["anvar"], {"is_primary": True, "crm_demoted": [502]})
    assert done.status_code == 200, done.content
    world["anvar"].refresh_from_db()
    world["malika"].refresh_from_db()
    assert world["anvar"].is_primary is True and world["malika"].is_primary is False


def test_release_primary_frees_only_erp_owned_contacts(world):
    """Перед явной отметкой контакта CRM: главные ERP сняты, главный контакт CRM не тронут (его ведёт CRM)."""
    target = Contact.objects.create(company=world["company"], name="Целевой Контакт", email="t@south.example.uz")
    CrmContactMapping.objects.create(crm_contact_id=503, contact=target)
    other_crm = Contact.objects.create(
        company=world["company"], name="Главный Из CRM", email="c@south.example.uz", is_primary=True
    )
    CrmContactMapping.objects.create(crm_contact_id=504, contact=other_crm)
    world["anvar"].is_primary = True
    world["anvar"].save(update_fields=["is_primary"])

    done = world["clients"]["supply"].post(f"{PEOPLE}{target.pk}/release-primary/")

    assert done.status_code == 200, done.content
    assert done.json() == {"released": [world["anvar"].pk]}
    world["anvar"].refresh_from_db()
    other_crm.refresh_from_db()
    assert world["anvar"].is_primary is False
    assert other_crm.is_primary is True, "контакт CRM остаётся главным: его ведёт CRM"
    assert world["clients"]["manager"].post(f"{PEOPLE}{target.pk}/release-primary/").status_code == 403


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("other", ["crm_snapshot", "set_contact_name"])
def test_primary_mark_is_ordered_with_the_other_writers_of_the_flag(light_world, other):
    world = light_world
    """Другие пути записи отметки берут ту же блокировку компании: отметка «Сделать главным» и снимок CRM или
    «Контактное лицо» идут одновременно — главный остаётся один. Без блокировки в любом из путей главных двое
    (мутация: краснеет)."""
    import threading
    from contextlib import contextmanager

    from django.db import connections
    from integration.services import crm_projections
    from parties import people, persons

    company = world["company"]
    CrmClientMapping.objects.get_or_create(crm_client_id=77, defaults={"company": company})
    CrmContactMapping.objects.create(crm_contact_id=601, contact=world["malika"])
    real = persons.edited_by
    state = {"armed": True}

    def second() -> None:
        try:
            if other == "crm_snapshot":
                from datetime import datetime, timezone

                crm_projections.apply_contact_snapshot(
                    {
                        "contact": {
                            "crm_contact_id": 601,
                            "crm_client_id": 77,
                            "full_name": "Малика Рахимова",
                            "email": "malika@south.example.uz",
                            "is_primary": True,
                            "updated_at": datetime(2026, 12, 15, tzinfo=timezone.utc)
                            .isoformat()
                            .replace("+00:00", "Z"),
                        }
                    },
                    "contact.updated",
                )
            else:
                people.set_contact_name(company, "Малика Рахимова")
        finally:
            connections.close_all()

    @contextmanager
    def slow(actor):
        with real(actor):
            if state.pop("armed", False):
                thread = threading.Thread(target=second)
                state["thread"] = thread
                thread.start()
                thread.join(timeout=2)
            yield

    persons.edited_by = slow
    try:
        first = patch(world, world["anvar"], {"is_primary": True})
        state["thread"].join(timeout=20)
    finally:
        persons.edited_by = real
    assert first.status_code == 200, first.content
    primaries = Contact.objects.filter(company=company, is_primary=True)
    assert primaries.count() == 1, [c.name for c in primaries]


def test_archived_primary_row_does_not_block_marking_an_erp_contact(world):
    """Старая строка: контакт CRM удалён (в архиве), но с отметкой «главный». Она не держит место: отметка другого
    контакта проходит сразу, без 409 `PRIMARY_HELD_BY_CRM` про удалённый контакт."""
    from django.utils import timezone

    CrmClientMapping.objects.create(crm_client_id=77, company=world["company"])
    CrmContactMapping.objects.create(crm_contact_id=502, contact=world["malika"])
    world["malika"].is_primary = True
    world["malika"].archived_at = timezone.now()
    world["malika"].save(update_fields=["is_primary", "archived_at"])

    done = patch(world, world["anvar"], {"is_primary": True})

    assert done.status_code == 200, done.content
    world["anvar"].refresh_from_db()
    assert world["anvar"].is_primary is True


def test_marking_a_contact_clears_an_old_archived_primary_row_and_it_is_never_the_request_contact(world):
    """Старая строка «архив + главный», имя раньше по алфавиту: после отметки другого контакта она не главная, и
    заявка (`_contact`) и получатель КП берут отметенного, а не удалённого."""
    from types import SimpleNamespace

    from django.utils import timezone
    from integration.services import client_requests

    from crm.services.quotes._shared import resolve_quote_recipient

    gone = Contact.objects.create(
        company=world["company"],
        name="Аброр Удалённый",
        email="gone@old.example.uz",
        is_primary=True,
        archived_at=timezone.now(),
    )
    world["anvar"].email = "anvar@south.example.uz"
    world["anvar"].save(update_fields=["email"])

    done = patch(world, world["anvar"], {"is_primary": True})

    assert done.status_code == 200, done.content
    gone.refresh_from_db()
    assert gone.is_primary is False
    picked = client_requests._contact(world["company"], {})
    assert picked.pk == world["anvar"].pk
    recipient = resolve_quote_recipient(
        SimpleNamespace(deal=SimpleNamespace(client=None, contact=picked, company=world["company"]))
    )
    assert "gone@old.example.uz" not in str(recipient)

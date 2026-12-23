"""PTY-16, срез 1: «человек» отдельной записью, ключ — e-mail в нижнем регистре, затем телефон E.164.

Связь с организацией — прежний `Contact`; к каждой связи подбирается `Person`. Событие `person.upserted` — в outbox той же
транзакции при создании и правке человека или его связей; прежние поля и правила `Contact` не меняются.
"""

from __future__ import annotations

import pytest
from django.db import IntegrityError, transaction
from integration.models import CrmContactMapping
from integration.tests.bus_support import assert_matches_contract
from parties.models import Company, Contact, Person
from parties.person_keys import normalize_email, normalize_phone, person_key
from rt_bus.django.models import Outbox

pytestmark = pytest.mark.django_db

SHORT = "uz.railtech.erp.person.upserted.v1"


def published(_type=SHORT) -> list[dict]:
    return [row.envelope for row in Outbox.objects.filter(type=_type).order_by("created_at", "id")]


def only(_type=SHORT) -> dict:
    found = published(_type)
    assert len(found) == 1, found
    return found[0]


def _company(inn="300100200", name="ООО Пример") -> Company:
    return Company.objects.create(name=name, inn=inn)


def _contact(company=None, **extra) -> Contact:
    extra.setdefault("name", "Анна Пример")
    return Contact.objects.create(company=company or _company(), **extra)


PHONE_CASES = {
    "+998 90 123-45-67": "+998901234567",
    "998901234567": "+998901234567",
    "998 90 123 45 67": "+998901234567",
    "00998901234567": "+998901234567",
    "90 123 45 67": "+998901234567",
    "+7 495 123-45-67": "+74951234567",
    "74951234567": "+74951234567",
    "(998) 90 777 66 55": "+998907776655",
    "8 90 123 45 67": "",  # местный префикс «8»: страна неизвестна
    "8 495 123 45 67": "",
    "0012345": "",  # «00» и слишком короткий номер
    "99890123456": "",  # 998 и не 12 цифр
    "+998 90 123": "",
    "1": "",
    "abc": "",
    "": "",
}


def test_keys_email_lowercase_then_phone_e164():
    assert normalize_email("  Anna@Example.TEST ") == "anna@example.test"
    assert normalize_email("not an email") == ""
    assert normalize_phone("+998 90 123-45-67") == "+998901234567"
    assert normalize_phone("90 123 45 67") == "+998901234567"
    assert normalize_phone("00998901234567") == "+998901234567"
    assert normalize_phone("+7 495 123-45-67") == "+74951234567"
    assert normalize_phone("1") == ""
    assert normalize_phone("") == ""
    assert person_key("Anna@Example.test", "+998901234567") == ("email", "anna@example.test")
    assert person_key("", "90 123 45 67") == ("phone", "+998901234567")
    assert person_key("", "1") == ("", "")
    # те же исходы, что у CRM `normalize_phone_e164` (копия набора входов, без импорта CRM)
    for raw, expected in PHONE_CASES.items():
        assert normalize_phone(raw) == expected, raw
    for raw, expected in {
        "@": "",
        "a@": "",
        "@b.test": "",
        "a@@b.test": "",
        "a b@c.test": "",
        "a@b.test": "a@b.test",
    }.items():
        assert normalize_email(raw) == expected, raw


def test_a_new_contact_gets_a_person_with_the_beginning_and_the_event():
    contact = _contact(email="Anna@Example.test", phone="+998 90 123-45-67", language="uz", position="Закупки")

    contact.refresh_from_db()
    person = contact.person
    assert (person.name, person.email, person.phone_e164, person.language) == (
        "Анна Пример",
        "anna@example.test",
        "+998901234567",
        "uz",
    )
    assert person.origin_kind == "record" and person.origin_ref == {"type": "parties.contact", "id": str(contact.pk)}
    assert person.author_kind == "system_rule"
    event = only(SHORT)
    assert_matches_contract(event)
    data = event["data"]
    assert data["erp_person_id"] == person.pk
    assert data["person"]["email"] == "anna@example.test"
    assert data["links"] == [
        {
            "erp_contact_id": contact.pk,
            "erp_company_id": contact.company_id,
            "crm_contact_id": None,
            "name": contact.name,
            "email": contact.email,
            "phone": contact.phone or None,
            "position": "Закупки",
            "archived": False,
        }
    ]


def test_same_email_in_other_case_is_one_person_with_two_links_in_one_company():
    company = _company()
    first = _contact(company, email="Anna@Example.test")
    second = _contact(company, name="Анна П.", email="anna@EXAMPLE.test")

    first.refresh_from_db()
    second.refresh_from_db()
    assert first.person_id == second.person_id
    assert Person.objects.count() == 1
    assert Contact.objects.filter(company=company).count() == 2  # связи не сливаются
    assert Person.objects.get().name == "Анна Пример"  # у человека несколько связей: имя не затирается


def test_one_person_in_two_companies_is_one_person_and_two_links():
    first = _contact(email="anna@example.test")
    second = _contact(_company("300100201"), email="ANNA@example.test", position="Директор")

    first.refresh_from_db()
    second.refresh_from_db()
    assert first.person_id == second.person_id and Person.objects.count() == 1
    links = only_last_links()
    assert {(link["erp_company_id"], link["position"]) for link in links} == {
        (first.company_id, None),
        (second.company_id, "Директор"),
    }


def only_last_links():
    return published(SHORT)[-1]["data"]["links"]


def test_phone_is_the_key_when_there_is_no_email():
    first = _contact(phone="+998 90 123-45-67")
    second = _contact(_company("300100201"), phone="90 123 45 67")

    first.refresh_from_db()
    second.refresh_from_db()
    assert first.person_id == second.person_id and Person.objects.count() == 1
    assert Person.objects.get().phone_e164 == "+998901234567"


def test_people_without_a_key_stay_separate_records():
    company = _company()
    a = _contact(company, name="Один", phone="1")
    b = _contact(company, name="Один", phone="1")

    a.refresh_from_db()
    b.refresh_from_db()
    assert a.person_id != b.person_id and Person.objects.count() == 2


def test_an_unrelated_save_publishes_nothing_and_a_change_publishes_a_snapshot():
    contact = _contact(email="anna@example.test")
    before = len(published(SHORT))

    contact.last_login_at = contact.created_at
    contact.save()
    Contact.objects.filter(pk=contact.pk).update(is_primary=True)
    contact.save()
    assert len(published(SHORT)) == before

    contact.name = "Анна Новая"
    contact.save()
    assert len(published(SHORT)) == before + 1
    assert published(SHORT)[-1]["data"]["person"]["name"] == "Анна Новая"
    contact.person.refresh_from_db()
    assert contact.person.name == "Анна Новая"  # единственная связь: человек следует за ней


def test_position_change_and_archive_go_out_in_the_links():
    contact = _contact(email="anna@example.test")
    before = len(published(SHORT))
    contact.position = "Главный инженер"
    contact.save()
    contact.archived_at = contact.created_at
    contact.save()

    assert len(published(SHORT)) == before + 2
    link = only_last_links()[0]
    assert (link["position"], link["archived"]) == ("Главный инженер", True)


def test_each_link_carries_its_own_values_and_their_change_goes_out():
    first = _contact(email="anna@example.test", name="Анна", phone="+998901112233")
    second = _contact(company=first.company, email="anna@example.test", name="Анна К.")
    links = only_last_links()
    assert [(link["name"], link["phone"]) for link in links] == [("Анна", "+998901112233"), ("Анна К.", None)]

    before = len(published(SHORT))
    second.name = "Анна Каримова"  # the person keeps the non-empty name: only the link changes
    second.save()
    assert len(published(SHORT)) == before + 1
    assert only_last_links()[1]["name"] == "Анна Каримова"
    assert only_last_links()[0]["erp_contact_id"] == first.pk


def test_crm_contact_mapping_is_in_the_link():
    contact = _contact(email="anna@example.test")
    CrmContactMapping.objects.create(crm_contact_id=308, contact=contact)
    contact.name = "Анна"
    contact.save()
    assert only_last_links()[0]["crm_contact_id"] == 308


def test_new_email_of_the_only_link_moves_the_person_key_and_a_taken_email_moves_the_link():
    contact = _contact(email="old@example.test")
    person_id = contact.person_id
    contact.email = "New@Example.test"
    contact.save()
    contact.refresh_from_db()
    assert contact.person_id == person_id and contact.person.email == "new@example.test"

    other = _contact(_company("300100201"), name="Другой", email="other@example.test")
    contact.email = "other@example.test"
    contact.save()
    contact.refresh_from_db()
    assert contact.person_id == other.person_id  # ключ занят: связь уходит к человеку с этим e-mail
    assert Person.objects.filter(pk=person_id).exists()  # бывший человек остаётся записью без организации
    assert published(SHORT)[-1]["data"]["erp_person_id"] in {person_id, other.person_id}


def test_a_person_may_exist_without_an_organization():
    person_id = _contact(email="anna@example.test").person_id
    Contact.objects.all().delete()
    assert Person.objects.filter(pk=person_id).exists()


def test_the_database_keeps_the_key_of_living_people():
    from core import provenance

    provenance_args = {"origin": provenance.Origin.manual(), "author": provenance.Author.system("t")}
    provenance.create(Person, fields={"name": "A", "email": "a@example.test"}, **provenance_args)
    with pytest.raises(IntegrityError), transaction.atomic():
        provenance.create(Person, fields={"name": "B", "email": "a@example.test"}, **provenance_args)
    provenance.create(Person, fields={"name": "C", "phone_e164": "+998901234567"}, **provenance_args)
    with pytest.raises(IntegrityError), transaction.atomic():
        provenance.create(Person, fields={"name": "D", "phone_e164": "+998901234567"}, **provenance_args)
    # телефон — ключ только человека без e-mail
    provenance.create(
        Person, fields={"name": "E", "email": "e@example.test", "phone_e164": "+998901234567"}, **provenance_args
    )


def test_a_rolled_back_contact_leaves_no_person_and_no_event():
    with pytest.raises(RuntimeError):
        with transaction.atomic():
            _contact(email="anna@example.test")
            raise RuntimeError("rollback")
    assert not Person.objects.exists() and not published(SHORT)


def test_counterparty_people_api_does_not_change():
    from portal.serializers import TeamMemberSerializer

    from accounts.views.clients import ContactSerializer

    assert "person" not in ContactSerializer().fields and "person" not in TeamMemberSerializer().fields
    assert list(TeamMemberSerializer().fields) == [
        "id", "name", "email", "phone", "has_telegram", "language", "preferred_channel", "can_act", "is_primary",
        "is_admin", "invited_at", "last_login_at",
    ]  # fmt: skip


def test_quiet_loading_links_people_but_publishes_nothing():
    from parties import persons

    with persons.quiet():
        contact = _contact(email="anna@example.test")
    contact.refresh_from_db()
    assert contact.person_id and not published()


def test_the_same_phone_written_in_different_ways_is_one_person():
    first = _contact(phone="998 90 777 66 55")
    second = _contact(_company("300100201"), phone="+998907776655")
    first.refresh_from_db()
    second.refresh_from_db()
    assert first.person_id == second.person_id and Person.objects.count() == 1


def test_relinked_contact_does_not_fill_the_empty_fields_of_the_other_person():
    other = _contact(_company("300100201"), name="Другой", email="other@example.test", language="en")
    Person.objects.filter(pk=other.person_id).update(phone="", phone_e164="")
    mine = _contact(email="old@example.test", phone="+998 90 111-22-33")
    kept = mine.person_id
    _contact(mine.company, name="Третий", email="old@example.test")  # у человека две связи: он не «единственная»
    mine.email = "other@example.test"
    mine.save()
    mine.refresh_from_db()
    assert mine.person_id == other.person_id != kept
    person = Person.objects.get(pk=other.person_id)
    assert (person.phone, person.phone_e164, person.name) == ("", "", "Другой")


def test_deleting_a_link_publishes_the_person_without_it():
    first = _contact(email="anna@example.test")
    second = _contact(_company("300100201"), email="anna@example.test")
    before = len(published())
    second.delete()
    assert len(published()) == before + 1
    data = published()[-1]["data"]
    assert [link["erp_contact_id"] for link in data["links"]] == [first.pk]
    assert Person.objects.filter(pk=data["erp_person_id"]).exists()


@pytest.mark.django_db(transaction=True)
def test_two_parallel_contacts_with_one_email_make_one_person(monkeypatch):
    import threading

    from django.db import connection
    from parties import persons

    companies = [_company("300100301"), _company("300100302")]
    barrier = threading.Barrier(2, timeout=10)
    seen = threading.local()
    real_find = persons._find

    def find(kind, key):
        found = real_find(kind, key)
        if found is None and not getattr(seen, "waited", False):
            seen.waited = True
            barrier.wait()  # обе связи проверили «такого человека нет» до того, как кто-то его завёл
        return found

    monkeypatch.setattr(persons, "_find", find)
    errors: list[BaseException] = []

    def work(company):
        try:
            Contact.objects.create(company=company, name="Анна", email="Anna@example.test")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=work, args=(company,)) for company in companies]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    assert errors == []
    assert Person.objects.count() == 1
    assert set(Contact.objects.values_list("person_id", flat=True)) == {Person.objects.get().pk}

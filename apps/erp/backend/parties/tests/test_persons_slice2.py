"""PTY-16, срез 2 (ERP): автор правки, очистка поля у единственной связи, ошибка схемы события, разовая выдача снимков,
паритет ключа человека с CRM по общему файлу входов `packages/contracts/data-model/person-key-cases.json`."""

from __future__ import annotations

import json
from io import StringIO
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from parties import persons
from parties.models import Company, Contact, Person
from parties.person_keys import normalize_email, normalize_phone, person_key
from rt_bus.django.models import Outbox

pytestmark = pytest.mark.django_db

SHORT = "uz.railtech.erp.person.upserted.v1"


def published() -> list[dict]:
    return [row.envelope for row in Outbox.objects.filter(type=SHORT).order_by("created_at", "id")]


def _company(inn="300100200") -> Company:
    return Company.objects.create(name=f"ООО {inn}", inn=inn)


def _contact(company=None, **extra) -> Contact:
    extra.setdefault("name", "Анна Пример")
    return Contact.objects.create(company=company or _company(), **extra)


def _user(name="manager"):
    return get_user_model().objects.create_user(username=name, email=f"{name}@example.test", password="x")  # noqa: S106


def _last_author(person, field):
    from core.models.provenance import FieldOrigin

    row = FieldOrigin.objects.filter(record_type="parties.person", record_id=str(person.pk), field=field).latest("pk")
    return row.author_kind, row.author_ref


def _cases() -> dict:
    here = Path(__file__).resolve()
    for root in ("/packages/contracts", *(str(p / "packages/contracts") for p in here.parents)):
        path = Path(root, "data-model/person-key-cases.json")
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    raise AssertionError("person-key-cases.json не найден")


# --- паритет с CRM ------------------------------------------------------------------------------------------------


def test_the_person_key_follows_the_shared_cases_like_crm_does():
    cases = _cases()
    for raw, expected in cases["phone_e164"].items():
        assert normalize_phone(raw) == expected, raw
    for raw, expected in cases["email"].items():
        assert normalize_email(raw) == expected, raw
    for case in cases["key"]:
        assert person_key(case["email"], case["phone"]) == tuple(case["key"]), case


# --- автор правки -------------------------------------------------------------------------------------------------


def test_the_author_of_an_edit_is_the_one_who_edited_not_the_creator():
    creator, editor = _user("creator"), _user("editor")
    contact = _contact(email="anna@example.test", phone="+998 90 123-45-67", created_by=creator)
    person = Person.objects.get(pk=contact.person_id)
    assert person.author_kind == "system_rule"  # создание без указанного автора — правило, не created_by
    assert person.author_ref == "person_sync"

    contact.phone = "+998 90 999-88-77"
    with persons.edited_by(editor):
        contact.save()
    person.refresh_from_db()
    assert person.phone_e164 == "+998909998877"
    assert _last_author(person, "phone_e164") == ("employee", str(editor.pk))


def test_a_system_rule_can_be_the_editor_and_an_anonymous_actor_changes_nothing():
    from core import provenance

    contact = _contact(email="anna@example.test", phone="+998 90 123-45-67")
    contact.phone = "+998 90 999-88-77"
    with persons.edited_by(provenance.Author.system("crm_contact_put")):
        with persons.edited_by(None):  # неаутентифицированный блок прежнего редактора не сбрасывает
            contact.save()
    person = Person.objects.get(pk=contact.person_id)
    assert _last_author(person, "phone_e164") == ("system_rule", "crm_contact_put")


# --- очистка поля -------------------------------------------------------------------------------------------------


def test_a_cleared_phone_of_the_only_link_clears_it_for_the_person_and_goes_out():
    contact = _contact(email="anna@example.test", phone="+998 90 123-45-67")
    contact.phone = ""
    contact.save()
    person = Person.objects.get(pk=contact.person_id)
    assert (person.phone, person.phone_e164, person.email) == ("", "", "anna@example.test")
    assert published()[-1]["data"]["person"]["phone"] is None
    assert published()[-1]["data"]["person"]["phone_e164"] is None


def test_a_cleared_email_moves_the_key_to_the_phone_and_a_fully_cleared_link_loses_both():
    contact = _contact(email="anna@example.test", phone="+998 90 123-45-67")
    contact.email = ""
    contact.save()
    person = Person.objects.get(pk=contact.person_id)
    assert (person.email, person.phone_e164) == ("", "+998901234567")
    contact.phone = ""
    contact.save()
    person.refresh_from_db()
    assert (person.email, person.phone, person.phone_e164) == ("", "", "")
    assert person.name == "Анна Пример"  # имя обязательно и не очищается


def test_with_several_links_the_value_is_cleared_only_if_no_other_link_has_it():
    first = _contact(email="anna@example.test", phone="+998 90 123-45-67")
    second = _contact(_company("300100201"), email="ANNA@example.test", phone="+998 90 123-45-67")
    first.refresh_from_db()
    second.refresh_from_db()
    assert first.person_id == second.person_id

    first.phone = ""
    first.save()  # у второй связи телефон есть — у человека он остаётся
    person = Person.objects.get(pk=first.person_id)
    assert person.phone_e164 == "+998901234567"

    second.phone = ""
    second.save()  # теперь телефона нет ни в одной связи
    person.refresh_from_db()
    assert (person.phone, person.phone_e164) == ("", "")


# --- ошибка схемы события -----------------------------------------------------------------------------------------


def test_an_event_schema_error_does_not_break_saving_the_contact(monkeypatch, caplog):
    from integration.bus import get_bus
    from rt_bus.errors import EventValidationError

    def refuse(*args, **kwargs):
        raise EventValidationError("схема не сошлась")

    monkeypatch.setattr(get_bus(), "publish", refuse)
    with caplog.at_level("ERROR"):
        contact = _contact(email="anna@example.test")
    contact.refresh_from_db()
    assert contact.pk and contact.person_id  # строка и человек записаны
    assert not published()
    assert any("person_event_invalid" in record.getMessage() for record in caplog.records)


# --- разовая выдача снимков ---------------------------------------------------------------------------------------


def _quietly_make_people(count: int) -> list[int]:
    with persons.quiet():
        for index in range(count):
            _contact(_company(f"3002{index:05d}"), name=f"Человек {index}", email=f"p{index}@example.test")
    return list(Person.objects.order_by("pk").values_list("pk", flat=True))


def _run(*args) -> str:
    out = StringIO()
    call_command("publish_person_snapshots", *args, stdout=out, stderr=StringIO())
    return out.getvalue()


def test_the_command_publishes_a_snapshot_of_every_person_in_batches_and_a_rerun_is_safe():
    ids = _quietly_make_people(5)
    assert not published()

    _run("--batch", "2")
    first_run = published()
    assert sorted(event["data"]["erp_person_id"] for event in first_run) == ids
    stamps = {event["data"]["erp_person_id"]: event["data"]["person"]["updated_at"] for event in first_run}

    _run("--batch", "2")  # повтор: те же снимки с теми же метками — подписчик их отбросит как не новее
    again = published()[len(first_run) :]
    assert len(again) == len(ids)
    assert {event["data"]["erp_person_id"]: event["data"]["person"]["updated_at"] for event in again} == stamps
    assert len({event["id"] for event in first_run + again}) == 2 * len(ids)


def test_the_command_continues_after_a_number_and_can_take_one_person():
    ids = _quietly_make_people(4)
    _run("--after", str(ids[1]))
    assert sorted(event["data"]["erp_person_id"] for event in published()) == ids[2:]
    Outbox.objects.filter(type=SHORT).delete()
    _run("--person", str(ids[0]))
    assert [event["data"]["erp_person_id"] for event in published()] == [ids[0]]


def test_the_command_reports_people_whose_snapshot_was_refused(monkeypatch):
    from integration.bus import get_bus
    from rt_bus.errors import EventValidationError

    _quietly_make_people(1)

    def refuse(*args, **kwargs):
        raise EventValidationError("схема не сошлась")

    monkeypatch.setattr(get_bus(), "publish", refuse)
    with pytest.raises(CommandError):
        _run()


def test_a_different_value_or_an_archived_link_does_not_keep_the_cleared_field():
    from django.utils import timezone

    first = _contact(email="anna@example.test", phone="+998 90 123-45-67")
    second = _contact(_company("300100201"), email="anna@example.test", phone="+998 90 777-66-55")
    first.refresh_from_db()
    person = Person.objects.get(pk=first.person_id)
    assert person.phone_e164 == "+998901234567"
    first.phone = ""
    first.save()  # у второй связи другой телефон — значение человека не подтверждено: очищается
    person.refresh_from_db()
    assert person.phone_e164 == ""

    third = _contact(_company("300100202"), email="anna@example.test", phone="+998 90 111-22-33")
    person.refresh_from_db()
    Contact.objects.filter(pk=third.pk).update(archived_at=timezone.now())
    second.phone = ""
    second.save()
    person.refresh_from_db()
    assert person.phone_e164 == ""


# --- разовая выдача задачей Celery ----------------------------------------------------------------------------------


@pytest.fixture
def fresh_mark():
    from parties import snapshot_issue

    storage = snapshot_issue._storage()
    if storage.exists(snapshot_issue.MARK_PATH):
        storage.delete(snapshot_issue.MARK_PATH)
    yield snapshot_issue
    if storage.exists(snapshot_issue.MARK_PATH):
        storage.delete(snapshot_issue.MARK_PATH)


def test_the_first_run_publishes_everything_and_sets_the_mark_the_second_does_nothing(fresh_mark):
    from parties.tasks import issue_person_snapshots

    ids = _quietly_make_people(3)
    result = issue_person_snapshots()
    assert result == {"status": "issued", "published": 3}
    assert sorted(event["data"]["erp_person_id"] for event in published()) == ids
    assert fresh_mark.is_issued()

    again = issue_person_snapshots()
    assert again == {"status": "already_issued"}
    assert len(published()) == 3


def test_a_refused_snapshot_leaves_no_mark_so_the_next_run_tries_again(fresh_mark, monkeypatch):
    from integration.bus import get_bus
    from rt_bus.errors import EventValidationError

    _quietly_make_people(1)

    def refuse(*args, **kwargs):
        raise EventValidationError("схема не сошлась")

    monkeypatch.setattr(get_bus(), "publish", refuse)
    assert fresh_mark.issue_once()["status"] == "incomplete"
    assert not fresh_mark.is_issued()


def test_a_run_started_while_another_holds_the_lock_publishes_nothing(fresh_mark):
    from django.core.cache import cache

    _quietly_make_people(2)
    assert cache.add(fresh_mark.LOCK_KEY, 1, 60)
    try:
        assert fresh_mark.issue_once() == {"status": "busy"}
    finally:
        cache.delete(fresh_mark.LOCK_KEY)
    assert not published()


@pytest.mark.django_db(transaction=True)
def test_two_simultaneous_runs_publish_once(fresh_mark, monkeypatch):
    import threading

    from django.db import connection
    from parties import persons

    _quietly_make_people(2)
    inside = threading.Event()
    release = threading.Event()
    real = persons.publish_person

    def slow(person, user=None):
        inside.set()
        release.wait(10)  # первый запуск держит блокировку, пока второй пробует войти
        return real(person, user)

    monkeypatch.setattr(persons, "publish_person", slow)
    results: list[dict] = []

    def run():
        try:
            results.append(fresh_mark.issue_once())
        finally:
            connection.close()

    first = threading.Thread(target=run)
    first.start()
    assert inside.wait(10)
    second = threading.Thread(target=run)
    second.start()
    second.join(10)
    release.set()
    first.join(20)
    assert sorted(r["status"] for r in results) == ["busy", "issued"]
    assert len(published()) == 2

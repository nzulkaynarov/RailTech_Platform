"""Миграция parties/0052 на данных (PTY-16, срез 1): существующие люди контрагента получают «Человека» по ключу — e-mail в
нижнем регистре, затем телефон E.164; без ключа — отдельная запись; строки `Contact` не сливаются и не пропадают; откат
возвращает прежнее, не трогая людей контрагента."""

from __future__ import annotations

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from parties.models import Company

pytestmark = pytest.mark.django_db

BEFORE = [("parties", "0051_quote_threshold_hint")]
AFTER = [("parties", "0052_person_pty16")]


def _migrate(targets):
    connection.cursor().execute("SET CONSTRAINTS ALL IMMEDIATE")
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)
    return executor.loader.project_state(targets).apps


def _companies():
    return (
        Company.objects.create(name="Первая", inn="300100201").pk,
        Company.objects.create(name="Вторая", inn="300100202").pk,
    )


def _seed(old):
    Contact = old.get_model("parties", "Contact")
    first, second = _companies()
    rows = [
        (first, "Анна Пример", "Anna@Example.test", "+998 90 123-45-67"),
        (first, "Анна П.", "anna@EXAMPLE.test", ""),  # тот же e-mail в другом регистре, та же организация
        (second, "Анна Пример", "ANNA@example.test", "90 123 45 67"),  # тот же человек в другой организации
        (first, "Без e-mail", "", "+998 91 000-00-01"),
        (second, "Без e-mail", "", "91 000 00 01"),  # тот же телефон, нет e-mail
        (first, "Никак", "", ""),  # ни e-mail, ни телефона
        (second, "Никак", "", "1"),  # телефон, который не привести к E.164
        (first, "Тот же номер", "", "998 90 777 66 55"),  # без «+» — тот же номер, что у CRM
        (second, "Тот же номер", "", "+998907776655"),
    ]
    return [
        Contact.objects.create(company_id=company, name=name, email=email, phone=phone).pk
        for company, name, email, phone in rows
    ]


def test_people_are_linked_by_key_and_nobody_is_lost_or_merged():
    ids = _seed(_migrate(BEFORE))

    new = _migrate(AFTER)
    Person = new.get_model("parties", "Person")
    Contact = new.get_model("parties", "Contact")
    person_of = {pk: Contact.objects.get(pk=pk).person_id for pk in ids}

    assert Contact.objects.count() == 9  # связи на месте
    assert person_of[ids[0]] == person_of[ids[1]] == person_of[ids[2]]  # e-mail без учёта регистра, обе организации
    assert person_of[ids[3]] == person_of[ids[4]]  # без e-mail — по телефону E.164
    assert (
        len({person_of[ids[5]], person_of[ids[6]], person_of[ids[0]], person_of[ids[3]]}) == 4
    )  # без ключа — отдельно
    assert person_of[ids[7]] == person_of[ids[8]]  # 998… без «+» и «+998…» — один человек
    assert Person.objects.count() == 5
    anna = Person.objects.get(pk=person_of[ids[0]])
    assert (anna.name, anna.email, anna.phone_e164) == ("Анна Пример", "anna@example.test", "+998901234567")
    assert anna.origin_kind == "before_provenance" and anna.author_kind == ""
    assert Person.objects.get(pk=person_of[ids[3]]).email == ""


def test_the_migration_publishes_no_events():
    from rt_bus.django.models import Outbox

    _seed(_migrate(BEFORE))
    before = Outbox.objects.count()
    _migrate(AFTER)
    assert Outbox.objects.count() == before


def test_down_and_up_again_keep_the_people_of_the_counterparty():
    ids = _seed(_migrate(BEFORE))
    _migrate(AFTER)

    back = _migrate(BEFORE)
    Contact = back.get_model("parties", "Contact")
    assert sorted(Contact.objects.values_list("pk", flat=True)) == sorted(ids)
    assert not hasattr(Contact, "person")

    again = _migrate(AFTER)
    assert again.get_model("parties", "Person").objects.count() == 5
    assert not again.get_model("parties", "Contact").objects.filter(person__isnull=True).exists()

"""Миграция sales/0036 на справочнике с правками (DM-CLOSE-REASONS-1): значения «для лида» без затирания.

Настоящий прогон: `MigrationExecutor` откатывает `sales` к 0035, данные пишутся историческими моделями,
затем применяется 0036, проверяются подписи, порядок и признаки, откат и повтор. Всё в транзакции теста.
"""

from __future__ import annotations

import importlib

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

pytestmark = pytest.mark.django_db

BEFORE = [("sales", "0035_close_reason_applies_to")]
AFTER = [("sales", "0036_close_reasons_for_lead_seed")]
LEAD_CODES = ["PRICE", "COMPETITOR", "NO_BUDGET", "NOT_RELEVANT", "NO_CONTACT"]


def _migrate(targets):
    with connection.cursor() as cursor:  # отложенные проверки данных теста — сейчас, иначе ALTER TABLE не пустят
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cursor.execute("SET CONSTRAINTS ALL DEFERRED")
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)
    return executor.loader.project_state(targets).apps


@pytest.fixture
def old():
    state = _migrate(BEFORE)
    yield state
    _migrate(AFTER)  # дерево остаётся на листе: следующие тесты ждут новую схему


def _reason(apps, code, name, **fields):
    model = apps.get_model("sales", "DealCloseReason")
    return model.objects.create(code=code, name=name, **fields)


def _row(apps, code):
    return apps.get_model("sales", "DealCloseReason").objects.get(code=code)


def test_clean_dictionary_gets_five_lead_values_and_other_for_lead(old):
    assert not old.get_model("sales", "DealCloseReason").objects.filter(code__in=LEAD_CODES).exists()
    new = _migrate(AFTER)
    for order, code in enumerate(LEAD_CODES, start=51):
        row = _row(new, code)
        assert (row.sort_order, row.applies_to_lead, row.applies_to_request, row.is_active) == (
            order,
            True,
            False,
            True,
        )
        assert row.name and row.name_uz and row.name_en
    assert _row(new, "NO_BUDGET").name_uz == "Byudjet yöq"
    other = _row(new, "OTHER")
    assert other.applies_to_lead is True
    assert other.sort_order > 55  # «Другое» в окне лида стоит последним


def test_existing_code_is_kept_as_it_was_and_only_gets_the_lead_flag(old):
    _reason(old, "PRICE", "Цена не устроила", sort_order=7, applies_to_request=True)
    new = _migrate(AFTER)
    row = _row(new, "PRICE")
    assert (row.name, row.sort_order, row.applies_to_request, row.applies_to_lead) == (
        "Цена не устроила",
        7,
        True,
        True,
    )


def test_value_with_the_same_label_is_reused_not_duplicated(old):
    _reason(old, "EXPENSIVE", "  дорого ", sort_order=9, applies_to_request=True)
    new = _migrate(AFTER)
    model = new.get_model("sales", "DealCloseReason")
    assert not model.objects.filter(code="PRICE").exists()
    assert [r.code for r in model.objects.all() if r.name.strip().casefold() == "дорого"] == ["EXPENSIVE"]
    row = _row(new, "EXPENSIVE")
    assert (row.applies_to_lead, row.applies_to_request, row.sort_order) == (True, True, 9)


def test_inactive_value_with_the_same_label_does_not_block_a_new_one(old):
    _reason(old, "OLD_PRICE", "Дорого", is_active=False)
    new = _migrate(AFTER)
    assert _row(new, "PRICE").applies_to_lead is True
    assert _row(new, "OLD_PRICE").applies_to_lead is False


def test_running_the_seed_twice_changes_nothing(old):
    _reason(old, "EXPENSIVE", "Дорого")
    new = _migrate(AFTER)
    model = new.get_model("sales", "DealCloseReason")
    before = sorted(model.objects.values_list("code", "name", "sort_order", "applies_to_lead", "applies_to_request"))
    importlib.import_module("sales.migrations.0036_close_reasons_for_lead_seed").seed(new, None)
    assert before == sorted(
        model.objects.values_list("code", "name", "sort_order", "applies_to_lead", "applies_to_request")
    )


def test_rollback_removes_only_what_the_migration_created(old):
    from integration.tests.world import make_company, make_deal

    _reason(old, "PRICE", "Цена не устроила", applies_to_request=True)  # своя правка до миграции
    _reason(old, "EXPENSIVE", "Дорого", applies_to_request=True)
    new = _migrate(AFTER)
    used = _row(new, "COMPETITOR")  # создана миграцией, но на неё уже сослалась заявка
    from sales.models import Deal, DealCloseReason

    deal = make_deal(make_company())
    Deal.objects.filter(pk=deal.pk).update(close_reason=DealCloseReason.objects.get(pk=used.pk))
    back = _migrate(BEFORE)
    model = back.get_model("sales", "DealCloseReason")
    codes = set(model.objects.values_list("code", flat=True))
    assert {"NO_BUDGET", "NOT_RELEVANT", "NO_CONTACT"}.isdisjoint(codes)  # созданные миграцией — удалены
    assert {"PRICE", "EXPENSIVE", "COMPETITOR"} <= codes  # чужие и использованные — остались
    for code in ("PRICE", "EXPENSIVE", "COMPETITOR", "OTHER"):
        assert _row(back, code).applies_to_lead is False
    assert _row(back, "PRICE").name == "Цена не устроила"
    assert _row(back, "EXPENSIVE").applies_to_request is True
    again = _migrate(AFTER)  # и снова вперёд: дублей нет
    assert [r.code for r in again.get_model("sales", "DealCloseReason").objects.all() if r.name == "Дорого"] == [
        "EXPENSIVE"
    ]

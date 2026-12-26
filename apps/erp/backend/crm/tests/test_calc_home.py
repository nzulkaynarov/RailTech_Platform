"""RESP-CALC-HOME: «Мои» и «Главная» отбирают расчёт по одному правилу (`zone_access.my_zones`).

Зона нужна (в ней есть строки или КП ещё без строк), и человек — её исполнитель или держатель права свободной зоны.
Суперпользователь без ролей исполнителем не становится. Строка списка `mine=1` несёт `my_zones` — по нему «Главная» (BFF)
решает, чьё это задание, а не по роли шаблона."""

from __future__ import annotations

import pytest

from crm.models import CalcTaskAssignee, QuoteItem
from crm.services import calc_tasks
from crm.tests.test_calc import _api, _staff, world  # noqa: F401 — фикстура world
from crm.tests.test_calc_zone_assignee import MANAGER, _direct_deal, _free_world

pytestmark = pytest.mark.django_db

BOTH = [*MANAGER, "quote.visa_goods", "quote.visa_services"]


def _mine(user):
    return _api(user).get("/api/v1/calc/tasks/", {"mine": "1"}).json()["results"]


def _zones(row):
    return {z["zone"]: z["kind"] for z in row["my_zones"]}


def test_director_with_both_rights_sees_the_free_task_with_both_zones(world):  # noqa: F811
    _free_world(world)
    director = _staff(world["seller"], "director@demo.test", BOTH, 31)
    rows = _mine(director)
    assert len(rows) == 1
    assert _zones(rows[0]) == {"goods": "free", "services": "free"}


def test_engineer_does_not_get_a_request_without_services(world):  # noqa: F811
    _, services_id = _free_world(world)
    assert [r["my_zones"] for r in _mine(world["engineer"])] == [
        [{"zone": "services", "kind": "free", "can_take": True}]
    ]
    QuoteItem.objects.filter(pk=services_id).delete()  # заявка без услуг: зона услуг не нужна
    assert _mine(world["engineer"]) == []
    # держатель права товаров эту же заявку по-прежнему видит
    assert _zones(_mine(world["supply"])[0]) == {"goods": "free"}


def test_request_without_lines_is_not_sorted_yet_so_both_zones_are_needed(world):  # noqa: F811
    goods_id, services_id = _free_world(world)
    QuoteItem.objects.filter(pk__in=[goods_id, services_id]).delete()
    assert _zones(_mine(world["engineer"])[0]) == {"services": "free"}


def test_superuser_without_roles_does_not_get_the_task(world):  # noqa: F811
    _free_world(world)
    admin = _staff(world["seller"], "admin@demo.test", [], 32)
    admin.is_superuser = True
    admin.save(update_fields=["is_superuser"])
    assert _mine(admin) == []


def test_assigned_zone_is_reported_as_assigned_and_free_zone_is_not_taken_from_the_assignee(world):  # noqa: F811
    _free_world(world)
    task = calc_tasks.latest_task(world["deal"].pk)
    CalcTaskAssignee.objects.create(task=task, crm_user_id=12, zone="services", user=world["engineer"])
    assert _zones(_mine(world["engineer"])[0]) == {"services": "assigned"}
    # зону товаров ведёт свободный держатель, зону услуг — назначенный: директор получает только товары
    director = _staff(world["seller"], "director@demo.test", BOTH, 31)
    assert _zones(_mine(director)[0]) == {"goods": "free"}


def test_assignee_who_lost_the_right_is_not_in_mine_and_has_no_zone(world):  # noqa: F811
    """«Мои» и `my_zones` расходились: потерявший право исполнитель был в списке с пустыми зонами."""
    from accounts.models import CompanyRole

    _free_world(world)
    ex = _staff(world["seller"], "ex@demo.test", [*MANAGER, "quote.visa_services"], 33)
    task = calc_tasks.latest_task(world["deal"].pk)
    CalcTaskAssignee.objects.create(task=task, crm_user_id=33, zone="services", user=ex)
    assert _zones(_mine(ex)[0]) == {"services": "assigned"}
    CompanyRole.objects.filter(name="Роль ex@demo.test").update(permissions=MANAGER)
    assert _mine(ex) == []


def test_assigned_superuser_is_not_in_mine_and_the_zone_stays_free_for_holders(world):  # noqa: F811
    _free_world(world)
    admin = _staff(world["seller"], "admin@demo.test", MANAGER, 34)
    admin.is_superuser = True
    admin.save(update_fields=["is_superuser"])
    task = calc_tasks.latest_task(world["deal"].pk)
    CalcTaskAssignee.objects.create(task=task, crm_user_id=34, zone="services", user=admin)
    assert _mine(admin) == []
    assert _zones(_mine(world["engineer"])[0]) == {"services": "free"}


def test_responsible_without_zones_keeps_the_request_with_empty_zones(world):  # noqa: F811
    _free_world(world)
    owner = _staff(world["seller"], "owner@demo.test", MANAGER, 35)
    world["deal"].manager = owner
    world["deal"].save(update_fields=["manager"])
    [row] = _mine(owner)
    assert row["my_zones"] == []


def test_mine_queries_do_not_grow_with_the_number_of_tasks(world):  # noqa: F811
    """Зоны сотрудника считаются одним набором запросов: добавка «Мои» к обычному списку не зависит от числа заданий."""
    from datetime import date

    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from crm.services.calculation import list_tasks_page

    _free_world(world)
    director = _staff(world["seller"], "director@demo.test", BOTH, 31)
    manager = _staff(world["seller"], "manager@demo.test", MANAGER, 36)

    def count(mine):
        with CaptureQueriesContext(connection) as ctx:
            list_tasks_page(director, mine=mine, state="open")
        return len(ctx)

    def grow(extra):
        for _ in range(extra):
            deal = _direct_deal(world, manager)
            calc_tasks.apply_without_resolution(deal, crm_user_id=36, due=date(2026, 12, 20))

    grow(4)
    mine_few, all_few = count(True), count(False)
    grow(20)
    mine_many, all_many = count(True), count(False)
    assert mine_many - mine_few == all_many - all_few, "зоны сотрудника не должны добавлять запросов на каждое задание"


def test_payment_terms_assignee_stays_in_mine_and_the_zone_is_shown(world):  # noqa: F811
    """Исполнитель зоны вне виз (условия оплаты) видит строку, как и раньше; зона в `my_zones` названа."""
    _free_world(world)
    accountant = _staff(world["seller"], "terms@demo.test", MANAGER, 37)
    task = calc_tasks.latest_task(world["deal"].pk)
    CalcTaskAssignee.objects.create(task=task, crm_user_id=37, zone="payment_terms", user=accountant)
    [row] = _mine(accountant)
    assert _zones(row) == {"payment_terms": "assigned"}

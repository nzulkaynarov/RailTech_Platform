"""RESP-CALC-HOME: «Мои» и «Главная» отбирают расчёт по одному правилу (`zone_access.my_zones`).

Зона нужна (в ней есть строки или КП ещё без строк), и человек — её исполнитель или держатель права свободной зоны.
Суперпользователь без ролей исполнителем не становится. Строка списка `mine=1` несёт `my_zones` — по нему «Главная» (BFF)
решает, чьё это задание, а не по роли шаблона."""

from __future__ import annotations

import pytest

from crm.models import CalcTaskAssignee, QuoteItem
from crm.services import calc_tasks
from crm.tests.test_calc import _api, _staff, world  # noqa: F401 — фикстура world
from crm.tests.test_calc_zone_assignee import MANAGER, _free_world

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
    assert [r["my_zones"] for r in _mine(world["engineer"])] == [[{"zone": "services", "kind": "free"}]]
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

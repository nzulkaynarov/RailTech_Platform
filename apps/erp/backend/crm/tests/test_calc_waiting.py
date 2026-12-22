"""REQ-WAITING: «Сейчас ждём» в карточке заявки — кто держит шаг и «Напомнить» (не чаще раза в час на шаг)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from crm.models import ActivityLog
from crm.tests.test_calc import _api, _priced, _sheet, _started, _url, world  # noqa: F401 — фикстура world
from notifications.models import Notification

pytestmark = pytest.mark.django_db


def _remind(world, user="supply"):  # noqa: F811
    return _api(world[user]).post(_url(world, "remind/"))


def test_lines_without_visa_wait_for_the_zone_executor(world):  # noqa: F811
    _started(world)
    waiting = _sheet(world, world["supply"])["waiting"]
    assert waiting["step"] == "calc"
    # товары держит сам ответственный (supply) — это его ход; ждут инженера по услугам
    assert [(h["name"], h["zone"]) for h in waiting["holders"]] == [("Engineer", "services")]
    assert waiting["since"] and waiting["remindable"] is True and waiting["missing_zones"] == []


def test_zone_without_an_executor_is_led_by_its_holders(world):  # noqa: F811
    from crm.models import CalcTaskAssignee

    _started(world)
    CalcTaskAssignee.objects.filter(zone="services").delete()
    waiting = _sheet(world, world["supply"])["waiting"]
    # RESP-CALC: свободную зону ведут держатели права зоны, ждём их; «не назначен» — только когда держателей нет
    assert [(h["name"], h["zone"]) for h in waiting["holders"]] == [("Engineer", "services")]
    assert waiting["missing_zones"] == [] and waiting["remindable"] is True


def test_nothing_to_show_when_the_move_is_the_managers(world):  # noqa: F811
    assert _sheet(world, world["supply"])["waiting"] is None  # расчёт не начат
    goods_id, service_id = _priced(world)
    assert _sheet(world, world["supply"])["waiting"]["step"] == "calc"
    assert _api(world["supply"]).post(_url(world, f"lines/{goods_id}/visa/")).status_code == 200
    assert _api(world["engineer"]).post(_url(world, f"lines/{service_id}/visa/")).status_code == 200
    assert _sheet(world, world["supply"])["waiting"] is None  # все визы стоят: дальше «Расчёт готов» — ход менеджера


def test_remind_notifies_the_executor_and_names_the_time(world):  # noqa: F811
    _started(world)
    response = _remind(world)
    assert response.status_code == 200, response.json()
    sent = Notification.objects.filter(event_code="calc.waiting_reminded")
    assert [n.user_id for n in sent] == [world["engineer"].pk]
    waiting = _sheet(world, world["supply"])["waiting"]
    # кнопка остаётся (ответственный и есть кому), но «снова можно с…» названо
    assert waiting["last_reminded_at"] and waiting["remindable"] is True and waiting["remind_available_at"]


def test_second_remind_within_an_hour_is_429_and_after_an_hour_goes(world):  # noqa: F811
    _started(world)
    assert _remind(world).status_code == 200
    again = _remind(world)
    assert again.status_code == 429 and again.json()["detail"] == "REMIND_TOO_SOON"
    assert again.json()["retry_after_seconds"] > 0
    assert Notification.objects.filter(event_code="calc.waiting_reminded").count() == 1
    ActivityLog.objects.filter(event_code="calc.waiting_reminded").update(
        timestamp=timezone.now() - timedelta(minutes=61)
    )
    assert _remind(world).status_code == 200
    assert Notification.objects.filter(event_code="calc.waiting_reminded").count() == 2


def test_only_those_who_act_on_the_request_may_remind(world):  # noqa: F811
    _started(world)
    # RESP-3: напомнить может ведущий и держатель `deal.manage` (инженер); читатель заявки — нет
    assert _remind(world, "accountant").status_code == 403
    assert _sheet(world, world["accountant"])["waiting"]["remindable"] is False


def test_request_without_a_task_waits_for_the_resolution_and_nobody_is_named(world):  # noqa: F811
    from crm.models import CalcTask

    CalcTask.objects.filter(deal=world["deal"]).delete()
    card = _api(world["supply"]).get(_url(world, "request/"))
    assert card.status_code == 200, card.json()
    waiting = card.json()["waiting"]
    assert waiting["step"] == "resolution" and waiting["holders"] == [] and waiting["remindable"] is False

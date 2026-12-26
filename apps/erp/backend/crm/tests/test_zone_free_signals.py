"""ZONE-EXEC-2: a free costing zone tells the truth in every state and somebody is always told.

World (`test_calc.world`): `supply` is the only holder of the goods right, `engineer` of the services right; `crowd` adds
two more holders of the services right and a lead who holds neither zone right.
"""

from __future__ import annotations

import uuid

import pytest
from integration.services.provision import provision_crm_user, revoke_crm_user_sessions

from accounts.models import CustomUser
from crm.models import CalcTaskAssignee
from crm.services import calc_tasks, zone_access
from crm.tests.test_calc import _api, _sheet, _staff, _started, _url, world  # noqa: F401 — фикстура world
from crm.tests.test_calc_signal import (  # noqa: F401 — фикстура crowd
    ASSIGNED,
    ENGINEER_RIGHTS,
    LEAD,
    MISSING,
    _direct,
    _resolve,
    _resolved,
    crowd,
)
from notifications import done
from notifications.models import Notification

pytestmark = pytest.mark.django_db

REMINDED = "calc.waiting_reminded"
BOTH_ZONES = ["quote.build", "quote.visa_goods", "quote.visa_services"]


def _person(email):
    return CustomUser.objects.get(email=email)


def _unread(user, code=ASSIGNED):
    return list(Notification.objects.filter(user=user, event_code=code, is_read=False))


def _told(deal):
    rows = Notification.objects.filter(deal=deal, is_read=False, event_code__in=(ASSIGNED, MISSING))
    return sorted(rows.values_list("user__email", "event_code"))


def _take(deal, user, zone="services"):
    response = _api(user).post(f"/api/v1/calc/{deal.pk}/zones/{zone}/executor/", {}, format="json")
    assert response.status_code == 200, response.data
    return response


def _read_bell(user):
    done.reconcile(user)


def _one_person_on_both_zones(world):  # noqa: F811
    _started(world)
    both = _staff(world["seller"], "both@demo.test", BOTH_ZONES, 60)
    task = calc_tasks.latest_task(world["deal"].pk)
    CalcTaskAssignee.objects.filter(task=task).delete()
    for zone in ("goods", "services"):
        CalcTaskAssignee.objects.create(task=task, crm_user_id=60, zone=zone, user=both)
    return both


def test_one_person_on_both_zones_leads_both_and_neither_is_free(world, crowd):  # noqa: F811
    _one_person_on_both_zones(world)
    waiting = _sheet(world, world["supply"])["waiting"]
    assert [(h["name"], h["zone"]) for h in waiting["holders"]] == [("Both", "goods"), ("Both", "services")]
    assert waiting["missing_zones"] == []


def test_a_reminder_goes_once_to_the_one_who_leads_both_zones(world, crowd):  # noqa: F811
    both = _one_person_on_both_zones(world)
    assert _api(world["supply"]).post(_url(world, "remind/")).status_code == 200
    [row] = Notification.objects.filter(event_code=REMINDED)
    assert row.user_id == both.pk and row.event_params["zones"] == ["goods", "services"]


def _released_world(world, lead_rights=LEAD):  # noqa: F811
    """`engineer` got the task as the only holder, then a second holder appeared, took the zone, and the bell closed the
    first one's row."""
    lead = _staff(world["seller"], "lead@demo.test", lead_rights, 40)
    deal, _ = _direct(world, lead, 40)
    second = _staff(world["seller"], "second@demo.test", ENGINEER_RIGHTS, 42)
    _take(deal, second)
    return deal, lead, second


@pytest.mark.parametrize("closed_first", [True, False], ids=["row closed: taken by another", "row still unread"])
def test_disabling_a_zone_only_executor_tells_the_one_who_can_take_it(world, closed_first):  # noqa: F811
    deal, _lead, second = _released_world(world)
    engineer = world["engineer"]
    if closed_first:
        _read_bell(engineer)
        assert _unread(engineer) == []
    assert revoke_crm_user_sessions(42)
    [row] = _unread(engineer)
    assert row.deal_id == deal.pk and row.event_params["zones"] == ["services"]
    _read_bell(engineer)
    assert len(_unread(engineer)) == 1
    total = Notification.objects.count()
    assert revoke_crm_user_sessions(42)  # the same release again tells nobody
    assert Notification.objects.count() == total


def test_two_zones_released_at_once_tell_each_holder_once(world):  # noqa: F811
    lead = _staff(world["seller"], "lead@demo.test", LEAD, 40)
    deal, _ = _direct(world, lead, 40)
    both = _staff(world["seller"], "both@demo.test", BOTH_ZONES, 60)
    for zone in ("goods", "services"):
        _take(deal, both, zone)
    for user in (world["supply"], world["engineer"]):
        _read_bell(user)
    assert revoke_crm_user_sessions(60)
    assert _told(deal) == [("engineer@demo.test", ASSIGNED), ("supply@demo.test", ASSIGNED)]


def test_a_released_zone_with_several_holders_asks_the_lead_only(world, crowd):  # noqa: F811
    deal, _ = _direct(world, crowd, 40)
    _take(deal, _person("engineer2@demo.test"))
    assert revoke_crm_user_sessions(42)
    assert _told(deal) == [("lead@demo.test", MISSING), ("supply@demo.test", ASSIGNED)]
    row = Notification.objects.get(deal=deal, event_code=MISSING, is_read=False)
    assert row.event_params["zones"] == ["services"] and "Engineer2" not in row.message


def test_a_zone_taken_over_without_the_request_tells_the_successor(world, crowd):  # noqa: F811
    deal, _ = _direct(world, crowd, 40)
    _take(deal, _person("engineer2@demo.test"))
    Notification.objects.all().delete()
    assert revoke_crm_user_sessions(42, transfer_to=43)
    assert _told(deal) == [("engineer3@demo.test", ASSIGNED)]


def test_a_resolution_that_drops_the_executor_tells_who_can(world, crowd):  # noqa: F811
    letter = uuid.uuid4()
    deal, _ = _resolved(world, crowd, [(11, "goods"), (42, "services")], letter=letter)
    _resolve(deal, [(11, "goods")], director=3, letter=letter, minutes=5)
    assert ("lead@demo.test", MISSING) in _told(deal)


def test_a_zone_right_taken_away_releases_the_zone_and_tells_who_can(world):  # noqa: F811
    lead = _staff(world["seller"], "lead@demo.test", LEAD, 40)
    deal, _ = _direct(world, lead, 40)
    data = {
        "crm_user_id": 77,
        "email": "synced@demo.test",
        "name": "Synced",
        "role": "backoffice",
        "permissions": ENGINEER_RIGHTS,
    }
    provision_crm_user(data)
    _take(deal, _person("synced@demo.test"))
    _read_bell(world["engineer"])
    provision_crm_user({**data, "permissions": ["quote.build"]})
    [row] = _unread(world["engineer"])
    assert row.event_params["zones"] == ["services"]


def test_who_can_names_only_platform_employees(world, crowd):  # noqa: F811
    _staff(world["seller"], "ghost@demo.test", ENGINEER_RIGHTS)  # an ERP account CRM never provisioned
    robot = _staff(world["seller"], "robot@demo.test", ENGINEER_RIGHTS, 66)
    robot.is_service = True
    robot.save(update_fields=["is_service"])
    expected = ["Engineer", "Engineer2", "Engineer3"]
    assert [p["name"] for p in zone_access.who_can("quote.visa_services")] == expected
    assert [p["name"] for p in zone_access.who_can_any(["quote.visa_services"])] == expected
    deal, _ = _direct(world, crowd, 40)
    row = Notification.objects.get(deal=deal, event_code=MISSING)
    assert "Ghost" not in row.message and "Взять могут: Engineer, Engineer2 и ещё 1." in row.message


def test_an_account_outside_the_platform_does_not_count_as_a_second_holder(world):  # noqa: F811
    _staff(world["seller"], "ghost@demo.test", ENGINEER_RIGHTS)
    lead = _staff(world["seller"], "lead@demo.test", LEAD, 40)
    deal, _ = _direct(world, lead, 40)
    assert _told(deal) == [("engineer@demo.test", ASSIGNED), ("supply@demo.test", ASSIGNED)]


def test_a_reminder_row_leaves_once_a_colleague_takes_the_zone(world, crowd):  # noqa: F811
    _started(world)
    CalcTaskAssignee.objects.filter(task=calc_tasks.latest_task(world["deal"].pk), zone="services").delete()
    assert _api(world["supply"]).post(_url(world, "remind/")).status_code == 200
    engineer, second = world["engineer"], _person("engineer2@demo.test")
    _read_bell(engineer)
    assert len(_unread(engineer, REMINDED)) == 1
    _take(world["deal"], second)
    for user in (engineer, second):
        _read_bell(user)
    assert _unread(engineer, REMINDED) == [] and len(_unread(second, REMINDED)) == 1


def test_a_short_bell_row_promises_no_people_when_nobody_holds_the_right(world, monkeypatch):  # noqa: F811
    from accounts.models import CompanyRole

    lead = _staff(world["seller"], "lead@demo.test", LEAD, 40)
    _staff(world["seller"], "owner@demo.test", ["team.manage"], 90)
    for role in CompanyRole.objects.all():
        role.permissions = [p for p in role.permissions if p != "quote.visa_services"]
        role.save(update_fields=["permissions"])
    monkeypatch.setattr(calc_tasks, "BELL_TEXT", 75)
    deal, _ = _direct(world, lead, 40)
    text = Notification.objects.get(deal=deal, event_code=MISSING).message
    assert "кто выдаст" in text and "взять" not in text.lower()

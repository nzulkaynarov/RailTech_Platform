"""ZONE-EXEC-2: a free costing zone tells the truth in every state and somebody is always told.

World (`test_calc.world`): `supply` is the only holder of the goods right, `engineer` of the services right; `crowd` adds
two more holders of the services right and a lead who holds neither zone right.
"""

from __future__ import annotations

import uuid
from datetime import date

import pytest
from integration.models import CrmUserMapping
from integration.services.provision import provision_crm_user, revoke_crm_user_sessions

from accounts.models import CustomUser
from crm.models import CalcTaskAssignee, DealStage
from crm.services import calc_tasks, zone_access
from crm.tests.test_calc import _api, _sheet, _staff, _started, _url, world  # noqa: F401 — фикстура world
from crm.tests.test_calc_signal import (  # noqa: F401 — фикстура crowd
    ASSIGNED,
    ENGINEER_RIGHTS,
    LEAD,
    MISSING,
    _deal,
    _direct,
    _resolve,
    _resolved,
    _strip_appointers,
    crowd,
)
from crm.tests.zone_invariant import assert_every_waiting_zone_is_told, zone_invariant  # noqa: F401 — фикстура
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


@pytest.mark.by_hand
def test_one_person_on_both_zones_leads_both_and_neither_is_free(world, crowd):  # noqa: F811
    _one_person_on_both_zones(world)
    waiting = _sheet(world, world["supply"])["waiting"]
    assert [(h["name"], h["zone"]) for h in waiting["holders"]] == [("Both", "goods"), ("Both", "services")]
    assert waiting["missing_zones"] == []


@pytest.mark.by_hand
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
    assert_every_waiting_zone_is_told(deal)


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
    assert_every_waiting_zone_is_told(deal)


def test_a_released_zone_with_several_holders_asks_the_lead_only(world, crowd):  # noqa: F811
    deal, _ = _direct(world, crowd, 40)
    _take(deal, _person("engineer2@demo.test"))
    assert revoke_crm_user_sessions(42)
    assert _told(deal) == [("lead@demo.test", MISSING), ("supply@demo.test", ASSIGNED)]
    row = Notification.objects.get(deal=deal, event_code=MISSING, is_read=False)
    assert row.event_params["zones"] == ["services"] and "Engineer2" not in row.message
    assert_every_waiting_zone_is_told(deal)


def test_a_zone_taken_over_without_the_request_tells_the_successor(world, crowd):  # noqa: F811
    deal, _ = _direct(world, crowd, 40)
    _take(deal, _person("engineer2@demo.test"))
    Notification.objects.exclude(user=world["supply"]).delete()
    assert revoke_crm_user_sessions(42, transfer_to=43)
    assert _told(deal) == [("engineer3@demo.test", ASSIGNED), ("supply@demo.test", ASSIGNED)]
    assert_every_waiting_zone_is_told(deal)


def test_a_resolution_that_drops_the_executor_tells_who_can(world, crowd):  # noqa: F811
    letter = uuid.uuid4()
    deal, _ = _resolved(world, crowd, [(11, "goods"), (42, "services")], letter=letter)
    _resolve(deal, [(11, "goods")], director=3, letter=letter, minutes=5)
    assert ("lead@demo.test", MISSING) in _told(deal)
    assert_every_waiting_zone_is_told(deal)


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
    assert_every_waiting_zone_is_told(deal)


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


SUPPLY_RIGHTS = ["quote.build", "quote.visa_goods"]


@pytest.fixture
def crowds(world, crowd):  # noqa: F811
    """Several holders on BOTH zones: a free zone of either has no single person."""
    _staff(world["seller"], "supply2@demo.test", SUPPLY_RIGHTS, 71)
    return crowd


def _asked(deal):
    """Unread «нужен исполнитель» of the request: (who, zones)."""
    rows = Notification.objects.filter(deal=deal, event_code=MISSING, is_read=False)
    return sorted((row.user.email, row.event_params["zones"]) for row in rows)


def _both_open_then_services_taken(world, lead, taker):  # noqa: F811
    deal, _ = _direct(world, lead, 40)
    assert _asked(deal) == [("lead@demo.test", ["goods", "services"])]
    _take(deal, _person(taker))
    assert _asked(deal) == [("lead@demo.test", ["goods"])]
    return deal


def _goods_stay_told(deal):
    """Services are taken again: the row narrows to the goods that are still free."""
    _take(deal, _person("engineer3@demo.test"))
    assert _asked(deal) == [("lead@demo.test", ["goods"])]
    assert_every_waiting_zone_is_told(deal)


def test_a_disabled_executor_keeps_the_other_waiting_zone_in_the_row(world, crowds):  # noqa: F811
    deal = _both_open_then_services_taken(world, crowds, "engineer2@demo.test")
    assert revoke_crm_user_sessions(42)
    assert _asked(deal) == [("lead@demo.test", ["goods", "services"])]
    assert_every_waiting_zone_is_told(deal)
    _goods_stay_told(deal)


def test_a_repeated_resolution_keeps_the_other_waiting_zone_in_the_row(world, crowds):  # noqa: F811
    letter = uuid.uuid4()
    deal, _ = _resolved(world, crowds, [(40, "goods"), (42, "services")], letter=letter)
    assert _asked(deal) == [("lead@demo.test", ["goods"])]
    _resolve(deal, [(40, "payment_terms")], director=3, letter=letter, minutes=5)
    assert _asked(deal) == [("lead@demo.test", ["goods", "services"])]
    assert_every_waiting_zone_is_told(deal)
    _goods_stay_told(deal)


def test_a_right_taken_away_keeps_the_other_waiting_zone_in_the_row(world, crowds):  # noqa: F811
    provision_crm_user(_synced())
    deal = _both_open_then_services_taken(world, crowds, "synced@demo.test")
    provision_crm_user({**_synced(), "permissions": ["quote.build"]})
    assert _asked(deal) == [("lead@demo.test", ["goods", "services"])]
    assert_every_waiting_zone_is_told(deal)
    _goods_stay_told(deal)


def _synced():
    return {
        "crm_user_id": 77,
        "email": "synced@demo.test",
        "name": "Synced",
        "role": "backoffice",
        "permissions": ENGINEER_RIGHTS,
    }


def _six_managers(world, taker):  # noqa: F811
    deals = []
    for n in range(6):
        manager = _staff(world["seller"], f"mgr{n}@demo.test", LEAD, 200 + n)
        deals.append(_direct(world, manager, 200 + n)[0])
    for deal in deals:
        _take(deal, _person(taker))
    Notification.objects.all().delete()
    return deals


def _assert_every_manager_told(deals):
    for n, deal in enumerate(deals):
        assert _asked(deal) == [(f"mgr{n}@demo.test", ["services"])]
        message = Notification.objects.get(deal=deal, event_code=MISSING).message
        assert "Ещё заявок" not in message and "переданных" not in message


def test_the_cap_is_per_recipient_when_an_executor_is_disabled(world, crowd):  # noqa: F811
    deals = _six_managers(world, "engineer2@demo.test")
    assert revoke_crm_user_sessions(42)
    _assert_every_manager_told(deals)


def test_the_cap_is_per_recipient_when_a_right_is_taken_away(world, crowd):  # noqa: F811
    provision_crm_user(_synced())
    deals = _six_managers(world, "synced@demo.test")
    provision_crm_user({**_synced(), "permissions": ["quote.build"]})
    _assert_every_manager_told(deals)


def test_a_recipient_over_the_cap_is_not_told_the_requests_were_handed_over(world, crowd):  # noqa: F811
    deals = [_direct(world, crowd, 40)[0] for _ in range(5)]
    for deal in deals:
        _take(deal, _person("engineer2@demo.test"))
    Notification.objects.all().delete()
    assert revoke_crm_user_sessions(42)
    messages = [n.message for n in Notification.objects.filter(event_code=MISSING).order_by("pk")]
    assert len(messages) == calc_tasks.UNATTENDED_CAP
    assert [m.endswith(" Ещё заявок: 2 (в «Заявках»).") for m in messages] == [False, False, True]


def test_the_executor_request_passes_over_an_account_outside_the_platform(world, crowd):  # noqa: F811
    _strip_appointers()
    _staff(world["seller"], "ghosthead@demo.test", ["deal.assign"])  # never provisioned from CRM
    _staff(world["seller"], "runner@demo.test", ["deal.manage"], 91)
    deal, _ = _direct(world, crowd, 40)
    _take(deal, _person("engineer2@demo.test"))
    type(deal).objects.filter(pk=deal.pk).update(manager=None, assigned_to=None)
    Notification.objects.all().delete()
    assert revoke_crm_user_sessions(42)
    assert [who for who, _zones in _asked(deal)] == ["runner@demo.test"]


def test_a_request_over_the_cap_still_updates_the_row_it_already_has(world, crowds):  # noqa: F811
    deals = [_deal(world, crowds) for _ in range(5)]  # not `_direct`: it wipes the rows of the earlier requests
    for deal in deals:
        calc_tasks.apply_without_resolution(deal, crm_user_id=40, due=date(2026, 12, 30), actor_id=None)
        _take(deal, _person("engineer2@demo.test"))
        assert _asked(deal) == [("lead@demo.test", ["goods"])]
    assert revoke_crm_user_sessions(42)
    for deal in deals:
        assert _asked(deal) == [("lead@demo.test", ["goods", "services"])]


def _given(deal, email):
    rows = Notification.objects.filter(deal=deal, event_code=ASSIGNED, is_read=False, user__email=email)
    return [row.event_params["zones"] for row in rows]


def _goods_with_two_holders(world):  # noqa: F811
    return _staff(world["seller"], "both@demo.test", BOTH_ZONES, 72)


def test_the_only_goods_holder_left_by_a_disabled_one_is_told(world, crowd):  # noqa: F811
    both = _goods_with_two_holders(world)
    deal, _ = _direct(world, crowd, 40)
    _take(deal, both)
    assert _asked(deal) == [("lead@demo.test", ["goods"])]
    assert revoke_crm_user_sessions(72)
    assert _asked(deal) == [("lead@demo.test", ["services"])]
    assert _given(deal, "supply@demo.test") == [["goods"]]
    assert_every_waiting_zone_is_told(deal)


def test_the_only_goods_holder_left_by_a_right_taken_away_is_told(world, crowd):  # noqa: F811
    data = {**_synced(), "permissions": BOTH_ZONES}
    provision_crm_user(data)
    deal, _ = _direct(world, crowd, 40)
    _take(deal, _person("synced@demo.test"))
    provision_crm_user({**data, "permissions": ["quote.build"]})
    assert _asked(deal) == [("lead@demo.test", ["services"])]
    assert _given(deal, "supply@demo.test") == [["goods"]]
    assert_every_waiting_zone_is_told(deal)


def test_goods_holders_dropped_earlier_and_the_row_rewritten_for_services(world, crowd):  # noqa: F811
    both = _goods_with_two_holders(world)
    provision_crm_user(_synced())
    deal, _ = _direct(world, crowd, 40)
    _take(deal, _person("synced@demo.test"))
    CrmUserMapping.objects.filter(user=both).delete()  # one goods holder fewer, with no signal about it
    assert _asked(deal) == [("lead@demo.test", ["goods"])]
    provision_crm_user({**_synced(), "permissions": ["quote.build"]})
    assert _asked(deal) == [("lead@demo.test", ["services"])]
    assert _given(deal, "supply@demo.test") == [["goods"]]
    assert_every_waiting_zone_is_told(deal)


def test_a_take_over_keeps_the_other_zone_named_and_rings_nobody(world, crowd):  # noqa: F811
    both = _goods_with_two_holders(world)
    deal, _ = _direct(world, crowd, 40)
    CrmUserMapping.objects.filter(user=both).delete()
    before = Notification.objects.count()
    _take(deal, _person("engineer2@demo.test"))
    assert _asked(deal) == [("lead@demo.test", ["goods"])]
    assert Notification.objects.count() == before
    assert_every_waiting_zone_is_told(deal)


def test_an_account_outside_the_platform_cannot_receive_a_request(world):  # noqa: F811
    _staff(world["seller"], "ghost@demo.test", ["quote.send"])
    response = _api(world["supply"]).post(
        _url(world, "executor/"), {"executor": _person("ghost@demo.test").pk}, format="json"
    )
    assert response.status_code == 400 and response.json()["detail"] == "EXECUTOR_NOT_ELIGIBLE"


def _sup2(world):  # noqa: F811
    return _staff(world["seller"], "supply2@demo.test", SUPPLY_RIGHTS, 71)


def _read(deal, email="lead@demo.test"):
    assert Notification.objects.filter(deal=deal, user__email=email, is_read=False).update(is_read=True)


def test_the_only_holder_who_resolves_his_zone_away_leaves_it_in_the_row(world, crowd):  # noqa: F811
    letter = uuid.uuid4()
    # the director is `supply` (crm 11), the only goods holder: first he keeps the goods, then he drops them
    deal, _ = _resolved(world, crowd, [(11, "goods"), (42, "services")], director=11, letter=letter)
    _resolve(deal, [(40, "services")], director=11, letter=letter, minutes=5)
    assert _asked(deal) == [("lead@demo.test", ["goods", "services"])]
    assert _given(deal, "supply@demo.test") == []  # nothing about his own action


@pytest.mark.parametrize("second", [False, True], ids=["one holder", "two holders"])
def test_a_zone_the_resolution_did_not_name_is_told(world, crowd, second):  # noqa: F811
    if second:
        _sup2(world)
    deal, _ = _resolved(world, crowd, [(42, "services")])
    if second:
        assert _asked(deal) == [("lead@demo.test", ["goods"])]
    else:
        assert _given(deal, "supply@demo.test") == [["goods"]]


def test_a_read_row_and_holders_shrunk_to_one_tell_that_one(world, crowd):  # noqa: F811
    _sup2(world)
    deal, _ = _direct(world, crowd, 40)
    _read(deal)
    revoke_crm_user_sessions(71)
    assert _given(deal, "supply@demo.test") == [["goods"]]
    assert _asked(deal) == []  # the services have not changed: the lead is not rung again


@pytest.mark.parametrize("off", ["disabled", "right taken away"])
def test_the_only_holder_who_was_told_and_never_took_it_leaves(world, off):  # noqa: F811
    lead = _staff(world["seller"], "lead@demo.test", LEAD, 40)
    CrmUserMapping.objects.filter(user=world["engineer"]).delete()
    provision_crm_user(_synced())
    deal, _ = _direct(world, lead, 40)
    assert _given(deal, "synced@demo.test") == [["services"]]
    if off == "disabled":
        revoke_crm_user_sessions(77)
    else:
        provision_crm_user({**_synced(), "permissions": ["quote.build"]})
        assert _given(deal, "synced@demo.test") == []
    assert _asked(deal) == [("lead@demo.test", ["services"])]


def test_an_unchanged_zone_never_rings_a_person_who_read_about_it(world, crowd):  # noqa: F811
    deal, _ = _direct(world, crowd, 40)
    _read(deal)
    _read(deal, "supply@demo.test")
    before = Notification.objects.count()
    revoke_crm_user_sessions(43)  # services still have two holders
    provision_crm_user({**_synced(), "permissions": ["quote.build"]})
    assert Notification.objects.count() == before


def test_a_read_task_of_a_zone_taken_and_freed_rings_again(world):  # noqa: F811
    lead = _staff(world["seller"], "lead@demo.test", LEAD, 40)
    deal, _ = _direct(world, lead, 40)
    _read(deal, "engineer@demo.test")
    second = _staff(world["seller"], "second@demo.test", ENGINEER_RIGHTS, 42)
    _take(deal, second)
    revoke_crm_user_sessions(42)
    assert _given(deal, "engineer@demo.test") == [["services"]]


def test_a_holder_who_becomes_a_platform_employee_is_told_and_the_row_narrows(world):  # noqa: F811
    lead = _staff(world["seller"], "lead@demo.test", LEAD, 40)
    CrmUserMapping.objects.filter(user=world["engineer"]).delete()
    deal, _ = _direct(world, lead, 40)
    assert _asked(deal) == [("lead@demo.test", ["services"])]
    provision_crm_user(_synced())
    assert _given(deal, "synced@demo.test") == [["services"]]
    assert _asked(deal) == []


def test_one_more_platform_employee_rewrites_the_row_and_rings_nobody(world, crowd):  # noqa: F811
    deal, _ = _direct(world, crowd, 40)
    before = Notification.objects.count()
    provision_crm_user(_synced())
    assert Notification.objects.count() == before
    assert "и ещё 2" in Notification.objects.get(deal=deal, event_code=MISSING).message


@pytest.mark.parametrize("read", [False, True], ids=["unread", "read"])
def test_a_right_granted_to_a_second_person_keeps_the_task_of_the_first(world, read):  # noqa: F811
    lead = _staff(world["seller"], "lead@demo.test", LEAD, 40)
    deal, _ = _direct(world, lead, 40)
    if read:
        _read(deal, "engineer@demo.test")
    before = Notification.objects.count()
    provision_crm_user(_synced())
    assert Notification.objects.count() == before


def _forget_the_marker():
    """The rows as they were before the rollout: read, without «the situation when written»."""
    for row in Notification.objects.filter(event_code__in=(ASSIGNED, MISSING)):
        row.event_params = {k: v for k, v in row.event_params.items() if k != "state"}
        row.is_read = True
        row.save()


def _new(world, lead):  # noqa: F811
    deal = _deal(world, lead)
    calc_tasks.apply_without_resolution(deal, crm_user_id=40, due=date(2026, 12, 30), actor_id=None)
    return deal


@pytest.mark.parametrize("asked", [True, False], ids=["with rows of the responsible", "tasks only"])
def test_the_first_change_after_the_rollout_rings_nobody_about_what_was_read(world, crowd, asked):  # noqa: F811
    if not asked:  # the only engineer: every request is told by «Задание»
        revoke_crm_user_sessions(42)
        revoke_crm_user_sessions(43)
        Notification.objects.all().delete()
    for _ in range(8):
        _new(world, crowd)
    _forget_the_marker()
    before = Notification.objects.count()
    for rights in (["deal.assign", *LEAD], LEAD, ["quote.build", "quote.visa_goods"], LEAD):
        provision_crm_user({**_synced(), "permissions": rights})
        assert Notification.objects.filter(is_read=False, event_code__in=(ASSIGNED, MISSING)).count() == 0
        assert Notification.objects.count() == before


@pytest.mark.parametrize("zone", ["services", "payment_terms"])
def test_a_hand_over_announces_no_zone_of_an_earlier_letter(world, crowd, zone):  # noqa: F811
    deal, _ = _resolved(world, crowd, [(42, zone)], letter=uuid.uuid4())
    _resolve(deal, [(12, zone), (11, "goods")], director=3, letter=uuid.uuid4(), minutes=60)
    Notification.objects.all().update(is_read=True)
    assert revoke_crm_user_sessions(42, transfer_to=43)
    assert _given(deal, "engineer3@demo.test") == []


@pytest.mark.parametrize("stage", ["CLOSED_LOST", "CLOSED_WON"])
def test_a_resolution_updated_on_a_closed_request_tells_the_named_executor_only(world, crowd, stage):  # noqa: F811
    letter = uuid.uuid4()
    deal, _ = _resolved(world, crowd, [(42, "services")], letter=letter)
    type(deal).objects.filter(pk=deal.pk).update(stage=DealStage.objects.get(code=stage))
    Notification.objects.all().delete()
    _resolve(deal, [(43, "services")], director=3, letter=letter, minutes=9)
    assert _told(deal) == [("engineer3@demo.test", ASSIGNED)]


def test_a_row_read_after_the_zone_changed_and_changed_back_is_still_a_notice(world, crowd):  # noqa: F811
    revoke_crm_user_sessions(43)
    revoke_crm_user_sessions(42)
    provision_crm_user(_synced())
    deal, _ = _direct(world, crowd, 40)
    provision_crm_user({**_synced(), "permissions": ["quote.build"]})
    provision_crm_user(_synced())
    Notification.objects.all().update(is_read=True)
    before = Notification.objects.filter(deal=deal).count()
    for n in range(3):
        provision_crm_user({**_synced(), "crm_user_id": 400 + n, "email": f"n{n}@demo.test", "permissions": LEAD})
    assert Notification.objects.filter(deal=deal).count() == before


def test_the_task_of_an_executor_a_resolution_removed_closes_when_others_can_take_it(world, crowd):  # noqa: F811
    letter = uuid.uuid4()
    deal, _ = _resolved(world, crowd, [(42, "services")], letter=letter)
    _resolve(deal, [(11, "goods")], director=3, letter=letter, minutes=9)
    assert _given(deal, "engineer2@demo.test") == []
    assert _asked(deal) == [("lead@demo.test", ["services"])]


def test_one_change_sends_a_person_three_tasks_at_most(world, crowd):  # noqa: F811
    deals = [_new(world, crowd) for _ in range(12)]
    Notification.objects.filter(event_code=MISSING).update(is_read=True)
    revoke_crm_user_sessions(42)
    Notification.objects.all().update(is_read=True)
    revoke_crm_user_sessions(43)  # services: three engineers, one left
    rows = Notification.objects.filter(event_code=ASSIGNED, is_read=False, user=world["engineer"]).order_by("pk")
    services = sum(1 for deal in deals if calc_tasks.zones_without_executor(deal, calc_tasks.latest_task(deal.pk)))
    assert len(rows) == calc_tasks.UNATTENDED_CAP
    assert ["Ещё заявок" in row.message for row in rows] == [False, False, True]
    cut = services - calc_tasks.UNATTENDED_CAP
    assert rows[2].message.startswith("Расчёт по заявке ")
    assert rows[2].message.endswith(f" Ещё заявок: {cut} (ждут расчёта в «Задачах»).")


def _sent_before_the_rollout():
    """Rows as they are on the day of the rollout: read, without the `state` marker."""
    for row in Notification.objects.filter(event_code__in=(ASSIGNED, MISSING)):
        row.event_params = {k: v for k, v in row.event_params.items() if k != "state"}
        row.is_read = True
        row.save(update_fields=["event_params", "is_read"])


@pytest.mark.parametrize("takers", ["one", "several"])
@pytest.mark.parametrize("how", ["disabled", "right", "resolution", "new letter"])
def test_an_old_read_row_is_no_notice_of_a_zone_taken_since(world, crowd, takers, how):  # noqa: F811
    """The zone waited when the row was sent, then had an executor, and this change takes him away."""
    if takers == "one":
        revoke_crm_user_sessions(42)
        revoke_crm_user_sessions(43)
    letter = uuid.uuid4()
    deal, _ = _resolved(world, crowd, [(11, "goods")], letter=letter)
    provision_crm_user(_synced())
    _take(deal, _person("synced@demo.test"))
    _sent_before_the_rollout()
    if how == "disabled":
        revoke_crm_user_sessions(77)
    elif how == "right":
        provision_crm_user({**_synced(), "permissions": ["quote.build"]})
    elif how == "resolution":
        _resolve(deal, [(11, "goods")], director=3, letter=letter, minutes=9)
    else:
        _resolve(deal, [(11, "goods")], director=3, letter=uuid.uuid4(), minutes=9)
    told = Notification.objects.filter(deal=deal, is_read=False, event_code__in=(ASSIGNED, MISSING))
    # a resolution removes him from the zone but not his right: then two can take it
    kind = ASSIGNED if takers == "one" and how in ("disabled", "right") else MISSING
    assert [row.event_code for row in told if "services" in row.event_params["zones"]] == [kind]

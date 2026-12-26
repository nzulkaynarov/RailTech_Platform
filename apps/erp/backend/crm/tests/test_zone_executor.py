"""ZONE-EXEC-1: a free costing zone gets its executor by «Взять расчёт» or «Назначить исполнителя».

World (`test_calc.world`): `supply` is the only holder of the goods right, `engineer` of the services right; `crowd` adds
two more holders of the services right and a lead who holds neither zone right, so a services zone stays free.
"""

from __future__ import annotations

import uuid

import pytest

from crm.models import ActivityLog, CalcTaskAssignee, DealStage
from crm.services import calc_tasks, calc_zone_executor
from crm.tests.test_calc import _api, _priced, _staff, _url, world  # noqa: F401 — фикстура world
from crm.tests.test_calc_signal import crowd  # noqa: F401 — фикстура
from crm.tests.test_calc_signal import (  # noqa: F401 — фикстура crowd
    ASSIGNED,
    ENGINEER_RIGHTS,
    MISSING,
    _direct,
    _resolve,
    _resolved,
    _rows,
)
from crm.tests.zone_invariant import zone_invariant  # noqa: F401 — autouse fixture
from notifications import done
from notifications.models import Notification

pytestmark = pytest.mark.django_db

ASSIGNER = ["deal.assign", "quote.build"]


def _person(email):
    from accounts.models import CustomUser

    return CustomUser.objects.get(email=email)


def _name(world, deal, user, zone="services", executor=None):  # noqa: F811
    body = {} if executor is None else {"executor": executor.pk}
    return _api(user).post(f"/api/v1/calc/{deal.pk}/zones/{zone}/executor/", body, format="json")


def _executors(deal, zone="services"):
    task = calc_tasks.latest_task(deal.pk)
    return list(CalcTaskAssignee.objects.filter(task=task, zone=zone).values_list("user__email", flat=True))


def _journal(deal):
    return list(ActivityLog.objects.filter(deal=deal, event_code=calc_zone_executor.EVENT).order_by("pk"))


def _zone(world, deal, user, zone="services"):  # noqa: F811
    sheet = _api(user).get(f"/api/v1/calc/{deal.pk}/")
    assert sheet.status_code == 200, sheet.data
    return next(z for z in sheet.data["task"]["zones"] if z["zone"] == zone)


@pytest.fixture
def free(world, crowd):  # noqa: F811
    """A request in calculation whose services zone waits for an executor, with a holder of `deal.assign`."""
    boss = _staff(world["seller"], "boss@demo.test", ASSIGNER, 50)
    deal, _ = _direct(world, crowd, 40)
    assert _rows(deal) == [("lead@demo.test", MISSING), ("supply@demo.test", ASSIGNED)]
    return {"deal": deal, "lead": crowd, "boss": boss, "engineer2": _person("engineer2@demo.test")}


def test_a_holder_takes_a_free_zone(world, free):  # noqa: F811
    deal, engineer2 = free["deal"], free["engineer2"]
    response = _name(world, deal, engineer2)
    assert response.status_code == 200, response.data
    zone = next(z for z in response.data["task"]["zones"] if z["zone"] == "services")
    assert zone["assignee"] == "Engineer2" and zone["free"] is False
    assert (zone["awaits_executor"], zone["can_take"], zone["can_assign"]) == (False, False, False)
    assert _executors(deal) == ["engineer2@demo.test"]
    [entry] = _journal(deal)
    assert entry.user_id == engineer2.pk and entry.detail == "услуги: Engineer2"
    assert entry.event_params == {"zone": "services", "to_user_id": engineer2.pk, "to": "Engineer2", "taken": True}
    # no «Задание на расчёт» to the one who took it, none to the other holders; the lead's request is closed
    assert _rows(deal) == [("lead@demo.test", MISSING), ("supply@demo.test", ASSIGNED)]
    assert Notification.objects.get(deal=deal, event_code=MISSING).is_read is True


def test_an_assigner_names_a_holder_who_gets_one_row(world, free):  # noqa: F811
    deal, boss, engineer2 = free["deal"], free["boss"], free["engineer2"]
    assert _name(world, deal, boss, executor=engineer2).status_code == 200
    assert _executors(deal) == ["engineer2@demo.test"]
    assert _rows(deal) == [
        ("engineer2@demo.test", ASSIGNED),
        ("lead@demo.test", MISSING),
        ("supply@demo.test", ASSIGNED),
    ]
    row = Notification.objects.get(deal=deal, user=engineer2)
    assert row.event_params["zones"] == ["services"] and row.message.startswith("Расчёт по заявке ")
    [entry] = _journal(deal)
    assert entry.user_id == boss.pk and entry.event_params["taken"] is False
    assert Notification.objects.get(deal=deal, event_code=MISSING).is_read is True


def test_repeating_what_already_is_is_not_an_error_and_writes_nothing(world, free):  # noqa: F811
    deal, boss, engineer2 = free["deal"], free["boss"], free["engineer2"]
    assert _name(world, deal, boss, executor=engineer2).status_code == 200
    rows = Notification.objects.count()
    for user, executor in ((boss, engineer2), (engineer2, None), (engineer2, engineer2)):
        assert _name(world, deal, user, executor=executor).status_code == 200
    assert Notification.objects.count() == rows and len(_journal(deal)) == 1


def test_a_taken_zone_refuses_the_second_window_naming_the_executor(world, free):  # noqa: F811
    deal, boss, engineer2 = free["deal"], free["boss"], free["engineer2"]
    assert _name(world, deal, engineer2).status_code == 200
    for user, executor in ((_person("engineer3@demo.test"), None), (boss, _person("engineer3@demo.test"))):
        response = _name(world, deal, user, executor=executor)
        assert response.status_code == 409, response.data
        assert response.data == {"detail": "ZONE_TAKEN", "executor": "Engineer2"}
    assert _executors(deal) == ["engineer2@demo.test"]


def test_only_a_holder_of_the_zone_right_takes_it(world, free):  # noqa: F811
    deal = free["deal"]
    for user in (free["lead"], free["boss"]):
        response = _name(world, deal, user)
        assert response.status_code == 403, response.data
        assert response.data["detail"] == "ZONE_NOT_PERMITTED"
        assert [p["name"] for p in response.data["who_can"]] == ["Engineer", "Engineer2", "Engineer3"]
    assert _executors(deal) == [] and _journal(deal) == []


def test_naming_another_needs_deal_assign(world, free):  # noqa: F811
    # the lead runs the request (`deal.manage`) and a holder of the zone is no assigner either
    for user in (free["lead"], free["engineer2"]):
        response = _name(world, free["deal"], user, executor=_person("engineer3@demo.test"))
        assert response.status_code == 403, response.data
        assert response.data["detail"] == "ROLE_NOT_PERMITTED"
        assert [p["name"] for p in response.data["who_can"]] == ["Boss"]
    assert _executors(free["deal"]) == []


def test_only_a_holder_of_the_zone_right_is_named(world, free):  # noqa: F811
    deal, boss = free["deal"], free["boss"]
    unmapped = _staff(world["seller"], "erp-only@demo.test", ENGINEER_RIGHTS)  # not known to CRM
    for person in (free["lead"], _person("supply@demo.test"), unmapped):
        response = _name(world, deal, boss, executor=person)
        assert response.status_code == 400, response.data
        assert response.data["detail"] == "ZONE_CANDIDATE_NOT_ELIGIBLE"
    assert _executors(deal) == []


def test_candidates_are_the_holders_of_the_zone_right_for_an_assigner_only(world, free):  # noqa: F811
    _staff(world["seller"], "erp-only@demo.test", ENGINEER_RIGHTS)
    url = f"/api/v1/calc/{free['deal'].pk}/zones/services/candidates/"
    response = _api(free["boss"]).get(url)
    assert response.status_code == 200, response.data
    assert [p["name"] for p in response.data["results"]] == ["Engineer", "Engineer2", "Engineer3"]
    assert _api(free["lead"]).get(url).status_code == 403


@pytest.mark.parametrize(
    "who,awaits,take,assign",
    [("engineer2", True, True, False), ("boss", True, False, True), ("lead", True, False, False)],
)
def test_the_sheet_says_what_the_viewer_can_do(world, free, who, awaits, take, assign):  # noqa: F811
    zone = _zone(world, free["deal"], free[who])
    assert (zone["awaits_executor"], zone["can_take"], zone["can_assign"]) == (awaits, take, assign)


def test_the_sheet_offers_both_to_a_holder_who_assigns(world, free):  # noqa: F811
    both = _staff(world["seller"], "chief@demo.test", [*ASSIGNER, "quote.visa_services"], 51)
    zone = _zone(world, free["deal"], both)
    assert (zone["can_take"], zone["can_assign"]) == (True, True)
    # goods has one holder: he was told, but nobody is named until he takes it
    assert _zone(world, free["deal"], both, "goods")["awaits_executor"] is True


@pytest.mark.by_hand
def test_a_signed_zone_needs_no_executor(world, free):  # noqa: F811
    world["deal"] = free["deal"]
    Notification.objects.filter(event_code=ASSIGNED).delete()
    _goods, service = _priced(world)
    assert _api(_person("engineer@demo.test")).post(_url(world, f"lines/{service}/visa/")).status_code == 200
    zone = _zone(world, free["deal"], free["engineer2"])
    assert (zone["awaits_executor"], zone["can_take"]) == (False, False)
    response = _name(world, free["deal"], free["engineer2"])
    assert response.status_code == 409 and response.data["detail"] == "ZONE_ALREADY_SIGNED", response.data


def test_a_zone_without_lines_needs_no_executor(world, free):  # noqa: F811
    world["deal"] = free["deal"]
    api = _api(_person("supply@demo.test"))
    assert api.post(_url(world, "start/")).status_code == 200
    sheet = api.post(
        _url(world, "lines/"), {"lines": [{"name": "Шпала", "quantity": 1, "kind": "goods"}]}, format="json"
    )
    assert sheet.status_code in (200, 201), sheet.data
    assert _zone(world, free["deal"], free["engineer2"])["awaits_executor"] is False
    response = _name(world, free["deal"], free["engineer2"])
    assert response.status_code == 409 and response.data["detail"] == "ZONE_NOT_NEEDED", response.data


@pytest.mark.parametrize("stage", ["CLOSED_LOST", "QUOTE_SENT"])
def test_a_request_out_of_calculation_takes_nobody(world, free, stage):  # noqa: F811
    deal = free["deal"]
    deal.stage = DealStage.objects.get(code=stage)
    deal.save(update_fields=["stage"])
    assert _zone(world, deal, free["engineer2"])["can_take"] is False
    response = _name(world, deal, free["engineer2"])
    assert response.status_code == 409 and response.data["detail"] == "ZONE_REQUEST_CLOSED", response.data
    assert _executors(deal) == []


def test_rows_of_people_who_cannot_act_are_replaced(world, free):  # noqa: F811
    deal, engineer2 = free["deal"], free["engineer2"]
    task = calc_tasks.latest_task(deal.pk)
    CalcTaskAssignee.objects.create(task=task, crm_user_id=999, zone="services", user=None)  # never entered ERP
    assert _name(world, deal, engineer2).status_code == 200
    assert _executors(deal) == ["engineer2@demo.test"]


def test_the_row_of_the_only_holder_is_not_repeated(world, free):  # noqa: F811
    """A goods zone with one holder: he already has his row, naming him rings nobody twice."""
    deal, boss = free["deal"], free["boss"]
    assert _name(world, deal, boss, zone="goods", executor=_person("supply@demo.test")).status_code == 200
    assert Notification.objects.filter(deal=deal, user__email="supply@demo.test").count() == 1


@pytest.mark.by_hand
def test_the_request_for_an_executor_keeps_only_the_zones_still_waiting(world, free):  # noqa: F811
    """Both zones waited: after one is named the unread row speaks of the other only, without a new ring."""
    _staff(world["seller"], "supply2@demo.test", ["quote.build", "quote.visa_goods"], 60)
    deal, _ = _direct(world, free["lead"], 40)
    row = Notification.objects.get(deal=deal, event_code=MISSING)
    assert row.event_params["zones"] == ["goods", "services"]
    assert _name(world, deal, free["engineer2"]).status_code == 200
    row.refresh_from_db()
    assert Notification.objects.filter(deal=deal, event_code=MISSING).count() == 1
    assert row.is_read is False and row.event_params["zones"] == ["goods"]
    assert "нет исполнителя: товары. Взять могут: Supply, Supply2." in row.message and "услуги" not in row.message
    assert done.reconcile(free["lead"]) == 0
    assert _name(world, deal, free["boss"], zone="goods", executor=_person("supply@demo.test")).status_code == 200
    row.refresh_from_db()
    assert row.is_read is True


def test_the_named_persons_row_closes_when_he_signs(world, free):  # noqa: F811
    deal, engineer2 = free["deal"], free["engineer2"]
    assert _name(world, deal, free["boss"], executor=engineer2).status_code == 200
    assert done.reconcile(engineer2) == 0
    world["deal"] = deal
    _goods, service = _priced(world)
    assert _api(engineer2).post(_url(world, f"lines/{service}/visa/")).status_code == 200
    assert done.reconcile(engineer2) == 1


def test_a_later_resolution_replaces_the_manual_naming(world, crowd):  # noqa: F811
    letter = uuid.uuid4()
    deal, _ = _resolved(world, crowd, [(11, "goods")], letter=letter)
    assert _name(world, deal, _person("engineer2@demo.test")).status_code == 200
    _resolve(deal, [(11, "goods"), (43, "services")], director=3, letter=letter, minutes=5)
    assert _executors(deal) == ["engineer3@demo.test"]
    # and one that names nobody for services leaves the zone free again
    _resolve(deal, [(11, "goods")], director=3, letter=letter, minutes=10)
    assert _executors(deal) == []


def test_take_offered_in_my_tasks_only_where_the_action_would_work(world, free):  # noqa: F811
    deal, engineer2 = free["deal"], free["engineer2"]

    def entries(user):
        rows = _api(user).get("/api/v1/calc/tasks/?mine=1").data["results"]
        return {z["zone"]: z for row in rows if row["deal"]["id"] == deal.pk for z in row["my_zones"]}

    assert entries(engineer2)["services"] == {"zone": "services", "kind": "free", "can_take": True}
    assert entries(_person("supply@demo.test"))["goods"]["can_take"] is True
    unmapped = _staff(world["seller"], "erp-only@demo.test", ENGINEER_RIGHTS)
    assert entries(unmapped)["services"]["can_take"] is False
    assert _name(world, deal, engineer2).status_code == 200
    assert entries(engineer2)["services"] == {"zone": "services", "kind": "assigned", "can_take": False}


def test_a_disabled_executor_leaves_the_zone_to_be_taken_again(world, free):  # noqa: F811
    deal, engineer2 = free["deal"], free["engineer2"]
    assert _name(world, deal, engineer2).status_code == 200
    engineer2.is_active = False
    engineer2.save(update_fields=["is_active"])
    assert _name(world, deal, _person("engineer3@demo.test")).status_code == 200
    assert _executors(deal) == ["engineer3@demo.test"]


def test_the_row_of_a_colleague_closes_once_somebody_else_takes_the_zone(world, free):  # noqa: F811
    deal, supply = free["deal"], _person("supply@demo.test")
    other = _staff(world["seller"], "supply2@demo.test", ["quote.build", "quote.visa_goods"], 51)
    assert done.reconcile(supply) == 0
    assert _name(world, deal, other, zone="goods").status_code == 200
    # ZONE-EXEC-3: closed by the change itself, the bell has nothing left to do
    assert Notification.objects.get(deal=deal, user=supply, event_code=ASSIGNED).is_read is True
    assert done.reconcile(supply) == 0


def test_the_row_of_the_named_person_closes_when_a_resolution_names_another(world, crowd):  # noqa: F811
    letter = uuid.uuid4()
    deal, _ = _resolved(world, crowd, [(11, "goods")], letter=letter)
    engineer2 = _person("engineer2@demo.test")
    assert (
        _name(world, deal, _staff(world["seller"], "boss@demo.test", ASSIGNER, 50), executor=engineer2).status_code
        == 200
    )
    assert done.reconcile(engineer2) == 0
    _resolve(deal, [(11, "goods"), (43, "services")], director=3, letter=letter, minutes=5)
    assert not Notification.objects.filter(user=engineer2, event_code=ASSIGNED, is_read=False).exists()
    assert done.reconcile(engineer2) == 0
    assert done.reconcile(_person("engineer3@demo.test")) == 0


def test_a_row_of_two_zones_stays_while_one_of_them_is_still_the_persons(world, free):  # noqa: F811
    deal, supply = free["deal"], _person("supply@demo.test")
    row = Notification.objects.get(deal=deal, user=supply, event_code=ASSIGNED)
    row.event_params = {**row.event_params, "zones": ["goods", "services"]}
    row.save(update_fields=["event_params"])
    assert _name(world, deal, free["engineer2"]).status_code == 200
    assert done.reconcile(supply) == 0  # goods is still nobody's
    other = _staff(world["seller"], "supply2@demo.test", ["quote.build", "quote.visa_goods"], 51)
    assert _name(world, deal, other, zone="goods").status_code == 200
    row.refresh_from_db()
    assert row.is_read and done.reconcile(supply) == 0


@pytest.mark.parametrize("flag", ["superuser", "service"])
def test_who_cannot_name_gets_no_candidates(world, free, flag):  # noqa: F811
    from accounts.models import CustomUser

    if flag == "superuser":
        user = CustomUser.objects.create_superuser(email="root@erp.example", username="root", password=None)
    else:
        user = free["boss"]
        CustomUser.objects.filter(pk=user.pk).update(is_service=True)
        user.refresh_from_db()
    base = f"/api/v1/calc/{free['deal'].pk}/zones/services/"
    assert _api(user).get(base + "candidates/").status_code == 403
    assert _api(user).post(base + "executor/", {"executor": free["engineer2"].pk}, format="json").status_code == 403

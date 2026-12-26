"""RESP-CALC: зона расчёта достаётся тому, кто может в ней действовать; иначе зона свободна и её называет экран.

Правило — `crm.services.zone_access` и `calc_tasks.apply_*`: ответственный получает зону, только если держит её право;
назначенный, потерявший право, отключённый, суперпользователь без роли или служебная запись — не исполнитель (зона свободна).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

import pytest

from accounts.models import CompanyMember, CustomUser
from crm.models import CalcTaskAssignee, Deal, DealStage
from crm.services import calc_tasks, request_executor, zone_access
from crm.tests.test_calc import _api, _staff, _url, world  # noqa: F401 — фикстура world

pytestmark = pytest.mark.django_db

MANAGER = ["deal.manage", "quote.send", "quote.build"]
GOODS_ONLY = ["deal.manage", "quote.send", "quote.build", "quote.visa_goods"]


def _direct_deal(world, manager):  # noqa: F811
    return Deal.objects.create(
        title="Заявка без резолюции",
        company=world["deal"].company,
        manager=manager,
        stage=DealStage.objects.get(code="RFQ_OPEN"),
    )


def _direct(world, manager, crm_user_id):  # noqa: F811
    deal = _direct_deal(world, manager)
    task = calc_tasks.apply_without_resolution(deal, crm_user_id=crm_user_id, due=date(2026, 12, 20))
    return deal, task


def _rows(task):
    return sorted(task.assignees.values_list("zone", "user__email"))


def test_responsible_with_both_rights_gets_both_zones(world):  # noqa: F811
    boss = _staff(world["seller"], "boss@demo.test", [*MANAGER, "quote.visa_goods", "quote.visa_services"], 21)
    _, task = _direct(world, boss, 21)
    assert _rows(task) == [("goods", "boss@demo.test"), ("services", "boss@demo.test")]


def test_responsible_without_zone_rights_leaves_zones_free(world):  # noqa: F811
    manager = _staff(world["seller"], "manager@demo.test", MANAGER, 21)
    deal, task = _direct(world, manager, 21)
    assert _rows(task) == []
    zones = {z["zone"]: z for z in _api(manager).get(_url({"deal": deal}, "")).json()["task"]["zones"]}
    assert zones["goods"]["free"] is True and zones["goods"]["assignee"] is None and zones["goods"]["can_act"] is False
    assert [p["name"] for p in zones["goods"]["who_can"]] == ["Supply"]
    assert [p["name"] for p in zones["services"]["who_can"]] == ["Engineer"]
    # экран не называет менеджера исполнителем зоны
    assert _api(manager).get(_url({"deal": deal}, "")).json()["task"]["assignees"] == []


def test_responsible_with_one_right_gets_only_that_zone(world):  # noqa: F811
    buyer = _staff(world["seller"], "buyer@demo.test", GOODS_ONLY, 22)
    _, task = _direct(world, buyer, 22)
    assert _rows(task) == [("goods", "buyer@demo.test")]


def test_a_superuser_with_a_role_is_a_holder_like_any_other_but_a_bare_one_and_a_service_account_are_not(
    world,  # noqa: F811
):
    """RESP-3b (DECISIONS 2026-12-21): владелец-директор — суперпользователь с ролью из своих наборов; в «кто может» и среди
    исполнителей он стоит, как любой держатель права. Суперпользователь без роли и служебная запись — нет."""
    owner = _staff(world["seller"], "owner@demo.test", [*MANAGER, "quote.visa_goods"], 23)
    owner.is_superuser = True
    owner.save(update_fields=["is_superuser"])
    bare = _staff(world["seller"], "bare@demo.test", [], 25)
    bare.is_superuser = True
    bare.save(update_fields=["is_superuser"])
    service = _staff(world["seller"], "service@demo.test", [*MANAGER, "quote.visa_goods"], 26)
    service.is_superuser = True
    service.is_service = True
    service.save(update_fields=["is_superuser", "is_service"])
    named = {p["name"] for p in zone_access.who_can("quote.visa_goods")}
    assert "Owner" in named and not named & {"Bare", "Service"}
    options = {o["id"] for o in request_executor.executor_options(world["deal"].pk, world["supply"])}
    assert owner.pk in options and not options & {bare.pk, service.pk}
    _, task = _direct(world, owner, 23)
    assert _rows(task) == [("goods", "owner@demo.test")]  # держатель зоны — исполнитель, как любой


def test_free_zone_holders_are_notified_and_inactive_ones_are_not(world):  # noqa: F811
    from notifications.models import Notification

    gone = _staff(world["seller"], "gone@demo.test", ["quote.build", "quote.visa_goods"], 24)
    gone.is_active = False
    gone.save(update_fields=["is_active"])
    manager = _staff(world["seller"], "manager@demo.test", MANAGER, 21)
    deal, _ = _direct(world, manager, 21)
    recipients = set(
        Notification.objects.filter(deal=deal, event_code="deal.calc_assigned").values_list("user__email", flat=True)
    )
    # CALC-SIGNAL-1: one holder per zone — only they are told; the lead costs nothing here
    assert recipients == {"supply@demo.test", "engineer@demo.test"}


def test_resolution_naming_a_person_without_the_right_leaves_the_zone_free(world):  # noqa: F811
    manager = _staff(world["seller"], "manager@demo.test", MANAGER, 21)
    deal = _direct_deal(world, manager)
    outcome = calc_tasks.apply_resolution(
        deal,
        eds_letter_id=uuid.uuid4(),
        letter_number="ВХ-1/26",
        letter_subject="Запрос",
        text="Считать",
        due=date(2026, 12, 20),
        min_margin_pct=None,
        decided_by_crm_user_id=3,
        decided_by_name="Директор",
        decided_at=datetime(2026, 12, 16, 6, 0, tzinfo=timezone.utc),
        assignees=[calc_tasks.Assignment(21, "goods"), calc_tasks.Assignment(12, "services")],
    )
    # назвали человека без права зоны: исполнителем он не становится, зона свободна (как при «резолюция не нужна»)
    assert _rows(outcome.task) == [("services", "engineer@demo.test")]
    states = {z["zone"]: z for z in zone_access.zone_states(outcome.task, manager)}
    assert states["goods"]["free"] is True and states["goods"]["assignee"] is None
    assert [p["name"] for p in states["goods"]["who_can"]] == ["Supply"]
    assert states["services"]["free"] is False and states["services"]["assignee"] == "Engineer"


def test_assignee_who_lost_the_right_or_was_disabled_stops_being_the_executor(world):  # noqa: F811
    task = calc_tasks.latest_task(world["deal"].pk)
    assert [(z, u) for _c, z, u in calc_tasks.visa_assignees(task, persist=False, acting_only=True)] == [
        ("goods", world["supply"].pk),
        ("services", world["engineer"].pk),
    ]
    world["supply"].is_active = False
    world["supply"].save(update_fields=["is_active"])
    role = CompanyMember.objects.get(user=world["engineer"]).company_roles.first()
    role.permissions = ["quote.build"]
    role.save(update_fields=["permissions"])
    assert calc_tasks.visa_assignees(task, persist=False, acting_only=True) == []
    assert len(calc_tasks.visa_assignees(task, persist=False)) == 2  # цепочка виз берёт всех назначенных
    assert [(z["zone"], z["free"]) for z in _api(world["supply"]).get(_url(world, "")).json()["task"]["zones"]] == [
        ("goods", True),
        ("services", True),
    ]


def test_free_zone_waiting_names_the_holders_and_missing_only_when_nobody_holds_it(world):  # noqa: F811
    from crm.tests.test_calc import _started

    _started(world)
    CalcTaskAssignee.objects.filter(zone="services").delete()
    waiting = _api(world["supply"]).get(_url(world, "")).json()["waiting"]
    assert [(h["name"], h["zone"]) for h in waiting["holders"]] == [("Engineer", "services")]
    assert waiting["missing_zones"] == [] and waiting["remindable"] is True
    CompanyMember.objects.get(user=world["engineer"]).company_roles.update(permissions=["quote.build"])
    waiting = _api(world["supply"]).get(_url(world, "")).json()["waiting"]
    assert waiting["holders"] == [] and waiting["missing_zones"] == ["services"]


def test_refusal_names_who_can_without_contacts(world):  # noqa: F811
    from crm.tests.test_calc import _started

    _started(world)
    response = _api(world["engineer"]).post(
        _url(world, "lines/"), {"lines": [{"product_id": world["rail"].pk, "quantity": 1}]}, format="json"
    )
    assert response.status_code == 403
    body = response.json()
    assert body["detail"] == "ZONE_NOT_PERMITTED" and body["reason"] == "zone_not_permitted"
    assert body["who_can"] == [{"name": "Supply", "position": None}]


def test_hand_over_candidates_follow_one_rule(world):  # noqa: F811
    colleague = _staff(world["seller"], "colleague@demo.test", MANAGER, 31)
    admin = _staff(world["seller"], "service@demo.test", MANAGER, 32)
    admin.is_service = True
    admin.save(update_fields=["is_service"])
    away = _staff(world["seller"], "away@demo.test", MANAGER, 33)
    away.is_active = False
    away.save(update_fields=["is_active"])
    no_right = _staff(world["seller"], "viewer@demo.test", ["deal.read"], 34)
    options = request_executor.executor_options(world["deal"].pk, world["supply"])
    emails = {CustomUser.objects.get(pk=o["id"]).email for o in options}
    assert "colleague@demo.test" in emails
    assert not emails & {"service@demo.test", "away@demo.test", "viewer@demo.test"}
    assert request_executor._eligible(colleague) and not request_executor._eligible(admin)
    assert not request_executor._eligible(no_right)


def _free_world(world):  # noqa: F811
    """Расчёт начат держателями прав, а исполнителей зон у задания нет: обе зоны свободны."""
    from crm.tests.test_calc import _priced

    goods_id, services_id = _priced(world)
    CalcTaskAssignee.objects.all().delete()
    return goods_id, services_id


def test_free_zone_is_not_an_open_zone_for_people_without_the_right(world):  # noqa: F811
    """Мутация: пропустить `_require_zone` у зоны без исполнителя — менеджер без права зоны пишет и подтверждает."""
    goods_id, _ = _free_world(world)
    manager = _staff(world["seller"], "manager@demo.test", MANAGER, 21)
    rows = {"lines": [{"product_id": world["rail"].pk, "quantity": 1}]}
    for response in (
        _api(manager).post(_url(world, "lines/"), rows, format="json"),  # строка товара без права зоны товаров
        _api(world["engineer"]).post(
            _url(world, f"lines/{goods_id}/visa/")
        ),  # виза товарной строки: право только услуг
    ):
        assert response.status_code == 403, response.json()
        body = response.json()
        assert body["detail"] == "ZONE_NOT_PERMITTED" and body["zone"] == "goods"
        assert [p["name"] for p in body["who_can"]] == ["Supply"]
    assert (
        _api(manager).post(_url(world, f"lines/{goods_id}/visa/")).status_code == 403
    )  # без права зон — отказ на входе


def test_all_signed_bell_reaches_the_responsible_when_the_zones_are_free(world):  # noqa: F811
    from notifications.models import Notification

    goods_id, services_id = _free_world(world)
    owner = world["deal"].manager or world["deal"].assigned_to
    if owner is None:
        owner = _staff(world["seller"], "owner@demo.test", MANAGER, 41)
        world["deal"].manager = owner
        world["deal"].save(update_fields=["manager"])
    assert _api(world["supply"]).post(_url(world, f"lines/{goods_id}/visa/")).status_code == 200
    assert _api(world["engineer"]).post(_url(world, f"lines/{services_id}/visa/")).status_code == 200
    assert Notification.objects.filter(event_code="calc.all_signed", user=owner).exists()


def test_mine_includes_free_zone_tasks_for_holders_only(world):  # noqa: F811
    _free_world(world)
    manager = _staff(world["seller"], "manager@demo.test", MANAGER, 21)
    # инженер — держатель права услуг, но не ответственный и не исполнитель: задание ему «моё» только как свободная зона
    assert world["deal"].manager_id != world["engineer"].pk
    holder = _api(world["engineer"]).get("/api/v1/calc/tasks/", {"mine": "1"}).json()
    other = _api(manager).get("/api/v1/calc/tasks/", {"mine": "1"}).json()
    assert len(holder["results"]) == 1 and other["results"] == []


def test_holder_bell_clears_when_the_zone_he_holds_is_signed(world):  # noqa: F811
    from notifications import done

    goods_id, _ = _free_world(world)
    task = calc_tasks.latest_task(world["deal"].pk)
    from notifications.models import Notification

    calc_tasks._notify(world["supply"].pk, world["deal"], task, title="t", message="m", code=calc_tasks.ASSIGNED)
    row = Notification.objects.filter(user=world["supply"], event_code="deal.calc_assigned").latest("id")
    assert done._calc_done(row) is False
    assert _api(world["supply"]).post(_url(world, f"lines/{goods_id}/visa/")).status_code == 200
    assert done._calc_done(row) is True


def test_superuser_acts_through_has_perm_but_is_not_assigned_or_called(world):  # noqa: F811
    admin = _staff(world["seller"], "admin@demo.test", [], 51)
    admin.is_superuser = True
    admin.save(update_fields=["is_superuser"])
    _, task = _direct(world, admin, 51)
    assert _rows(task) == []
    assert not zone_access.holds_zone(admin.pk, "goods")
    # служебная запись — суперпользователь, но действовать через has_perm она может
    assert _api(admin).post(_url({"deal": task.deal}, "start/")).status_code in (200, 201)


def test_who_can_names_only_holders_and_never_superusers_or_bare_admins(world):  # noqa: F811
    """WAY-1b: «кто может» — держатели права по ролям; нет держателей — те, кто может его назначить (`team.manage`, `assign`),
    а не пустой список; «кто выдаст» (`who_can_grant`) без самого права пуст (не выше своего уровня). Суперпользователь не
    называется никогда."""
    admin = _staff(world["seller"], "admin@demo.test", [], 52)
    admin.is_superuser = True
    admin.save(update_fields=["is_superuser"])
    head = _staff(world["seller"], "head@demo.test", ["team.manage"], 53)
    assert [p["name"] for p in zone_access.who_can("quote.visa_goods")] == ["Supply"]
    CompanyMember.objects.get(user=world["supply"]).company_roles.update(permissions=["quote.build"])
    assert zone_access.who_can("quote.visa_goods") == [{"name": "Head", "position": None, "assign": True}]
    assert head.pk and zone_access.who_can_grant("quote.visa_goods") == []
    assert "Admin" not in {p["name"] for p in zone_access.who_can_grant("quote.visa_goods")}


def test_mine_mixed_case_goods_assigned_services_free(world):  # noqa: F811
    """Товары ведёт назначенный, услуги свободны: задание «моё» у держателя услуг; у держателя товаров, не назначенного, — нет."""
    _free_world(world)
    task = calc_tasks.latest_task(world["deal"].pk)
    CalcTaskAssignee.objects.create(task=task, crm_user_id=11, zone="goods", user=world["supply"])
    other_goods = _staff(world["seller"], "goods2@demo.test", [*MANAGER, "quote.visa_goods"], 61)
    mine = lambda user: _api(user).get("/api/v1/calc/tasks/", {"mine": "1"}).json()["results"]  # noqa: E731
    assert len(mine(world["engineer"])) == 1  # держатель свободной зоны услуг
    assert mine(other_goods) == []  # зону товаров ведёт назначенный


def test_zone_assigned_to_a_manager_without_the_right_is_still_free_for_the_holder(world):  # noqa: F811
    """Данные прода: зона закреплена за менеджером БЕЗ права зоны — строка исполнителя есть, но действовать он не может."""
    _free_world(world)
    manager = _staff(world["seller"], "manager@demo.test", MANAGER, 21)
    task = calc_tasks.latest_task(world["deal"].pk)
    CalcTaskAssignee.objects.create(task=task, crm_user_id=21, zone="services", user=manager)
    results = _api(world["engineer"]).get("/api/v1/calc/tasks/", {"mine": "1"}).json()["results"]
    assert len(results) == 1, "строка исполнителя без права зоны не делает зону занятой"


def test_free_zone_condition_is_one_query_without_loading_task_ids(world):  # noqa: F811
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from crm.models import CalcTask
    from crm.services.calculation import _free_zone_cond

    _free_world(world)
    cond = _free_zone_cond(world["engineer"])
    with CaptureQueriesContext(connection) as queries:
        found = list(CalcTask.objects.filter(cond).values_list("pk", flat=True))
    assert found and len(queries) == 1


def test_list_rows_assignees_cost_the_same_number_of_queries_for_5_and_50_tasks(world):  # noqa: F811
    """Исполнители строк реестра считаются одним набором запросов: держатели прав не пересчитываются на каждой строке."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from crm.models import CalcTask
    from crm.services.calculation import _assignees_many

    _free_world(world)
    base = calc_tasks.latest_task(world["deal"].pk)

    def make(count):
        tasks = [base]
        for number in range(count - 1):
            deal = _direct_deal(world, world["supply"])
            tasks.append(calc_tasks.apply_without_resolution(deal, crm_user_id=11 + number * 0, due=date(2026, 12, 20)))
        return tasks

    def queries(tasks):
        with CaptureQueriesContext(connection) as ctx:
            _assignees_many(list(CalcTask.objects.filter(pk__in=[t.pk for t in tasks])))
        return len(ctx)

    few = queries(make(5))
    many = queries(make(50))
    assert few == many, (few, many)

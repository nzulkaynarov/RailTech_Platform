"""CALC-SIGNAL-1: «Задание на расчёт» goes to one person, never to every holder of a zone right.

World (`test_calc.world`): `supply` is the only holder of the goods right, `engineer` of the services right.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from crm.models import CalcTaskAssignee, Deal, DealStage
from crm.services import calc_tasks
from crm.tests.test_calc import _api, _staff, _url, world  # noqa: F401 — фикстура world
from notifications import done
from notifications.models import Notification

pytestmark = pytest.mark.django_db

LEAD = ["deal.manage", "quote.send", "quote.build"]
ENGINEER_RIGHTS = ["quote.build", "quote.visa_services"]
ASSIGNED, MISSING = calc_tasks.ASSIGNED, calc_tasks.EXECUTOR_MISSING
SIGNALS = (ASSIGNED, MISSING)


def _deal(world, manager):  # noqa: F811
    return Deal.objects.create(
        title="Заявка",
        company=world["deal"].company,
        manager=manager,
        stage=DealStage.objects.get(code="RFQ_OPEN"),
    )


def _direct(world, manager, crm_user_id, *, actor=None):  # noqa: F811
    """A new request with the resolution off."""
    Notification.objects.all().delete()
    deal = _deal(world, manager)
    task = calc_tasks.apply_without_resolution(
        deal,
        crm_user_id=crm_user_id,
        due=date(2026, 12, 30),
        actor_id=getattr(actor, "pk", None),
    )
    return deal, task


def _resolved(world, manager, assignees, *, director=3, letter=None, minutes=0):  # noqa: F811
    """A new request with the resolution on."""
    Notification.objects.all().delete()
    deal = _deal(world, manager)
    return deal, _resolve(deal, assignees, director=director, letter=letter or uuid.uuid4(), minutes=minutes)


def _resolve(deal, assignees, *, director, letter, minutes):
    return calc_tasks.apply_resolution(
        deal,
        eds_letter_id=letter,
        letter_number="ВХ-1/26",
        letter_subject="Запрос",
        text="Считать",
        due=date(2026, 12, 30),
        min_margin_pct=None,
        decided_by_crm_user_id=director,
        decided_by_name="Директор",
        decided_at=datetime(2026, 12, 26, 6, 0, tzinfo=timezone.utc) + timedelta(minutes=minutes),
        assignees=[calc_tasks.Assignment(*a) for a in assignees],
    ).task


def _rows(deal):
    return sorted(
        Notification.objects.filter(deal=deal, event_code__in=SIGNALS).values_list("user__email", "event_code")
    )


@pytest.fixture
def crowd(world):  # noqa: F811
    """Three holders of the services right and a lead who holds neither zone right."""
    for n in (2, 3):
        _staff(world["seller"], f"engineer{n}@demo.test", ENGINEER_RIGHTS, 40 + n)
    return _staff(world["seller"], "lead@demo.test", LEAD, 40)


def test_free_zones_with_one_holder_go_to_that_holder_only(world):  # noqa: F811
    lead = _staff(world["seller"], "lead@demo.test", LEAD, 40)
    deal, _ = _direct(world, lead, 40)
    assert _rows(deal) == [("engineer@demo.test", ASSIGNED), ("supply@demo.test", ASSIGNED)]


def test_free_zone_with_several_holders_tells_only_the_responsible(world, crowd):  # noqa: F811
    deal, _ = _direct(world, crowd, 40)
    assert _rows(deal) == [("lead@demo.test", MISSING), ("supply@demo.test", ASSIGNED)]
    row = Notification.objects.get(deal=deal, event_code=MISSING)
    assert row.user_id == crowd.pk and row.event_params["zones"] == ["services"]
    assert "исполнитель не назначен. Услуги — взять могут: Engineer, Engineer2, Engineer3." in row.message
    assert row.link == f"#deal/{deal.pk}"


def test_resolution_free_zone_with_several_holders_tells_only_the_responsible(world, crowd):  # noqa: F811
    # services named to a person without the right: the zone is free
    deal, _ = _resolved(world, crowd, [(11, "goods"), (40, "services")])
    assert _rows(deal) == [("lead@demo.test", MISSING), ("supply@demo.test", ASSIGNED)]


def test_resolution_named_executor_is_told_alone_whoever_else_holds_the_right(world, crowd):  # noqa: F811
    deal, _ = _resolved(world, crowd, [(42, "services")])
    assert _rows(deal) == [("engineer2@demo.test", ASSIGNED)]


def test_a_named_person_who_never_entered_erp_leaves_the_zone_free(world, crowd):  # noqa: F811
    deal, _ = _resolved(world, crowd, [(999, "services")])
    assert _rows(deal) == [("lead@demo.test", MISSING)]


def test_updated_resolution_does_not_repeat_the_row_of_the_same_executor(world, crowd):  # noqa: F811
    letter = uuid.uuid4()
    deal, _ = _resolved(world, crowd, [(42, "services")], letter=letter)
    _resolve(deal, [(42, "services")], director=3, letter=letter, minutes=5)
    assert _rows(deal) == [("engineer2@demo.test", ASSIGNED)]


def test_the_actor_is_never_told_about_their_own_task(world, crowd):  # noqa: F811
    head = _staff(world["seller"], "head@demo.test", ["deal.assign"], 50)
    # the responsible created the request: those who appoint a lead are told, the responsible is not
    deal, _ = _direct(world, crowd, 40, actor=crowd)
    assert _rows(deal) == [("head@demo.test", MISSING), ("supply@demo.test", ASSIGNED)]
    # the only holder of a zone created it: nothing for them, the other zone is told as usual
    deal, _ = _direct(world, crowd, 40, actor=world["supply"])
    assert _rows(deal) == [("lead@demo.test", MISSING)]
    assert head.pk != crowd.pk
    # the director who names himself in the resolution
    deal, _ = _resolved(world, crowd, [(42, "services")], director=42)
    assert _rows(deal) == []


def test_reminder_does_not_go_to_every_holder_of_a_free_zone(world, crowd):  # noqa: F811
    deal, task = _started_for(world, crowd)
    CalcTaskAssignee.objects.filter(task=task, zone="services").delete()
    Notification.objects.all().delete()
    api = _api(crowd)
    waiting = api.get(f"/api/v1/calc/{deal.pk}/request/").json()["waiting"]
    # supply is one person and is reminded; the three engineers are shown as waited for but not broadcast to
    assert waiting["remindable"] is True
    assert {h["name"] for h in waiting["holders"]} >= {"Supply", "Engineer", "Engineer2", "Engineer3"}
    assert api.post(f"/api/v1/calc/{deal.pk}/remind/").status_code == 200
    reminded = Notification.objects.filter(event_code="calc.waiting_reminded")
    assert [n.user_id for n in reminded] == [world["supply"].pk]


def test_nobody_to_remind_when_only_a_crowded_free_zone_is_waited_for(world, crowd):  # noqa: F811
    deal, task = _started_for(world, crowd)
    CalcTaskAssignee.objects.filter(task=task, zone="services").delete()
    goods = deal.quotes.get().items.get(product=world["rail"])
    assert _api(world["supply"]).post(f"/api/v1/calc/{deal.pk}/lines/{goods.pk}/visa/").status_code == 200
    waiting = _api(crowd).get(f"/api/v1/calc/{deal.pk}/request/").json()["waiting"]
    assert waiting["remindable"] is False
    assert _api(crowd).post(f"/api/v1/calc/{deal.pk}/remind/").status_code == 409


def _started_for(world, lead):  # noqa: F811
    """A request of `lead` with a goods and a service line."""
    deal, task = _direct(world, lead, 40)
    api = _api(world["supply"])
    assert api.post(f"/api/v1/calc/{deal.pk}/start/").status_code == 200
    for who, product in (("supply", world["rail"]), ("engineer", world["mounting"])):
        api = _api(world[who])
        body = {"lines": [{"product_id": str(product.pk), "quantity": 1}]}
        response = api.post(f"/api/v1/calc/{deal.pk}/lines/", body, format="json")
        assert response.status_code in (200, 201), response.json()
    return deal, task


def test_the_missing_executor_row_closes_when_the_zone_is_taken(world, crowd):  # noqa: F811
    deal, task = _direct(world, crowd, 40)
    row = Notification.objects.get(deal=deal, event_code=MISSING)
    row = Notification.objects.select_related("deal__stage").get(pk=row.pk)
    api = _api(world["supply"])
    assert api.post(f"/api/v1/calc/{deal.pk}/start/").status_code == 200
    assert done._calc_done(row) is False
    CalcTaskAssignee.objects.create(task=task, crm_user_id=42, zone="services")
    assert done.reconcile(crowd) == 1
    row.refresh_from_db()
    assert row.is_read


def test_zone_holders_keep_the_task_in_their_list_without_a_bell_row(world, crowd):  # noqa: F811
    deal, _ = _direct(world, crowd, 40)
    for email in ("engineer@demo.test", "engineer2@demo.test", "engineer3@demo.test"):
        holder = type(crowd).objects.get(email=email)
        assert not Notification.objects.filter(user=holder).exists()
        results = _api(holder).get("/api/v1/calc/tasks/", {"mine": "1"}).json()["results"]
        assert str(deal.pk) in {str(r["deal"]["id"]) for r in results}, results

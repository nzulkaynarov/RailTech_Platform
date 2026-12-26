"""CALC-SIGNAL-1: «Задание на расчёт» goes to one person, never to every holder of a zone right.

World (`test_calc.world`): `supply` is the only holder of the goods right, `engineer` of the services right.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from integration.services.provision import revoke_crm_user_sessions
from parties.models import Company

from accounts.models import CompanyRole, CustomUser
from crm.models import CalcTaskAssignee, Deal, DealStage
from crm.services import assignment, calc_tasks
from crm.services.deal_recipients import calc_task_audience
from crm.tests.test_calc import _api, _staff, _url, world  # noqa: F401 — фикстура world
from crm.tests.zone_invariant import zone_invariant  # noqa: F401 — autouse fixture
from notifications import done
from notifications.models import Notification
from notifications.text_format import request_ref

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
    assert row.message.startswith(f"{request_ref(deal)}, ")
    assert ": нет исполнителя: услуги. Взять могут: Engineer, Engineer2 и ещё 1." in row.message
    assert row.link == f"#deal/{deal.pk}"


def test_resolution_free_zone_with_several_holders_tells_only_the_responsible(world, crowd):  # noqa: F811
    # services named to a person without the right: the zone is free
    deal, _ = _resolved(world, crowd, [(11, "goods"), (40, "services")])
    assert _rows(deal) == [("lead@demo.test", MISSING), ("supply@demo.test", ASSIGNED)]


def test_resolution_named_executor_is_told_alone_whoever_else_holds_the_right(world, crowd):  # noqa: F811
    deal, _ = _resolved(world, crowd, [(42, "services")])
    # the goods the resolution did not name wait too: their only holder is told (ZONE-EXEC-3)
    assert _rows(deal) == [("engineer2@demo.test", ASSIGNED), ("supply@demo.test", ASSIGNED)]


def test_a_named_person_who_never_entered_erp_leaves_the_zone_free(world, crowd):  # noqa: F811
    deal, _ = _resolved(world, crowd, [(999, "services")])
    assert _rows(deal) == [("lead@demo.test", MISSING), ("supply@demo.test", ASSIGNED)]


def test_updated_resolution_does_not_repeat_the_row_of_the_same_executor(world, crowd):  # noqa: F811
    letter = uuid.uuid4()
    deal, _ = _resolved(world, crowd, [(42, "services")], letter=letter)
    _resolve(deal, [(42, "services")], director=3, letter=letter, minutes=5)
    assert _rows(deal) == [("engineer2@demo.test", ASSIGNED), ("supply@demo.test", ASSIGNED)]


def _row_of(user, deal, code):
    return Notification.objects.select_related("deal__stage").get(user=user, deal=deal, event_code=code, is_read=False)


def _strip_appointers(keep=None):
    for role in CompanyRole.objects.all():
        if keep is None or role.name != f"Роль {keep.email}":
            role.permissions = [p for p in role.permissions if p not in ("deal.assign", "deal.manage")]
            role.save(update_fields=["permissions"])


def _grant(user, right):
    role = CompanyRole.objects.get(name=f"Роль {user.email}")
    role.permissions = [*role.permissions, right]
    role.save(update_fields=["permissions"])


def test_a_responsible_who_is_the_actor_is_passed_over_while_somebody_else_can_be_asked(world, crowd):  # noqa: F811
    _strip_appointers()
    _staff(world["seller"], "head@demo.test", ["deal.assign"], 50)
    deal, _ = _direct(world, crowd, 40, actor=crowd)
    assert _rows(deal) == [("head@demo.test", MISSING), ("supply@demo.test", ASSIGNED)]


def test_a_request_is_never_left_unheard_of(world, crowd):  # noqa: F811
    # nobody but the responsible holds `deal.assign` or `deal.manage`, and the responsible created the request
    _strip_appointers(keep=crowd)
    deal, _ = _direct(world, crowd, 40, actor=crowd)
    assert _rows(deal) == [("lead@demo.test", MISSING), ("supply@demo.test", ASSIGNED)]


def test_a_request_without_a_responsible_still_reaches_somebody(world, crowd):  # noqa: F811
    _strip_appointers()
    deal = _deal(world, None)
    audience = calc_task_audience(deal, ["services"], [], actor_id=crowd.pk)
    assert audience.unnamed == ["services"] and audience.lead == [crowd.pk]
    nobody_acted = calc_task_audience(deal, ["services"], [], actor_id=None)
    assert nobody_acted.lead, "a zone waits for an executor: somebody must be asked"


def _mine(user):
    results = _api(user).get("/api/v1/calc/tasks/", {"mine": "1"}).json()["results"]
    return {str(r["deal"]["id"]) for r in results}


@pytest.mark.by_hand
def test_the_actor_gets_no_row_about_their_own_zone_and_finds_it_in_the_list(world, crowd):  # noqa: F811
    # the only goods holder created the request
    deal, _ = _direct(world, crowd, 40, actor=world["supply"])
    assert _rows(deal) == [("lead@demo.test", MISSING)]
    assert str(deal.pk) in _mine(world["supply"])
    # the director names himself
    deal, _ = _resolved(world, crowd, [(42, "services")], director=42)
    assert _rows(deal) == [("supply@demo.test", ASSIGNED)]  # nothing about his own zone
    assert str(deal.pk) in _mine(type(crowd).objects.get(email="engineer2@demo.test"))


def test_the_actor_is_not_counted_among_the_holders_of_a_free_zone(world):  # noqa: F811
    lead = _staff(world["seller"], "lead@demo.test", LEAD, 40)
    second = _staff(world["seller"], "engineer2@demo.test", ENGINEER_RIGHTS, 42)
    deal, _ = _direct(world, lead, 40, actor=second)
    assert _rows(deal) == [("engineer@demo.test", ASSIGNED), ("supply@demo.test", ASSIGNED)]


def test_a_responsible_named_for_goods_gets_both_rows(world, crowd):  # noqa: F811
    _grant(crowd, "quote.visa_goods")
    deal, _ = _resolved(world, crowd, [(40, "goods"), (999, "services")])
    assert _rows(deal) == [("lead@demo.test", ASSIGNED), ("lead@demo.test", MISSING)]


def test_the_only_goods_holder_who_appoints_leads_keeps_his_own_row(world, crowd):  # noqa: F811
    _strip_appointers(keep=crowd)
    supply = world["supply"]
    _grant(supply, "deal.assign")
    deal, task = _direct(world, crowd, 40, actor=crowd)
    assert _rows(deal) == [("supply@demo.test", ASSIGNED), ("supply@demo.test", MISSING)]
    mine, asked = _row_of(supply, deal, ASSIGNED), _row_of(supply, deal, MISSING)
    assert _api(supply).post(f"/api/v1/calc/{deal.pk}/start/").status_code == 200
    CalcTaskAssignee.objects.create(task=task, crm_user_id=42, zone="services")
    done.reconcile(supply)
    mine.refresh_from_db()
    asked.refresh_from_db()
    assert asked.is_read and not mine.is_read


def test_naming_an_executor_closes_the_row_before_the_calculation_starts(world, crowd):  # noqa: F811
    letter = uuid.uuid4()
    deal, _ = _resolved(world, crowd, [(999, "services")], letter=letter)
    row = _row_of(crowd, deal, MISSING)
    assert done.reconcile(crowd) == 0
    _resolve(deal, [(42, "services")], director=3, letter=letter, minutes=5)
    row.refresh_from_db()
    assert row.is_read and done.reconcile(crowd) == 0  # closed by the change itself, not at the next bell read
    assert _rows(deal) == [
        ("engineer2@demo.test", ASSIGNED),
        ("lead@demo.test", MISSING),
        ("supply@demo.test", ASSIGNED),
    ]


def test_a_repeated_row_replaces_the_unread_one(world, crowd):  # noqa: F811
    letter = uuid.uuid4()
    deal, _ = _resolved(world, crowd, [(999, "services")], letter=letter)
    _resolve(deal, [(999, "services")], director=3, letter=letter, minutes=5)
    assert Notification.objects.filter(deal=deal, event_code=MISSING, is_read=False).count() == 1


def test_no_row_stays_for_a_zone_the_request_does_not_need(world, crowd):  # noqa: F811
    deal, _ = _direct(world, crowd, 40)
    api = _api(world["supply"])
    assert api.post(f"/api/v1/calc/{deal.pk}/start/").status_code == 200
    assert done.reconcile(crowd) == 0  # no lines yet: both zones are still needed
    body = {"lines": [{"product_id": str(world["rail"].pk), "quantity": 1}]}
    assert api.post(f"/api/v1/calc/{deal.pk}/lines/", body, format="json").status_code in (200, 201)
    assert done.reconcile(crowd) == 1


def test_the_row_moves_with_the_request_to_its_new_lead(world, crowd):  # noqa: F811
    other = _staff(world["seller"], "other@demo.test", LEAD, 60)
    deal, _ = _direct(world, crowd, 40)
    response = _api(crowd).post(f"/api/v1/calc/{deal.pk}/executor/", {"executor": other.pk}, format="json")
    assert response.status_code == 200, response.json()
    unread = Notification.objects.filter(deal=deal, event_code=MISSING, is_read=False)
    assert [n.user_id for n in unread] == [other.pk]


def test_reminder_pressed_by_a_person_reaches_the_holders_of_a_free_zone(world, crowd):  # noqa: F811
    deal, task = _started_for(world, crowd)
    CalcTaskAssignee.objects.filter(task=task, zone="services").delete()
    api = _api(crowd)
    assert api.get(f"/api/v1/calc/{deal.pk}/request/").json()["waiting"]["remindable"] is True
    assert api.post(f"/api/v1/calc/{deal.pk}/remind/").status_code == 200
    reminded = Notification.objects.filter(event_code="calc.waiting_reminded")
    assert sorted(n.user.email for n in reminded) == [
        "engineer2@demo.test",
        "engineer3@demo.test",
        "engineer@demo.test",
        "supply@demo.test",
    ]
    assert api.post(f"/api/v1/calc/{deal.pk}/remind/").status_code == 429


def test_reminder_never_goes_to_the_one_who_pressed(world, crowd):  # noqa: F811
    boss = _staff(world["seller"], "boss@demo.test", [*ENGINEER_RIGHTS, "deal.manage"], 61)
    deal, task = _started_for(world, crowd)
    CalcTaskAssignee.objects.filter(task=task, zone="services").delete()
    assert _api(boss).post(f"/api/v1/calc/{deal.pk}/remind/").status_code == 200
    reminded = Notification.objects.filter(event_code="calc.waiting_reminded")
    assert reminded.exists() and boss.pk not in {n.user_id for n in reminded}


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


def _unread(deal=None, code=MISSING):
    rows = Notification.objects.filter(event_code=code, is_read=False)
    if deal is not None:
        rows = rows.filter(deal=deal)
    return sorted(rows.values_list("user__email", flat=True))


def test_holders_of_deal_manage_are_not_asked_past_a_living_lead(world, crowd):  # noqa: F811
    for n in range(5):
        _staff(world["seller"], f"runner{n}@demo.test", ["deal.manage"], 70 + n)
    _grant(crowd, "deal.assign")  # the lead is the only one who appoints, and created the request himself
    deal, _ = _direct(world, crowd, 40, actor=crowd)
    assert _unread(deal) == ["lead@demo.test"]


def _head(world):  # noqa: F811
    return _staff(world["seller"], "head@demo.test", ["deal.assign"], 50)


def test_disabling_the_lead_without_a_successor_asks_those_who_appoint_one(world, crowd):  # noqa: F811
    _head(world)
    deal, _ = _direct(world, crowd, 40)
    assert _unread(deal) == ["lead@demo.test"]
    assert revoke_crm_user_sessions(40)
    assert _unread(deal) == ["head@demo.test"]
    assert "lead" not in Notification.objects.get(deal=deal, event_code=MISSING, is_read=False).message.lower()


def test_returning_the_request_to_the_queue_moves_the_row_to_those_who_appoint(world, crowd):  # noqa: F811
    _head(world)
    Notification.objects.all().delete()
    deal = _deal(world, None)
    deal.assigned_to = crowd
    deal.save(update_fields=["assigned_to"])
    calc_tasks.apply_without_resolution(deal, crm_user_id=40, due=date(2026, 12, 30))
    assert _unread(deal) == ["lead@demo.test"]
    _, error = assignment.release_deal(deal.pk, crowd)
    assert error is None
    assert _unread(deal) == ["head@demo.test"]


def test_an_updated_resolution_does_not_tell_the_only_holder_twice(world, crowd):  # noqa: F811
    letter = uuid.uuid4()
    deal, _ = _resolved(world, crowd, [(40, "goods")], letter=letter)
    assert _unread(deal, ASSIGNED) == ["supply@demo.test"]
    _resolve(deal, [(40, "goods")], director=3, letter=letter, minutes=5)
    assert _unread(deal, ASSIGNED) == ["supply@demo.test"]


def _many(world, lead, count):  # noqa: F811
    deals = []
    for _ in range(count):
        deal = _deal(world, lead)
        calc_tasks.apply_without_resolution(deal, crm_user_id=40, due=date(2026, 12, 30))
        deals.append(deal)
    return deals


def _successor(world):  # noqa: F811
    return _staff(world["seller"], "next@demo.test", LEAD, 61)


def _executor_messages():
    return [n.message for n in Notification.objects.filter(event_code=MISSING, is_read=False).order_by("pk")]


@pytest.mark.parametrize("count", [5, 10])
def test_a_bulk_hand_over_asks_the_successor_up_to_the_cap(world, crowd, count):  # noqa: F811
    _successor(world)
    _many(world, crowd, count)
    with CaptureQueriesContext(connection) as queries:
        assert revoke_crm_user_sessions(40, transfer_to=61)
    print(f"QUERIES moved {count}: {len(queries)}")
    assert _unread(code="calc.request_handed_over") == ["next@demo.test"]
    assert _unread() == ["next@demo.test"] * calc_tasks.UNATTENDED_CAP
    summary = Notification.objects.get(event_code="calc.request_handed_over").message
    assert summary.startswith(f"Заявок и проектов: {count}.") and "сполнител" not in summary
    last = f"Ещё заявок: {count - 3} (в переданных)."
    _assert_only_the_last_row_says(last)
    assert all("нет исполнителя: услуги" in m for m in _executor_messages())
    assert all(len(m) <= calc_tasks.BELL_TEXT for m in _executor_messages())


def _assert_only_the_last_row_says(words):
    """After the request and the zones, and in one row of the set: the one sent last."""
    rows = Notification.objects.filter(event_code=MISSING, is_read=False).order_by("pk")
    messages = [row.message for row in rows]
    assert [words in message for message in messages] == [False, False, True]
    assert messages[-1].endswith(f" {words}") and messages[-1].index("нет исполнителя") < messages[-1].index(words)


@pytest.mark.parametrize("count", [5, 10])
def test_requests_freed_in_bulk_get_at_most_the_cap_of_rows(world, crowd, count):  # noqa: F811
    _head(world)
    _many(world, crowd, count)
    with CaptureQueriesContext(connection) as queries:
        assert revoke_crm_user_sessions(40)
    print(f"QUERIES freed {count}: {len(queries)}")
    assert _unread() == ["head@demo.test"] * calc_tasks.UNATTENDED_CAP
    last = f"Ещё заявок: {count - 3} (в «Без ответственного»)."
    _assert_only_the_last_row_says(last)
    assert all("нет исполнителя: услуги" in m for m in _executor_messages())
    assert all(len(m) <= calc_tasks.BELL_TEXT for m in _executor_messages())


def test_the_cut_number_counts_only_requests_that_need_an_executor(world, crowd):  # noqa: F811
    _head(world)
    for deal in _many(world, crowd, 7)[:2]:
        task = calc_tasks.latest_task(deal.pk)
        CalcTaskAssignee.objects.create(task=task, crm_user_id=42, zone="services")
    assert revoke_crm_user_sessions(40)
    assert len(_executor_messages()) == 3
    rows = Notification.objects.filter(event_code=MISSING, is_read=False).order_by("pk")
    assert ["Ещё заявок: 2 (" in row.message for row in rows] == [False, False, True]


@pytest.mark.parametrize("named", ["free", "named who cannot act"])
def test_the_successor_learns_of_a_free_zone_next_to_a_named_one(world, crowd, named):  # noqa: F811
    _successor(world)
    assignees = [(11, "goods")] if named == "free" else [(11, "goods"), (11, "services")]
    deal, _ = _resolved(world, crowd, assignees)
    assert revoke_crm_user_sessions(40, transfer_to=61)
    assert _unread(deal) == ["next@demo.test"]
    message = Notification.objects.get(event_code=MISSING, is_read=False).message
    assert "нет исполнителя: услуги. Взять могут: " in message and "товары" not in message


@pytest.mark.parametrize("successor", [61, None])
def test_zones_with_one_told_holder_each_ask_for_nobody(world, successor):  # noqa: F811
    lead = _staff(world["seller"], "lead@demo.test", LEAD, 40)
    _successor(world)
    _head(world)
    deal, _ = _direct(world, lead, 40)
    assert _unread(deal, ASSIGNED) == ["engineer@demo.test", "supply@demo.test"]
    assert revoke_crm_user_sessions(40, transfer_to=successor)
    assert _unread() == []


@pytest.mark.parametrize("lead_is", ["nobody", "a living creator"])
def test_the_rows_of_a_disabled_appointer_are_asked_again(world, crowd, lead_is):  # noqa: F811
    _strip_appointers(keep=crowd)
    _head(world)
    Notification.objects.all().delete()
    deal = _deal(world, None if lead_is == "nobody" else crowd)
    actor_id = None if lead_is == "nobody" else crowd.pk
    calc_tasks.apply_without_resolution(deal, crm_user_id=40, due=date(2026, 12, 30), actor_id=actor_id)
    assert _unread(deal) == ["head@demo.test"]
    assert revoke_crm_user_sessions(50)
    assert _unread(deal) == ["lead@demo.test"]


LONG_NAME = "Абдурахмонходжаев-Мирзаалиев Шахзодбек Нуриддинови"  # 50 characters


def test_the_request_for_an_executor_fits_the_bell_with_long_names_and_two_zones(world, crowd):  # noqa: F811
    assert len(LONG_NAME) == 50
    CustomUser.objects.filter(email__in=["engineer@demo.test", "engineer2@demo.test"]).update(
        first_name="", last_name=LONG_NAME
    )
    Company.objects.filter(pk=world["deal"].company_id).update(name="Общество с очень длинным названием " * 3)
    _staff(world["seller"], "supply2@demo.test", ["quote.build", "quote.visa_goods"], 44)
    deal, _ = _direct(world, crowd, 40)
    message = Notification.objects.get(deal=deal, event_code=MISSING).message
    assert len(message) <= calc_tasks.BELL_TEXT, message
    assert message.startswith(f"{request_ref(deal)}, Общество")
    assert ": нет исполнителя: товары, услуги. Взять могут: " in message
    assert "и ещё " in message


@pytest.mark.by_hand
@pytest.mark.parametrize("gone_zone_has_nobody", [False, True])
def test_the_longest_request_for_an_executor_is_cut_between_words(world, crowd, gone_zone_has_nobody):  # noqa: F811
    CustomUser.objects.exclude(email="manager@demo.test").update(first_name="", last_name=LONG_NAME)
    deal, _ = _direct(world, crowd, 40)
    task = calc_tasks.latest_task(deal.pk)
    if gone_zone_has_nobody:
        CompanyRole.objects.filter(permissions__contains=["quote.visa_goods"]).update(permissions=["quote.build"])
    words = "Ещё заявок: 125 (в переданных и в «Без ответственного»)."
    text = calc_tasks._executor_text(deal, task, ["goods", "services"], more=words)
    assert len(text) <= calc_tasks.BELL_TEXT, (len(text), text)
    assert text.startswith(request_ref(deal)) and text.endswith(f" {words}")
    text = text.removesuffix(f" {words}")
    assert "нет исполнителя: товары, услуги." in text
    assert text.endswith(("в заявке.", "прав нет.", "ни у кого нет."))

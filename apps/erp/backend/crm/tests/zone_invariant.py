"""ZONE-EXEC-3: the invariant of the costing zone signals, checked at the end of a scenario.

For every zone a request waits for an executor in, exactly one holds: it is named in a live «Расчёту нужен
исполнитель» row, or a person who can take it holds a live «Задание на расчёт». A live row names no zone that has an
executor. Over the cap, a recipient's rows say exactly how many of their requests have no row.
"""

from __future__ import annotations

import re

import pytest

from crm.models import CalcTask, Deal
from crm.services import calc_tasks, zone_access
from crm.services.calculation import OPEN_STAGES, ZONE_PERMISSION
from crm.services.deal_recipients import calc_lead_ids, executor_askers, executor_row_holders
from notifications.models import Notification

_CUT = re.compile(r"^Ещё заявок: (\d+) ")


def _situation(takers):
    if len(takers) == 1:
        return f"one:{next(iter(takers))}"
    return "several" if takers else "none"


def _live(row, zone, situation):
    written = (row.event_params.get("state") or {}).get(zone)
    if not row.is_read:
        return True
    return written == situation or (str(written).startswith("one") and situation == "several")


def assert_every_waiting_zone_is_told(*only, without=()):
    deals = Deal.objects.filter(stage__code__in=OPEN_STAGES, calc_tasks__isnull=False)
    if only:
        deals = deals.filter(pk__in=[deal.pk for deal in only])
    deals = deals.exclude(pk__in=without)
    uncovered: dict[int, set[int]] = {}  # who answers -> their requests with a zone nothing tells about
    for deal in Deal.objects.filter(pk__in=deals.values("pk")).select_related("stage", "company"):
        task = CalcTask.objects.filter(deal=deal).order_by("-decided_at", "-id").first()
        waiting = calc_tasks.zones_without_executor(deal, task)
        takers = {zone: zone_access.taker_ids(perm) for zone, perm in ZONE_PERMISSION.items()}
        acting = {(zone, uid) for _c, zone, uid in calc_tasks.visa_assignees(task, persist=False, acting_only=True)}
        lead = next(iter(calc_lead_ids(deal)), None)
        askers = executor_row_holders(deal, sorted(waiting), lead)
        rows = Notification.objects.filter(
            deal=deal, event_code__in=(calc_tasks.ASSIGNED, calc_tasks.EXECUTOR_MISSING)
        ).select_related("user")
        for row in rows.filter(is_read=False):
            who = (deal.pk, row.user.email, row.event_code, row.event_params["zones"])
            if row.event_code == calc_tasks.EXECUTOR_MISSING:
                assert row.user_id in askers, ("a row at somebody who does not answer", who)
                # a zone the lines or a visa no longer need leaves the row when the bell is read (`notifications.done`)
                taken = {zone for zone, _uid in acting}
                assert not set(row.event_params["zones"]) & taken, ("a row names a zone that has an executor", who)
            else:
                for zone in set(row.event_params["zones"]) & set(ZONE_PERMISSION):
                    mine = (zone, row.user_id) in acting or (zone in waiting and row.user_id in takers[zone])
                    assert mine, ("a task at a person who cannot take the zone", who)
        for zone in waiting:
            situation = _situation(takers[zone])
            named = [
                row
                for row in rows
                if row.event_code == calc_tasks.EXECUTOR_MISSING
                and zone in row.event_params["zones"]
                and row.user_id in askers
                and _live(row, zone, situation)
            ]
            given = [
                row
                for row in rows
                if row.event_code == calc_tasks.ASSIGNED
                and zone in row.event_params["zones"]
                and row.user_id in takers[zone]
                and _live(row, zone, situation)
                and (zone in (row.event_params.get("state") or {}) or takers[zone] == {row.user_id})
            ]
            assert not (named and given), ("told twice", deal.pk, zone)
            if named or given:
                continue
            if lead is not None and takers[zone] == {lead}:  # the lead's own action: it is in «Мои», not in the bell
                assert zone in zone_access.my_zones(task, lead)
                continue
            for uid in [lead] if lead else executor_askers(deal, [zone], [], None):
                uncovered.setdefault(uid, set()).add(deal.pk)
    for uid, requests in uncovered.items():
        unread = Notification.objects.filter(user_id=uid, event_code=calc_tasks.EXECUTOR_MISSING, is_read=False)
        said = {int(found[1]) for found in (_CUT.match(row.message) for row in unread) if found}
        dump = [
            (n.deal_id, n.user.email, n.event_code, n.is_read, n.event_params.get("zones"), n.event_params.get("state"))
            for n in Notification.objects.filter(deal_id__in=requests).select_related("user").order_by("pk")
        ]
        assert said == {len(requests)}, ("waiting zones nobody is told about", uid, sorted(requests), said, dump)


@pytest.fixture(autouse=True)
def zone_invariant(request):
    """Every scenario ends in a state the signals are true for. `by_hand` marks a scenario that edits the database
    past the services or clears the bell of a request (no change of the system, so nothing reconciles)."""
    world = request.getfixturevalue("world") if "world" in request.fixturenames else None
    yield
    if "db" in request.fixturenames and not request.node.get_closest_marker("by_hand"):
        wiped = []  # the fixture's own request, when the scenario cleared the bell it was told through
        if world and not Notification.objects.filter(deal=world["deal"]).exists():
            wiped.append(world["deal"].pk)
        assert_every_waiting_zone_is_told(without=wiped)

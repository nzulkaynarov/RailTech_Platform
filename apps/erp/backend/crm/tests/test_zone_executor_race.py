"""ZONE-EXEC-1 on real Postgres connections: two windows name an executor of the same zone.

`name_executor` takes the request row under `select_for_update` (`_locked_deal_or_404`): one names, the other is told who
did. Mutation check (in the PR): without the lock both succeed and this test is red.
"""

from __future__ import annotations

import threading

import pytest

from crm.models import ActivityLog, CalcTaskAssignee
from crm.services import calc_tasks, calc_zone_executor
from crm.services import calculation as calc
from crm.tests.test_calc import _staff, world  # noqa: F401 — фикстура world
from crm.tests.test_calc_signal import ENGINEER_RIGHTS, _direct
from crm.tests.test_quote_withdraw_race import _pause_once, _race, lookups  # noqa: F401 — lookups: autouse-фикстура

pytestmark = pytest.mark.django_db(transaction=True)


def test_two_windows_take_one_zone_one_wins_the_other_is_told_who(world, monkeypatch):  # noqa: F811
    second_engineer = _staff(world["seller"], "engineer2@demo.test", ENGINEER_RIGHTS, 42)
    lead = _staff(world["seller"], "lead@demo.test", ["deal.manage"], 40)
    deal, _ = _direct(world, lead, 40)
    first = threading.Event()
    # the pause stands after «is the zone taken»: without the lock the second window passes that check too
    monkeypatch.setattr(calc, "calc_quote", _pause_once(first, calc.calc_quote))
    take = lambda user: lambda: calc_zone_executor.name_executor(deal.pk, "services", user)  # noqa: E731

    results = _race(take(world["engineer"]), take(second_engineer), first)

    lost = [v for v in results.values() if isinstance(v, BaseException)]
    assert len(lost) == 1, results
    assert isinstance(lost[0], calc.CalcError) and lost[0].code == "ZONE_TAKEN", results
    assert lost[0].extra == {"executor": "Engineer"}
    task = calc_tasks.latest_task(deal.pk)
    named = list(CalcTaskAssignee.objects.filter(task=task, zone="services").values_list("user__email", flat=True))
    assert named == ["engineer@demo.test"]
    assert ActivityLog.objects.filter(deal=deal, event_code=calc_zone_executor.EVENT).count() == 1

"""ZONE-EXEC-3: whatever happens to three requests and five people, in any order, the zone signals stay true.

A seeded sequence of the changes the system has: a repeated resolution, take, release and claim of a request, disable
and enable of an employee, a right granted or taken away, a hand-over. The invariant is checked after each.
"""

from __future__ import annotations

import random
import uuid

import pytest
from integration.services.provision import provision_crm_user, revoke_crm_user_sessions

from accounts.models import CustomUser
from crm.models import CalcTask, Deal
from crm.services import assignment
from crm.tests.test_calc import _api, _staff, world  # noqa: F401 — фикстура world
from crm.tests.test_calc_signal import _resolve, _resolved
from crm.tests.zone_invariant import assert_every_waiting_zone_is_told, zone_invariant  # noqa: F401 — фикстура
from notifications.models import Notification

pytestmark = pytest.mark.django_db

PEOPLE = (81, 82, 83, 84, 85)
RIGHTS = ("quote.visa_goods", "quote.visa_services", "quote.send", "deal.manage", "deal.assign")
EVENTS = ("resolve", "take", "take", "release", "claim", "disable", "enable", "grant", "revoke", "hand_over", "read")


class _World:
    def __init__(self, rng):
        self.rng = rng
        self.rights = {
            81: {"quote.visa_goods", "quote.send", "deal.manage"},
            82: {"quote.visa_services", "quote.send"},
            83: {"quote.visa_services", "quote.visa_goods", "quote.send"},
            84: {"quote.send", "deal.manage", "deal.assign"},
            85: {"deal.assign"},
        }
        self.active = dict.fromkeys(PEOPLE, True)

    def sync(self, crm_id, *, active=True):
        self.active[crm_id] = active
        provision_crm_user(
            {
                "crm_user_id": crm_id,
                "email": f"p{crm_id}@demo.test",
                "name": f"P{crm_id}",
                "role": "backoffice",
                "permissions": sorted({"quote.build", *self.rights[crm_id]}),
                "is_active": active,
            }
        )

    def user(self, crm_id):
        return CustomUser.objects.get(email=f"p{crm_id}@demo.test")


def _step(state, deals, letters, minute):
    rng = state.rng
    event = rng.choice(EVENTS)
    deal = Deal.objects.select_related("stage").get(pk=rng.choice(deals))
    who = rng.choice(PEOPLE)
    zone = rng.choice(("goods", "services"))
    if event == "resolve":
        named = [(rng.choice(PEOPLE), z) for z in ("goods", "services") if rng.random() < 0.4]
        _resolve(
            deal,
            named or [(who, "payment_terms")],
            director=rng.choice(PEOPLE),
            letter=letters[deal.pk],
            minutes=minute,
        )
    elif event == "take":
        _api(state.user(who)).post(f"/api/v1/calc/{deal.pk}/zones/{zone}/executor/", {}, format="json")
    elif event == "release":
        assignment.release_deal(deal.pk, state.user(who))
    elif event == "claim":
        assignment.claim_deal(deal.pk, state.user(who))
    elif event == "disable" and state.active[who]:
        state.active[who] = False
        others = [p for p in PEOPLE if state.active[p]]
        revoke_crm_user_sessions(who, transfer_to=rng.choice([None, *others]))
    elif event == "enable":
        state.sync(who)
    elif event in ("grant", "revoke") and state.active[who]:
        right = rng.choice(RIGHTS)
        (state.rights[who].add if event == "grant" else state.rights[who].discard)(right)
        state.sync(who)
    elif event == "hand_over":
        _api(state.user(who)).post(
            f"/api/v1/calc/{deal.pk}/executor/", {"executor": state.user(rng.choice(PEOPLE)).pk}, format="json"
        )
    elif event == "read":
        Notification.objects.filter(user=state.user(who)).update(is_read=True)
    return f"{event} who={who} deal={deal.pk} zone={zone}"


@pytest.mark.parametrize("seed", [1, 7, 2026, *range(100, 112)])
def test_the_signals_stay_true_after_any_sequence_of_changes(world, seed):  # noqa: F811
    _staff(world["seller"], "keeper@demo.test", ["team.manage"], 90)
    for person in ("supply", "engineer", "accountant"):  # only the five below take part
        CustomUser.objects.filter(pk=world[person].pk).update(is_active=False)
    CalcTask.objects.filter(deal=world["deal"]).delete()
    state = _World(random.Random(seed))
    for crm_id in PEOPLE:
        state.sync(crm_id)
    letters, deals = {}, []
    for _ in range(3):
        letter = uuid.uuid4()
        deal, _task = _resolved(world, state.user(84), [(84, "payment_terms")], director=85, letter=letter)
        letters[deal.pk] = letter
        deals.append(deal.pk)
    # `_resolved` wipes the bell: a resolution brings the rows of the earlier requests back
    for pk in deals:
        _resolve(Deal.objects.get(pk=pk), [(84, "payment_terms")], director=85, letter=letters[pk], minutes=1)
    assert_every_waiting_zone_is_told()
    done_steps = []
    for minute in range(2, 42):
        done_steps.append(_step(state, deals, letters, minute))
        try:
            assert_every_waiting_zone_is_told()
        except AssertionError as error:
            raise AssertionError(f"seed {seed}: {done_steps}\n{error}") from error

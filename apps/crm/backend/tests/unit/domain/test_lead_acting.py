"""RESP-1: the one rule «who may act on a lead» as a table, for every action."""

from dataclasses import replace

import pytest

from app.domain.lead_acting import UNOWNED_FOR_ALL, Action, Facts, decide

ME, OWNER = 1, 2
ALL = list(Action)

STRANGER = Facts(user_id=ME, owner_id=OWNER, owner_free=False, works_leads=True, human_led=True)


def facts(**kw: object) -> Facts:
    return replace(STRANGER, **kw)  # type: ignore[arg-type]


@pytest.mark.parametrize("action", [a for a in ALL if a is not Action.HAND_OVER])
def test_owner_may_do_everything(action: Action) -> None:
    d = decide(facts(owner_id=ME), action)
    assert (d.allowed, d.on_behalf_of, d.via) == (True, None, "owner")


@pytest.mark.parametrize("action", [a for a in ALL if a is not Action.HAND_OVER])
def test_deputy_works_for_the_owner_even_when_the_owner_is_inactive(action: Action) -> None:
    d = decide(facts(is_deputy=True, owner_free=True, works_leads=False), action)
    assert (d.allowed, d.on_behalf_of, d.via) == (True, OWNER, "deputy")


@pytest.mark.parametrize("action", [a for a in ALL if a is not Action.HAND_OVER])
def test_override_holder_acts_on_any_lead(action: Action) -> None:
    d = decide(facts(holds_override=True, works_leads=False), action)
    assert d.allowed
    assert d.via == "override"
    assert (d.led_by if action in (Action.CLOSE, Action.DISCARD) else d.on_behalf_of) == OWNER


@pytest.mark.parametrize("action", [a for a in ALL if a is not Action.HAND_OVER])
def test_free_lead_goes_to_anyone_who_works_leads_and_is_journaled_for_whom(
    action: Action,
) -> None:
    for owner in (None, OWNER):
        d = decide(facts(owner_id=owner, owner_free=True), action)
        assert (d.allowed, d.on_behalf_of) == (True, owner)


@pytest.mark.parametrize("action", [a for a in ALL if a is not Action.HAND_OVER])
def test_free_lead_is_not_for_somebody_who_does_not_work_leads(action: Action) -> None:
    d = decide(facts(owner_free=True, works_leads=False), action)
    assert d.allowed is False


@pytest.mark.parametrize("action", ALL)
def test_stranger_is_refused_everywhere(action: Action) -> None:
    d = decide(facts(), action)
    if action is Action.HAND_OVER:
        assert not d.allowed  # a lead a person leads is never handed over by the first line
    else:
        assert (d.allowed, d.reason) == (False, "not_lead_owner")


def test_zone_holder_closes_and_discards_but_does_not_reply() -> None:
    f = facts(holds_zone=True)
    assert decide(f, Action.CLOSE).led_by == OWNER
    assert decide(f, Action.DISCARD).allowed
    assert not decide(f, Action.REPLY).allowed
    assert not decide(f, Action.TAKE).allowed


def test_zone_holder_hands_a_team_members_lead_over() -> None:
    d = decide(facts(owner_in_zone=True), Action.ASSIGN)
    assert (d.allowed, d.via) == (True, "zone")
    assert not decide(facts(), Action.ASSIGN).allowed


@pytest.mark.parametrize("action", ALL)
def test_unowned_lead_lets_light_actions_through_without_the_work_role(action: Action) -> None:
    d = decide(facts(owner_id=None, owner_free=True, works_leads=False), action)
    assert d.allowed == (action in UNOWNED_FOR_ALL or action is Action.HAND_OVER)


def test_claimable_lead_is_taken_or_replied_by_anyone_who_works_leads() -> None:
    f = facts(claimable=True, human_led=False)
    assert decide(f, Action.TAKE).allowed
    assert decide(f, Action.REPLY).allowed
    assert not decide(f, Action.ASSIGN).allowed
    assert not decide(facts(claimable=True, works_leads=False), Action.TAKE).allowed


def test_first_line_hands_over_only_a_lead_nobody_leads() -> None:
    assert decide(facts(human_led=False), Action.HAND_OVER).allowed
    assert decide(facts(human_led=True, owner_free=True), Action.HAND_OVER).allowed
    assert not decide(facts(human_led=True, owner_free=False), Action.HAND_OVER).allowed

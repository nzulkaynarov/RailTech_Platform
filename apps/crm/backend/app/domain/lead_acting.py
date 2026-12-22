"""RESP-1: one rule «who may act on a lead». Pure function over prefetched facts.

Every action on a lead (take, reply, assign, close, snooze, assist, consent, ...) asks `decide`;
no action keeps its own copy of «owner or admin». The rule:

a. the owner;
b. the owner's deputy (works even when the owner is inactive: one rule in every system, RESP-3b);
c. a holder of the capability «распоряжаться чужими лидами» (`crm.leads.override`);
d. a zone holder: closes and discards the lead of a person of the zone, hands a team member's lead;
e. a FREE lead — no owner, or the owner is a service account, inactive or lost the work role:
   anyone who works leads (`crm.leads: full`) acts, and the action is journaled «за кого».

The base role `admin` is not part of the rule (RESP-3 removed `Principal.is_admin`):
an «or admin» gate was a promise nobody could keep.
"""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final


class Action(StrEnum):
    TAKE = "take"
    REPLY = "reply"
    ASSIGN = "assign"
    HAND_OVER = "hand_over"
    RETURN_TO_BOT = "return_to_bot"
    CLOSE = "close"
    DISCARD = "discard"
    PARTNER = "partner"
    SNOOZE = "snooze"
    ASSIST = "assist"
    EDIT = "edit"
    MAKE_CLIENT = "make_client"
    CREATE_REQUEST = "create_request"
    CONSENT = "consent"


# Actions an unowned lead lets anyone through whose route right (RBAC) already passed: a lead that
# nobody leads is a shared queue item, so the object rule does not narrow it.
UNOWNED_FOR_ALL: Final = frozenset(
    {
        Action.TAKE,
        Action.CLOSE,
        Action.DISCARD,
        Action.SNOOZE,
        Action.EDIT,
        Action.MAKE_CLIENT,
        Action.CREATE_REQUEST,
        Action.CONSENT,
    }
)
# Zone holders close and discard; handing over needs the owner to be a person of the zone.
ZONE_ACTIONS: Final = frozenset({Action.CLOSE, Action.DISCARD})
CLOSING: Final = frozenset({Action.CLOSE, Action.DISCARD})


@dataclass(frozen=True, slots=True)
class Facts:
    """What the decision needs; filled by `services/lead_acting.py`."""

    user_id: int
    owner_id: int | None = None
    # Nobody can work as the owner: no owner, a service account, inactive, lost the work role.
    owner_free: bool = True
    is_deputy: bool = False
    holds_override: bool = False
    holds_zone: bool = False
    owner_in_zone: bool = False
    works_leads: bool = False
    # The lead is not led by a person right now (bot or paused) and no open hand-over names
    # a colleague: whoever works leads may claim it.
    claimable: bool = False
    # The lead is led by a person.
    human_led: bool = False
    # A closed lead in bot mode is nobody's: anyone who works leads may close or discard it.
    closed_unowned: bool = False
    extra: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Decision:
    allowed: bool
    # The owner the actor works for (deputy, override holder, free-lead taker): journaled «за кого».
    on_behalf_of: int | None = None
    # The owner of a lead closed by somebody else: the history says «закрыл … (вёл …)».
    led_by: int | None = None
    reason: str | None = None
    # Which clause let the actor through: owner, deputy, override, free, claim, zone.
    via: str | None = None


DENIED: Final = Decision(False, reason="not_lead_owner")

# Reopening spam, a test or a duplicate must not write «менеджер подключился» to its sender.
SILENT_REOPEN: Final = frozenset({"spam", "test", "duplicate"})


def manager_joined_goes(owner_mode: str, channel: str | None, discarded_kind: str | None) -> bool:
    """OUT-A1: the client hears «менеджер подключился» only when a person first takes a CHAT lead
    (Telegram, cabinet) from the bot; a mail lead, a colleague taking over and spam never do.
    One rule for the take and for the line shown before it."""
    return (
        owner_mode != "human"
        and channel in ("telegram", "cabinet")
        and discarded_kind not in SILENT_REOPEN
    )


def decide(facts: Facts, action: Action) -> Decision:
    """The one answer to «may `facts.user_id` do `action` to this lead»."""
    f = facts
    if action is Action.ASSIST:
        action = Action.REPLY  # drafting a reply is allowed to whoever may send it
    if action is Action.HAND_OVER:
        # First line (narrower on purpose): only a lead nobody leads is handed to a colleague.
        return Decision(True, via="free") if not f.human_led or f.owner_free else DENIED
    if f.owner_id == f.user_id:
        return Decision(True, via="owner")
    if f.owner_id is not None and f.is_deputy:
        return Decision(True, on_behalf_of=f.owner_id, via="deputy")
    if f.holds_override:
        if action in CLOSING:
            return Decision(True, led_by=f.owner_id, via="override")
        return Decision(True, on_behalf_of=f.owner_id, via="override")
    if f.owner_id is None and action in UNOWNED_FOR_ALL:
        return Decision(True, via="free")
    if f.closed_unowned and action in CLOSING and f.works_leads:
        return Decision(True, via="free")
    if action in (Action.TAKE, Action.REPLY) and f.claimable and f.works_leads:
        return Decision(True, via="claim")
    if f.owner_free and f.works_leads:
        return Decision(True, on_behalf_of=f.owner_id, via="free")
    if action in ZONE_ACTIONS and f.holds_zone and f.owner_id is not None:
        return Decision(True, led_by=f.owner_id, via="zone")
    if action is Action.ASSIGN and f.owner_in_zone:
        return Decision(True, on_behalf_of=f.owner_id, via="zone")
    return DENIED

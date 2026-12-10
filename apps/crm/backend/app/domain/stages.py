"""Стадии жизненного цикла лида и источники переходов.

Основание: SPEC §6.1, docs/systems/crm/BUSINESS.md §5.
"""

from enum import StrEnum


class Stage(StrEnum):
    NEW = "new"
    ENGAGED = "engaged"
    QUALIFIED = "qualified"
    HANDOFF = "handoff"
    IN_PROGRESS = "in_progress"
    WON = "won"
    CUSTOMER = "customer"
    LOST = "lost"
    UNRESPONSIVE = "unresponsive"


def lead_number(lead_id: int) -> str:
    """Number of the lead as people see it: `L-0042`."""
    return f"L-{lead_id:04d}"


class TransitionSource(StrEnum):
    QUALIFIER = "qualifier"
    TRIGGER = "trigger"
    USER = "user"
    TIMER = "timer"
    SYSTEM = "system"
    # Событие ERP (ADR-0022): никогда не меняет стадию лида, в `stage_transitions` не пишется.
    ERP = "erp"


class OwnerMode(StrEnum):
    BOT = "bot"
    HUMAN = "human"
    PAUSED = "paused"


def can_give_to_bot(
    owner_mode: str, assigned_user_id: int | None, *, has_open_escalation: bool
) -> bool:
    """A web request waits in `paused` only because the bot had no Telegram to write to. Once the
    client came through the signed link, the bot may answer it, unless a manager took it
    (assigned, or `human`) or a handoff is open."""
    return (
        owner_mode == OwnerMode.PAUSED.value
        and assigned_user_id is None
        and not has_open_escalation
    )

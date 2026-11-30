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


STAGE_LABEL_RU: dict[str, str] = {
    Stage.NEW: "Новый",
    Stage.ENGAGED: "В диалоге",
    Stage.QUALIFIED: "Квалифицирован",
    Stage.HANDOFF: "Передан менеджеру",
    Stage.IN_PROGRESS: "В работе",
    Stage.WON: "Сделка выиграна",
    Stage.CUSTOMER: "Клиент",
    Stage.LOST: "Отказ",
    Stage.UNRESPONSIVE: "Без ответа",
}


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

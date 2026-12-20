"""Объектные правила доступа к лиду, которые решает код (SPEC §1.3). Чистые функции."""

from collections.abc import Iterable
from typing import Final

from app.domain.backoffice import BackofficeMode

WORK_ROLES: Final = frozenset({"manager", "admin"})


def may_make_customer(*, stage: str, mode: BackofficeMode = BackofficeMode.LOCAL) -> bool:
    """«Сделать клиентом» / «Передать в бэк-офис» (ADR-0022): в local — выигранный лид
    (или клиент); в erp — также из работы (in_progress). Кто вправе — решает `lead_acting`
    (RESP-1)."""
    allowed = (
        ("in_progress", "won", "customer") if mode == BackofficeMode.ERP else ("won", "customer")
    )
    return stage in allowed


def may_acknowledge(*, priority: str, status: str) -> bool:
    """«Принято к сведению»: только информационная передача, пока она открыта или отложена.

    Горячие и тёплые передачи ждут человека — их закрывает «Забрать», а не отметка.
    """
    return priority == "info" and status in ("open", "snoozed")


def loses_work_role(before: Iterable[str], after: Iterable[str]) -> bool:
    """Смена ролей лишает права вести лидов: работу передают, как при деактивации."""
    return bool(WORK_ROLES & set(before)) and not WORK_ROLES & set(after)

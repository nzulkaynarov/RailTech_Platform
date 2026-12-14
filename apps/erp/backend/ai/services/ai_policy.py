"""Проекция политики защиты данных для ИИ (ADR-0034 §8, ИМП-1б).

Владелец политики — CRM (`ai.pii_policy`, решение владельца 2026-11-03); сюда она приходит событием
`crm.ai_policy.changed` (снимок значения целиком). Снимок с `changed_at` не новее применённого не применяется. Пока
событие ни разу не приходило, служба распознавания ведёт себя как при «Строгой»: расхождение с CRM не может открыть
больше данных, чем выбрал администратор. CRM повторно публикует политику при каждом старте воркера.
"""

from __future__ import annotations

from datetime import datetime
from typing import Final, Literal

from django.db import transaction
from django.utils.dateparse import parse_datetime

from ..models import AIPolicyProjection

PiiPolicy = Literal["business", "strict"]
STRICT: Final[PiiPolicy] = "strict"
POLICIES = ("business", "strict")


def current_policy() -> PiiPolicy:
    """Действующая политика: проекция или «Строгая», если проекции нет."""
    row = AIPolicyProjection.objects.filter(pk=AIPolicyProjection.SINGLETON_ID).first()
    return "business" if row is not None and row.pii_policy == "business" else STRICT


def apply_policy_changed(data: dict) -> bool:
    """`crm.ai_policy.changed`: заменить проекцию; более старое или то же по времени событие не применяется."""
    policy = str(data.get("pii_policy") or "")
    changed_at = _moment(data.get("changed_at"))
    if policy not in POLICIES or changed_at is None:
        return False
    with transaction.atomic():
        row, _created = AIPolicyProjection.objects.select_for_update().get_or_create(
            pk=AIPolicyProjection.SINGLETON_ID, defaults={"pii_policy": policy, "changed_at": changed_at}
        )
        if _created:
            return True
        if changed_at <= row.changed_at:
            return False
        row.pii_policy, row.changed_at = policy, changed_at
        row.save(update_fields=["pii_policy", "changed_at"])
    return True


def _moment(value) -> datetime | None:
    parsed = parse_datetime(str(value)) if value else None
    return parsed if parsed is not None and parsed.tzinfo is not None else None

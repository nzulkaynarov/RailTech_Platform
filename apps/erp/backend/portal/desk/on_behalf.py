"""«Со слов партнёра» для договора и реквизитов (ПАРТНЁР-ЗАМЕЧАНИЯ): кто из сотрудников записал, как партнёр сообщил,
кто у партнёра и когда.

Те же каналы, что у «Отметить за контрагента» (КП, заказ партнёру): телефон, почта, мессенджер, лично, бумага. Кто у партнёра
и дата события (не позже сегодня) обязательны; внутренний комментарий партнёру не уходит.
"""

from __future__ import annotations

from datetime import date
from typing import Optional

from django.utils import timezone
from portal.desk.service import AccessError
from supply.models import COMMENT_MAX, PERSON_MAX, SOURCE_WORDS, STAFF_SOURCES

SOURCES = STAFF_SOURCES


def clean(source: str, person: str, occurred_on: Optional[date], comment: str = "") -> tuple[str, str, date, str]:
    """Проверенная атрибуция; нарушение — `AccessError("VALIDATION_ERROR", 422)`."""
    person = (person or "").strip()
    if (
        source not in SOURCES
        or not person
        or len(person) > PERSON_MAX
        or occurred_on is None
        or occurred_on > timezone.localdate()
        or len(comment or "") > COMMENT_MAX
    ):
        raise AccessError("VALIDATION_ERROR", 422)
    return source, person, occurred_on, (comment or "").strip()


def words(source: str, person: str, occurred_on: Optional[date]) -> str:
    """«телефон, Ли Вэй, 27.11.2026» — строка для журнала и уведомлений."""
    when = occurred_on.strftime("%d.%m.%Y") if occurred_on else ""
    return ", ".join(part for part in (SOURCE_WORDS.get(source, source), person, when) if part)

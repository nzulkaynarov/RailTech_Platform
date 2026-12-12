"""Причины закрытия: значение справочника ERP и выбор причины отказа лида (DM-CLOSE-REASONS-1).

Справочник один — в ERP (REF-08, DIC-close_reason); CRM хранит код значения, а не текст.
Чистые функции без I/O. Правило неизвестного значения (`unknown_value: raw_and_queue`): старый
текст, не совпавший ни с одной подписью, остаётся текстом и показывается как есть.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

# Причина «Другое» — всегда допустима: ею помечается отказ без причины из справочника.
OTHER_REASON: Final = "Другое"
OTHER_CODE: Final = "OTHER"


@dataclass(frozen=True, slots=True)
class CloseReason:
    """Значение справочника причин закрытия: код, подписи на трёх языках, применимость, правила."""

    code: str
    name_ru: str
    name_uz: str
    name_en: str
    is_active: bool = True
    applies_to_lead: bool = False
    applies_to_request: bool = True
    requires_comment: bool = False
    sort_order: int = 0

    def labels(self) -> tuple[str, str, str]:
        return (self.name_ru, self.name_uz, self.name_en)


@dataclass(frozen=True, slots=True)
class LostReason:
    """Что записать в сделку: код (если значение известно) и русская подпись-снимок."""

    code: str | None
    text: str


def _norm(value: str | None) -> str:
    return (value or "").strip().casefold()


def lead_choices(reasons: Iterable[CloseReason]) -> list[CloseReason]:
    """Что предлагать при закрытии лида: действующие значения «для лида» по порядку показа."""
    chosen = [r for r in reasons if r.is_active and r.applies_to_lead]
    return sorted(chosen, key=lambda r: (r.sort_order, r.name_ru))


def find_by_code(code: str | None, reasons: Iterable[CloseReason]) -> CloseReason | None:
    key = (code or "").strip().upper()
    return next((r for r in reasons if r.code.upper() == key), None) if key else None


def pick_lead_reason(value: str | None, reasons: Sequence[CloseReason]) -> LostReason:
    """Причина отказа лида: код из справочника (или подпись на любом из трёх языков — её присылают
    клиенты прежней версии), иначе «Другое». Выбор — только из действующих значений «для лида»."""
    allowed = lead_choices(reasons)
    text = (value or "").strip()
    match = find_by_code(text, allowed)
    if match is None and text:
        wanted = _norm(text)
        match = next((r for r in allowed if wanted in {_norm(x) for x in r.labels()}), None)
    if match is not None:
        return LostReason(code=match.code, text=match.name_ru)
    return other_reason(reasons)


def other_reason(reasons: Iterable[CloseReason]) -> LostReason:
    """Отказ без причины из списка: код всегда `OTHER`; подпись — из списка, если значение там есть
    (даже выключенное), иначе «Другое»."""
    other = find_by_code(OTHER_CODE, reasons)
    return LostReason(code=OTHER_CODE, text=(other.name_ru if other else "") or OTHER_REASON)


def minimal_list() -> list[CloseReason]:
    """Список на крайний случай — ERP молчит и сохранённой копии нет: одно системное значение."""
    return [
        CloseReason(
            code=OTHER_CODE,
            name_ru=OTHER_REASON,
            name_uz="Boşqa",
            name_en="Other",
            applies_to_lead=True,
            sort_order=60,
        )
    ]

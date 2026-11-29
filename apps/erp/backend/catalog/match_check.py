"""СОПОСТ-1: ключевые числа с единицами в словах клиента и в названии карточки — предупреждение, не запрет.

«Автомат 250 А, 36 кА» против «Автомат 3P 63 А, 10 кА»: единицы совпали, числа нет — строка помечается, решает человек.
Единица, которой нет в названии карточки, расхождением не считается (нечего сравнивать).
"""

import re
from decimal import Decimal, InvalidOperation

# Регистр значим для односимвольных единиц («а» — союз). Латинские написания приводятся к кириллическим.
_UNITS = {
    "кА": "кА", "kA": "кА", "кВт": "кВт", "kW": "кВт", "кВА": "кВА", "kVA": "кВА", "кВ": "кВ", "kV": "кВ",
    "мм": "мм", "mm": "мм", "см": "см", "cm": "см", "кг": "кг", "kg": "кг", "Вт": "Вт",
    "W": "Вт", "Гц": "Гц", "Hz": "Гц", "мкФ": "мкФ", "А": "А", "A": "А", "В": "В", "V": "В", "м": "м", "m": "м",
    "т": "т", "л": "л",
}  # fmt: skip
_NUMBER_UNIT = re.compile(
    r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*("
    + "|".join(sorted(map(re.escape, _UNITS), key=len, reverse=True))
    + r")(?![^\W\d_])"
)


def key_numbers(text: str) -> dict[str, set[Decimal]]:
    """Единица → числа, написанные рядом с ней в тексте."""
    found: dict[str, set[Decimal]] = {}
    for raw, unit in _NUMBER_UNIT.findall(text or ""):
        try:
            value = Decimal(raw.replace(",", ".")).normalize()
        except InvalidOperation:
            continue
        found.setdefault(_UNITS[unit], set()).add(value)
    return found


def _show(values: set[Decimal]) -> str:
    return "/".join(f"{value:f}" for value in sorted(values))


def mismatches(asked: str, card_name: str) -> list[dict]:
    """Единицы, которые есть и в словах клиента, и в названии карточки, но с разными числами."""
    wanted, offered = key_numbers(asked), key_numbers(card_name)
    return [
        {"unit": unit, "asked": _show(values), "card": _show(offered[unit])}
        for unit, values in sorted(wanted.items())
        if unit in offered and not values & offered[unit]
    ]

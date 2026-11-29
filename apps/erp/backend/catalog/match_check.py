"""СОПОСТ-1: ключевые числа с единицами в словах клиента и в названии карточки — предупреждение, не запрет.

«Автомат 250 А, 36 кА» против «Автомат 3P 63 А, 10 кА»: единицы совпали, числа нет — строка помечается, решает человек.
Единицы: ток, мощность, напряжение, мм, сечение мм² (в т.ч. «3х2,5 мм²»), DN/Ду и др.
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
# Защита от полиномиального отката: клиентский текст — недоверенный ввод. Все повторы ограничены, пробел — не более трёх
# подряд, соседних неоднозначных повторов нет, текст перед разбором режется до _MAX_TEXT.
_MAX_TEXT = 500
_SP = r"[ \t\u00a0]{0,3}"
_NUM = r"\d{1,9}(?:[.,]\d{1,9})?"
_NUMBER_UNIT = re.compile(
    r"(?<![\w.,])("
    + _NUM
    + r")"
    + _SP
    + "("
    + "|".join(sorted(map(re.escape, _UNITS), key=len, reverse=True))
    + r")(?![^\W\d_²³\d])(?![²³\d])"
)
# Сечение: «2,5 мм²», «2,5 мм2», «3х2,5 мм²» (число жил отбрасываем — сечение это последнее число). Отдельная единица, не «мм».
_SECTION = re.compile(
    r"(?<![\w.,])(?:\d{1,3}"
    + _SP
    + r"[xх×]"
    + _SP
    + r"){0,3}("
    + _NUM
    + r")"
    + _SP
    + r"(?:мм|mm)"
    + _SP
    + r"(?:²|2|\^2)(?![\w])",
    re.IGNORECASE,
)
# Условный проход: «DN100», «DN 100», «Ду 100», «Ду100».
_DIAMETER = re.compile(
    r"(?<![^\W\d_])(?:DN|Ду)" + _SP + r"(?:[:=]" + _SP + r")?(\d{1,6})(?!\d)",
    re.IGNORECASE,
)


def key_numbers(text: str) -> dict[str, set[Decimal]]:
    """Единица → числа, написанные рядом с ней в тексте."""
    found: dict[str, set[Decimal]] = {}

    def add(unit: str, raw: str) -> None:
        try:
            value = Decimal(raw.replace(",", ".")).normalize()
        except InvalidOperation:
            return
        found.setdefault(unit, set()).add(value)

    text = (text or "")[:_MAX_TEXT]
    for raw, unit in _NUMBER_UNIT.findall(text):
        add(_UNITS[unit], raw)
    for raw in _SECTION.findall(text):
        add("мм²", raw)
    for raw in _DIAMETER.findall(text):
        add("DN", raw)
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

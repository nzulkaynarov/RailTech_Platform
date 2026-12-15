"""Типографика печатного текста (стандарт документов §4а): кавычки «ёлочки» в ru и uz, тире, неразрывные пробелы.

Функции чистые и работают по строке; код, номер документа и адрес ссылки им не передаются. Адрес и название не рвутся
посреди элемента: в адресе единицы между запятыми склеены неразрывными пробелами, перенос строки — только по запятой.
"""

from __future__ import annotations

import re

from .model import Lang

NBSP = " "
_QUOTED_LANGS = frozenset({"ru", "uz"})
# Слово перед числом или названием, которое не должно оставаться в конце строки одно.
_ABBREVIATIONS = (
    "г",
    "д",
    "ул",
    "пр",
    "пр-т",
    "пер",
    "корп",
    "стр",
    "оф",
    "кв",
    "пом",
    "мкр",
    "р-н",
    "обл",
    "п",
    "тел",
    "шт",
    "№",
    "No",
    "St",
    "Rd",
    "Ave",
    "Bldg",
    "Fl",
    "Ofis",
    "uy",
    "ko'ç",
    "ko‘ç",
)
_AFTER_ABBR = re.compile(r"(?<![\w.])(" + "|".join(re.escape(a) for a in _ABBREVIATIONS) + r")(\.?) (?=[\w«(№])")
_NUMBER_NO = re.compile(r"№ ")
_NUMBER_UNIT = re.compile(
    r"(?<=\d) (?=(?:%|сум|so'm|som|UZS|USD|EUR|RUB|мм|см|м|кг|т|шт|дн|мес|кВт|кВА|В|А|л|мин|ч"
    r"|pcs|kg|mm|cm|days|months)(?![\w]))"
)
_OPEN_BEFORE = "  \t\n([{—–-/"


def quotes(text: str, lang: Lang) -> str:
    """Прямые и «английские» кавычки → «ёлочки» (внутренние — „лапки“) в ru и uz; en и прочее — без изменений."""
    if lang not in _QUOTED_LANGS or not text:
        return text
    out: list[str] = []
    depth = 0
    previous = ""
    for char in text:
        if char == '"' and depth == 0 and previous.isdigit():
            out.append(char)  # прямая кавычка сразу после цифры вне кавычек — знак дюйма (1/2", 27"), не трогаем
        elif char in '"“”„':
            if char in "“„":
                opening = True
            elif char == "”":
                opening = False
            else:
                opening = previous == "" or previous in _OPEN_BEFORE
            if opening:
                out.append("«" if depth == 0 else "„")
                depth += 1
            else:
                depth = max(0, depth - 1)
                out.append("»" if depth == 0 else "“")
        else:
            out.append(char)
        previous = char
    return "".join(out)


def tidy(text: str, lang: Lang) -> str:
    """Типографика строки: кавычки, тире между словами, неразрывные пробелы после сокращений и перед единицами."""
    if not text:
        return text
    text = quotes(text, lang)
    text = text.replace(" - ", f"{NBSP}— ").replace(" – ", f"{NBSP}— ")
    text = _NUMBER_NO.sub(f"№{NBSP}", text)
    text = _AFTER_ABBR.sub(lambda m: f"{m.group(1)}{m.group(2)}{NBSP}", text)
    return _NUMBER_UNIT.sub(NBSP, text)


def address(text: str, lang: Lang) -> str:
    """Адрес и название: типографика строки и склейка внутри элементов между запятыми — строка рвётся только по запятой
    (так «ул. Образцовая, 46» не теряет номер дома на новой строке)."""
    text = tidy(text, lang)
    if "," not in text:
        return text
    parts = [part.strip() for part in text.split(",")]
    return ", ".join(part.replace(" ", NBSP) if len(part) <= 28 else part for part in parts if part)

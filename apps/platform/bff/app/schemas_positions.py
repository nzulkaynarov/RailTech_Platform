"""Очередь «не из справочника» для должностей сотрудников (DM-POSITIONS-1; tag `admin`).

Данные о сотрудниках ERP не хранит: очередь собирает BFF из сводки CRM («текст → число»).
Код новой должности предлагается из текста латиницей — его можно поправить до создания.
"""

import re
import unicodedata
from collections.abc import Iterable

from pydantic import BaseModel, ConfigDict, Field

POSITION_CODE = r"^[a-z][a-z0-9_-]*$"
_MAX_CODE = 50

_RU = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z",
    "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r",
    "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh",
    "щ": "shch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    "ў": "o", "қ": "q", "ғ": "g", "ҳ": "h",
}  # fmt: skip


def suggest_code(text: str, taken: Iterable[str] = ()) -> str:
    """Код из текста должности: латиница в нижнем регистре, слова через `_`; занятый — с номером."""
    plain = "".join(_RU.get(ch, ch) for ch in text.casefold())
    plain = unicodedata.normalize("NFKD", plain).encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9]+", "_", plain).strip("_")
    if not base or not base[0].isalpha():
        base = f"position_{base}".strip("_")
    base = base[:_MAX_CODE].rstrip("_")
    used = set(taken)
    code, n = base, 2
    while code in used:
        suffix = f"_{n}"
        code, n = f"{base[: _MAX_CODE - len(suffix)]}{suffix}", n + 1
    return code


class UnlistedPosition(BaseModel):
    text: str
    count: int = Field(ge=1)
    suggested_code: str = Field(pattern=POSITION_CODE, max_length=_MAX_CODE)


class UnlistedPositionList(BaseModel):
    items: list[UnlistedPosition]


class PositionAddIn(BaseModel):
    """Создать должность из текста и привязать к ней всех с этим текстом."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=120)
    code: str = Field(pattern=POSITION_CODE, max_length=_MAX_CODE)


class PositionLinkIn(BaseModel):
    """Привязать всех с этим текстом к существующей должности (без создания)."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=120)
    code: str = Field(pattern=POSITION_CODE, max_length=_MAX_CODE)


class PositionLinkResult(BaseModel):
    """Итог: привязано; `skipped` — выше вашего уровня, остались без должности из справочника."""

    bound: int = Field(ge=0)
    skipped: int = Field(ge=0)

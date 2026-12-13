"""Должности сотрудников: значение справочника ERP и показ должности (DM-POSITIONS-1).

Справочник один — в ERP (PTY-15, DIC-staff_position); у сотрудника CRM хранит код.
Чистые функции без I/O.
Правило неизвестного значения (`unknown_value: raw_and_queue`): текст должности без кода
остаётся текстом и показывается как есть, а в очереди «не из справочника» собирается по тексту.
"""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Final

LANGUAGES: Final = ("ru", "uz", "en")


@dataclass(frozen=True, slots=True)
class StaffPosition:
    """Значение справочника: код, названия на трёх языках, действует ли, порядок показа."""

    code: str
    name_ru: str
    name_uz: str = ""
    name_en: str = ""
    is_active: bool = True
    sort_order: int = 0

    def names(self) -> dict[str, str]:
        return {"ru": self.name_ru, "uz": self.name_uz, "en": self.name_en}


def norm_text(value: str | None) -> str:
    """Ключ сравнения текстов должности: без крайних пробелов и без учёта регистра."""
    return " ".join((value or "").split()).casefold()


def find(code: str | None, positions: Iterable[StaffPosition]) -> StaffPosition | None:
    key = (code or "").strip()
    return next((p for p in positions if p.code == key), None) if key else None


def offered(positions: Iterable[StaffPosition]) -> list[StaffPosition]:
    """Что предлагать при выборе: действующие значения по порядку показа."""
    return sorted((p for p in positions if p.is_active), key=lambda p: (p.sort_order, p.name_ru))


def label(names: Mapping[str, str] | None, lang: str | None) -> str:
    """Название на языке; пустое — по-русски."""
    if not names:
        return ""
    return (names.get(lang or "ru") or "").strip() or (names.get("ru") or "").strip()


def display(raw: str | None, names: Mapping[str, str] | None, lang: str | None) -> str | None:
    """Должность для показа: выбрана — название на языке читающего; иначе прежняя строка."""
    text = label(names, lang)
    if text:
        return text
    return (raw or "").strip() or None


def unlisted(texts: Iterable[str | None]) -> list[tuple[str, int]]:
    """Очередь «не из справочника»: тексты должностей без кода → (первое написание, число).

    Тексты, различающиеся регистром и крайними пробелами, — одна строка; порядок — по числу."""
    counts: Counter[str] = Counter()
    first: dict[str, str] = {}
    for text in texts:
        key = norm_text(text)
        if not key:
            continue
        counts[key] += 1
        first.setdefault(key, " ".join((text or "").split()))
    return sorted(
        ((first[k], n) for k, n in counts.items()), key=lambda r: (-r[1], norm_text(r[0]))
    )


def parse_staff_position(row: object) -> StaffPosition | None:
    """Строка ответа ERP → должность; негодная строка пропускается (терпимый читатель)."""
    if not isinstance(row, dict):
        return None
    code = row.get("code")
    names: Any = row.get("name")
    if not isinstance(code, str) or not code.strip() or not isinstance(names, dict):
        return None

    def label(lang: str) -> str:
        value = names.get(lang)
        return value.strip() if isinstance(value, str) else ""

    if not label("ru"):
        return None
    return StaffPosition(
        code=code.strip(),
        name_ru=label("ru"),
        name_uz=label("uz"),
        name_en=label("en"),
        is_active=row.get("is_active") is not False,
        sort_order=row["sort_order"] if isinstance(row.get("sort_order"), int) else 0,
    )

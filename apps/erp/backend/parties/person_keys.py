"""Ключ тождества человека (PTY-16, data-standard DS-15): e-mail в нижнем регистре, затем телефон в E.164.

Чистые функции без обращений к базе: их же использует миграция `parties/0052`, поэтому модуль не импортирует модели.
Телефон без кода страны из 9 цифр — местный номер Узбекистана (`+998`), как в CRM (`lead_sources.normalize_phone_e164`);
всё, что не удалось привести к E.164, ключом не служит (человек остаётся отдельной записью).
"""

from __future__ import annotations

import re

_PHONE_CHARS = re.compile(r"[(\s]*\+?[\d\s()\-.]+", re.ASCII)
_NON_DIGITS = re.compile(r"\D", re.ASCII)
_UZ_COUNTRY = "998"
_UZ_LOCAL_LEN = 9
_E164_MIN, _E164_MAX = 8, 15


def normalize_email(raw: str | None) -> str:
    """Нижний регистр без пробелов по краям; без «@» — не e-mail, ключа нет."""
    value = (raw or "").strip().lower()
    return value if "@" in value else ""


def normalize_phone(raw: str | None) -> str:
    """Телефон → E.164 (`+998901234567`); не получилось — пустая строка."""
    text = (raw or "").strip()
    if not text or not _PHONE_CHARS.fullmatch(text):
        return ""
    digits = _NON_DIGITS.sub("", text)
    if not text.lstrip("( ").startswith("+"):
        if digits.startswith("00"):
            digits = digits[2:]
        elif len(digits) == _UZ_LOCAL_LEN:
            digits = _UZ_COUNTRY + digits
        else:
            return ""
    if digits.startswith(_UZ_COUNTRY) and len(digits) != len(_UZ_COUNTRY) + _UZ_LOCAL_LEN:
        return ""
    if not (_E164_MIN <= len(digits) <= _E164_MAX) or digits.startswith("0"):
        return ""
    return f"+{digits}"


def person_key(email: str | None, phone: str | None) -> tuple[str, str]:
    """`("email", значение)`, иначе `("phone", значение)`, иначе `("", "")` — ключа нет."""
    mail = normalize_email(email)
    if mail:
        return "email", mail
    number = normalize_phone(phone)
    if number:
        return "phone", number
    return "", ""

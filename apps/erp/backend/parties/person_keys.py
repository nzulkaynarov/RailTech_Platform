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
_INTL_MIN_AFTER_00 = 10
_E164 = re.compile(r"[1-9]\d{7,14}")


def normalize_email(raw: str | None) -> str:
    """Нижний регистр без пробелов по краям; ключ — только форма `локальная@домен` с непустыми частями, иначе пусто."""
    value = (raw or "").strip().lower()
    local, sep, domain = value.partition("@")
    if not sep or not local or not domain or "@" in domain or any(ch.isspace() for ch in value):
        return ""
    return value


def normalize_phone(raw: str | None) -> str:
    """Телефон → E.164 (`+998901234567`) теми же исходами, что у CRM (`lead_sources.normalize_phone_e164`); не вышло — пусто."""
    text = (raw or "").strip()
    if not text or not _PHONE_CHARS.fullmatch(text):
        return ""
    digits = _NON_DIGITS.sub("", text)
    if not text.lstrip("( ").startswith("+"):
        if digits.startswith("00"):
            digits = digits[2:]
            if len(digits) < _INTL_MIN_AFTER_00:
                return ""
        elif len(digits) == _UZ_LOCAL_LEN:
            digits = _UZ_COUNTRY + digits
        elif digits.startswith("8") and len(digits) in (_UZ_LOCAL_LEN + 1, _UZ_LOCAL_LEN + 2):
            return ""  # местный префикс «8»: страна неизвестна
    if digits.startswith(_UZ_COUNTRY) and len(digits) != len(_UZ_COUNTRY) + _UZ_LOCAL_LEN:
        return ""
    return f"+{digits}" if _E164.fullmatch(digits) else ""


def person_key(email: str | None, phone: str | None) -> tuple[str, str]:
    """`("email", значение)`, иначе `("phone", значение)`, иначе `("", "")` — ключа нет."""
    mail = normalize_email(email)
    if mail:
        return "email", mail
    number = normalize_phone(phone)
    if number:
        return "phone", number
    return "", ""

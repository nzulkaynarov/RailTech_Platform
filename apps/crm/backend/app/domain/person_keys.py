"""Ключ тождества человека (PTY-16, data-standard DS-15): e-mail в нижнем регистре, затем
телефон E.164.

То же правило, что у ERP (`parties/person_keys.py`): две реализации и общий файл входов
`packages/contracts/data-model/person-key-cases.json`, по которому оба приложения проверяют
паритет в своих тестах. Телефон — `lead_sources.normalize_phone_e164` (общий с приёмом лидов).
Чистые функции без базы.
"""

from app.domain.lead_sources import normalize_phone_e164


def normalize_email(raw: str | None) -> str:
    """Нижний регистр без пробелов по краям; ключ — только форма `локальная@домен` с непустыми
    частями, иначе пусто."""
    value = (raw or "").strip().lower()
    local, sep, domain = value.partition("@")
    if not sep or not local or not domain or "@" in domain or any(ch.isspace() for ch in value):
        return ""
    return value


def normalize_phone(raw: str | None) -> str:
    """Телефон → E.164; не вышло — пустая строка."""
    return normalize_phone_e164(raw) or ""


def person_key(email: str | None, phone: str | None) -> tuple[str, str]:
    """`("email", значение)`, иначе `("phone", значение)`, иначе `("", "")` — ключа нет."""
    mail = normalize_email(email)
    if mail:
        return "email", mail
    number = normalize_phone(phone)
    if number:
        return "phone", number
    return "", ""

"""Единый сопоставитель контрагента для распознавания писем (ADR-0034 §1, ADR-0028; ЗАЯВКА-ПИСЬМО L1).

Вход — то, что письмо говорит об отправителе: налоговый номер, адреса, название. Выход — одно из трёх состояний:
`matched` (одна активная компания), `ambiguous` (несколько — человек выберет), `none` (нет). Идентификатор компании
всегда берёт код из базы, модель его не называет (ORCHESTRATOR §3 п. 4); компания не создаётся и не выбирается за человека.

Порядок доверия — первый шаг, давший хоть одну компанию, решает: налоговый номер → адрес контакта → общий адрес
компании → домен адресов контактов → название. Публичная почта (gmail.com, mail.ru …) организацией не считается;
собственная компания (владелец ERP) в ответ не попадает — пересланное своё письмо не «клиент». Архивные не берутся.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final

from django.db.models import Q
from django.db.models.functions import Lower

MATCHED: Final = "matched"
AMBIGUOUS: Final = "ambiguous"
NONE: Final = "none"

CANDIDATES_LIMIT: Final = 5

PUBLIC_DOMAINS: Final = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "mail.ru",
        "inbox.ru",
        "list.ru",
        "bk.ru",
        "internet.ru",
        "yandex.ru",
        "yandex.com",
        "ya.ru",
        "rambler.ru",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "icloud.com",
        "me.com",
        "yahoo.com",
        "proton.me",
        "protonmail.com",
        "mail.uz",
        "umail.uz",
        "inbox.uz",
        "bk.uz",
    }
)

_FORMS: Final = re.compile(
    r"\b(ООО|ОАО|ЗАО|АО|ИП|ЧП|МЧЖ|АЖ|ХК|ОсОО|OOO|MChJ|MCHJ|AJ|XK|LLC|JSC|OJSC|CJSC|Ltd|Inc|GmbH|FZE|FZCO)\b\.?",
    re.IGNORECASE,
)
_NOISE: Final = re.compile(r"[«»\"“”„'`.,;:()\-–—]+")
_SPACES: Final = re.compile(r"\s+")
_EMAIL: Final = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")


@dataclass(frozen=True)
class PartyClues:
    """Что письмо говорит об отправителе; пустое — не сказано."""

    tax_id: str = ""
    emails: tuple[str, ...] = ()
    name: str = ""


@dataclass(frozen=True)
class Candidate:
    company_id: int
    name: str
    inn: str


@dataclass(frozen=True)
class PartyMatch:
    state: str = NONE
    basis: str = ""  # tax_id | contact_email | company_email | domain | name
    candidates: tuple[Candidate, ...] = field(default_factory=tuple)

    @property
    def company_id(self) -> int | None:
        return self.candidates[0].company_id if self.state == MATCHED else None

    def as_dict(self) -> dict:
        return {
            "state": self.state,
            "basis": self.basis,
            "company_id": self.company_id,
            "candidates": [{"company_id": c.company_id, "name": c.name, "inn": c.inn} for c in self.candidates],
        }


def emails_in(text: str) -> tuple[str, ...]:
    """Адреса из текста письма, в порядке появления, без повторов (нижний регистр)."""
    seen: dict[str, None] = {}
    for found in _EMAIL.findall(text or ""):
        seen.setdefault(found.lower().rstrip(".").strip(), None)
    return tuple(seen)


def public_or_empty(domain: str) -> bool:
    return (
        not domain
        or "." not in domain
        or domain in PUBLIC_DOMAINS
        or any(domain.endswith("." + public) for public in PUBLIC_DOMAINS)
    )


def domain_of(email: str) -> str:
    return email.strip().lower().rpartition("@")[2]


def normalize_name(name: str) -> str:
    """Название для точного сравнения: без формы организации, кавычек и знаков, в нижнем регистре."""
    value = _NOISE.sub(" ", _FORMS.sub(" ", name or ""))
    return _SPACES.sub(" ", value).strip().casefold()


def _own_company_id() -> int | None:
    from core.tenant import own_company_id

    try:
        return own_company_id()
    except Exception:  # noqa: BLE001 — не удалось определить свою компанию (несколько без настройки): не исключаем
        return None


def _result(basis: str, rows: list[Candidate]) -> PartyMatch:
    unique = list({row.company_id: row for row in rows}.values())
    if not unique:
        return PartyMatch()
    state = MATCHED if len(unique) == 1 else AMBIGUOUS
    return PartyMatch(state, basis, tuple(unique[:CANDIDATES_LIMIT]))


def match_party(clues: PartyClues) -> PartyMatch:
    """Сопоставить подсказки письма с контрагентами ERP (одна запись на юрлицо — ADR-0028)."""
    from parties.models import Company

    own_id = _own_company_id()
    companies = Company.objects.active()
    if own_id:
        companies = companies.exclude(pk=own_id)

    def pick(query) -> list[Candidate]:
        rows = query.order_by("name", "id").values_list("id", "name", "inn")[: CANDIDATES_LIMIT + 1]
        return [Candidate(pk, name, inn or "") for pk, name, inn in rows]

    if clues.tax_id:
        found = pick(companies.filter(Q(inn=clues.tax_id) | Q(stated_inn=clues.tax_id)).distinct())
        if found:
            return _result("tax_id", found)

    emails = tuple(address.lower() for address in clues.emails if "@" in address)
    if emails:
        found = pick(companies.filter(contacts__archived_at__isnull=True, contacts__email__in=emails).distinct())
        if found:
            return _result("contact_email", found)
        found = pick(companies.annotate(_mail=Lower("email")).filter(_mail__in=emails))
        if found:
            return _result("company_email", found)

    domains = sorted({domain_of(address) for address in emails if not public_or_empty(domain_of(address))})
    if domains:
        domain_q = Q()
        for domain in domains:
            domain_q |= Q(contacts__email__iendswith=f"@{domain}")
        found = pick(companies.filter(domain_q, contacts__archived_at__isnull=True).distinct())
        if found:
            return _result("domain", found)

    key = normalize_name(clues.name)
    if len(key) >= 3:
        # Совпадение по названию — только точное после нормализации; «похожие» человек находит поиском сам.
        rows = companies.filter(name__icontains=key.split()[0]).order_by("name", "id").values_list("id", "name", "inn")
        exact = [Candidate(pk, name, inn or "") for pk, name, inn in rows[:200] if normalize_name(name) == key]
        if exact:
            return _result("name", exact)
    return PartyMatch()

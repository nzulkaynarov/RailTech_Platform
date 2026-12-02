"""Единый сопоставитель контрагента для распознавания писем (ADR-0034 §1, ADR-0028; ЗАЯВКА-ПИСЬМО L1).

Вход — то, что документ говорит об отправителе, в том виде, как получено: налоговый номер, регистрационный номер и
страна, адреса, название. Выход — состояние `matched` (одна активная компания, надёжное совпадение), `ambiguous`
(несколько или неточное совпадение — человек выберет), `none` (нет); у каждого кандидата своя причина (`reason`) и
оценка (`score`, 0–100), исходные факты возвращаются как получены. Идентификатор компании всегда берёт код из базы, модель
его не называет (ORCHESTRATOR §3 п. 4); компания не создаётся и не выбирается за человека.

Порядок доверия — первый шаг, давший хоть одну компанию, решает: налоговый номер → регистрационный номер вместе со
страной → адрес контакта → общий адрес компании → домен адресов контактов → название (точное после нормализации — или
похожее не ниже порога, тогда только кандидат). Публичная почта (gmail.com, mail.ru …) организацией не считается;
собственная компания (владелец ERP) в ответ не попадает — пересланное своё письмо не «клиент». Архивные не берутся.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Final

from django.db.models import Q, Value
from django.db.models.functions import Lower, Replace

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

# Организационные формы и слова-«хвосты»: при сравнении названий отбрасываются (границы слова, регистр не важен).
FORMS: Final = (
    "ООО",
    "ОАО",
    "ЗАО",
    "АО",
    "ИП",
    "ЧП",
    "СП",
    "МЧЖ",
    "АЖ",
    "ХК",
    "ОсОО",
    "OOO",
    "MChJ",
    "MCHJ",
    "AJ",
    "XK",
    "QK",
    "LLC",
    "LLP",
    "JSC",
    "OJSC",
    "CJSC",
    "Ltd",
    "Inc",
    "Corp",
    "Corporation",
    "Company",
    "Co",
    "PLC",
    "GmbH",
    "FZE",
    "FZCO",
)
_FORMS: Final = re.compile(r"(?<![\w])(" + "|".join(FORMS) + r")(?![\w])\.?", re.IGNORECASE)
_NOISE: Final = re.compile(r"[«»\"“”„'`.,;:()\-–—&/]+")
_SPACES: Final = re.compile(r"\s+")
_EMAIL: Final = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
_CYRILLIC: Final = re.compile(r"[а-яё]")
# Латинские буквы, неотличимые на глаз от кириллических; в слове, где уже есть кириллица, это опечатка раскладки.
_LOOKALIKE: Final = str.maketrans("aceopxykmhtb", "асеорхукмнтв")

NAME_THRESHOLD: Final = 0.85  # ниже — не «похоже»; выше, но не точное — только кандидат, выбирает человек

SCORE_TAX_ID: Final = 100
SCORE_REGISTRATION: Final = 95
SCORE_CONTACT_EMAIL: Final = 90
SCORE_COMPANY_EMAIL: Final = 85
SCORE_DOMAIN: Final = 60


@dataclass(frozen=True)
class PartyClues:
    """Что документ говорит об отправителе, как получено; пустое — не сказано."""

    tax_id: str = ""
    registration_number: str = ""
    country: str = ""  # код ISO (alpha-2/alpha-3) или название страны, как написано
    emails: tuple[str, ...] = ()
    name: str = ""

    def facts(self) -> dict:
        return {
            "tax_id": self.tax_id,
            "registration_number": self.registration_number,
            "country": self.country,
            "emails": list(self.emails),
            "name": self.name,
        }


@dataclass(frozen=True)
class Candidate:
    company_id: int
    name: str
    inn: str
    reason: str  # tax_id | registration_number | contact_email | company_email | domain | name
    score: int  # 0–100


@dataclass(frozen=True)
class PartyMatch:
    state: str = NONE
    candidates: tuple[Candidate, ...] = field(default_factory=tuple)
    facts: dict = field(default_factory=dict)

    @property
    def company_id(self) -> int | None:
        return self.candidates[0].company_id if self.state == MATCHED else None

    def as_dict(self) -> dict:
        return {
            "state": self.state,
            "company_id": self.company_id,
            "candidates": [
                {
                    "company_id": c.company_id,
                    "name": c.name,
                    "inn": c.inn,
                    "reason": c.reason,
                    "score": c.score,
                }
                for c in self.candidates
            ],
            "facts": self.facts,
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
    """Название для сравнения: без формы организации, кавычек и знаков, нижний регистр, «ё» как «е»; латинские двойники
    букв внутри слова с кириллицей читаются как кириллица."""
    value = _SPACES.sub(" ", _NOISE.sub(" ", _FORMS.sub(" ", name or ""))).strip().casefold().replace("ё", "е")
    words = [w.translate(_LOOKALIKE) if _CYRILLIC.search(w) else w for w in value.split()]
    return " ".join(words)


def _own_company_id() -> int | None:
    from core.tenant import own_company_id

    try:
        return own_company_id()
    except Exception:  # noqa: BLE001 — не удалось определить свою компанию (несколько без настройки): не исключаем
        return None


def _result(clues: PartyClues, rows: list[Candidate], *, sure: bool = True) -> PartyMatch:
    """Кандидаты шага → итог. `matched` — ровно одна компания и надёжное совпадение (`sure`); иначе человек выбирает."""
    unique = sorted(
        {row.company_id: row for row in rows}.values(),
        key=lambda row: (-row.score, row.name, row.company_id),
    )
    if not unique:
        return PartyMatch(facts=clues.facts())
    state = MATCHED if len(unique) == 1 and sure else AMBIGUOUS
    return PartyMatch(state, tuple(unique[:CANDIDATES_LIMIT]), clues.facts())


def _name_candidates(companies, key: str) -> list[Candidate]:
    """Компании с названием не ниже порога схожести; точное после нормализации — оценка 100."""
    tokens = [word for word in key.split() if len(word) >= 3] or [key]
    name_q = Q()
    for token in tokens:
        name_q |= Q(_plain__contains=token)
    rows = (
        companies.annotate(_plain=Replace(Lower("name"), Value("ё"), Value("е")))
        .filter(name_q)
        .order_by("name", "id")
        .values_list("id", "name", "inn")[:300]
    )
    found: list[Candidate] = []
    for pk, name, inn in rows:
        ratio = SequenceMatcher(None, key, normalize_name(name)).ratio()
        if ratio >= NAME_THRESHOLD:
            # 100 — только полное совпадение после нормализации; неточное не округляется до 100.
            score = 100 if ratio == 1.0 else min(99, round(ratio * 100))
            found.append(Candidate(pk, name, inn or "", "name", score))
    return found


def match_party(clues: PartyClues) -> PartyMatch:
    """Сопоставить подсказки документа с контрагентами ERP (одна запись на юрлицо — ADR-0028)."""
    from parties.models import Company

    from core.models import Country

    own_id = _own_company_id()
    companies = Company.objects.active()
    if own_id:
        companies = companies.exclude(pk=own_id)

    def pick(query, reason: str, score: int) -> list[Candidate]:
        rows = query.order_by("name", "id").values_list("id", "name", "inn")[: CANDIDATES_LIMIT + 1]
        return [Candidate(pk, name, inn or "", reason, score) for pk, name, inn in rows]

    if clues.tax_id:
        found = pick(
            companies.filter(Q(inn=clues.tax_id) | Q(stated_inn=clues.tax_id)).distinct(),
            "tax_id",
            SCORE_TAX_ID,
        )
        if found:
            return _result(clues, found)

    number, country = clues.registration_number.strip(), clues.country.strip()
    if number and country:
        # Номера разных стран пересекаются: без страны регистрационный номер не признак (parties.Company).
        country_ids = Country.objects.filter(
            Q(alpha2__iexact=country)
            | Q(alpha3__iexact=country)
            | Q(code__iexact=country)
            | Q(name__iexact=country)
            | Q(name_en__iexact=country)
            | Q(name_uz__iexact=country)
        ).values_list("pk", flat=True)
        found = pick(
            companies.filter(registration_number__iexact=number, country__in=list(country_ids)),
            "registration_number",
            SCORE_REGISTRATION,
        )
        if found:
            return _result(clues, found)

    emails = tuple(address.lower() for address in clues.emails if "@" in address)
    if emails:
        found = pick(
            companies.filter(contacts__archived_at__isnull=True, contacts__email__in=emails).distinct(),
            "contact_email",
            SCORE_CONTACT_EMAIL,
        )
        if found:
            return _result(clues, found)
        found = pick(
            companies.annotate(_mail=Lower("email")).filter(_mail__in=emails),
            "company_email",
            SCORE_COMPANY_EMAIL,
        )
        if found:
            return _result(clues, found)

    domains = sorted({domain_of(address) for address in emails if not public_or_empty(domain_of(address))})
    if domains:
        domain_q = Q()
        for domain in domains:
            domain_q |= Q(contacts__email__iendswith=f"@{domain}")
        found = pick(
            companies.filter(domain_q, contacts__archived_at__isnull=True).distinct(),
            "domain",
            SCORE_DOMAIN,
        )
        if found:
            return _result(clues, found)

    key = normalize_name(clues.name)
    if len(key) >= 3:
        found = _name_candidates(companies, key)
        if found:
            # Один выбирается сам только при точном совпадении; «похожее» — кандидат, решает человек.
            return _result(clues, found, sure=all(c.score == 100 for c in found))
    return PartyMatch(facts=clues.facts())

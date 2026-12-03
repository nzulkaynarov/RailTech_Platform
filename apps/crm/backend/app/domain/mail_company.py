"""Организация из письма: название, налоговый номер, домен отправителя (MAIL-COMPANY).

Чистые функции без I/O. Читают только текст, уже лежащий в CRM (тема, имя отправителя, текст и
подпись письма), и ничего никуда не отправляют. Найденное — подсказка «как получено»: человек
сопоставляет её с записью компании сам (выбор в поле «Компания»), ничего не создаётся. Неоднозначное
(несколько разных названий или номеров в теле письма) не угадывается — подсказки нет.
"""

import re
from dataclasses import dataclass
from typing import Final

from app.domain.mail_types import PUBLIC_DOMAINS

_FORMS: Final = (
    r"ООО|ОАО|ЗАО|АО|ИП|ЧП|МЧЖ|АЖ|ХК|ОсОО|"
    r"OOO|MChJ|MCHJ|AJ|XK|LLC|JSC|OJSC|CJSC|Ltd|Inc|GmbH|FZE|FZCO"
)
_OPEN: Final = r"[«\"“„]"
_CLOSE: Final = r"[»\"”]"
# Форма и название: `ООО «Ромашка»` (в кавычках) или `ООО Ромашка Трейд` (до четырёх слов).
_PREFIXED_QUOTED: Final = re.compile(
    rf"\b(?P<form>{_FORMS})\.?\s*{_OPEN}\s*(?P<name>[^\n»\"”“„]{{2,80}}?)\s*{_CLOSE}"
)
_PREFIXED_PLAIN: Final = re.compile(
    rf"\b(?P<form>{_FORMS})\.?\s+(?P<name>[A-ZА-ЯЁ][\w&.\-]*(?:[ \t]+[A-ZА-ЯЁ][\w&.\-]*){{0,3}})"
)
_SUFFIXED: Final = re.compile(
    rf"\b(?P<name>[A-Z][\w&\-]*(?:[ \t]+[A-Z][\w&\-]*){{0,3}}?),?[ \t]+(?P<form>{_FORMS})\b\.?"
)
_TAX: Final = re.compile(
    r"(?:ИНН|INN|СТИР|STIR|Tax\s*ID)\s*(?:/\s*КПП\s*)?[:№#=\-]?\s*(?P<num>\d{9,12})(?!\d)",
    re.IGNORECASE,
)
_SPACES: Final = re.compile(r"\s+")
_NAME_MAX: Final = 255


@dataclass(frozen=True, slots=True)
class CompanyHint:
    """Что в письме сказано об организации отправителя; пустые поля — не найдено."""

    name: str | None = None
    tax_id: str | None = None
    domain: str | None = None

    @property
    def empty(self) -> bool:
        return self.name is None and self.tax_id is None and self.domain is None

    @property
    def raw(self) -> str | None:
        """Как получено: название, иначе налоговый номер, иначе домен (для поля «Компания»)."""
        return self.name or self.tax_id or self.domain


def _clean(value: str) -> str:
    return _SPACES.sub(" ", value).strip(" \t,.;:-")


def _names(text: str) -> list[str]:
    """Названия с организационной формой в порядке появления, без повторов."""
    found: list[tuple[int, str]] = []
    covered: list[tuple[int, int]] = []
    for pattern in (_PREFIXED_QUOTED, _PREFIXED_PLAIN, _SUFFIXED):
        for m in pattern.finditer(text):
            if any(a <= m.start() < b for a, b in covered):
                continue
            name, form = _clean(m.group("name")), m.group("form")
            if len(name) < 2 or name.casefold() in {f.casefold() for f in _FORMS.split("|")}:
                continue
            covered.append((m.start(), m.end()))
            if pattern is _SUFFIXED:
                full = f"{name} {form}"
            elif pattern is _PREFIXED_QUOTED:
                full = f"{form} «{name}»"
            else:
                full = f"{form} {name}"
            found.append((m.start(), full[:_NAME_MAX]))
    seen: set[str] = set()
    ordered: list[str] = []
    for _, full in sorted(found):
        if full.casefold() not in seen:
            seen.add(full.casefold())
            ordered.append(full)
    return ordered


def _single(values: list[str]) -> str | None:
    return values[0] if len({v.casefold() for v in values}) == 1 else None


def _tax_ids(text: str) -> list[str]:
    return [m.group("num") for m in _TAX.finditer(text)]


def sender_domain(email: str) -> str | None:
    """Домен адреса отправителя; публичная почта (gmail.com, mail.ru …) — не организация."""
    domain = email.strip().lower().rpartition("@")[2]
    if "." not in domain or domain in PUBLIC_DOMAINS:
        return None
    if any(domain.endswith("." + d) for d in PUBLIC_DOMAINS):
        return None
    return domain


def detect(*, from_name: str, from_email: str, subject: str, text: str, tail: str) -> CompanyHint:
    """Организация отправителя по письму. Порядок доверия: подпись и имя отправителя, затем тело
    (тема и тело — только если названа ровно одна организация и один номер)."""
    own = _names(f"{from_name}\n{tail}")
    body = _names(f"{subject}\n{text}")
    name = own[0] if own else _single(body)
    own_tax = _tax_ids(tail)
    tax_id = own_tax[0] if own_tax else _single(_tax_ids(f"{subject}\n{text}\n{from_name}"))
    return CompanyHint(name=name, tax_id=tax_id, domain=sender_domain(from_email))

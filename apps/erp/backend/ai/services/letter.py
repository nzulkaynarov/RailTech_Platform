"""Шапка документа-письма в единой службе распознавания (ADR-0034 §1; ЗАЯВКА-ПИСЬМО L1).

Сначала читает код (`origin = document`): налоговый и регистрационный номера, адреса почты, исходящий номер и дату, даты и
срок ответа, телефоны, названия организаций с формой, подпись (должность и ФИО). Модель (функция `letter_header`, тот же
шлюз) предлагает только то, чего код не прочитал, и то, что кодом не читается — тему, суть и вид (`origin = proposed`);
значение, прочитанное кодом, модель не заменяет. Контрагента по подсказкам выбирает сопоставитель (`party_matcher`):
идентификатор компании приходит только из базы, не от модели.

Нет модели (выключена, бюджет, «Строгая» политика у скана) — шапка из того, что прочитал код, без поддельных предложений.
Данные письма не пишутся никуда: итог — `Recognition.header`, запись результата — дело владельца результата
(«кому принадлежит результат, тот его и записывает»).
"""

from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from typing import Any, Final

from django.conf import settings
from django.utils import timezone

from .gateway import JsonCall, call_json, text_block
from .party_matcher import FORMS, PartyClues, domain_of, emails_in, match_party, public_or_empty
from .prompts import load_prompt

logger = logging.getLogger(__name__)

ORIGIN_DOCUMENT: Final = "document"
ORIGIN_PROPOSED: Final = "proposed"

KINDS: Final = ("request", "claim", "offer", "notice", "reply", "other")
LIMITS: Final = {
    "sender_name": 255,
    "sender_ref_number": 64,
    "subject": 300,
    "summary": 2000,
    "contact_name": 120,
    "contact_position": 120,
    "contact_phone": 32,
    "registration_number": 64,
    "country": 64,
}
MODEL_ONLY: Final = (
    "subject",
    "summary",
    "kind",
)  # кодом не читаются — всегда от модели, с пометкой «предложено»
DUE_PAST: Final = timedelta(days=365)  # срок не старше года и не дальше двух лет — иначе это ошибка чтения, не срок
DUE_AHEAD: Final = timedelta(days=730)
MAX_TEXT: Final = 12_000  # начало письма: суть, реквизиты, срок
MAX_TOKENS: Final = 1200
MAX_EMAILS: Final = 10
MAX_PHONES: Final = 5
HEAD_CHARS: Final = 700  # бланк: название организации в начале письма
TAIL_CHARS: Final = 900  # подпись: в конце письма

# ИНН организации РУз — 9 цифр рядом со словом ИНН/СТИР/STIR/INN/TIN/Tax ID; 14 цифр (ПИНФЛ) — личные данные, не берём.
_TAX: Final = re.compile(r"(?i)(?:\bИНН|\bСТИР|\bSTIR|\bINN|\bTIN|\bTax\s*ID)\b\D{0,12}?(?<!\d)(\d{9})(?!\d)")
_REG: Final = re.compile(
    r"(?i)(?:рег(?:истрационный)?\.?\s*(?:номер|№)|registration\s*(?:number|no\.?|#)|company\s*(?:number|no\.?|reg\w*))"
    r"\s*[:№#]?\s*(?P<num>[A-Z0-9][A-Z0-9\-/]{3,23})"
)
_COUNTRY: Final = re.compile(r"(?i)(?:страна|country|davlat)\s*[:\-]\s*(?P<name>[^\n,;]{2,40})")

_MONTHS: Final = {
    "января": 1,
    "февраля": 2,
    "марта": 3,
    "апреля": 4,
    "мая": 5,
    "июня": 6,
    "июля": 7,
    "августа": 8,
    "сентября": 9,
    "октября": 10,
    "ноября": 11,
    "декабря": 12,
}
_DATE_PART: Final = (
    r"(?:\d{1,2}[./]\d{1,2}[./]\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}\s+(?:" + "|".join(_MONTHS) + r")\s+\d{4})"
)
_DATE: Final = re.compile(_DATE_PART, re.IGNORECASE)
# Исходящий номер: «исх. № 12/34 от 01.12.2026», «Исх. 12/34», «Ref: A-12 dated 01.12.2026»; без слова «исх» — «№ 12/34 от …».
_NUM: Final = r"(?P<num>[0-9A-Za-zА-Яа-я][0-9A-Za-zА-Яа-я/\-_.]{0,30})"
_REF: Final = re.compile(
    rf"(?i)(?:\bисх(?:одящий)?\b\.?\s*(?:№|N|No\.?|#)?|\bref(?:erence)?\b\.?\s*(?:№|N|No\.?|#|:)?|(?<![\w])(?:№|No\.?)\s*)"
    rf"\s*{_NUM}(?:\s*(?:от|dated?|from|dan)?\s*(?P<date>{_DATE_PART}))?"
)
_DUE_CUE: Final = re.compile(r"(?i)\b(?:просим|прошу|ответ|направ|предостав|сообщ|срок|please|reply|respond|deadline)")
_DUE_DATE: Final = re.compile(
    rf"(?i)(?:не\s+позднее|до|срок(?:\s+ответа)?\s*[:\-]?|by|until|before)\s*(?P<date>{_DATE_PART})"
)
_DUE_DAYS: Final = re.compile(
    r"(?i)(?:в\s+течение|в\s+срок|within)\s+(?P<n>\d{1,3})\s*(?P<work>рабочих|раб\.?|business|working)?\s*(?:дн|day)"
)
_PHONE: Final = re.compile(r"(?<![\w/.])(?:\+\s?\d|\(?\d)[\d\s\-()]{7,17}\d(?!\d)")
_PHONE_LABEL: Final = re.compile(r"(?i)(?:тел|tel|phone|моб|mob|т\.|ф\.?)[\w.]*[\s:]*$")

# Названия организаций: «ООО «Ромашка»», «ООО Ромашка Трейд», «Example Trade LLC». Правила те же, что у CRM (разбор
# письма): тут они продублированы, потому что домены не импортируют друг друга (ORCHESTRATOR §3).
_FORM_ALT: Final = "|".join(sorted(FORMS, key=len, reverse=True))
_OPEN: Final = r"[«\"“„]"
_CLOSE: Final = r"[»\"”]"
_PREFIXED_QUOTED: Final = re.compile(
    rf"(?<!\w)(?P<form>{_FORM_ALT})\.?\s*{_OPEN}\s*(?P<name>[^\n»\"”“„]{{2,80}}?)\s*{_CLOSE}",
    re.IGNORECASE,
)
_PREFIXED_PLAIN: Final = re.compile(
    rf"(?<!\w)(?P<form>{_FORM_ALT})\.?\s+(?P<name>[A-ZА-ЯЁ][\w&.\-]*(?:[ \t]+[A-ZА-ЯЁ][\w&.\-]*){{0,3}})",
    re.IGNORECASE,
)
_SUFFIXED: Final = re.compile(
    rf"(?<!\w)(?P<name>[A-Z][\w&\-]*(?:[ \t]+[A-Z][\w&\-]*){{0,3}}?),?[ \t]+(?P<form>{_FORM_ALT})(?!\w)\.?"
)
_SPACES: Final = re.compile(r"\s+")

# Подпись: должность и ФИО рядом («Генеральный директор  Иванов И.И.», «Директор» → строкой ниже «Пётр Сидоров»).
_POSITION: Final = re.compile(
    r"(?i)^(?P<pos>(?:(?:первый\s+)?(?:заместитель|зам\.?)\s+)?(?:(?:генеральный|исполнительный|коммерческий|технический|"
    r"финансовый|главный|старший|ведущий)\s+)*(?:директор|начальник|руководитель|менеджер|председатель|специалист|"
    r"инженер|бухгалтер|director|manager|ceo|cfo|coo|head|chief|president|direktor|boshliq|rahbar)"
    r"(?:\s+(?:отдела|департамента|управления|службы|of|по)\s+[^\n\-–—,.]{2,40})?)\b"
)
_WORD: Final = r"[A-ZА-ЯЁ][a-zа-яё]+(?:-[A-ZА-ЯЁ][a-zа-яё]+)?"
_INITIALS: Final = r"[A-ZА-ЯЁ]\.\s?[A-ZА-ЯЁ]\."
_PERSON: Final = re.compile(rf"^(?:{_WORD}\s+{_INITIALS}|{_INITIALS}\s*{_WORD}|{_WORD}\s+{_WORD}(?:\s+{_WORD})?)$")
_NOT_PERSON: Final = re.compile(
    r"(?i)\b(?:директор|начальник|руководитель|менеджер|отдел|director|manager|company|group)\b"
)

_NULLABLE = {"type": ["string", "null"]}
SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "sender_name",
        "sender_ref_number",
        "sender_ref_date",
        "subject",
        "summary",
        "kind",
        "document_due",
        "contact_name",
        "contact_position",
        "contact_phone",
        "registration_number",
        "country",
    ],
    "properties": {
        key: _NULLABLE
        for key in (
            "sender_name",
            "sender_ref_number",
            "sender_ref_date",
            "subject",
            "summary",
            "kind",
            "document_due",
            "contact_name",
            "contact_position",
            "contact_phone",
            "registration_number",
            "country",
        )
    },
}


def tax_ids_in(text: str) -> list[str]:
    """Налоговые номера организаций из текста, в порядке появления, без повторов."""
    return list(dict.fromkeys(_TAX.findall(text or "")))


def parse_date(value: object) -> date | None:
    """Дата из ISO, `ДД.ММ.ГГГГ`, `ДД/ММ/ГГГГ` или «1 декабря 2026»; нечитаемое — None."""
    raw = str(value or "").strip().lower()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", raw):
            return date.fromisoformat(raw[:10])
        m = re.fullmatch(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", raw)
        if m:
            return date(int(m[3]), int(m[2]), int(m[1]))
        m = re.fullmatch(r"(\d{1,2})\s+([а-я]+)\s+(\d{4})", raw)
        if m and m[2] in _MONTHS:
            return date(int(m[3]), _MONTHS[m[2]], int(m[1]))
    except ValueError:
        return None
    return None


def dates_in(text: str) -> list[str]:
    """Все даты текста в ISO, по возрастанию, без повторов (нечитаемые отброшены)."""
    found = {d.isoformat() for d in (parse_date(m.group(0)) for m in _DATE.finditer(text or "")) if d}
    return sorted(found)


def reference_in(text: str, today: date) -> tuple[str, str] | None:
    """Исходящий номер и дата («исх. № 12/34 от 01.12.2026»). Номер без даты — тоже находка (дата пустая)."""
    for m in _REF.finditer(text or ""):
        number = m.group("num").rstrip("./-_")
        if not any(ch.isdigit() for ch in number):
            continue  # «Исх. Иванов» — не номер
        when = parse_date(m.group("date")) if m.group("date") else None
        if when and when > today + timedelta(days=1):
            when = None
        return number[:64], when.isoformat() if when else ""
    return None


def _add_workdays(start: date, days: int) -> date:
    current = start
    while days > 0:
        current += timedelta(days=1)
        if current.weekday() < 5:
            days -= 1
    return current


def due_in(text: str, base: date) -> date | None:
    """Срок ответа: названная дата в предложении с просьбой («до 20.12.2026») либо «в течение N дней» от `base`."""
    for sentence in re.split(r"(?<=[.!?])\s+(?=[A-ZА-ЯЁ])|\n+", text or ""):
        if not _DUE_CUE.search(sentence):
            continue
        for m in _DUE_DATE.finditer(sentence):
            due = parse_date(m.group("date"))
            if due:
                return due
        m = _DUE_DAYS.search(sentence)
        if m:
            days = int(m.group("n"))
            return _add_workdays(base, days) if m.group("work") else base + timedelta(days=days)
    return None


def phones_in(text: str) -> list[str]:
    """Телефоны: с «+» либо после слова «тел./phone»; 9–15 цифр; налоговые и регистрационные номера не телефоны."""
    found: dict[str, None] = {}
    text = text or ""
    for m in _PHONE.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if not 9 <= len(digits) <= 15:
            continue
        if not (m.group(0).lstrip().startswith("+") or _PHONE_LABEL.search(text[max(0, m.start() - 12) : m.start()])):
            continue
        found.setdefault(m.group(0).strip(" -"), None)
    return list(found)


def names_in(text: str) -> list[str]:
    """Названия с организационной формой в порядке появления, без повторов."""
    forms = {form.casefold() for form in FORMS}
    found: list[tuple[int, str]] = []
    covered: list[tuple[int, int]] = []
    for pattern in (_PREFIXED_QUOTED, _PREFIXED_PLAIN, _SUFFIXED):
        for m in pattern.finditer(text or ""):
            if any(a <= m.start() < b for a, b in covered):
                continue
            name = _SPACES.sub(" ", m.group("name")).strip(" \t,.;:-")
            form = m.group("form")
            if len(name) < 2 or name.casefold() in forms:
                continue
            covered.append((m.start(), m.end()))
            if pattern is _SUFFIXED:
                full = f"{name} {form}"
            elif pattern is _PREFIXED_QUOTED:
                full = f"{form} «{name}»"
            else:
                full = f"{form} {name}"
            found.append((m.start(), full[:255]))
    seen: set[str] = set()
    ordered: list[str] = []
    for _pos, full in sorted(found):
        if full.casefold() not in seen:
            seen.add(full.casefold())
            ordered.append(full)
    return ordered


def sender_name_in(text: str) -> str | None:
    """Организация-отправитель: подпись (конец письма), затем бланк (начало), затем единственная названная в теле."""
    for part in (text[-TAIL_CHARS:], text[:HEAD_CHARS]):
        names = names_in(part)
        if names:
            return names[-1] if part is text[-TAIL_CHARS:] else names[0]
    body = names_in(text)
    return body[0] if len({n.casefold() for n in body}) == 1 else None


def signature_in(text: str) -> tuple[str, str] | None:
    """(должность, ФИО) из подписи в конце письма: на одной строке или в соседних строках."""
    lines = [line.strip(" \t-–—,;") for line in (text or "")[-TAIL_CHARS:].splitlines() if line.strip()]
    for index in range(len(lines) - 1, -1, -1):
        m = _POSITION.match(lines[index])
        if not m:
            continue
        position = _SPACES.sub(" ", m.group("pos")).strip()
        rest = lines[index][m.end() :].strip(" \t-–—,;:")
        for candidate in (
            rest,
            *(lines[j] for j in (index + 1, index - 1) if 0 <= j < len(lines)),
        ):
            if candidate and _PERSON.match(candidate) and not _NOT_PERSON.search(candidate):
                return position[:120], candidate[:120]
    return None


def registration_in(text: str) -> tuple[str, str]:
    """(регистрационный номер, страна) как написано — только когда названы оба признака рядом со словами-метками."""
    m, c = _REG.search(text or ""), _COUNTRY.search(text or "")
    return (
        m.group("num") if m else "",
        _SPACES.sub(" ", c.group("name")).strip() if c else "",
    )


def _iso(value: object) -> date | None:
    return parse_date(value)


def clean_fields(data: dict | None, today: date) -> dict[str, str]:
    """Ответ модели → чистые поля: длины, вид из списка, даты ISO и правдоподобные; пустое отброшено."""
    result: dict[str, str] = {}
    for key, limit in LIMITS.items():
        value = str((data or {}).get(key) or "").strip()
        if value:
            result[key] = value[:limit]
    kind = str((data or {}).get("kind") or "").strip().lower()
    if kind in KINDS:
        result["kind"] = kind
    ref_date = _iso((data or {}).get("sender_ref_date"))
    if ref_date and ref_date <= today + timedelta(days=1):
        result["sender_ref_date"] = ref_date.isoformat()
    else:
        result.pop("sender_ref_date", None)
    due = _iso((data or {}).get("document_due"))
    if due and today - DUE_PAST <= due <= today + DUE_AHEAD:
        result["document_due"] = due.isoformat()
    else:
        result.pop("document_due", None)
    return result


def read_by_code(text: str, today: date) -> dict[str, str]:
    """Что код читает сам: поле → значение (нет в тексте — нет ключа)."""
    read: dict[str, str] = {}
    tax_ids = tax_ids_in(text)
    if tax_ids:
        read["tax_id"] = tax_ids[0]
    reference = reference_in(text, today)
    if reference:
        read["sender_ref_number"] = reference[0]
        if reference[1]:
            read["sender_ref_date"] = reference[1]
    base = parse_date(read.get("sender_ref_date")) or today
    due = due_in(text, base)
    if due and today - DUE_PAST <= due <= today + DUE_AHEAD:
        read["document_due"] = due.isoformat()
    name = sender_name_in(text)
    if name:
        read["sender_name"] = name
    signature = signature_in(text)
    if signature:
        read["contact_position"], read["contact_name"] = signature
    phones = phones_in(text)
    if phones:
        read["contact_phone"] = phones[0]
    number, country = registration_in(text)
    if number:
        read["registration_number"] = number
    if country:
        read["country"] = country
    return read


def read_header(
    text: str | None,
    *,
    use_model: bool,
    vision_block: dict | None = None,
    today: date | None = None,
) -> tuple[dict, str | None]:
    """Текст письма (или блок скана) → (шапка, причина без модели).

    Причина — код, почему предложений модели нет (`ai_budget_exhausted`, `ai_unavailable`), либо None. Исключения
    `AIBudgetExceeded` здесь нет: бюджет — результат кода, чтение кодом продолжается.
    """
    from .errors import AIBudgetExceeded

    today = today or timezone.localdate()
    text = text or ""
    read = read_by_code(text, today)
    fields: dict[str, dict] = {key: {"value": value, "origin": ORIGIN_DOCUMENT} for key, value in read.items()}
    emails = emails_in(text)[:MAX_EMAILS]
    tax_ids = tax_ids_in(text)
    reason: str | None = None
    proposed: dict[str, str] = {}
    if use_model and (text.strip() or vision_block is not None):
        try:
            proposed = _ask_model(text, vision_block, today, known=sorted(read))
        except AIBudgetExceeded:
            reason = "ai_budget_exhausted"
        except RuntimeError as exc:
            logger.warning("letter recognition: model path unavailable: %s", str(exc)[:200])
            reason = "ai_unavailable"
    for key, value in proposed.items():
        if key not in fields:  # прочитанное кодом модель не заменяет
            fields[key] = {"value": value, "origin": ORIGIN_PROPOSED}

    def value_of(key: str) -> str:
        return fields.get(key, {}).get("value", "")

    # Несколько разных налоговых номеров — неоднозначно: сопоставление по номеру не угадываем, номера остаются в шапке.
    clues = PartyClues(
        tax_id=tax_ids[0] if len(tax_ids) == 1 else "",
        registration_number=value_of("registration_number"),
        country=value_of("country"),
        emails=tuple(emails),
        name=value_of("sender_name"),
    )
    header: dict[str, Any] = {
        "fields": fields,
        "emails": emails,
        "tax_ids": tax_ids,
        "phones": phones_in(text)[:MAX_PHONES],
        "dates": dates_in(text),
        "organizations": names_in(text)[:MAX_EMAILS],
        "domains": sorted({d for d in map(domain_of, emails) if not public_or_empty(d)}),
        "party": match_party(clues).as_dict(),
    }
    return header, reason


def _ask_model(text: str, vision_block: dict | None, today: date, *, known: list[str]) -> dict[str, str]:
    prompt = load_prompt("letter_header")
    retries = getattr(settings, "AI_MAX_RETRIES", 0)
    hint = f"Уже прочитано кодом, не возвращай (null): {', '.join(known)}.\n" if known else ""
    content = (
        [vision_block, text_block(f"{hint}Прочитай шапку этого письма.")]
        if vision_block is not None
        else [text_block(f"{hint}Текст письма:\n\n{text[:MAX_TEXT]}")]
    )
    result = call_json(
        JsonCall(
            feature="letter_header",
            prompt=prompt,
            system=prompt.render(),
            user_content=content,
            schema=SCHEMA,
            max_tokens=MAX_TOKENS,
            retries=retries,
            mask_input=True,  # содержимое письма в Langfuse не копируется (ADR-0034 §8)
        )
    )
    if result.status in ("error", "disabled"):
        raise RuntimeError("AI_GATEWAY_UNAVAILABLE")
    return clean_fields(result.data if result.ok else None, today)

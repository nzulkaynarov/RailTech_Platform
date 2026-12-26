"""Единая маска персональных данных для журнала ИИ (ADR-0035): шлюз и, с ИИ-2, клиент `rt-ai`.

Правила — те же, что у CRM `app/security/pii.py` (общие векторы `packages/contracts/pii/policy-vectors.json`);
только стандартная библиотека. Остальная справка ниже — из CRM.

Маскирование персональных данных: в логах и трейсах (SPEC §11, docs/systems/crm/BUSINESS.md §8)
и перед вызовом модели по политике защиты данных для ИИ (PD-BIZ, решение владельца 2026-11-03).

Логи и трейсы — всегда «строго» (`mask_text`): e-mail, длинные цифровые последовательности
(телефоны, ИНН, ПИНФЛ — 14 цифр, номера карт и счетов), паспорт РУз (две латинские буквы и 7 цифр,
`AA1234567`) и дата рождения рядом со словами «дата рождения», «д.р.», «г.р.», «tug'ilgan sana».
Используется как процессор structlog и mask-функция Langfuse.

Текст для модели (`mask_for_model`) — по политике из настройки `ai.pii_policy` (админ, Платформа):
* `business` («Деловая», по умолчанию): паспорт, ПИНФЛ, номера банковских карт (проверка Луна) и
  даты рождения в контексте. Реквизиты компании публичны и в письмах обычны, поэтому ИНН, расчётные
  счета, МФО, телефоны, e-mail, ФИО и адреса остаются;
* `strict` («Строгая»): всё, что скрывает `mask_text` (решение юриста 2026-11-02).

Тексты в БД не маскируются — это рабочие данные CRM.
"""

import re
from collections.abc import Callable, Iterable, Mapping, MutableMapping
from typing import Any, Final, Literal

PiiPolicy = Literal["business", "strict"]
DEFAULT_POLICY: Final[PiiPolicy] = "business"

# Время маски линейно по длине текста: всё это идёт синхронно в процессе шлюза, и квадратичный разбор длинной строки
# без пробелов (base64, ряд цифр) останавливал бы все вызовы. Поэтому пробег символов адреса берётся целиком и один раз
# (с «@домен» или без), а соседние повторы пробелов в правилах паспорта и даты рождения захватывающие (`*+`).
_EMAIL: Final = re.compile(r"[\w.+-]++(@[\w-]++(?:\.[\w-]++)++)?", re.UNICODE)
# ≥ 7 цифр, допускаются пробелы, дефисы, скобки и ведущий плюс: телефоны, ИНН, карты
# («Строгая»).
_DIGITS: Final = re.compile(r"(?<!\w)\+?\d(?:[\s\-()]*\d){6,}(?!\w)")

# --- Общие правила CRM и EDS: код продублирован (домены не делят пакетов), совпадение держит
# один набор векторов packages/contracts/pii/policy-vectors.json, его читают тесты обеих систем;
# правка правил — в обоих местах одним PR.
# Паспорт РУз: серия из двух букв и 7 цифр. Серия — латиницей или похожей кириллицей
# (А В Е К М Н О Р С Т Х); строчные — только слитно с номером («aa1234567»), заглавные — ещё и
# через пробелы, дефис, «№» («AA № 1234567»).
_NOT_WORD: Final = r"(?<![A-Za-z0-9А-Яа-яЁё])"
_PASSPORT: Final = re.compile(
    rf"{_NOT_WORD}(?:[A-Za-zАВЕКМНОРСТХавекмнорстх]{{2}}"
    rf"|[A-ZАВЕКМНОРСТХ]{{2}}[ \t \-]*+(?:[№#][ \t \-]*+)?)\d{{7}}(?!\d)"
)
# Дата рождения — только в контексте: метка перед датой («дата рождения», «д.р.», «tug'ilgan
# sana», «туғилган сана») или «г.р.» / «д.р.» после (год без числа — тоже).
_MONTHS: Final = (
    "январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр"
    "|yanvar|fevral|mart|aprel|may|iyun|iyul|avgust|sentabr|oktabr|noyabr|dekabr"
    "|january|february|march|april|june|july|august|september|october|november|december"
)
_DATE: Final = (
    r"(?:\d{1,2}[./\-]\d{1,2}[./\-]\d{2,4}|\d{4}-\d{2}-\d{2}"
    rf"|\d{{1,2}}\s+(?:{_MONTHS})\w*\s+\d{{4}}(?:\s*г(?:ода|\.)?)?)"
)
_BIRTH_LABEL: Final = (
    r"(?:дата\s+рожд(?:ения|\.)?|д\.\s?р\.|г\.\s?р\.|рожд\.|родил(?:ся|ась)"
    r"|birth\s*date|date\s+of\s+birth|dob|born"
    r"|tug['‘’ʻʼ`]?ilgan\s+(?:sana|kun|yil)(?:i|si)?"
    r"|ту[гғ]илган\s+(?:сана|кун|йил)(?:и|си)?)"
)
_BIRTH_BEFORE: Final = re.compile(rf"(?<!\w)({_BIRTH_LABEL}\s*+(?:[:\-]\s*+)?){_DATE}", re.IGNORECASE)
_BIRTH_AFTER: Final = re.compile(
    rf"(?:{_DATE}|(?<!\d)\d{{4}}(?!\d))(\s*(?:г\.\s?р\.|д\.\s?р\.|г/р))", re.IGNORECASE
)
# ПИНФЛ — ровно 14 цифр подряд (не часть более длинной цифровой последовательности, например
# 20-значного расчётного счёта), число после слова ПИНФЛ/PINFL/ЖШШИР с пробелами и дефисами,
# либо запись 1-4-4-4-1.
_PINFL: Final = re.compile(r"(?<!\d)\d{14}(?!\d)")
_PINFL_LABELLED: Final = re.compile(
    r"(?i)(\b(?:ПИНФЛ|PINFL|ЖШШИР|JSHSHIR)\b[^\d]{0,8})(\d(?:[ \-]?\d){13})(?!\d)"
)
_PINFL_GROUPED: Final = re.compile(
    r"(?<!\d)(?<!\d[ \-.])\d[ \-]\d{4}[ \-]\d{4}[ \-]\d{4}[ \-]\d(?!\d)"
)
# Карта: 13, 15–19 цифр подряд или четыре группы по 4 через пробел, дефис, точку или двойной
# пробел — только с проверкой Луна, независимо от соседних чисел (срок «03/27»). Группа цифр,
# которой предшествует длинный блок цифр, и цепочка из пяти и более групп по 4 (расчётный счёт
# «2020 8000 9001 2345 6001») картой не считаются; пятая группа-год — срок.
_CARD_PLAIN: Final = re.compile(r"(?<!\d)(?:\d{13}|\d{15,19})(?!\d)")
_SEP: Final = r"(?:[ \-.]|  )"
_CHAIN: Final = re.compile(
    rf"(?<!\d)(?<!\d\d\d[ \-.])(?<!\d\d\d  )\d{{4}}(?!\d)(?:{_SEP}\d{{4}}(?!\d))+"
)
_TAIL: Final = re.compile(rf"{_SEP}\d{{3}}")
_YEAR: Final = re.compile(r"(?:19|20)\d\d")

Hide = Callable[[str, str], str]


def _emails(text: str, hide: Callable[[str], str]) -> str:
    if "@" not in text:
        return text
    return _EMAIL.sub(lambda m: hide(m.group(0)) if m.group(1) else m.group(0), text)


def luhn_ok(digits: str) -> bool:
    """Проверка Луна: номер банковской карты отличается от случайного числа."""
    total = 0
    for index, char in enumerate(reversed(digits)):
        number = int(char)
        if index % 2 == 1:
            number = number * 2 - 9 if number > 4 else number * 2
        total += number
    return total % 10 == 0


def _birth(text: str, hide: Hide | None = None) -> str:
    """Даты рождения в контексте: метка («д.р.», «г.р.») остаётся, дата скрывается (`hide("date", дата)`)."""
    if hide is None:
        return _BIRTH_AFTER.sub(r"[date]\1", _BIRTH_BEFORE.sub(r"\1[date]", text))
    before = _BIRTH_BEFORE.sub(
        lambda m: m.group(1) + hide("date", m.group(0)[len(m.group(1)) :]), text
    )
    return _BIRTH_AFTER.sub(
        lambda m: hide("date", m.group(0)[: len(m.group(0)) - len(m.group(1))]) + m.group(1),
        before,
    )


def _chains(text: str, hide: Hide) -> str:
    out: list[str] = []
    last = 0
    for match in _CHAIN.finditer(text):
        groups = list(re.finditer(r"\d{4}", match.group(0)))
        if len(groups) == 4 and not _TAIL.match(text, match.end()):
            span = (match.start(), match.end())
        elif len(groups) == 5 and _YEAR.fullmatch(groups[4].group(0)):
            span = (match.start(), match.start() + groups[3].end())
        else:
            continue
        if luhn_ok("".join(g.group(0) for g in groups[:4])):
            out.append(text[last : span[0]] + hide("card", text[span[0] : span[1]]))
            last = span[1]
    return "".join(out) + text[last:]


def _business(text: str, hide: Hide) -> str:
    """«Деловая»: паспорт, ПИНФЛ, номера карт, даты рождения в контексте; остальное остаётся."""
    text = _PASSPORT.sub(lambda m: hide("passport", m.group(0)), _birth(text, hide))
    text = _PINFL_LABELLED.sub(lambda m: m.group(1) + hide("pinfl", m.group(2)), text)
    text = _PINFL_GROUPED.sub(lambda m: hide("pinfl", m.group(0)), text)
    text = _PINFL.sub(lambda m: hide("pinfl", m.group(0)), text)
    text = _CARD_PLAIN.sub(
        lambda m: hide("card", m.group(0)) if luhn_ok(m.group(0)) else m.group(0), text
    )
    return _chains(text, hide)


SAFE_LOG_KEYS: Final = frozenset(
    {"event", "level", "logger", "timestamp", "request_id", "lead_id", "trace_id", "exception"}
)


def _label(kind: str, _value: str) -> str:
    return f"[{kind}]"


def mask_text(text: str) -> str:
    """Строгая маска: логи, трейсы и политика «Строгая»."""
    text = _birth(_emails(text, lambda _value: "[email]"))
    text = _chains(_PASSPORT.sub("[passport]", text), lambda _kind, _value: "[number]")
    return _DIGITS.sub("[number]", text)


def mask_business(text: str) -> str:
    """«Деловая» маска: паспорт, ПИНФЛ, карты, даты рождения в контексте; остальное — как есть."""
    return _business(text, _label)


def mask_for_model(text: str, policy: PiiPolicy = DEFAULT_POLICY) -> str:
    """Текст, который можно отдать модели, по политике защиты данных для ИИ."""
    return mask_text(text) if policy == "strict" else mask_business(text)


_TOKEN: Final = re.compile(r"\[[a-z]+-\d+\]")


# Метка в тексте в любом написании. `0*` и `[1-9]\d*|0` не делят нули: на «[A-000…» без «]» разбор линейный.
LOOSE_TOKEN: Final = re.compile(r"\[\s*([A-Za-z]+)\s*[-_]\s*0*([1-9]\d*|0)\s*\]")


def normalize_token(match: re.Match[str]) -> str:
    return f"[{match.group(1).lower()}-{int(match.group(2))}]"


def literal_tokens(value: Any) -> frozenset[str]:
    """Метки `[вид-N]`, уже стоящие в любой строке структуры (сообщения, аргументы и результаты инструментов)."""
    if isinstance(value, str):
        return frozenset(normalize_token(m) for m in LOOSE_TOKEN.finditer(value))
    items: Iterable[Any] = ()
    if isinstance(value, Mapping):
        items = value.values()
    elif isinstance(value, list | tuple):
        items = value
    return frozenset().union(*(literal_tokens(item) for item in items))


class TokenMap(dict[str, str]):
    """Токен `[вид-N]` → исходное значение одного вызова; одно значение — один токен, номера общие на все тексты вызова.

    `reserved` — метки, уже стоящие в тексте (их мог поставить клиент до шлюза): такой номер не выдаётся заново,
    иначе при возврате чужой метке достанется новое значение.
    """

    def __init__(self, reserved: frozenset[str] = frozenset()) -> None:
        super().__init__()
        self._reserved = reserved
        self._by_value: dict[tuple[str, str], str] = {}
        self._counters: dict[str, int] = {}

    def hide(self, kind: str, value: str) -> str:
        known = self._by_value.get((kind, value))
        if known is not None:
            return known
        while True:
            self._counters[kind] = self._counters.get(kind, 0) + 1
            token = f"[{kind}-{self._counters[kind]}]"
            if token not in self._reserved:
                break
        self._by_value[(kind, value)] = token
        self[token] = value
        return token


def mask_for_model_reversible(
    text: str, policy: PiiPolicy = DEFAULT_POLICY, tokens: TokenMap | None = None
) -> str:
    """Как `mask_for_model`, но скрытое заменяется токеном `[вид-N]`, а значение остаётся в `tokens`.

    Модель видит токен, шлюз возвращает значение вызывающему через `restore`. Один `tokens` — на все тексты одного вызова.
    """
    return _mask_with(text, policy, (tokens if tokens is not None else TokenMap()).hide)


def _mask_with(text: str, policy: PiiPolicy, hide: Hide) -> str:
    if policy != "strict":
        return _business(text, hide)
    text = _birth(_emails(text, lambda value: hide("email", value)), hide)
    text = _chains(
        _PASSPORT.sub(lambda m: hide("passport", m.group(0)), text),
        lambda _kind, value: hide("number", value),
    )
    return _DIGITS.sub(lambda m: hide("number", m.group(0)), text)


def restore(text: str, tokens: Mapping[str, str]) -> str:
    """Токены из словаря вызова — обратно в значения; чужие и незнакомые токены остаются как есть."""
    if not tokens:
        return text
    return _TOKEN.sub(lambda m: tokens.get(m.group(0), m.group(0)), text)


def mask_value(value: Any) -> Any:
    if isinstance(value, str):
        return mask_text(value)
    if isinstance(value, Mapping):
        return {k: mask_value(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return type(value)(mask_value(v) for v in value)
    return value


def structlog_processor(
    _logger: Any, _method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    for key, value in list(event_dict.items()):
        if key not in SAFE_LOG_KEYS:
            event_dict[key] = mask_value(value)
    return event_dict


def langfuse_mask(*, data: Any, **_: Any) -> Any:
    """Сигнатура mask-функции Langfuse SDK: `mask(data=...)`."""
    return mask_value(data)

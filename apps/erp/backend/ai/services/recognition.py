"""Единая служба распознавания файлов ERP (ADR-0034 §1, §3, §8; ИМП-1б): вход в действующий разбор прайса и заявки.

Принимает байты файла, имя, подсказку типа и политику защиты данных для ИИ; возвращает итог: состояние, тип (предложение),
строки и число предложений модели. Разбор — те же ядра, что уже работают (`price_list.extract_price_rows`,
`intake.extract_request_items`), через тот же шлюз LiteLLM (ADR-0005); четвёртого клиента модели нет.

* Код решает, ИИ предлагает (ORCHESTRATOR §3 п. 4): таблицы читает код без модели; модель берёт только то, что кодом не
  прочитать (текст без таблицы, PDF, фото), и каждая строка от неё помечена `origin = "proposed"`.
* Политика защиты данных: текст перед моделью маскирует шлюз (`gateway.call_json` по `trace.pii_policy`); при «Строгой»
  PDF и изображения в модель не уходят — файл читается кодом, предложений нет, причина названа.
* ИИ выключен, недоступен или расходы исчерпаны — импорт читается кодом, поддельных предложений нет, причина названа
  кодом (`ai_unavailable`, `ai_budget_exhausted`, `ai_policy_strict_scan`).
* Тип: подсказка точки входа (`type_hint`), без неё — определение кодом по шапке таблицы. Модель тип не определяет
  (предложение типа моделью — срез ИМП-3); неопределённый тип — `None`, человек выберет его одним нажатием.
* Подсказка прайса не сильнее прочитанного (IMPORT-TRUE-1): если строки разбирала модель и цены есть меньше чем у
  половины из них (или строк нет), это не прайс — тип `None`, строк нет, причина `type_unknown`. Выбор человека
  (`chosen`) не перепроверяется.

Коды типов `price_list` и `request` — пока значения этого модуля; справочник типов документов в настройках
(ADR-0034 §2) — срез ИМП-2.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from io import BytesIO

from django.conf import settings

from core.external_status import is_enabled

from . import intake, letter, price_list
from .errors import AIBudgetExceeded
from .payloads import IMAGE_TYPES, WORD_TYPES, _extension, file_to_payload, pdf_text

logger = logging.getLogger(__name__)

TYPE_PRICE_LIST = "price_list"
TYPE_REQUEST = "request"
TYPE_DICTIONARY = "dictionary"  # справочник файлом: строки читает код по шапке шаблона, модель не нужна
TYPE_LETTER = "letter_in"  # входящее письмо: шапка и контрагент, строк нет (ЗАЯВКА-ПИСЬМО L1)

STATE_REVIEW = "awaiting_review"
STATE_UNREADABLE = "unreadable"
REASON_TYPE_UNKNOWN = "type_unknown"  # тип не определён: его выбирает человек

ORIGIN_DOCUMENT = "document"  # прочитано кодом
ORIGIN_PROPOSED = "proposed"  # предложено моделью

TABLE_EXTENSIONS = {"xlsx", "xls", "csv", "tsv"}
SCAN_EXTENSIONS = {"pdf", *IMAGE_TYPES}
#: Таблица читается кодом без модели — предел как у прежнего входа прайса (20 МБ); скан и документ идут в модель и
#: ограничены `AI_IMPORT_MAX_BYTES`.
TABLE_MAX_BYTES = 20 * 1024 * 1024
SUPPORTED_EXTENSIONS = TABLE_EXTENSIONS | SCAN_EXTENSIONS | set(WORD_TYPES) | {"txt"}


@dataclass
class Recognition:
    state: str
    type_code: str | None = None
    rows: list[dict] = field(default_factory=list)
    reason: str | None = None
    header: dict = field(default_factory=dict)  # шапка письма и контрагент: у письма и заявки; у прайса пусто

    @property
    def proposals_count(self) -> int:
        return sum(1 for row in self.rows if row["origin"] == ORIGIN_PROPOSED)


def _unreadable(reason: str) -> Recognition:
    return Recognition(state=STATE_UNREADABLE, reason=reason)


def detect_type(content: bytes, filename: str) -> str | None:
    """Тип по шапке таблицы, кодом: есть колонка наименования и цены — прайс, наименования без цены — заявка."""
    extension = _extension(filename)
    if extension not in TABLE_EXTENSIONS:
        return None
    columns = _header(content, extension)
    if columns is None:
        return None
    from sourcing.catalog_import import _resolve_columns

    resolved = _resolve_columns(columns)
    if not resolved["name"]:
        return None
    return TYPE_PRICE_LIST if resolved["price"] else TYPE_REQUEST


def _header(content: bytes, extension: str) -> list[str] | None:
    import pandas as pd

    try:
        if extension in ("xlsx", "xls"):
            frame = pd.read_excel(BytesIO(content), nrows=0, dtype=str)
        else:
            frame = pd.read_csv(BytesIO(content), nrows=0, sep=None, engine="python", dtype=str)
    except Exception:  # noqa: BLE001 — файл не таблица или повреждён: тип не определён, читать будет другой путь
        return None
    return [str(column).lower().strip() for column in frame.columns]


def _ai_ready() -> bool:
    return bool(getattr(settings, "AI_IMPORT_ENABLED", False)) and is_enabled("litellm")


def _cell(value: object) -> str | int | float:
    """Значение ячейки для JSON: пустое и NaN — пустая строка (JSON не знает NaN), числа остаются числами."""
    if value is None or value != value:
        return ""
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else str(value)


def _rows(items: list[dict], origin: str) -> list[dict]:
    return [
        {
            "origin": origin,
            "values": {str(key): _cell(value) for key, value in item.items()},
        }
        for item in items
    ]


def hint_rejected(rows: list[dict], *, by_model: bool, chosen: bool) -> bool:
    """Не подтверждает ли прочитанное подсказку «прайс»: строки разобрала модель, человек тип не называл, а цен мало.
    Одно правило и для свежего чтения, и для взятого у другого импорта того же файла."""
    return by_model and not chosen and not _priced(rows)


def _priced(items: list[dict]) -> bool:
    """Похоже ли прочитанное моделью на прайс: цена читается хотя бы у половины строк."""
    from sourcing.price_values import parse_price

    def has_price(item: dict) -> bool:
        try:
            return parse_price(item.get("Цена"))[0] is not None
        except ValueError:
            return False

    return bool(items) and 2 * sum(map(has_price, items)) >= len(items)


def recognize(
    content: bytes, filename: str, *, type_hint: str | None, policy: str, chosen: bool = False
) -> Recognition:
    """Файл → итог чтения. Вызывается из фонового задания в контексте трейса (`trace_scope`), вне запроса пользователя."""
    extension = _extension(filename)
    if not content:
        return _unreadable("file_empty")
    if extension not in SUPPORTED_EXTENSIONS:
        return _unreadable("file_unsupported")
    limit = (
        TABLE_MAX_BYTES if extension in TABLE_EXTENSIONS else getattr(settings, "AI_IMPORT_MAX_BYTES", 10 * 1024 * 1024)
    )
    if len(content) > limit:
        return _unreadable("file_too_large")

    if type_hint == TYPE_DICTIONARY:
        return _recognize_dictionary(content, extension)
    if type_hint == TYPE_LETTER:
        return _recognize_letter(content, filename, policy)
    type_code = type_hint if type_hint in (TYPE_PRICE_LIST, TYPE_REQUEST) else detect_type(content, filename)
    if type_code is None:
        return Recognition(state=STATE_REVIEW)  # тип не определён, строки не разбираются: тип выберет человек

    if type_code == TYPE_PRICE_LIST and extension == "xlsx":
        # Бесплатный путь прайса (таблица с понятной шапкой) не обращается к модели — политика ему не мешает.
        table_rows = price_list._rows_from_template_xlsx(content)
        if table_rows is not None:
            return Recognition(STATE_REVIEW, type_code, _rows(table_rows, ORIGIN_DOCUMENT))

    scan_blocked = extension in SCAN_EXTENSIONS and policy != "business"
    if scan_blocked:
        return Recognition(
            STATE_REVIEW,
            type_code,
            reason="ai_policy_strict_scan",
            header=_header_for(type_code, content, filename, use_model=False),
        )
    if not _ai_ready():
        return Recognition(
            STATE_REVIEW,
            type_code,
            reason="ai_unavailable",
            header=_header_for(type_code, content, filename, use_model=False),
        )
    try:
        if type_code == TYPE_PRICE_LIST:
            rows, used_ai = price_list.extract_price_rows(content, filename)
            if hint_rejected(rows, by_model=used_ai, chosen=chosen):
                return Recognition(STATE_REVIEW, reason=REASON_TYPE_UNKNOWN)
            return Recognition(
                STATE_REVIEW,
                type_code,
                _rows(rows, ORIGIN_PROPOSED if used_ai else ORIGIN_DOCUMENT),
            )
        items = intake.extract_request_items(content, filename)
        rows = _rows(items, ORIGIN_PROPOSED)
    except AIBudgetExceeded:
        return Recognition(
            STATE_REVIEW,
            type_code,
            reason="ai_budget_exhausted",
            header=_header_for(type_code, content, filename, use_model=False),
        )
    except RuntimeError as exc:
        logger.warning("import recognition: model path unavailable: %s", str(exc)[:200])
        return Recognition(
            STATE_REVIEW,
            type_code,
            reason="ai_unavailable",
            header=_header_for(type_code, content, filename, use_model=False),
        )
    return Recognition(
        STATE_REVIEW,
        type_code,
        rows,
        header=_header_for(type_code, content, filename, use_model=True),
    )


def _recognize_dictionary(content: bytes, extension: str) -> Recognition:
    """Справочник: xlsx или csv шаблона; шапку и размер проверяет `master_data.dictionary_file`, значения — проверка и
    запись окна. Строки идут как в файле, номер строки файла хранится рядом (`line`)."""
    from master_data import dictionary_file

    if extension not in ("xlsx", "csv"):
        return _unreadable("file_unsupported")
    try:
        header, rows = dictionary_file.read(content)
    except dictionary_file.FileProblemError as exc:
        return _unreadable(exc.reason)
    if "code" not in header or "name_ru" not in header:
        return _unreadable("missing_columns")
    return Recognition(
        STATE_REVIEW,
        TYPE_DICTIONARY,
        [
            {"origin": ORIGIN_DOCUMENT, "line": line, "values": {k: _cell(v) for k, v in values.items()}}
            for line, values in rows
        ],
    )


def _header_for(type_code: str | None, content: bytes, filename: str, *, use_model: bool) -> dict:
    """Шапка заявки (письмо-заявка): код читает текст, модель дополняет. Для прайса шапки нет; сбой чтения шапки не
    должен ронять разбор строк — строки важнее."""
    if type_code != TYPE_REQUEST:
        return {}
    try:
        text, vision_block = file_to_payload(content, filename)
        return letter.read_header(text, use_model=use_model, vision_block=vision_block)[0]
    except Exception:  # noqa: BLE001
        logger.warning("request header: not readable", exc_info=True)
        return {}


def _recognize_letter(content: bytes, filename: str, policy: str) -> Recognition:
    """Письмо: код читает текст, номер и адреса; модель (если можно) предлагает шапку; контрагента находит сопоставитель.

    Тип письма пока только по подсказке точки входа: определение типа моделью — срез ИМП-3. Скан при «Строгой» политике в
    модель не уходит; без текста кодом читать нечего — шапка пустая, причина названа.
    """
    extension = _extension(filename)
    if extension in SCAN_EXTENSIONS and policy != "business" and not _has_text_layer(content, extension):
        header, _unused = letter.read_header(None, use_model=False)
        return Recognition(STATE_REVIEW, TYPE_LETTER, reason="ai_policy_strict_scan", header=header)
    try:
        text, vision_block = file_to_payload(content, filename)
    except RuntimeError as exc:  # docx без docling-serve и подобное: читать нечем
        logger.warning("letter recognition: file not readable: %s", str(exc)[:200])
        return _unreadable("file_unreadable")
    except Exception:  # noqa: BLE001 — повреждённый файл не должен ронять задание
        logger.exception("letter recognition: file not readable")
        return _unreadable("file_unreadable")
    ready = _ai_ready()
    header, reason = letter.read_header(text, vision_block=vision_block, use_model=ready)
    return Recognition(
        STATE_REVIEW,
        TYPE_LETTER,
        reason=reason or (None if ready else "ai_unavailable"),
        header=header,
    )


def _has_text_layer(content: bytes, extension: str) -> bool:
    return extension == "pdf" and bool(pdf_text(content))

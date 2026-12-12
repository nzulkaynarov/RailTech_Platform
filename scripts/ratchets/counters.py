"""Описание счётчиков-«храповиков» принятых программ (docs/PROGRAMS.md, мера 3 владельца 2026-12-12).

Один файл — все счётчики: имя, программа, как считается, что делать при росте, функция подсчёта. Только stdlib,
считает по `git ls-files`, без сети и сборок. Базовые значения — baseline.json рядом; понижает базу
`python scripts/ratchets/check.py --update`, повысить её команда не умеет (см. README раздела в docs/PROGRAMS.md).

Функция подсчёта возвращает `(значение, элементы)`: элементы — словарь «путь -> число» там, где важно, КАКИЕ места
считаются (списки файлов, места проверки роли): новый путь в нём краснит проверку, даже если общее число не выросло
(переименованием файла счётчик не обойти). Для счётчиков-чисел элементы — None.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[2]
Result = tuple[int, "dict[str, int] | None"]


@cache
def tracked() -> tuple[str, ...]:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z"], check=True, capture_output=True, text=True
    ).stdout
    return tuple(p for p in out.split("\0") if p and (ROOT / p).is_file())


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8", errors="replace")


# Общие исключения: тесты, моки, сгенерированное, миграции, размеченные данные.
_NOISE = re.compile(
    r"(^|/)(tests?|__tests__|mocks?|fixtures|generated|migrations|alembic/versions|node_modules|e2e)(/|$)"
    r"|(^|/)(test_[^/]*|[^/]*\.(test|spec)\.[jt]sx?|[^/]*_test\.py|conftest\.py|schema\.json)$"
)


def files(pattern: str) -> list[str]:
    rx = re.compile(pattern)
    return [p for p in tracked() if rx.search(p) and not _NOISE.search(p)]


def count_lines(paths: list[str], line_rx: str, per_file: bool = False, occurrences: bool = False) -> Result:
    """Строки файлов, где встречается выражение (или все вхождения, если `occurrences`)."""
    rx = re.compile(line_rx)
    items: dict[str, int] = {}
    for p in paths:
        lines = read(p).splitlines()
        n = sum(len(rx.findall(line)) for line in lines) if occurrences else sum(1 for line in lines if rx.search(line))
        if n:
            items[p] = n
    return sum(items.values()), (items if per_file else None)


def existing(paths: list[str]) -> Result:
    """Явный список: счётчик = число существующих файлов списка; список лежит в базе поимённо."""
    have = {p: 1 for p in paths if (ROOT / p).is_file()}
    return len(have), have


# ---------------------------------------------------------------- DATA-MODEL
def _free_text() -> Result:
    # Пометки в схемах `x-free-text: <почему>`: OpenAPI и схемы событий (не as-is-выгрузка и не generated).
    paths = [p for p in tracked() if re.match(r"packages/contracts/(openapi/[^/]+\.yaml|events/.+\.(json|ya?ml))$", p)]
    return count_lines(paths, r"\bx-free-text\"?\s*:")


def _allowlist(path: str) -> Result:
    return len(json.loads(read(path))), None


def _as_is(key: str, system: str | None = None) -> Result:
    data = json.loads(read("packages/contracts/data-model/as-is/summary.json"))
    return (data["systems"][system][key] if system else data["total"][key]), None


# ---------------------------------------------------------------- ACCESS
def _settings_people_pages() -> Result:
    # Страницы группы «people» («Люди и доступ») в реестре настроек Платформы: записи с `group: "people"`.
    return count_lines(["apps/platform/web/src/modules/admin/settingsRegistry.ts"], r'^\s*group:\s*"people"\s*,')


_ADMIN_CHECK = (
    r"""(==|===|!=|!==)\s*["']ADMIN["']|\bcode\s*=\s*["']ADMIN["']|__code\s*=\s*["']ADMIN["']"""
    r"""|\bin\s*\(?["']ADMIN["']|\b[A-Z_]*ROLE_CODE\s*(:[^=]+)?=\s*["']ADMIN["']|\bADMIN_CODE\s*="""
)


def _admin_role_checks() -> Result:
    paths = files(r"^apps/(crm/backend/app|eds/app|erp/backend|platform/bff/app|platform/web/src)/.*\.(py|ts|tsx)$")
    paths = [p for p in paths if not re.search(r"/(management/commands|seeds?|data)/|seed|/cli/", p)]
    return count_lines(paths, _ADMIN_CHECK, per_file=True)


# ---------------------------------------------------------------- IMPORT
# Входы распознавания и разбора файлов вне общего окна «Импорт» (ADR-0034, ИМП-6). Новый вход — красный;
# вход удалён вместе с файлом — число падает. Файл с двумя входами считается один раз.
IMPORT_ENTRIES = [
    "apps/erp/backend/sourcing/views_imports.py",  # прайс каталога: Excel и «Любой» (ExcelImport, CatalogImport, ImportCatalogAi)
    "apps/erp/backend/sourcing/views_ai.py",  # «Разобрать заявку», «Заполнить из файла» (QuoteParseRequestText, DocumentExtract, QuoteImportFile)
    "apps/erp/backend/crm/views/calc.py",  # разбор файла в расчёте (CalcParse)
    "apps/erp/backend/portal/services/partner_price_list.py",  # прайс партнёра
    "apps/platform/bff/app/api/erp_price_import.py",  # вход прайса в BFF
    "apps/platform/bff/app/api/eds_letter_intake.py",  # «Подсказать» по письму и вложению (ИИ-разбор письма в EDS)
    "apps/platform/web/src/modules/eds/register/AiFillBar.tsx",  # «Заполнить из файла» в реестре писем
]

# ---------------------------------------------------------------- AI-CLIENT (вне packages/rt-ai)
AI_CLIENTS = [
    "apps/crm/backend/app/integrations/litellm.py",
    "apps/eds/app/ai/gateway.py",
    "apps/erp/backend/ai/services/gateway.py",
]
PII_MASKS = [
    "apps/crm/backend/app/security/pii.py",
    "apps/eds/app/security/pii.py",
    "apps/erp/backend/ai/services/pii.py",
    "infra/ai/litellm/rt_ai/masking.py",  # копия маски у шлюза
]

# ---------------------------------------------------------------- TEMPLATES
TEMPLATE_EDITORS = [
    "apps/platform/web/src/modules/admin/company/tabs/ContractTemplates.tsx",
    "apps/platform/web/src/modules/admin/company/tabs/DocumentTemplates.tsx",
    "apps/platform/web/src/modules/admin/company/tabs/EmailTemplates.tsx",
    "apps/platform/web/src/modules/admin/company/tabs/LetterTemplates.tsx",
    "apps/platform/web/src/modules/admin/bot/TemplatesView.tsx",
    "apps/platform/web/src/modules/admin/docflow/TemplatesTab.tsx",
]
SUBSTITUTION_SYNTAXES = [
    "apps/erp/backend/crm/services/document_placeholders.py",  # {{ключ}} в документах
    "apps/erp/backend/portal/services/legal.py",  # {{company.*}} в правовых текстах
    "apps/crm/backend/app/schemas/reply_templates.py",  # {name}, {manager} в быстрых ответах
    "apps/platform/bff/app/feeds/notification_text.py",  # {поле} в тексте уведомлений
    "apps/erp/backend/templates/emails/base.html",  # шаблоны Django писем
]

# ---------------------------------------------------------------- SIMILAR
SIMILAR_BLOCKS = [
    "apps/platform/web/src/modules/crm/leads/LeadSimilar.tsx",
    "apps/platform/web/src/modules/eds/inbox/SimilarLetters.tsx",
    "apps/platform/web/src/modules/eds/inbox/MarkDuplicate.tsx",
    "apps/platform/web/src/modules/eds/register/DuplicateCheck.tsx",
    "apps/erp/backend/crm/services/quotes/duplicate.py",
]


# ---------------------------------------------------------------- DOC-REGISTRY
def _old_pdf_render() -> Result:
    paths = files(r"^apps/.*\.py$")
    return count_lines(paths, r"^\s*(from weasyprint import|import weasyprint)", per_file=True)


# ---------------------------------------------------------------- UI-STANDARD
def _css(scope: str) -> list[str]:
    return files(rf"^{scope}.*\.css$")


def _px_in_platform_css() -> Result:
    return count_lines(_css("apps/platform/web/src/"), r"\d(?:\.\d+)?px\b", occurrences=True)


def _css_lines_outside_shared() -> Result:
    total = 0
    for p in _css("apps/platform/web/src/"):
        if not p.startswith("apps/platform/web/src/shared/"):
            total += len(read(p).splitlines())
    return total, None


def _inline_styles() -> Result:
    return count_lines(files(r"^apps/platform/web/src/.*\.tsx$"), r"\bstyle=\{")


# Два пути к тосту AntD: прямой импорт и `const { message } = App.useApp()`; единственный слой — shared/notify.
_MSG_IMPORT = re.compile(
    r"import\s*\{[^}]*\bmessage\b[^}]*\}\s*from\s*[\"']antd[\"']|\{[^}]*\bmessage\b[^}]*\}\s*=\s*App\.useApp\(\)", re.S
)


def _antd_message_imports() -> Result:
    n = 0
    for p in files(r"^apps/platform/web/src/.*\.(ts|tsx)$"):
        if p.startswith("apps/platform/web/src/shared/notify/"):
            continue
        n += len(_MSG_IMPORT.findall(read(p)))
    return n, None


def _cabinet_text_sizes() -> Result:
    # Шкала текста Кабинета — классы Tailwind text-xs…text-4xl; размер в квадратных скобках — вне шкалы.
    return count_lines(files(r"^apps/cabinet/src/.*\.(ts|tsx|css)$"), r"\btext-\[[0-9.]+(px|rem|em)\]|\btext-[4-9]xl\b|font-size\s*:")


# ---------------------------------------------------------------- PROCESSES
def _process_additions() -> Result:
    return len(files(r"^docs/research/2026-11-21-processes-as-data/additions/[^/]+$")), None


def _eml(paths: list[str]) -> Result:
    return len(paths), None


def _email_files() -> Result:
    return _eml(files(r"^apps/[^/]+/(backend/)?(app/)?templates/emails/.*\.(txt|html)$"))


@dataclass(frozen=True)
class Counter:
    name: str
    program: str  # код программы из docs/PROGRAMS.md
    how: str  # как считается
    fix: str  # что делать, если вырос
    compute: Callable[[], Result]
    registry: str | None = None  # подпись числа в колонке «Счётчик» реестра («<подпись> — N»); None — в реестре не стоит


COUNTERS: tuple[Counter, ...] = (
    Counter("free-text-marks", "DATA-MODEL", "строки `x-free-text:` в openapi/*.yaml и events/ контрактов",
            "поле — ссылка на запись (`*_id`) или список (`enum`), а не помеченный свободный текст", _free_text,
            "полей свободного текста"),
    Counter("allowlist-contracts", "DATA-MODEL", "записей в packages/contracts/records-not-text-allowlist.json",
            "новое поле-текст вместо записи не вносится в список исключений: сделайте его ссылкой на запись",
            lambda: _allowlist("packages/contracts/records-not-text-allowlist.json"), "исключений сторожа в контрактах"),
    Counter("allowlist-screens", "DATA-MODEL", "записей в apps/platform/web/ui-guards/records-allowlist.json",
            "ввод текста вместо записи на экране не вносится в список исключений: выбирайте запись",
            lambda: _allowlist("apps/platform/web/ui-guards/records-allowlist.json"), "исключений сторожа на экранах"),
    Counter("text-record-columns-crm", "DATA-MODEL", "`text_record_columns` CRM в data-model/as-is/summary.json",
            "колонка с текстом вместо ссылки на запись: сначала запись в модели данных", lambda: _as_is("text_record_columns", "crm"),
            "колонок текста вместо записи в CRM"),
    Counter("text-record-columns-erp", "DATA-MODEL", "`text_record_columns` ERP в as-is/summary.json",
            "колонка с текстом вместо ссылки на запись: сначала запись в модели данных", lambda: _as_is("text_record_columns", "erp"),
            "колонок текста вместо записи в ERP"),
    Counter("text-record-columns-eds", "DATA-MODEL", "`text_record_columns` EDS в as-is/summary.json",
            "колонка с текстом вместо ссылки на запись: сначала запись в модели данных", lambda: _as_is("text_record_columns", "eds"),
            "колонок текста вместо записи в EDS"),
    Counter("tables-as-is", "DATA-MODEL", "таблиц во всех трёх базах в as-is/summary.json (`total.tables`)",
            "новая таблица: сначала запись в модели данных (docs/PROGRAMS.md, DATA-MODEL)", lambda: _as_is("tables"), "таблиц во всех базах"),
    Counter("access-settings-pages", "ACCESS", "записи `group: \"people\"` в admin/settingsRegistry.ts",
            "новая страница «Люди и доступ» не добавляется: всё идёт в один пункт «Сотрудники» (ADR-0033)", _settings_people_pages,
            "страниц «Люди и доступ»"),
    Counter("access-admin-role-checks", "ACCESS", "проверки роли по коду ADMIN (`== \"ADMIN\"`, `code=\"ADMIN\"`) в коде приложений, без тестов, моков, seed и миграций",
            "доступ решает возможность человека, а не код роли ADMIN (ADR-0033)", _admin_role_checks, "мест проверки роли ADMIN"),
    Counter("import-entries", "IMPORT", "существующие файлы списка IMPORT_ENTRIES (counters.py): входы распознавания вне общего окна",
            "разбор файла идёт через общее окно «Импорт» (ADR-0034), новый вход не добавляется", lambda: existing(IMPORT_ENTRIES),
            "входов распознавания вне общего окна"),
    Counter("ai-clients", "AI-CLIENT", "существующие файлы списка AI_CLIENTS: клиенты шлюза моделей вне packages/rt-ai",
            "вызывайте модель через пакет packages/rt-ai (ADR-0035)", lambda: existing(AI_CLIENTS), "клиентов ИИ"),
    Counter("pii-masks", "AI-CLIENT", "существующие файлы списка PII_MASKS: реализации маски данных вне packages/rt-ai",
            "маска персональных данных одна — в packages/rt-ai (ADR-0035)", lambda: existing(PII_MASKS), "масок данных"),
    Counter("template-editors", "TEMPLATES", "существующие файлы списка TEMPLATE_EDITORS: редакторы шаблонов в Платформе",
            "тексты правятся в едином редакторе службы шаблонов, второй не заводится", lambda: existing(TEMPLATE_EDITORS), "редакторов"),
    Counter("mail-template-files", "TEMPLATES", "файлы .txt и .html в каталогах templates/emails бэкендов",
            "письмо хранится в службе шаблонов, а не файлом в коде", _email_files, "писем файлами в коде"),
    Counter("substitution-syntaxes", "TEMPLATES", "существующие файлы списка SUBSTITUTION_SYNTAXES: модули со своим синтаксисом подстановок",
            "подстановки — единым синтаксисом службы шаблонов, свой не вводится", lambda: existing(SUBSTITUTION_SYNTAXES), "синтаксисов подстановок"),
    Counter("similar-blocks", "SIMILAR", "существующие файлы списка SIMILAR_BLOCKS: блоки похожести вне общего",
            "похожие записи показывает один общий блок «Похоже на», отдельный не заводится", lambda: existing(SIMILAR_BLOCKS),
            "блоков похожести вне общего"),
    Counter("old-pdf-render", "DOC-REGISTRY", "`from weasyprint import` в коде приложений (печать PDF мимо общего генератора)",
            "PDF печатает общий генератор документов (packages/rt-docs), не прямой вызов weasyprint", _old_pdf_render,
            "мест печати PDF старым рендером"),
    Counter("px-literals", "UI-STANDARD", "значения `px` литералами в CSS Платформы (apps/platform/web/src)",
            "размер и отступ — из токенов (var(--rt-*)), не литералом px", _px_in_platform_css, "значений px литералами"),
    Counter("css-lines-outside-shared", "UI-STANDARD", "строк в CSS Платформы вне src/shared",
            "стиль — в общем слое src/shared, не в стилях модуля", _css_lines_outside_shared, "строк CSS вне общего слоя"),
    Counter("inline-styles", "UI-STANDARD", "`style={` в tsx Платформы",
            "стиль — классом из общего слоя, не inline", _inline_styles, "inline style в tsx"),
    Counter("antd-message-imports", "UI-STANDARD", "`message` из antd (импорт и `App.useApp()`) вне src/shared/notify",
            "сообщения — через useNotify() из shared/notify", _antd_message_imports, "импортов message мимо слоя сообщений"),
    Counter("cabinet-text-sizes", "UI-STANDARD", "классы `text-[…]`, `text-4xl` и крупнее, `font-size:` в apps/cabinet/src",
            "размер текста — из шкалы (text-xs … text-4xl)", _cabinet_text_sizes, "классов размера текста вне шкалы"),
    Counter("process-additions", "PROCESSES", "файлы в docs/research/2026-11-21-processes-as-data/additions/",
            "зашитое правило переносится в данные процесса, а не описывается новым дополнением", _process_additions,
            "дополнений"),
)


def compute_all() -> dict[str, Result]:
    return {c.name: c.compute() for c in COUNTERS}

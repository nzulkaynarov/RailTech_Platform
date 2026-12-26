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


def by_signature(scope: str, signature: str, flags: int = re.M, per_file: bool = False) -> Result:
    """Файлы области `scope`, где есть признак `signature`: значение — число файлов, элементы — «путь -> вхождений».

    Счёт идёт по признаку в содержимом, а не по списку имён: переименованный или скопированный файл с тем же
    нарушением считается и, как новый путь, краснит проверку. `per_file` — элемент равен 1 на файл: считается сам
    файл, а не то, сколько раз признак в нём встретился (правка текста внутри уже учтённого файла счётчик не трогает).
    """
    rx = re.compile(signature, flags)
    items: dict[str, int] = {}
    for p in files(scope):
        n = len(rx.findall(read(p)))
        if n:
            items[p] = 1 if per_file else n
    return len(items), items


def by_path(scope: str) -> Result:
    """Файлы области `scope` как таковые: элемент — 1 на файл, содержимое не читается."""
    items = {p: 1 for p in files(scope)}
    return len(items), items


def without(result: Result, *paths: str) -> Result:
    """Убрать из счёта места, которые и есть общее решение программы (их перечень — рядом со счётчиком, с причиной)."""
    items = {p: n for p, n in (result[1] or {}).items() if p not in paths}
    return len(items), items


def by_all_signatures(scope: str, *signatures: str) -> Result:
    """Файлы, где есть ВСЕ признаки (например, компонент и хук сохранения шаблона)."""
    rxs = [re.compile(sig, re.M) for sig in signatures]
    items = {}
    for p in files(scope):
        text = read(p)
        if all(rx.search(text) for rx in rxs):
            items[p] = 1
    return len(items), items


def union(*parts: Result) -> Result:
    """Файл, найденный любым из признаков, считается один раз (элемент — 1 на файл)."""
    items: dict[str, int] = {}
    for _, part in parts:
        for p in part or {}:
            items[p] = 1
    return len(items), items


# ---------------------------------------------------------------- DATA-MODEL
def _free_text() -> Result:
    # Пометки в схемах `x-free-text: <почему>`: OpenAPI и схемы событий (не as-is-выгрузка и не generated).
    paths = [p for p in tracked() if re.match(r"packages/contracts/(openapi/[^/]+\.yaml|events/.+\.(json|ya?ml))$", p)]
    return count_lines(paths, r"\bx-free-text\"?\s*:")


def _allowlist(path: str) -> Result:
    return len(json.loads(read(path))), None


_DEVIATIONS = "packages/contracts/data-model/deviations.yaml"


def _deviations_section(name: str) -> list[str]:
    """Строки верхнеуровневого раздела deviations.yaml (до следующего ключа в первой колонке); пусто, если раздела нет."""
    out: list[str] = []
    inside = False
    for line in read(_DEVIATIONS).splitlines():
        if re.match(r"^[A-Za-z_]", line):
            inside = line.startswith(f"{name}:")
            continue
        if inside:
            out.append(line)
    return out


def _deviation_count(key: str) -> int:
    """Число из `counts.deviations.<key>`. Файл вычисляет и сверяет `data-model-check` («записано = вычислено»),
    поэтому рост без перегенерации краснит его, а перегенерированный — этот счётчик; своего подсчёта здесь нет."""
    for line in _deviations_section("counts"):
        m = re.match(rf"^    {re.escape(key)}:\s*(\d+)\s*$", line)
        if m:
            return int(m.group(1))
    raise KeyError(f"{_DEVIATIONS}: нет counts.deviations.{key}")


def _deviation_items(section: str, rx: str, under: str | None = None) -> dict[str, int]:
    """Места расхождения (id сущности, таблица, колонка) из списка раздела: по ним новый путь краснит при том же числе."""
    items: dict[str, int] = {}
    inside = under is None
    for line in _deviations_section(section):
        if under is not None and re.match(r"^  [A-Za-z_]", line):
            inside = line.strip().startswith(f"{under}:")
            continue
        m = re.match(rx, line)
        if inside and m:
            items[m.group(1).strip("'\"")] = 1
    return items


def _dm(key: str, section: str | None = None, rx: str = "", under: str | None = None) -> Callable[[], Result]:
    def compute() -> Result:
        value = _deviation_count(key)
        if section is None:
            return value, None
        items = _deviation_items(section, rx, under)
        if len(items) != value:  # список в файле и число в counts разошлись: файл правили руками
            raise ValueError(f"{_DEVIATIONS}: {key} = {value}, а в разделе {section} {len(items)} мест — перегенерируйте файл")
        return value, items

    return compute


def _ceiling(path: str) -> Result:
    m = re.search(r"^BASELINE_CEILING = (\d+)", read(path), re.M)
    return int(m.group(1)), None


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
# Входы распознавания и разбора файлов вне общего окна «Импорт» (ADR-0034, ИМП-6): по признаку — классу или маршруту входа,
# функции постановки разбора — во всех приложениях. Копия или переименование файла с тем же входом считается новым путём.
_PY_TS = r"^apps/.*\.(py|tsx?)$"
_IMPORT_ENTRY = (
    r"class (?:ExcelImportView|DocumentExtractView|QuoteImportFileView|CatalogImportView|ImportCatalogAiView"
    r"|QuoteParseRequestTextView|CalcParseView)\b"  # прайс каталога (Excel, «Любой»), заявка, «Заполнить из файла», расчёт
    r"|[\"'](?:/erp/catalog/price-import|/calc/\{number\}/parse-file|/letter-intake)[\"']"  # входы BFF: прайс, расчёт, «Подсказать» по письму
    r"|operation_id=[\"']suggestLetterFromFile[\"']"
    r"|^def enqueue_price_list\b"  # прайс партнёра
    r"|(?:function|const) AiFillBar\b"  # «Заполнить из файла» в реестре писем
    r"|[\"'][^\"'\n]*/(?:parse-request-text|import-deal|extract-document|import-quote-lines|import-catalog(?:-ai)?)/?[\"']"
    r"|^class RowPlan\b|^from app import dictionary_files\b"  # справочники из файла (ИМП-6)
)

# ---------------------------------------------------------------- AI-CLIENT (вне packages/rt-ai)
_AI_SCOPE = r"^(?:apps/(?:crm/backend/app|eds/app|erp/backend|platform/bff/app)|infra/ai|packages/(?!rt-ai/)).*\.py$"
_AI_CLIENT = r"[\"']/v1/chat/completions[\"']|\bAsyncOpenAI\(|\bOpenAI\(|/v1/embeddings"
_PII_MASK = r"^(?:async )?def (?:mask_for_model|mask_text|mask_numbered|mask_business|mask_pii\w*)\b"

# ---------------------------------------------------------------- TEMPLATES
_WEB_MODULES = r"^apps/platform/web/src/modules/.*\.tsx$"


def _template_editors() -> Result:
    return union(
        by_signature(_WEB_MODULES, r"\buse(?:Create|Update|Save|Patch)(?!Charge)\w*Template\w*\("),
        # `useList…Templates` — потребитель (выбирает готовый шаблон), а не редактор
        by_all_signatures(_WEB_MODULES, r"<BodyEditor\b", r"\buse(?!List)\w*Templates?\w*\("),
    )


# Общее решение программы TEMPLATES — служба шаблонов документов ERP: её разбор подстановок `{{…}}` не нарушение.
_TEMPLATE_SERVICE = ("apps/erp/backend/crm/services/template_word.py",)
# Промпты моделей (ADR-0005) — не тексты службы шаблонов: в счёт не входят.
_SYNTAX_SCOPE = r"^apps/(?:crm/backend/app|eds/app|erp/backend|platform/bff/app)/(?!.*(?:/|^)prompts\.py$).*\.py$"


def _syntaxes() -> Result:
    found = union(
        # регулярное выражение подстановки `{…}` / `{{…}}` в модулях, говорящих о шаблонах и подстановках
        by_all_signatures(_SYNTAX_SCOPE, r"re\.(?:compile|sub|findall)\(.*\\\{", r"placeholder|PLACEHOLDER|подстанов"),
        by_signature(r"^apps/crm/backend/app/.*\.py$", r"допустимы только \{"),  # {name}, {manager} в быстрых ответах
        by_signature(_SYNTAX_SCOPE, r"\bfrom string import Template\b|\bstring\.Template\b"),  # $имя в письмах CRM
        by_path(r"^apps/[^/]+/.*templates/emails?/base\.html$"),  # язык шаблонов Django в письмах ERP
    )
    return without(found, *_TEMPLATE_SERVICE)


def _email_files() -> Result:
    # Письма файлами в каталогах templates бэкендов: ERP (.txt, .html) и CRM (.md).
    return by_path(r"^apps/[^/]+/(?:backend/)?(?:app/)?templates/emails?/.*\.(?:txt|html|md)$")


# ---------------------------------------------------------------- SIMILAR
def _similar_blocks() -> Result:
    # Считаются ОПРЕДЕЛЕНИЯ блоков и их хуков в модулях, а не вызовы: экран, который показывает блок, — потребитель.
    # Общий слой `shared/` в счёт не входит: там и должен жить единственный блок «Похоже на».
    return by_signature(
        r"^apps/platform/web/src/(?:modules|features)/.*\.tsx?$",
        r"^(?:export )?(?:default )?(?:async )?(?:function|const) (?:use)?(?=[A-Z])[A-Za-z]*(?:Similar|Duplicate)\w*\b",
        per_file=True,
    )


# ---------------------------------------------------------------- DOC-REGISTRY
def _old_pdf_render() -> Result:
    paths = files(r"^apps/.*\.py$")
    return count_lines(paths, r"^\s*(from weasyprint import|import weasyprint)", per_file=True)


# ---------------------------------------------------------------- OUTBOX
#: Исходящее контрагенту без общего окна «Отправка»: письмо с документом, уведомление Кабинета о документе, старые окна
#: подтверждения во фронте. Место, где файл называет `outbox` / `OutboxWindow` (проверка подтверждения окна в ERP, общее окно
#: во фронте), в счёт не входит: отправка идёт под разрешением окна. Просмотр «Клиент получит» (`auto_messages`) не отправляет.
_OUTBOX_SEND = re.compile(
    r"(?<!def )\b(email_document|deliver_document_letter)\(|send_document_link_email\.(delay|apply_async)\("
    r"|notice_sources\.(invoice_issued|act_issued|quote_sent)\(|<(SendQuoteDialog|InviteConfirm|SendConfirm)\b"
)
_OUTBOX_GATED = re.compile(r"\boutbox\.(permit|permitted|confirmed)\b|OutboxWindow|DocumentOutbox")
_OUTBOX_EXEMPT = ("apps/erp/backend/portal/services/auto_messages.py",)


def _outbox_bypass() -> Result:
    items: dict[str, int] = {}
    for p in files(r"^apps/.*\.(py|tsx)$"):
        if p in _OUTBOX_EXEMPT:
            continue
        text = read(p)
        if _OUTBOX_GATED.search(text):
            continue
        n = len(_OUTBOX_SEND.findall(text))
        if n:
            items[p] = n
    return sum(items.values()), items


# ---------------------------------------------------------------- UI-STANDARD
# Проверки раскладки, добавленные после первой волны (DECISIONS 2026-12-23): у них свой счётчик
_SPACING_RULES = ("note-gap", "card-edge")
_FIELD_RULES = ("field-center", "pop-over-field")
_STRETCH_RULES = ("stretched-control",)
_DETACHED_RULES = ("detached-field",)


def _layout_list(app: str) -> set[str]:
    """Разные ключи списка нарушений раскладки приложения (`<app>/e2e/geometry-baseline`)."""
    keys: set[str] = set()
    for p in tracked():
        if re.match(rf"{app}/e2e/geometry-baseline/[^/]+\.json$", p):
            for found in json.loads(read(p)).values():
                keys.update(found)
    return keys


def _geometry_keys(rules: tuple[str, ...] | None) -> Result:
    """Ключи названных правил, без `rules` — всех остальных. Элементы — сами ключи: заменить старое нарушение новым
    при том же числе нельзя."""
    later = _SPACING_RULES + _FIELD_RULES + _STRETCH_RULES + _DETACHED_RULES
    keys = {
        k
        for k in _layout_list("apps/platform/web")
        if (k.split(" | ")[1] in rules if rules else k.split(" | ")[1] not in later)
    }
    return len(keys), {key: 1 for key in sorted(keys)}


def _geometry_violations() -> Result:
    return _geometry_keys(None)


def _geometry_spacing() -> Result:
    return _geometry_keys(_SPACING_RULES)


def _geometry_field_center() -> Result:
    return _geometry_keys(_FIELD_RULES)


def _geometry_stretched() -> Result:
    return _geometry_keys(_STRETCH_RULES)


def _geometry_detached() -> Result:
    return _geometry_keys(_DETACHED_RULES)


def _geometry_cabinet() -> Result:
    keys = _layout_list("apps/cabinet")
    return len(keys), {key: 1 for key in sorted(keys)}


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


# ---------------------------------------------------------------- WAY-OUT
# Коды отказа серверов (ERP, EDS, CRM, BFF) и их русские тексты на Платформе и в Кабинете. Код отказа — подкод (`reason`,
# `detail`) или имя ошибки в верхнем регистре, которым сервер отказывает действию. Текст есть, если код (в любом регистре)
# — ключ в русских словарях экранов. Новый код без текста краснит проверку (новый элемент), исправленный — снижает число.
_REFUSAL_PY = {
    "erp": (
        r"^apps/erp/backend/.*\.py$",
        (
            r"[A-Za-z]*(?:Error|Denied|Forbidden|Refused)\(\s*[\"']([A-Z][A-Z0-9_]{3,})[\"']",
            r"[\"']detail[\"']\s*:\s*[\"']([A-Z][A-Z0-9_]{3,})[\"']",
        ),
    ),
    "eds": (r"^apps/eds/app/.*\.py$", (r"[\"']reason[\"']\s*:\s*[\"']([a-z][a-z0-9_]{3,})[\"']", r"\breason=[\"']([a-z][a-z0-9_]{3,})[\"']")),
    "crm": (r"^apps/crm/backend/app/.*\.py$", (r"[\"']reason[\"']\s*:\s*[\"']([a-z][a-z0-9_]{3,})[\"']", r"\breason=[\"']([a-z][a-z0-9_]{3,})[\"']")),
    "bff": (r"^apps/platform/bff/app/.*\.py$", (r"[\"']reason[\"']\s*:\s*[\"']([a-z][a-z0-9_]{3,})[\"']", r"\breason=[\"']([a-z][a-z0-9_]{3,})[\"']")),
}
_WEB_RU = r"^(?:apps/platform/web/src/shared/i18n/ru/.*\.json|apps/cabinet/src/i18n/locales/ru\.json)$"


def _json_keys(node: object, out: set[str]) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            out.add(str(k).lower())
            _json_keys(v, out)


_REFUSAL_EXCLUSIONS = "scripts/ratchets/refusal_exclusions.txt"


def _refusal_patterns(system: str) -> list[re.Pattern[str]]:
    return [re.compile(x) for x in _REFUSAL_PY[system][1]]


def _raised_codes(text: str, rxs: list[re.Pattern[str]]) -> set[str]:
    return {
        code
        for line in text.splitlines()
        if "log." not in line and "logger." not in line
        for rx in rxs
        for code in rx.findall(line)
    }


def _raising_files() -> dict[str, set[str]]:
    """`system:CODE` -> every source file of the system that raises it."""
    raised: dict[str, set[str]] = {}
    for system, (scope, _patterns) in _REFUSAL_PY.items():
        rxs = _refusal_patterns(system)
        for p in files(scope):
            for code in _raised_codes(read(p), rxs):
                raised.setdefault(f"{system}:{code}", set()).add(p)
    return raised


def _refusal_exclusions(raised: dict[str, set[str]]) -> set[str]:
    """Codes that never reach a person. A stale, unsorted or unexplained line stops the check, so the list cannot rot,
    and a line covers only the files it names: the same code raised elsewhere has to be judged again."""
    if not (ROOT / _REFUSAL_EXCLUSIONS).is_file():
        return set()
    lines = [ln for ln in read(_REFUSAL_EXCLUSIONS).splitlines() if ln.strip() and not ln.startswith("#")]
    bad: list[str] = []
    out: set[str] = set()
    for line in lines:
        parts = [part.strip() for part in line.split("|")]
        if len(parts) != 3 or not all(parts) or ":" not in parts[0]:
            bad.append(f"bad line (need `system:CODE | file, file | reason`): {line}")
            continue
        key, paths, _why = parts
        system = key.split(":", 1)[0]
        if key in out:
            bad.append(f"duplicate: {key}")
        out.add(key)
        named = [path.strip() for path in paths.split(",")]
        for path in named:
            if system not in _REFUSAL_PY or not re.search(_REFUSAL_PY[system][0], path) or not (ROOT / path).is_file():
                bad.append(f"{key}: {path} is not a source file of {system}")
            elif path not in raised.get(key, set()):
                bad.append(f"{key}: {path} no longer raises it, remove it from the line")
        unnamed = sorted(raised.get(key, set()) - set(named))
        if unnamed:
            bad.append(f"{key}: also raised in a file the line does not name, judge it: {', '.join(unnamed)}")
    if [ln.split("|")[0].strip() for ln in lines] != sorted(ln.split("|")[0].strip() for ln in lines):
        bad.append("lines are not sorted by system:CODE")
    if bad:
        raise ValueError(f"{_REFUSAL_EXCLUSIONS}: " + "; ".join(bad))
    return out


def _refusal_codes_without_text() -> Result:
    raised = _raising_files()
    excluded = _refusal_exclusions(raised)
    have: set[str] = set()
    for p in files(_WEB_RU):
        _json_keys(json.loads(read(p)), have)
    twice = sorted(key for key in excluded if key.split(":", 1)[1].lower() in have)
    if twice:
        raise ValueError(f"{_REFUSAL_EXCLUSIONS}: a code has a text and an exclusion, keep one: {', '.join(twice)}")
    items = {key: 1 for key in raised if key.split(":", 1)[1].lower() not in have and key not in excluded}
    return len(items), items


_BFF_OWN_REFUSAL = re.compile(r"^apps/platform/bff/app/(refusal|deps|errors|auth)\.py$")
# Веб: любое сравнение с числом 403 вне общего слоя (`=== 403`, `== 403`, `!== 403`, `403 ===`, 403 последним
# операндом, перенос и скобка — `\s` берёт и перевод строки), `case 403:` и `?? t("…forbidden")`.
_WEB_403 = re.compile(
    r"[!=]==?\s*403\b|\b403\s*[!=]==?|\bcase\s+403\s*:|\?\?\s*t\(\s*[\"\'][^\"\']*forbidden", re.IGNORECASE
)
# BFF: `HTTPException(403`, `HTTP_403_FORBIDDEN`, `HTTPStatus.FORBIDDEN`, `status_code=403`, `code="FORBIDDEN"`;
# вызов `PlatformError(…)` с 403 или «FORBIDDEN» внутри — одна копия, а не две.
_BFF_403 = re.compile(
    r"HTTPException\(\s*(?:status_code\s*=\s*)?(?:403\b|[\w.]*HTTP_403_FORBIDDEN|HTTPStatus\.FORBIDDEN)"
    r"|HTTP_403_FORBIDDEN|HTTPStatus\.FORBIDDEN|status_code\s*=\s*403\b|code\s*=\s*[\"\']FORBIDDEN[\"\']"
)
_PLATFORM_ERROR = re.compile(r"PlatformError\(")
_BFF_ERROR_FORBIDDEN = re.compile(r"[\"\']FORBIDDEN[\"\']|\b403\b")


def _bff_copies(text: str) -> int:
    """Копии 403 в BFF: вызов `PlatformError(…)`, в котором есть FORBIDDEN/403, считается один раз."""
    n, rest, pos = 0, [], 0
    for m in _PLATFORM_ERROR.finditer(text):
        if m.start() < pos:
            continue
        depth, k = 0, m.end() - 1
        while k < len(text):
            depth += (text[k] == "(") - (text[k] == ")")
            if depth == 0:
                break
            k += 1
        call = text[m.start() : k + 1]
        rest.append(text[pos : m.start()])
        pos = k + 1
        if _BFF_ERROR_FORBIDDEN.search(call):
            n += 1
    rest.append(text[pos:])
    return n + len(_BFF_403.findall("\n".join(rest)))


def _refusal_copies() -> Result:
    """Свои разборы и свои 403 вместо общего переводчика (WAY-OUT), одно правило: в вебе — любое сравнение статуса с 403
    вне shared/api и shared/lib/permissionSection.ts, в BFF — 403 «FORBIDDEN», собранный руками мимо `refusal.py`."""
    items: dict[str, int] = {}
    for p in files(r"^apps/platform/web/src/.*\.(ts|tsx)$"):
        if "/shared/api/" in p or p.endswith("/shared/lib/permissionSection.ts"):
            continue
        n = len(_WEB_403.findall(read(p)))
        if n:
            items[p] = n
    for p in files(r"^apps/platform/bff/app/.*\.py$"):
        if _BFF_OWN_REFUSAL.search(p):
            continue
        n = _bff_copies(read(p))
        if n:
            items[p] = n
    return sum(items.values()), items


# Every member of the own company as an audience. `deal.company.members` is the client's side of a deal, not our team.
_ARGS = r"(?:[^()]|\((?:[^()]|\([^()]*\))*\))*?"  # arguments of a call, with up to two levels of nested parentheses
_TEAM_BROADCAST = (
    r"seller_team_user_ids|_own_staff_user_ids|memberships__can_sell\s*="
    rf"|CompanyMember\.objects\s*\.filter\({_ARGS}\bcan_sell\s*=\s*True"
    r"|(?<!deal\.company)\.members\s*\.filter\(\s*is_active\s*=\s*True"
)
# Not a mailing, each for its own reason.
_NOT_A_BROADCAST = {
    "apps/erp/backend/accounts/services/company_lifecycle.py",  # `.exists()`: may the company be deleted
    "apps/erp/backend/sourcing/views_imports.py",  # the requesting user's own membership: whose offers he imports
}


def _deal_team_broadcasts() -> Result:
    _, items = by_signature(r"^apps/erp/backend/.*\.py$", _TEAM_BROADCAST, per_file=True)
    kept = {p: n for p, n in (items or {}).items() if p not in _NOT_A_BROADCAST}
    return len(kept), kept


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
    Counter("dm-split-store-entities", "DATA-MODEL", "сущности, чья запись лежит в нескольких системах (D1): `counts.deviations.split_store_entities` в data-model/deviations.yaml",
            "перенесите запись в систему-источник («расширить → перенести → сузить»), второе хранилище не заводится", _dm("split_store_entities", "D1_split_store", r"^- entity: (\S+)$"),
            "сущностей в нескольких хранилищах"),
    Counter("dm-text-instead-of-ref-db-columns", "DATA-MODEL", "колонки БД с текстом вместо ссылки на запись (D2, правило сторожа «запись, а не текст»): `counts.deviations.text_instead_of_ref_db_columns`",
            "колонка с текстом вместо ссылки на запись: сначала запись в модели данных (_id или справочник)",
            _dm("text_instead_of_ref_db_columns", "D2_text_instead_of_ref", r"^    - (\S+)$", "db_columns_by_entity"), "колонок текста вместо записи"),
    Counter("dm-text-instead-of-ref-contract-properties", "DATA-MODEL", "свойства контрактов с текстом вместо ссылки на запись (D2, исключения сторожа): `counts.deviations.text_instead_of_ref_contract_properties`",
            "свойство контракта — ссылка на запись (`*_id`) или список, а не текст", _dm("text_instead_of_ref_contract_properties"), "свойств контрактов с текстом вместо записи"),
    Counter("dm-dictionaries-in-several-places", "DATA-MODEL", "справочники, живущие в нескольких системах (D3): `counts.deviations.dictionaries_in_several_places`",
            "справочник один, в системе-источнике; остальные читают его по шине или API", _dm("dictionaries_in_several_places", "D3_dictionaries_in_several_places", r"^- dictionary: (\S+)$"),
            "справочников в нескольких местах"),
    Counter("dm-dictionary-copies-in-code", "DATA-MODEL", "копии справочников в коде приложений (D3): `counts.deviations.dictionary_copies_in_code`",
            "значения справочника не копируются в код: читайте единый справочник", _dm("dictionary_copies_in_code"), "копий справочников в коде"),
    Counter("dm-erp-tables-without-provenance", "DATA-MODEL", "таблицы ERP без происхождения записи (D4): `counts.deviations.erp_tables_without_provenance`",
            "новая таблица ERP — сразу с происхождением (кто, когда, откуда запись) и описанием в модели", _dm("erp_tables_without_provenance", "D4_no_provenance", r"^  - (\S+)$", "erp_not_yet_covered"),
            "таблиц ERP без происхождения"),
    Counter("dm-crm-eds-tables-without-provenance", "DATA-MODEL", "деловые таблицы CRM и EDS без вида происхождения (D4): `counts.deviations.crm_eds_business_tables_without_provenance`",
            "новая таблица CRM или EDS — сразу с видом происхождения записи (`origin_kind`) в модели",
            _dm("crm_eds_business_tables_without_provenance", "D4_no_provenance", r"^  - (\S+)$", "crm_eds_business_tables_without_origin_kind"), "таблиц CRM и EDS без происхождения"),
    Counter("dm-erp-business-tables-as-service", "DATA-MODEL", "деловые таблицы ERP, записанные в служебные (D4): `counts.deviations.erp_business_tables_listed_as_service`",
            "деловая таблица не прячется в список служебных: отнесите её к сущности модели",
            _dm("erp_business_tables_listed_as_service", "D4_no_provenance", r"^  - (\S+)$", "erp_business_tables_listed_as_service"), "деловых таблиц ERP среди служебных"),
    Counter("dm-service-tables-with-money-columns", "DATA-MODEL", "служебные таблицы с денежными колонками (D7): `counts.deviations.service_tables_with_money_like_columns`",
            "таблица с суммами — деловая: отнесите её к сущности, а не к служебным", _dm("service_tables_with_money_like_columns"), "служебных таблиц с денежными колонками"),
    Counter("dm-entities-unresolved-source", "DATA-MODEL", "сущности без решённой системы-источника (D5): `counts.deviations.entities_with_unresolved_source`",
            "у сущности должна быть система-источник; нерешённое — открытым вопросом, новых не добавляется", _dm("entities_with_unresolved_source", "D5_source_unresolved", r"^- entity: (\S+)$"),
            "сущностей без решённого источника"),
    Counter("dm-contract-money-forms", "DATA-MODEL", "формы записи денег в свойствах контрактов (D6): `counts.deviations.contract_money_property_forms`",
            "деньги в контракте — одной формой (сумма и валюта), новая форма не вводится", _dm("contract_money_property_forms"), "форм записи денег в контрактах"),
    Counter("dm-contract-error-schemas", "DATA-MODEL", "схемы ответа с ошибкой в контрактах (D6): `counts.deviations.contract_error_response_schemas`",
            "ошибка в контракте — общая схема, своя не вводится", _dm("contract_error_response_schemas"), "схем ошибок в контрактах"),
    Counter("dm-contract-enums-not-lower-case", "DATA-MODEL", "перечисления контрактов со значениями не в нижнем регистре (D6): `counts.deviations.contract_enums_not_lower_case`",
            "значения перечисления — в нижнем регистре (стандарт данных)", _dm("contract_enums_not_lower_case"), "перечислений не в нижнем регистре"),
    Counter("tables-as-is", "DATA-MODEL", "таблиц во всех трёх базах в as-is/summary.json (`total.tables`)",
            "новая таблица до утверждения модели данных — только с решением владельца (строка DECISIONS, `raised_because`); когда в main появится packages/contracts/data-model/model.yaml, этот счётчик заменяется проверкой модели", lambda: _as_is("tables"), "таблиц во всех базах"),
    Counter("deal-team-broadcasts", "RESPONSIBLE",
            "файлы ERP с выборкой «всей своей команды» как адресата (`seller_team_user_ids`, участники по `can_sell=True`, `<компания>.members.filter(is_active=True)` кроме компании сделки)",
            "сигнал по делу идёт ответственному и тому, кто делает следующий шаг: `crm.services.deal_recipients.deal_event_recipients`",
            _deal_team_broadcasts),
    Counter("access-settings-pages", "ACCESS", "записи `group: \"people\"` в admin/settingsRegistry.ts",
            "новая страница «Люди и доступ» не добавляется: всё идёт в один пункт «Сотрудники» (ADR-0033)", _settings_people_pages,
            "страниц «Люди и доступ»"),
    Counter("access-admin-role-checks", "ACCESS", "проверки роли по коду ADMIN (`== \"ADMIN\"`, `code=\"ADMIN\"`) в коде приложений, без тестов, моков, seed и миграций",
            "доступ решает возможность человека, а не код роли ADMIN (ADR-0033)", _admin_role_checks, "мест проверки роли ADMIN"),
    Counter("import-entries", "IMPORT", "файлы приложений с входом разбора файла вне окна «Импорт»: классы и маршруты прайса, заявки, расчёта, письма, справочников (признак _IMPORT_ENTRY)",
            "разбор файла идёт через общее окно «Импорт» (ADR-0034), новый вход не добавляется", lambda: by_signature(_PY_TS, _IMPORT_ENTRY),
            "файлов с входом распознавания вне общего окна"),
    Counter("ai-clients", "AI-CLIENT", "файлы вне packages/rt-ai, обращающиеся к адресу шлюза моделей (`/v1/chat/completions`, `/v1/embeddings`, клиент OpenAI)",
            "вызывайте модель через пакет packages/rt-ai (ADR-0035)", lambda: by_signature(_AI_SCOPE, _AI_CLIENT), "клиентов ИИ"),
    Counter("pii-masks", "AI-CLIENT", "файлы вне packages/rt-ai с функцией маски персональных данных (`mask_for_model`, `mask_text`, `mask_numbered`…)",
            "маска персональных данных одна — в packages/rt-ai (ADR-0035)", lambda: by_signature(_AI_SCOPE, _PII_MASK), "масок данных"),
    Counter("template-editors", "TEMPLATES", "экраны Платформы, сохраняющие шаблон (`useCreate/Update…Template`) или правящие его в `<BodyEditor>` (выбор готового шаблона не считается)",
            "тексты правятся в едином редакторе службы шаблонов, второй не заводится", _template_editors, "экранов-редакторов шаблонов"),
    Counter("mail-template-files", "TEMPLATES", "файлы .txt, .html (ERP) и .md (CRM) в каталогах templates/emails бэкендов",
            "письмо хранится в службе шаблонов, а не файлом в коде", _email_files, "писем файлами в коде"),
    Counter("substitution-syntaxes", "TEMPLATES", "модули со своим разбором подстановок вне службы шаблонов: регулярные выражения `{…}`/`{{…}}`, `string.Template`, язык шаблонов Django писем (промпты моделей не считаются)",
            "подстановки — единым синтаксисом службы шаблонов, свой разбор не вводится", _syntaxes, "модулей со своим разбором подстановок"),
    Counter("similar-blocks", "SIMILAR", "файлы модулей Платформы, где определён блок или хук «Similar/Duplicate» (вызовы и общий слой shared не считаются)",
            "похожие записи показывает один общий блок «Похоже на», отдельный не заводится", _similar_blocks,
            "файлов с блоком похожести вне общего"),
    Counter("old-pdf-render", "DOC-REGISTRY", "`from weasyprint import` в коде приложений (печать PDF мимо общего генератора)",
            "PDF печатает общий генератор документов (packages/rt-docs), не прямой вызов weasyprint", _old_pdf_render,
            "мест печати PDF старым рендером"),
    Counter("outbox-bypass", "OUTBOX", "места отправки контрагенту мимо общего окна: письмо с документом (`email_document`, `send_document_link_email`), уведомление Кабинета о документе (`notice_sources`), старые окна подтверждения во фронте — в файлах, где нет проверки окна «Отправка» (`outbox`, `OutboxWindow`)",
            "отправка идёт через общее окно «Отправка» (ADR OUTBOX, DECISIONS 2026-12-15): ERP — под `outbox.permit` после `outbox.confirmed`, фронт — `OutboxWindow` / `DocumentOutbox`",
            _outbox_bypass, "мест отправки мимо общего окна"),
    Counter("ui-geometry-violations", "UI-STANDARD", "разные нарушения раскладки на экранах Платформы: ключи «экран@ширина | правило | элемент» в apps/platform/web/e2e/geometry-baseline (проверяет каждый `settledScreenshot`)",
            "новое нарушение в список не вносится: исправьте вёрстку (ui-standard «Как стандарт проверяется»)", _geometry_violations,
            "нарушений раскладки"),
    Counter("ui-geometry-spacing", "UI-STANDARD", "подписи и подсказки впритык к полю (note-gap) и заголовок карточки не в одну линию с телом (card-edge): ключи тех же списков apps/platform/web/e2e/geometry-baseline",
            "новое нарушение в список не вносится: исправьте вёрстку (ui-standard «Как стандарт проверяется»)", _geometry_spacing,
            "отступов не по стандарту"),
    Counter("ui-geometry-field-center", "UI-STANDARD", "значок, подсказка клавиш или значение не по центру поля (field-center) и выпавший список на поле (pop-over-field): ключи тех же списков apps/platform/web/e2e/geometry-baseline",
            "новое нарушение в список не вносится: исправьте вёрстку (ui-standard «Как стандарт проверяется»)", _geometry_field_center),
    Counter("ui-geometry-stretched-control", "UI-STANDARD", "поле, список, дата или кнопка растянуты по блоку на широком экране (stretched-control): ключи тех же списков apps/platform/web/e2e/geometry-baseline",
            "новое нарушение в список не вносится: ширина — по содержимому (ui-standard §4, shared/ui/control-width.css)", _geometry_stretched,
            "растянутых полей и кнопок"),
    Counter("ui-geometry-detached-field", "UI-STANDARD", "поля, оторванные от своей строки (detached-field): ключи «экран@ширина | правило | элемент» в apps/platform/web/e2e/geometry-baseline",
            "новое нарушение в список не вносится: значение стоит рядом с тем, к чему относится (ui-standard §4)", _geometry_detached,
            "оторванных полей"),
    Counter("cabinet-geometry-violations", "UI-STANDARD", "разные нарушения раскладки на экранах Кабинета: ключи «экран@ширина | правило | элемент» в apps/cabinet/e2e/geometry-baseline (проверяет каждый снимок e2e)",
            "новое нарушение в список не вносится: исправьте вёрстку (ui-standard «Как стандарт проверяется»)", _geometry_cabinet),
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
    Counter("copy-ceiling-platform", "UI-STANDARD", "потолок BASELINE_CEILING в scripts/tests/test_copy_guard_platform.py (сторож текстов)",
            "тексты Платформы — по правилам сторожа текстов, потолок не растёт", lambda: _ceiling("scripts/tests/test_copy_guard_platform.py"),
            "потолок сторожа текстов Платформы"),
    Counter("copy-ceiling-cabinet", "UI-STANDARD", "потолок BASELINE_CEILING в scripts/tests/test_copy_guard_cabinet.py (сторож текстов)",
            "тексты Кабинета — по правилам сторожа текстов, потолок не растёт", lambda: _ceiling("scripts/tests/test_copy_guard_cabinet.py"),
            "потолок сторожа текстов Кабинета"),
    Counter("refusal-codes-without-text", "WAY-OUT", "коды отказа ERP, EDS, CRM и BFF (подкод `reason`/`detail`, имя ошибки) без ключа в русских словарях Платформы и Кабинета",
            "добавьте русский текст отказа (ключ с кодом) в словарь экрана: отказ называет причину и выход", _refusal_codes_without_text,
            "кодов отказа без текста"),
    Counter("refusal-copies", "WAY-OUT", "свои разборы отказа вне общего переводчика: в вебе `status === 403 → forbidden` вне shared/api, в BFF 403 «FORBIDDEN», собранный руками мимо refusal.py",
            "отказ разбирает общий переводчик (shared/api/actionError.ts, statusReason) и BFF (`forbidden_for`, `name_deal_holders`); копию не заводите",
            _refusal_copies, "копий разбора отказов"),
    Counter("process-additions", "PROCESSES", "файлы в docs/research/2026-11-21-processes-as-data/additions/",
            "зашитое правило переносится в данные процесса, а не описывается новым дополнением", _process_additions,
            "дополнений"),
)


def compute_all() -> dict[str, Result]:
    return {c.name: c.compute() for c in COUNTERS}

"""Copy guard for the staff help (docs/kb/help): what exists today, said by capability (PROMISES-1).

No baseline — an article has no finding. The words come from the shared lists of the copy guard
(scripts/copy_guard/wordlists): ``jobtitle``, ``promise`` and ``vendor``; a new word goes there, not here.

A label quoted from a screen («Передать бухгалтеру») is not the article's own word and is skipped — but only when the
interface really has that label. Code in backticks is skipped. «Что нового» (changelog) is history, roadmap.md is the
architect's list: neither is checked.

The second half keeps the help from sending a person to a door that is not there: every «Настройки · …» address is a
real menu path and every quoted capability name exists in the capability catalog.
"""

import importlib.util
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HELP = ROOT / "docs/kb/help"
I18N = ROOT / "apps/platform/web/src/shared/i18n/ru"
CABINET = ROOT / "apps/cabinet/src/i18n/locales/ru.json"
REGISTRY = ROOT / "apps/platform/web/src/modules/admin/settingsRegistry.ts"
CAPABILITIES = ROOT / "packages/contracts/platform-capabilities.yaml"
RBAC = ROOT / "packages/contracts/platform-rbac.yaml"


def _guard():
    spec = importlib.util.spec_from_file_location("copy_guard", ROOT / "scripts/copy_guard/copy_guard.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader
    sys.modules["copy_guard"] = mod
    spec.loader.exec_module(mod)
    return mod


RULES = [
    rule
    for rule in _guard().load_rules()
    if rule.cls in {"jobtitle", "promise", "vendor"}
    and rule.applies("ru", "staff")
    # L-rules of promises ask a person to check a fact by eye; job titles of any severity are findings here.
    # The messenger the company itself connects (vendor, L) is named on the screens by the owner's decision.
    and not (rule.cls in {"promise", "vendor"} and rule.severity == "L")
    # «(проверить: …)» asks whether a fact is true («автоматически»), it does not forbid the word
    and not rule.proposal.startswith("(проверить")
]
# Not in the shared list yet: the interface itself still has these words, and its baseline only shrinks
HELP_ONLY_TITLES = re.compile(r"\b(?:делопроизводител|инженер)\w*", re.IGNORECASE)
# Normal in an empty state of a screen («Сообщений пока нет»), a promise in an article: help-only, not in the shared lists
HELP_ONLY = re.compile(
    r"\b(?:планиру\w+|ожидается|пока (?:нельзя|нет|недоступ\w*|не (?:поддерж|доступ|приклад|работа|умеет)\w*))\b",
    re.IGNORECASE,
)
MIXED_SCRIPT = re.compile(r"(?<![\w-])(?=[\w]*[а-яё])(?=[\w]*[a-z])[a-zа-яё]{3,}(?![\w-])", re.IGNORECASE)
# Articles about connection settings: there the provider's own name is what the person looks for
CONNECTION_ARTICLES = {"admin-integrations.md", "admin-mail.md", "admin-telegram.md"}
# Words that only look like a finding, each with its reason
ALLOWED: dict[str, tuple[str, ...]] = {
    # the messenger's own words: a bot's rights in a client group, and the account that reads such a group
    "admin-telegram.md": (r"права администратора", r"секретар\w+"),
    # a password manager is a program
    "*": (r"менеджер\w* паролей",),
}

QUOTED = re.compile(r"«([^«»]*)»|“([^“”]*)”|„([^„“]*)“")
CODE = re.compile(r"`[^`]*`")


def _norm(text: str) -> str:
    return " ".join(text.replace("ё", "е").replace("Ё", "Е").split()).strip(" .…:!?").casefold()


def _values(node: object) -> list[str]:
    if isinstance(node, str):
        return [node]
    if isinstance(node, dict):
        return [value for child in node.values() for value in _values(child)]
    if isinstance(node, list):
        return [value for child in node for value in _values(child)]
    return []


def _labels() -> tuple[set[str], list[re.Pattern[str]]]:
    raw: list[str] = []
    for path in [*sorted(I18N.glob("*.json")), CABINET]:
        raw += _values(json.loads(path.read_text(encoding="utf-8")))
    for path in (REGISTRY, CAPABILITIES, RBAC):
        raw += [a or b.strip() for a, b in re.findall(r'\bru: (?:"([^"]+)"|([^",{}\n]+))', path.read_text(encoding="utf-8"))]
    exact, patterns = set(), []
    for value in raw:
        if "{{" in value:
            parts = [re.escape(_norm(part)) for part in re.split(r"\{\{[^}]*\}\}", value)]
            if sum(map(len, parts)) >= 8:
                patterns.append(re.compile(r".{0,60}".join(parts)))
        else:
            exact.add(_norm(value))
            # the first sentence of a screen text is quoted on its own («Ответ клиенту — менеджер»)
            exact.add(_norm(value.split(". ")[0]))
    return exact, patterns


LABELS, LABEL_PATTERNS = _labels()


def is_label(text: str) -> bool:
    wanted = _norm(text)
    return wanted in LABELS or any(pattern.fullmatch(wanted) for pattern in LABEL_PATTERNS)


def own_words(line: str) -> str:
    """The article's own words: code and quoted interface labels are taken out."""
    line = CODE.sub(" ", line)
    previous = None
    while previous != line:
        previous = line
        line = QUOTED.sub(lambda m: " " if is_label(next(g for g in m.groups() if g is not None)) else m.group(0), line)
    return line


def findings(name: str, text: str) -> list[str]:
    found = []
    allowed = [*ALLOWED.get(name, ()), *ALLOWED["*"]]
    for number, line in enumerate(text.splitlines(), 1):
        words = own_words(line)
        for pattern in allowed:
            words = re.sub(pattern, " ", words, flags=re.IGNORECASE)
        for rule in RULES:
            if rule.cls == "vendor" and name in CONNECTION_ARTICLES:
                continue
            found += [f"{name}:{number}: {rule.cls}: {m.group(0)}" for m in rule.regex.finditer(words)]
        found += [f"{name}:{number}: promise: {m.group(0)}" for m in HELP_ONLY.finditer(words)]
        found += [f"{name}:{number}: jobtitle: {m.group(0)}" for m in HELP_ONLY_TITLES.finditer(words)]
        found += [f"{name}:{number}: mixed: {m.group(0)}" for m in MIXED_SCRIPT.finditer(words)]
    return found


def articles() -> list[Path]:
    return [path for path in sorted(HELP.glob("*.md")) if path.name != "roadmap.md"]


def _menu() -> tuple[dict[str, set[str]], set[str]]:
    """Group name -> its page names, and all page names, as the Settings menu shows them."""
    source = REGISTRY.read_text(encoding="utf-8")
    head, body = source.split("export const SETTINGS:", 1)
    groups = dict(re.findall(r'(\w+): (?:\{\s*)?ru: "([^"]+)"', head.split("GROUP_NAMES", 1)[1].split("};\n", 1)[0]))
    menu: dict[str, set[str]] = {name: set() for name in groups.values()}
    for group, page in re.findall(r'group: "(\w+)",.*?name: \{ ru: "([^"]+)"', body, re.S):
        menu[groups[group]].add(page)
    return menu, {page for pages in menu.values() for page in pages}


def _capability_names() -> set[str]:
    body = CAPABILITIES.read_text(encoding="utf-8").split("\ncapabilities:", 1)[1]
    return set(re.findall(r'^    name: \{ ru: "([^"]+)"', body, re.M))


# Section names of the roles screen: they look like addresses and are not ones.
ROLE_SECTIONS = {"Настройки · Компания и шаблоны документов"}
LEVEL = r"(?:Смотреть|смотреть|Работать|работать|Решать|решать)"
CAPABILITY = re.compile(
    rf"[«„“]([А-ЯЁ][^«»„“”]*?)[»“”] ?(?:— ?[«„“]|: ?){LEVEL}\b|[«„“]([А-ЯЁ][^«»„“”]*?): {LEVEL}[»“”]"
)

# A capability named without a level: «возможность «X»», «возможности «X» и «Y»».
NAMED_CAPABILITY = re.compile(
    r"[Вв]озможност(?:ь|и|ью|ей|ями|ям|ях) [«„]([^«»„“]+)[»“](?:(?:,| и| или) [«„]([^«»„“]+)[»“])?"
)


def _address_ok(parts: list[str], menu: dict[str, set[str]], pages: set[str]) -> bool:
    """`parts` is what follows «Настройки»: a group and its page, or a page, then tabs on that page."""
    if parts[0] in menu:
        if len(parts) == 1:
            return True
        if parts[1] not in menu[parts[0]]:
            return False
        rest = parts[2:]
    elif parts[0] in pages:
        rest = parts[1:]
    else:
        return False
    # A second page after a page is a wrong address («Сотрудники · Роли и права»), not a tab.
    return all(part not in pages and is_label(part) for part in rest)


def address_findings(name: str, text: str) -> list[str]:
    menu, pages = _menu()
    names = _capability_names()
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        where = f"{name}:{number}"
        # «A» → «B» is the same address as «A · B»
        joined = re.sub(r"[»”“] ?→ ?[«„“]", " → ", line)
        for quoted in re.findall(r"[«„]([^«»„]+)[»“]", joined):
            address = quoted.strip()
            parts = [part.strip() for part in re.split("[·→]", address)]
            if address in ROLE_SECTIONS or address == "Настройки · Состояние":
                continue
            if parts[0] == "Настройки" and len(parts) > 1:
                if not _address_ok(parts[1:], menu, pages):
                    found.append(f"{where}: address: {address}")
            elif "→" in address and parts[0] in menu:
                if not _address_ok(parts, menu, pages):
                    found.append(f"{where}: address: {address}")
            if address == "Все настройки":
                found.append(f"{where}: address: {address} (the screen is «Состояние»)")
        if re.search(r"(?<![«„])Настройки [·→] ", line):
            found.append(f"{where}: address: write it in quotes")
        for match in CAPABILITY.finditer(line):
            quoted = match.group(1) or match.group(2)
            if quoted not in names:
                found.append(f"{where}: capability: {quoted}")
        for match in NAMED_CAPABILITY.finditer(line):
            for quoted in filter(None, match.groups()):
                if re.sub(f": {LEVEL}$", "", quoted) not in names:
                    found.append(f"{where}: capability: {quoted}")
    return list(dict.fromkeys(found))


class HelpCopyGuard(unittest.TestCase):
    def test_articles_name_capabilities_and_only_what_exists(self) -> None:
        self.assertGreater(len(articles()), 40)
        found = [item for path in articles() for item in findings(path.name, path.read_text(encoding="utf-8"))]
        self.assertEqual(found, [], "\n".join(found))

    def test_addresses_and_capability_names_are_real(self) -> None:
        menu, pages = _menu()
        self.assertGreater(len(pages), 20)
        self.assertGreater(len(_capability_names()), 30)
        self.assertEqual(len(menu), 5)
        found = [item for path in articles() for item in address_findings(path.name, path.read_text(encoding="utf-8"))]
        self.assertEqual(found, [], "\n".join(found))

    def test_the_rules_catch_what_they_are_for(self) -> None:
        def kinds(text: str, name: str = "x.md") -> list[str]:
            return sorted({item.split(": ")[1] for item in findings(name, text)})

        for actor in ("администратор", "админу", "Директор", "руководитель", "логист", "закупщик", "менеджер",
                      "юрисконсульт", "инженер", "делопроизводителю"):
            self.assertEqual(kinds(f"Настраивает {actor}."), ["jobtitle"], actor)
        for promise in ("Чаты скоро заработают.", "Выгрузка планируется.", "Это появится в следующих версиях.",
                        "Поддержка появится.", "Пока не умеем отменять.", "Отклонить поручение пока нельзя.",
                        "В будущем добавим фильтр.",
                        "Запланировано на весну.", "Будет доступно позже.",
                        "Ответьте в «Чатах».", "Фото видят в чатах.", "Чаты с коллегами.", "Создастся чат проекта."):
            self.assertEqual(kinds(promise), ["promise"], promise)
        self.assertEqual(kinds("Внизу появится полоса, дата не может быть в будущем."), [])
        self.assertEqual(kinds("Бот пока не видит чатов, добавьте его в чат команды."), [])
        for brand in ("Google Календарь", "ваш ChatGPT", "Viber"):
            self.assertEqual(kinds(f"Подключите {brand}."), ["vendor"], brand)
        self.assertEqual(kinds("Провайдер imap.yandex.ru, Gmail.", "admin-mail.md"), [])
        # a Latin «o» inside a Russian word
        self.assertIn("mixed", kinds("Настраивает директoр."))
        # only a real label of the interface may be quoted
        self.assertEqual(kinds("Кнопка «Передать директору»."), ["jobtitle"])
        self.assertEqual(kinds("Вкладка «Сотрудники», «Настроить с администратором»."), ["jobtitle"])
        self.assertEqual(kinds("Дайте боту права администратора.", "admin-telegram.md"), [])
        self.assertEqual(kinds("Дайте боту права администратора."), ["jobtitle"])

    def test_the_address_rules_catch_what_they_are_for(self) -> None:
        def kinds(text: str) -> list[str]:
            return [item.split(": ")[1] for item in address_findings("x.md", text)]

        self.assertEqual(kinds("«Настройки · Правила работы · Справочники», «Настройки · Сотрудники»."), [])
        self.assertEqual(kinds("«Настройки · Компания · Справочники»."), ["address"])
        self.assertEqual(kinds("Возможность «Каналы» — «Работать»."), ["capability"])
        self.assertEqual(kinds("Возможность «Компания: реквизиты» — «Работать»."), ["capability"])
        self.assertEqual(kinds("«Компания» → «Категории»"), ["address"])
        self.assertEqual(kinds("«Настройки» → «Компания» → «Категории»"), ["address"])
        self.assertEqual(kinds("«Настройки · Сотрудники · Роли и права»"), ["address"])
        self.assertEqual(kinds("Откройте Настройки · Почта."), ["address"])
        self.assertEqual(kinds("На странице «Все настройки»."), ["address"])
        self.assertEqual(kinds("«Правила работы» → «Продажи», «Контакты» → «Контрагенты»."), [])
        self.assertEqual(kinds("Нужна возможность «Каналы»."), ["capability"])
        self.assertEqual(kinds("Нужны возможности «Сотрудники и возможности» и «Компания»."), ["capability"])
        self.assertEqual(kinds("Возможность «Договор: решать» и «Каналы, подключения, ИИ» — «Работать»."), [])


if __name__ == "__main__":
    unittest.main()

"""Copy guard for the staff help (docs/kb/help): what exists today, said by capability (PROMISES-1).

Three word lists, no baseline — an article has none of these words:

* job titles as the actor. Access is given to a person as capabilities, a position is a label: an article names the
  capability (the words of the screen «Кто что может») or the action («тот, кто накладывает резолюцию»);
* promises: «скоро», «в разработке», «планируется», «ожидается», «пока нельзя», «пока нет» — help says what works today
  and what to do instead;
* third-party brands outside the articles about connection settings.

A label quoted from a screen («Передать бухгалтеру», «Ожидает подписания») is not the article's own word and is skipped,
so is code in backticks. «Что нового» (changelog) is history, roadmap.md is the architect's list: neither is checked.
"""

import re
import unittest
from pathlib import Path

HELP = Path(__file__).resolve().parents[2] / "docs/kb/help"

JOB_TITLES = re.compile(
    r"\b(?:ген)?директор\w*|\b(?:глав)?бух(?:галтер|галтери)\w*|\bюрист\w*|\bюрисконсульт\w*|\bделопроизводител\w*"
    r"|\bадминистратор\w*|\bадмин\b|\bснабж?енец\w*|\bснабженц\w*|\bкладовщик\w*|\bинженер\w*",
    re.IGNORECASE,
)
PROMISES = re.compile(
    r"\b(?:скоро|вскоре|в разработке|планиру\w+|ожидается|в ближайшее время|позже появ\w+|появ\w+ позже)\b"
    r"|\bпока (?:нельзя|нет|недоступ\w*|не (?:поддерж|доступ|приклад|работа|умеет)\w*)",
    re.IGNORECASE,
)
BRANDS = re.compile(
    r"google|gmail|гугл|yandex|яндекс|microsoft|outlook|whatsapp|\bzoom\b|didox|дидокс|e-?imzo|\bpayme\b|\buzum\b"
    r"|(?<![0-9])1[сc]\b|bitrix|openai|anthropic|claude|gemini|chatgpt|deepseek|litellm|zoho|mail\.ru",
    re.IGNORECASE,
)
# Articles about connection settings: there the provider's own name is what the person looks for
CONNECTION_ARTICLES = {"admin-integrations.md", "admin-mail.md", "admin-telegram.md"}
# The one exception, with its reason: «права администратора» is the messenger's own word for a bot in a client group
ALLOWED = {("admin-telegram.md", "права администратора")}

QUOTED = re.compile(r"«[^«»]*»|`[^`]*`")


def own_words(line: str) -> str:
    """The article's own words: screen labels in «…» (nested too) and code are taken out."""
    previous = None
    while previous != line:
        previous, line = line, QUOTED.sub(" ", line)
    return line


def findings(name: str, text: str) -> list[str]:
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        words = own_words(line)
        for file, allowed in ALLOWED:
            if file == name:
                words = re.sub(allowed.replace("администратора", "администратора?"), " ", words, flags=re.IGNORECASE)
        rules = [("job title", JOB_TITLES), ("promise", PROMISES)]
        if name not in CONNECTION_ARTICLES:
            rules.append(("brand", BRANDS))
        found += [f"{name}:{number}: {kind}: {m.group(0)}" for kind, rx in rules for m in rx.finditer(words)]
    return found


class HelpCopyGuard(unittest.TestCase):
    def test_articles_name_capabilities_and_only_what_exists(self) -> None:
        articles = [path for path in sorted(HELP.glob("*.md")) if path.name != "roadmap.md"]
        self.assertGreater(len(articles), 40)
        found = [item for path in articles for item in findings(path.name, path.read_text(encoding="utf-8"))]
        self.assertEqual(found, [], "\n".join(found))

    def test_the_rules_catch_what_they_are_for(self) -> None:
        def kinds(text: str, name: str = "x.md") -> list[str]:
            return [item.split(": ")[1] for item in findings(name, text)]

        self.assertEqual(kinds("Настраивает администратор, Директор только читает."), ["job title", "job title"])
        self.assertEqual(kinds("Чаты скоро заработают, выгрузка в разработке."), ["promise", "promise"])
        self.assertEqual(kinds("Отклонить поручение пока нельзя."), ["promise"])
        self.assertEqual(kinds("Подпишитесь в Google Календаре."), ["brand"])
        self.assertEqual(kinds("Провайдер imap.yandex.ru.", "admin-mail.md"), [])
        # a screen label is not the article's own word; «until» is not a promise
        self.assertEqual(kinds("Кнопка «Передать бухгалтеру «срочно»», пока не выбрано — «Сообщений пока нет»."), [])
        self.assertEqual(kinds("Дайте боту права администратора.", "admin-telegram.md"), [])
        self.assertEqual(kinds("Дайте боту права администратора."), ["job title"])


if __name__ == "__main__":
    unittest.main()

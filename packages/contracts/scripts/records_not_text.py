"""ЕД-6 в контракте: «запись выбирают, а не вписывают» (ui-standard §8; DECISIONS 2026-11-19, 2026-11-22).

    uv run python scripts/records_not_text.py            # печатает нарушения и итог по файлам

Тело запроса, которое экран заполняет набранным текстом там, где есть запись (человек, адрес, письмо, единица, валюта),
— нарушение: поле должно быть ссылкой на запись (`*_id`, `format: uuid`) или выбором из закрытого списка (`enum`).
Проверяются контракты интерфейсов: Платформа (`platform-bff.yaml`) и Кабинет (`erp-portal.yaml`).

Законный свободный текст помечается в самой схеме, а не в списке исключений:
- `x-free-text: <почему>` — текст вписывают по смыслу (должность «и. о.» в письме, номер и тема письма корреспондента);
- `x-record-snapshot-of: <поле записи>` — значение копируется из записи системой, пользователь его не набирает;
- `x-record-ref` — поле само ссылка на запись (если тип строка, но значение — идентификатор).
Расширения `x-*` не меняют ни одну проверку oasdiff (ломающее — типы, обязательность, enum, пути).

Нарушения, которые есть сегодня, перечислены в `records-not-text-allowlist.json` (файл, схема.свойство, причина): список
только уменьшается — новое нарушение и устаревшая запись одинаково краснеют (tests/test_records_not_text.py).
Тот же набор правил для кода экранов Платформы — `apps/platform/web/ui-guards/records.mjs`.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

CONTRACTS = Path(__file__).resolve().parent.parent
OPENAPI = CONTRACTS / "openapi"
ALLOWLIST = CONTRACTS / "records-not-text-allowlist.json"
# Контракты, по которым человек что-то заполняет на экране: Платформа и Кабинет (портальный API ERP).
UI_CONTRACTS = ("platform-bff.yaml", "erp-portal.yaml")
HTTP_METHODS = ("post", "put", "patch")
MARKS = ("x-free-text", "x-record-snapshot-of", "x-record-ref")


@dataclass(frozen=True)
class Pattern:
    """Один шаблон: имя свойства (регулярное выражение целиком) и что делать вместо текстового поля."""

    names: str
    use: str


# ЕДИНСТВЕННЫЙ список шаблонов. Имя сопоставляется целиком; у каждого — слова для разработчика.
PATTERNS: tuple[Pattern, ...] = (
    # подписант документа и его должность: берутся из справочника сотрудников, бланк письма читает ту же запись
    Pattern(
        r"signatory_(name|position)",
        "выберите подписанта из справочника сотрудников и передавайте его id; должность берётся из записи",
    ),
    # человек на другой стороне (клиент, поставщик, партнёр): контакт компании, а не набранное имя
    Pattern(
        r"(contact|counterparty|confirm|source)_person|person|contact_name|to_name",
        "выберите человека из контактов компании и передавайте его id (поле `*_id`), а не имя текстом",
    ),
    # адрес получателя письма или заказа: адрес выбранного контакта
    Pattern(r"to_email|recipient_email", "выберите контакт и один из его адресов, а не вписывайте адрес"),
    # номер отправленного нами письма: письмо выбирают из реестра
    Pattern(r"outgoing_number", "выберите отправленное письмо из реестра и передавайте его id, а не номер текстом"),
    # единица и валюта — закрытые справочники компании
    Pattern(r"unit", "выберите единицу из справочника единиц (enum или ссылка), а не вписывайте"),
    Pattern(
        r"currency|purchase_currency|default_cost_currency",
        "выберите валюту из списка валют (enum), а не вписывайте код",
    ),
)


@dataclass(frozen=True)
class Violation:
    file: str
    where: str  # схема или «метод путь» для тела, описанного на месте
    prop: str
    use: str

    @property
    def key(self) -> str:
        return f"{self.file}: {self.where}.{self.prop}"

    def __str__(self) -> str:
        return f"{self.key} — {self.use}"


def _is_text(schema: dict[str, Any]) -> bool:
    kind = schema.get("type")
    return kind == "string" or (isinstance(kind, list) and "string" in kind)


def _is_record_or_choice(schema: dict[str, Any]) -> bool:
    return (
        schema.get("format") == "uuid" or "enum" in schema or "const" in schema or any(mark in schema for mark in MARKS)
    )


def _pattern_for(name: str) -> Pattern | None:
    return next((p for p in PATTERNS if re.fullmatch(p.names, name)), None)


def scan_file(name: str) -> list[Violation]:
    """Нарушения одного контракта из openapi/."""
    return scan_spec(name, yaml.safe_load((OPENAPI / name).read_text(encoding="utf-8")))


def scan_spec(name: str, spec: dict[str, Any]) -> list[Violation]:
    """Свойства-строки тел POST/PUT/PATCH (и вложенных схем), подходящие под шаблоны и без пометки."""
    schemas: dict[str, Any] = spec.get("components", {}).get("schemas", {})
    found: dict[str, Violation] = {}
    visited: set[str] = set()

    def walk(node: Any, where: str) -> None:
        if not isinstance(node, dict):
            return
        ref = node.get("$ref")
        if isinstance(ref, str):
            target = ref.rsplit("/", 1)[-1]
            if target not in visited and target in schemas:
                visited.add(target)
                walk(schemas[target], target)
            return
        for prop, sub in (node.get("properties") or {}).items():
            if isinstance(sub, dict) and "$ref" not in sub:
                pattern = _pattern_for(prop)
                if pattern and _is_text(sub) and not _is_record_or_choice(sub):
                    violation = Violation(name, where, prop, pattern.use)
                    found[violation.key] = violation
            walk(sub, where)
        for key in ("items", "additionalProperties"):
            walk(node.get(key), where)
        for key in ("allOf", "oneOf", "anyOf"):
            for sub in node.get(key) or []:
                walk(sub, where)

    for path, item in spec.get("paths", {}).items():
        for method in HTTP_METHODS:
            body = (item.get(method) or {}).get("requestBody") or {}
            for media in (body.get("content") or {}).values():
                walk(media.get("schema"), f"{method} {path}")
    return sorted(found.values(), key=lambda v: v.key)


def scan() -> list[Violation]:
    return [v for name in UI_CONTRACTS for v in scan_file(name)]


def load_allowlist() -> list[dict[str, str]]:
    return json.loads(ALLOWLIST.read_text(encoding="utf-8"))


def main() -> int:
    violations = scan()
    for violation in violations:
        print(violation)
    by_file: dict[str, int] = {}
    for violation in violations:
        by_file[violation.file] = by_file.get(violation.file, 0) + 1
    print(f"\nвсего {len(violations)}: {by_file}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

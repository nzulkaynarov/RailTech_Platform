"""ЕД-6 в контракте: «запись выбирают, а не вписывают» (ui-standard §8; DECISIONS 2026-11-19, 2026-11-22).

    uv run python scripts/records_not_text.py            # печатает нарушения и итог по файлам

Тело запроса, которое экран заполняет набранным текстом там, где есть запись (человек, адрес, письмо, единица, валюта),
— нарушение: поле должно быть ссылкой на запись (`*_id`, `format: uuid`) или выбором из закрытого списка (`enum`).
Проверяются ВСЕ документы `openapi/*.yaml` (Платформа, Кабинет, ERP internal и integration, EDS, CRM)
и все схемы событий `events/**/*.json`: поле в схеме события — тоже место, где текст подменяет запись.
Пара: если в той же схеме рядом есть `<основа>_id` или `<основа>_ref` (`contact_person` + `contact_person_id`),
текстовое поле — подпись к выбранной записи, а не вписанная запись, и нарушением не считается.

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
EVENTS = CONTRACTS / "events"
# Все документы OpenAPI: новое текстовое поле в любом из них проходит ту же проверку, что в Платформе и Кабинете.
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
OPENAPI_FILES = tuple(sorted(p.name for p in OPENAPI.glob("*.yaml")))
EVENT_WHERE = "event"
HTTP_METHODS = ("post", "put", "patch")
MARKS = ("x-free-text", "x-record-snapshot-of", "x-record-ref")


@dataclass(frozen=True)
class Pattern:
    """Один шаблон: имя свойства (регулярное выражение целиком) и что делать вместо текстового поля."""

    names: str
    use: str


# ЕДИНСТВЕННЫЙ список шаблонов. Имя сопоставляется целиком; у каждого — слова для разработчика.
PATTERNS: tuple[Pattern, ...] = (
    # человек (имя или должность), который подписывает, руководит, отвечает или получает: запись сотрудника или контакта
    Pattern(
        r"(person|contact|signatory|signer|director|manager|responsible|recipient)_(name|position)|recipient_attention",
        "выберите человека из справочника сотрудников или контактов компании и передавайте его id; "
        "имя и должность берутся из записи",
    ),
    # человек на другой стороне (клиент, поставщик, партнёр) и любое `*_person`: контакт компании, а не набранное имя
    Pattern(
        r"[a-z0-9]+(_[a-z0-9]+)*_person|person|to_name",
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


_SUFFIXES = ("_name", "_position", "_person", "_attention")


def _has_pair(prop: str, siblings: Any) -> bool:
    """Рядом есть `<имя>_id` или `<имя>_ref`, либо то же для основы (имя без `_name`, `_position` и т. п.)."""
    bases = {prop}
    for suffix in _SUFFIXES:
        if prop.endswith(suffix):
            bases.add(prop[: -len(suffix)])
    return any(f"{base}{tail}" in siblings for base in bases for tail in ("_id", "_ref"))


def _flag(properties: dict[str, Any], prop: str, sub: Any) -> Pattern | None:
    """Шаблон, если свойство — вписанный текст вместо записи; иначе None."""
    if not isinstance(sub, dict) or "$ref" in sub:
        return None
    pattern = _pattern_for(prop)
    if pattern and _is_text(sub) and not _is_record_or_choice(sub) and not _has_pair(prop, properties):
        return pattern
    return None


def scan_file(name: str) -> list[Violation]:
    """Нарушения одного контракта из openapi/."""
    return scan_spec(name, yaml.load((OPENAPI / name).read_text(encoding="utf-8"), Loader=_YAML_LOADER))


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
            pattern = _flag(node["properties"], prop, sub)
            if pattern:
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


def scan_event_schema(name: str, doc: Any) -> list[Violation]:
    """Свойства-строки схемы события: любое место документа, где есть `properties` (включая `$defs`)."""
    found: dict[str, Violation] = {}

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            props = node.get("properties")
            if isinstance(props, dict):
                for prop, sub in props.items():
                    pattern = _flag(props, prop, sub)
                    if pattern:
                        violation = Violation(name, EVENT_WHERE, prop, pattern.use)
                        found[violation.key] = violation
            for value in node.values():
                walk(value)

    walk(doc)
    return sorted(found.values(), key=lambda v: v.key)


def event_files() -> list[str]:
    return sorted(p.relative_to(CONTRACTS).as_posix() for p in EVENTS.rglob("*.json") if "examples" not in p.parts)


def scan() -> list[Violation]:
    found = [v for name in OPENAPI_FILES for v in scan_file(name)]
    for name in event_files():
        found.extend(scan_event_schema(name, json.loads((CONTRACTS / name).read_text(encoding="utf-8"))))
    return found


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

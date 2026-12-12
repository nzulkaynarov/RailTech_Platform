"""Паспорт вызова модели (ADR-0035 п. 1): схема — `packages/contracts/ai/call-passport.schema.json`.

Паспорт лежит в `metadata.passport` тела запроса; шлюз (`infra/ai/litellm/rt_ai_gateway`) проверяет его и по нему пишет
журнал. Здесь — сборка и проверка полноты на стороне клиента: вызов без полного паспорта не уходит, а падает в коде
вызывающего (ошибка разработчика, не поведение для сотрудника). Принадлежность функции системе проверяет шлюз по
закрытому перечню контракта; клиент перечня не копирует, чтобы второй список не разошёлся с первым.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, Literal

System = Literal["crm", "erp", "eds"]
AuthorKind = Literal["employee", "cabinet_user", "external_sender", "system_rule"]
PiiPolicyName = Literal["business", "strict", "not_applicable"]

SYSTEMS: Final = frozenset({"crm", "erp", "eds"})
AUTHOR_KINDS: Final = frozenset({"employee", "cabinet_user", "external_sender", "system_rule"})
RECORD_KINDS: Final = frozenset(
    {
        "import",
        "lead",
        "client",
        "letter",
        "request",
        "quote",
        "calculation",
        "document",
        "catalog_item",
        "kb_document",
        "check",
    }
)
PII_POLICIES: Final = frozenset({"business", "strict", "not_applicable"})


class PassportError(ValueError):
    """Паспорт неполный или неверный — ошибка кода вызывающего."""


@dataclass(frozen=True)
class PromptRef:
    name: str
    version: str


@dataclass(frozen=True)
class Author:
    """Кто запустил вызов: у `system_rule` — имя правила (`rule`), у остальных — идентификатор (`id`)."""

    kind: AuthorKind
    id: str | None = None
    rule: str | None = None


@dataclass(frozen=True)
class RecordRef:
    """Запись, ради которой зовут модель."""

    kind: str
    id: str


@dataclass(frozen=True)
class Passport:
    system: System
    function: str
    model_alias: str
    prompt: PromptRef
    session_id: str
    trace_id: str
    author: Author
    record: RecordRef
    pii_policy: PiiPolicyName

    def __post_init__(self) -> None:
        empty = [
            name
            for name, value in (
                ("function", self.function),
                ("model_alias", self.model_alias),
                ("prompt.name", self.prompt.name),
                ("prompt.version", self.prompt.version),
                ("session_id", self.session_id),
                ("trace_id", self.trace_id),
                ("record.id", self.record.id),
            )
            if not value
        ]
        if self.system not in SYSTEMS:
            empty.append("system")
        if self.pii_policy not in PII_POLICIES:
            empty.append("pii_policy")
        if self.record.kind not in RECORD_KINDS:
            empty.append("record.kind")
        if self.author.kind not in AUTHOR_KINDS:
            empty.append("author.kind")
        elif self.author.kind == "system_rule":
            if not self.author.rule:
                empty.append("author.rule")
        elif not self.author.id:
            empty.append("author.id")
        if empty:
            raise PassportError(f"incomplete call passport: {', '.join(sorted(set(empty)))}")

    def as_metadata(self) -> dict[str, Any]:
        """Значение `metadata.passport` — ровно поля схемы контракта."""
        author: dict[str, str] = {"kind": self.author.kind}
        if self.author.kind == "system_rule":
            author["rule"] = str(self.author.rule)
        else:
            author["id"] = str(self.author.id)
        return {
            "system": self.system,
            "function": self.function,
            "model_alias": self.model_alias,
            "prompt": {"name": self.prompt.name, "version": self.prompt.version},
            "session_id": self.session_id,
            "trace_id": self.trace_id,
            "author": author,
            "record": {"kind": self.record.kind, "id": self.record.id},
            "pii_policy": self.pii_policy,
        }

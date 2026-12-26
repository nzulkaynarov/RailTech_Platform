"""Паспорт вызова модели CRM (ADR-0035 п. 1): кто запустил вызов, ради какой записи, какой промпт.

Сведения, которые знает только вызывающий сервис, он кладёт в `ai_scope(...)`; клиент шлюза
(`integrations/litellm.py`) собирает из них паспорт. Паспорт полон всегда: чего нет в области
вызова, берётся по умолчанию из лида учёта (`llm_usage.lead_scope`) и функции — вызов без
паспорта из CRM уйти не может. Идентификаторы приходят из кода, не от модели (SPEC §1.5).
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Final
from uuid import uuid4

from rt_ai.passport import Author, Passport, PiiPolicyName, PromptRef, RecordRef

from app.integrations.llm_usage import current_lead_id

# Функции, которые запускает сообщение самого клиента: автор — внешний отправитель.
_CLIENT_FUNCTIONS: Final = frozenset({"dialog", "fallback", "kb-search"})
# Промпта нет (эмбеддинги, проверка модели) — имя функции и эта версия.
BUILTIN_VERSION: Final = "builtin"


@dataclass(frozen=True, slots=True)
class AiScope:
    author: Author | None = None
    record: RecordRef | None = None
    prompt: PromptRef | None = None
    pii_policy: PiiPolicyName | None = None
    trace_id: str | None = None


_scope: ContextVar[AiScope | None] = ContextVar("crm_ai_scope", default=None)


@contextmanager
def ai_scope(
    *,
    author: Author | None = None,
    record: RecordRef | None = None,
    prompt: PromptRef | None = None,
    pii_policy: PiiPolicyName | None = None,
) -> Iterator[None]:
    """Вложенная область дополняет внешнюю: не названное здесь остаётся как было."""
    outer = _scope.get() or AiScope(trace_id=uuid4().hex)
    inner = AiScope(
        author=author or outer.author,
        record=record or outer.record,
        prompt=prompt or outer.prompt,
        pii_policy=pii_policy or outer.pii_policy,
        trace_id=outer.trace_id,
    )
    token = _scope.set(inner)
    try:
        yield
    finally:
        _scope.reset(token)


def current_trace_id() -> str | None:
    """Трейс текущей области: под ним шлюз пишет в журнал все вызовы хода, запуска или нажатия."""
    scope = _scope.get()
    return scope.trace_id if scope else None


def employee(user_id: int) -> Author:
    return Author("employee", id=str(user_id))


def build_passport(function: str, alias: str) -> Passport:
    scope = _scope.get() or AiScope()
    lead_id = current_lead_id()
    record = scope.record or (
        RecordRef("lead", str(lead_id)) if lead_id is not None else RecordRef("check", function)
    )
    author = scope.author
    if author is None:
        author = (
            Author("external_sender", id=f"lead-{record.id}")
            if record.kind == "lead" and function in _CLIENT_FUNCTIONS
            else Author("system_rule", rule=function)
        )
    return Passport(
        system="crm",
        function=function,
        model_alias=alias,
        prompt=scope.prompt or PromptRef(function, BUILTIN_VERSION),
        session_id=f"{record.kind}-{record.id}",
        trace_id=scope.trace_id or uuid4().hex,
        author=author,
        record=record,
        pii_policy=scope.pii_policy or "business",
    )

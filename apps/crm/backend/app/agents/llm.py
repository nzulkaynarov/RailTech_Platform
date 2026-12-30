"""Вызов чат-моделей через LiteLLM по алиасам (SPEC §7.1, ADR-0004).

Таймаут 20 с и один ретрай на попытку (общий клиент шлюза `rt-ai`), затем `fallback-model`.
Каждый вызов несёт паспорт (`integrations/ai_scope.py`); generation в журнал пишет шлюз.
"""

import json
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import structlog
from rt_ai.chat import ChatReply

from app.integrations.litellm import Alias, GatewayError, GatewayRefusedError, LlmGateway
from app.integrations.llm_usage import Purpose, UsageEvent, UsageSink

logger = structlog.get_logger(__name__)

FALLBACK: Alias = "fallback-model"


class LlmUnavailableError(Exception):
    """И основная, и запасная модель недоступны."""


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ChatResult:
    text: str
    model: str
    tokens_in: int
    tokens_out: int
    latency_ms: int
    tool_calls: list[ToolCall] = field(default_factory=list)
    used_fallback: bool = False
    cost_usd: float | None = None
    # `length` — ответ оборван лимитом `max_tokens` (JSON structured output не закрыт).
    finish_reason: str | None = None


class ChatCompleter(Protocol):
    async def complete(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        tools: Sequence[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        name: str = "llm",
    ) -> "ChatResult": ...


PURPOSE_BY_ALIAS: dict[str, Purpose] = {
    "dialog-model": "dialog",
    "qualifier-model": "qualifier",
    "judge-model": "judge",
    "fallback-model": "fallback",
}


class ChatModel:
    def __init__(
        self,
        client: LlmGateway,
        alias: Alias,
        max_tokens: int = 1024,
        *,
        usage: UsageSink | None = None,
        purpose: Purpose | None = None,
    ) -> None:
        self._client = client
        self._alias = alias
        self._max_tokens = max_tokens
        self._usage = usage
        self._purpose: Purpose = purpose or PURPOSE_BY_ALIAS.get(alias, "dialog")

    @property
    def alias(self) -> Alias:
        return self._alias

    async def complete(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        tools: Sequence[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        name: str = "llm",
    ) -> ChatResult:
        for alias in (self._alias, FALLBACK):
            try:
                return await self._call(alias, messages, tools, response_format, name)
            except GatewayError as exc:
                # Код и текст ответа провайдера («credit balance is too low», квота) — без них
                # сбой ключей не отличить от сбоя кода; текст короткий, PII маскирует логгер.
                logger.warning(
                    "llm_call_failed",
                    alias=alias,
                    error=type(exc).__name__,
                    status=exc.status_code,
                    detail=_provider_message(exc.message),
                )
                if isinstance(exc, GatewayRefusedError):
                    break  # резервная модель получила бы тот же отказ
        raise LlmUnavailableError(self._alias)

    async def _call(
        self,
        alias: Alias,
        messages: Sequence[dict[str, Any]],
        tools: Sequence[dict[str, Any]] | None,
        response_format: dict[str, Any] | None,
        name: str,
    ) -> ChatResult:
        started = time.monotonic()
        # Запись вызова модели в журнал ИИ — у шлюза (ADR-0035): дубль здесь не пишем,
        # а шлюз не отключает вызов целиком (`no-log` убрал бы и учёт расхода).
        reply = await self._client.chat(
            alias,
            messages,
            purpose=self._purpose,
            max_tokens=self._max_tokens,
            step=name,
            tools=tools,
            response_format=response_format,
        )
        result = _to_result(reply, alias, started, used_fallback=alias == FALLBACK)
        if self._usage is not None:
            await self._usage.record(
                UsageEvent(
                    purpose=self._purpose,
                    alias=alias,
                    model=result.model,
                    input_tokens=result.tokens_in,
                    output_tokens=result.tokens_out,
                    cost_usd=result.cost_usd,
                )
            )
        return result


def _to_result(
    reply: ChatReply, alias: Alias, started: float, *, used_fallback: bool
) -> ChatResult:
    cost = reply.usage.cost_usd
    return ChatResult(
        text=reply.text.strip(),
        model=reply.model or alias,
        tokens_in=reply.usage.input_tokens,
        tokens_out=reply.usage.output_tokens,
        latency_ms=int((time.monotonic() - started) * 1000),
        tool_calls=[
            ToolCall(id=c.id, name=c.name, arguments=_parse_args(c.arguments))
            for c in reply.tool_calls
        ],
        used_fallback=used_fallback,
        cost_usd=float(cost) if cost is not None else None,
        finish_reason=reply.finish_reason,
    )


def _parse_args(raw: str | None) -> dict[str, Any]:
    try:
        parsed = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _provider_message(text: str) -> str:
    """Самое вложенное сообщение провайдера из обёрток LiteLLM («credit balance is too low»)."""
    marker = text.rfind("message")
    return (text[marker:] if marker >= 0 else text)[:200]

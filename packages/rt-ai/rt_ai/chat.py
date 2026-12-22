"""Диалоговые вызовы и эмбеддинги через шлюз ИИ (ADR-0035 п. 3): то, чего нет в структурном `call_json`.

Бот, квалификатор и база знаний шлют переписку из нескольких сообщений, инструменты и пакеты текстов на эмбеддинг.
Паспорт вызова обязателен и уходит в `metadata.passport`; политика паспорта применяется до модели (у чата — обратимые
токены `[вид-N]`, значения возвращаются в тексте ответа и аргументах инструментов; у эмбеддингов восстанавливать нечего,
маска необратимая). Повторы — по правилам OpenAI-совместимого клиента, которым эти вызовы делались раньше: предел
времени на **каждую** попытку, повтор на сбое соединения, таймауте, 408, 409, 429 и 5xx, пауза из `retry-after`.
Ошибка — результат с видом и текстом, исключений наружу нет (кроме `PassportError` при сборке паспорта).
"""

from __future__ import annotations

import asyncio
import json
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal

import httpx

from rt_ai.client import CHAT_PATH, CallTokens, GatewayConfig, Usage, _usage, literal_tokens, restore_loose
from rt_ai.masking import TokenMap, mask_for_model, mask_for_model_reversible
from rt_ai.passport import Passport

EMBEDDINGS_PATH: Final = "/v1/embeddings"
MAX_RETRY_AFTER_S: Final = 60.0
MAX_BACKOFF_S: Final = 8.0

ErrorKind = Literal["", "status", "timeout", "connection", "bad_response"]


@dataclass(frozen=True)
class ToolCallReply:
    id: str
    name: str
    arguments: str  # JSON-строка, как её вернула модель


@dataclass
class Failure:
    """Почему ответа нет: вид, код HTTP (если был) и текст шлюза для журнала системы."""

    kind: ErrorKind = ""
    http_status: int | None = None
    message: str = ""


@dataclass
class ChatReply:
    failure: Failure | None = None
    text: str = ""
    model: str | None = None
    finish_reason: str | None = None
    tool_calls: list[ToolCallReply] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)


@dataclass
class EmbeddingReply:
    failure: Failure | None = None
    vectors: list[list[float]] = field(default_factory=list)
    model: str | None = None
    usage: Usage = field(default_factory=Usage)


def _texts(messages: Sequence[Mapping[str, Any]]) -> list[str]:
    out: list[str] = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            out.append(content)
        elif isinstance(content, list):
            out.extend(p["text"] for p in content if isinstance(p, Mapping) and isinstance(p.get("text"), str))
        for call in message.get("tool_calls") or []:
            arguments = (call.get("function") or {}).get("arguments")
            if isinstance(arguments, str):
                out.append(arguments)
    return out


def mask_messages(messages: Sequence[Mapping[str, Any]], passport: Passport, tokens: TokenMap) -> list[dict[str, Any]]:
    """Все сообщения вызова по политике паспорта (как обработчик шлюза); вход не меняется."""
    policy = passport.pii_policy
    if policy == "not_applicable":
        return [dict(m) for m in messages]

    def hide(text: str) -> str:
        return mask_for_model_reversible(text, policy, tokens)

    def part(value: Any) -> Any:
        if isinstance(value, Mapping) and isinstance(value.get("text"), str):
            return {**value, "text": hide(value["text"])}
        return value

    def call(value: Mapping[str, Any]) -> dict[str, Any]:
        function = dict(value.get("function") or {})
        if isinstance(function.get("arguments"), str):
            function["arguments"] = hide(function["arguments"])
        return {**value, "function": function}

    out: list[dict[str, Any]] = []
    for message in messages:
        masked = dict(message)
        content = masked.get("content")
        if isinstance(content, str):
            masked["content"] = hide(content)
        elif isinstance(content, list):
            masked["content"] = [part(p) for p in content]
        if masked.get("tool_calls"):
            masked["tool_calls"] = [call(c) for c in masked["tool_calls"]]
        out.append(masked)
    return out


def _error_message(response: httpx.Response) -> str:
    """Тот же вид, что давал SDK: «Error code: N - {тело}» — по тексту домены узнают ключ и квоту провайдера."""
    try:
        body: Any = response.json()
    except ValueError:
        body = response.text.strip()
    return f"Error code: {response.status_code} - {body}" if body else f"Error code: {response.status_code}"


def _retry_after(response: httpx.Response) -> float | None:
    for header, scale in (("retry-after-ms", 0.001), ("retry-after", 1.0)):
        try:
            seconds = float(response.headers[header]) * scale
        except (KeyError, ValueError):
            continue
        if 0 < seconds <= MAX_RETRY_AFTER_S:
            return seconds
    return None


def _should_retry(response: httpx.Response) -> bool:
    asked = response.headers.get("x-should-retry")
    if asked in ("true", "false"):
        return bool(asked == "true")
    return response.status_code in (408, 409, 429) or response.status_code >= 500


class ChatGateway:
    """Один пул соединений на клиента; `close()` — при остановке процесса. `transport` — для тестов."""

    def __init__(self, config: GatewayConfig, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.config = config
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self.config.base_url.rstrip("/"),
                headers={"Authorization": f"Bearer {self.config.api_key}"},
                timeout=self.config.timeout_s,
                transport=self._transport,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _post(self, path: str, body: Mapping[str, Any]) -> tuple[httpx.Response | None, Failure | None]:
        attempts = self.config.retries + 1
        for attempt in range(attempts):
            last = attempt == attempts - 1
            pause = min(self.config.retry_backoff_s * 2**attempt, MAX_BACKOFF_S)
            pause *= 1 - 0.25 * random.random()  # noqa: S311 — разброс пауз, не криптография
            try:
                response = await self._http().post(path, json=dict(body))
            except httpx.TimeoutException:
                failure = Failure("timeout", message="Request timed out.")
            except httpx.HTTPError:
                failure = Failure("connection", message="Connection error.")
            else:
                if response.status_code < 400:
                    return response, None
                failure = Failure("status", response.status_code, _error_message(response))
                if not _should_retry(response):
                    return response, failure
                pause = _retry_after(response) or pause
            if last:
                break
            await asyncio.sleep(pause)
        return None, failure

    async def chat(
        self,
        passport: Passport,
        messages: Sequence[Mapping[str, Any]],
        *,
        max_tokens: int,
        tools: Sequence[Mapping[str, Any]] | None = None,
        response_format: Mapping[str, Any] | None = None,
        metadata: Mapping[str, Any] | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> ChatReply:
        """`metadata` — поля журнала сверх паспорта (метки расхода, шаг графа); `extra` — параметры прокси."""
        tokens = CallTokens(literal_tokens([{"text": t} for t in _texts(messages)]))
        body: dict[str, Any] = {
            "model": passport.model_alias,
            "messages": mask_messages(messages, passport, tokens),
            "max_tokens": max_tokens,
            "metadata": {**(metadata or {}), "passport": passport.as_metadata()},
            **(extra or {}),
        }
        if tools:
            body["tools"] = list(tools)
        if response_format:
            body["response_format"] = dict(response_format)
        response, failure = await self._post(CHAT_PATH, body)
        if failure is not None or response is None:
            return ChatReply(failure=failure)
        try:
            return _chat_reply(response, tokens)
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            return ChatReply(failure=Failure("bad_response", response.status_code, "Invalid response from gateway."))

    async def embeddings(
        self,
        passport: Passport,
        inputs: Sequence[str],
        *,
        dimensions: int | None = None,
        metadata: Mapping[str, Any] | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> EmbeddingReply:
        policy = passport.pii_policy
        texts = [t if policy == "not_applicable" else mask_for_model(t, policy) for t in inputs]
        body: dict[str, Any] = {
            "model": passport.model_alias,
            "input": texts,
            **({"dimensions": dimensions} if dimensions is not None else {}),
            "metadata": {**(metadata or {}), "passport": passport.as_metadata()},
            **(extra or {}),
        }
        response, failure = await self._post(EMBEDDINGS_PATH, body)
        if failure is not None or response is None:
            return EmbeddingReply(failure=failure)
        try:
            payload = response.json()
            ordered = sorted(payload["data"], key=lambda item: int(item["index"]))
            vectors = [[float(x) for x in item["embedding"]] for item in ordered]
            return EmbeddingReply(vectors=vectors, model=payload.get("model"), usage=_usage(response, payload))
        except (ValueError, KeyError, TypeError, AttributeError):
            return EmbeddingReply(
                failure=Failure("bad_response", response.status_code, "Invalid response from gateway.")
            )


def _chat_reply(response: httpx.Response, tokens: Mapping[str, str]) -> ChatReply:
    payload = json.loads(response.content)
    choice = payload["choices"][0]
    message = choice.get("message") or {}
    calls = [
        ToolCallReply(
            id=str(c["id"]),
            name=str(c["function"]["name"]),
            arguments=restore_loose(c["function"].get("arguments") or "", tokens),
        )
        for c in message.get("tool_calls") or []
    ]
    return ChatReply(
        text=restore_loose(message.get("content") or "", tokens),
        model=payload.get("model"),
        finish_reason=choice.get("finish_reason"),
        tool_calls=calls,
        usage=_usage(response, payload),
    )

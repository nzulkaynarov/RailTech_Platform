"""Клиент шлюза ИИ (ADR-0035 п. 3): один на все домены, синхронный и асинхронный.

Зовёт LiteLLM Proxy (`POST {base_url}/v1/chat/completions`) своим виртуальным ключом системы по **алиасу** модели из
паспорта — SDK провайдеров и имён моделей в коде нет. Паспорт вызова уходит в `metadata.passport` тела запроса: именно
там его читает обработчик шлюза (`infra/ai/litellm/rt_ai_gateway/handler.py`), из паспорта он собирает трейс, сессию,
метки и автора журнала. Что клиент делает сам: применяет политику защиты данных до модели (обратимые токены `[вид-N]`,
значения возвращаются в ответе локально), при необходимости повторяет вызов (сбой соединения и 502/503/504; таймаут
чтения не повторяется) и держит **общий предел времени** `timeout_s` на все попытки вместе, разбирает ответ, расход и
отказ шлюза.
Промпты, схемы ответа и решения остаются в доменах («код решает, модель предлагает»).

Ошибка — результат со статусом (`error`, `refusal`, `invalid`, `budget`), исключений наружу нет; исключение — только
неполный паспорт (`PassportError`): это ошибка кода вызывающего, а не состояние сети.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import httpx

from rt_ai.masking import TokenMap, mask_for_model_reversible
from rt_ai.passport import Passport

CHAT_PATH: Final = "/v1/chat/completions"
COST_HEADER: Final = "x-litellm-response-cost"
RETRY_STATUSES: Final = frozenset({502, 503, 504})


@dataclass(frozen=True)
class GatewayConfig:
    base_url: str
    api_key: str
    timeout_s: float = 60.0  # общий предел на вызов: все попытки вместе, включая паузы между ними
    retries: int = (
        1  # повторов после первой попытки; повтор — только в остаток `timeout_s` (вызов потребителя ждёт его)
    )
    retry_backoff_s: float = 0.5


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Decimal | None = None


@dataclass
class Result:
    status: str  # ok | error | refusal | invalid | budget
    data: dict[str, Any] | None = None
    error_code: str = ""
    usage: Usage = field(default_factory=Usage)


# Число без неоднозначности (`0*` и `[1-9]\d*|0` не делят нули): на «[A-000…» без «]» разбор линейный.
_LOOSE_TOKEN = re.compile(r"\[\s*([A-Za-z]+)\s*[-_]\s*0*([1-9]\d*|0)\s*\]")


def _norm(match: re.Match[str]) -> str:
    return f"[{match.group(1).lower()}-{int(match.group(2))}]"


class CallTokens(TokenMap):
    """Токены одного вызова. Метки, которые уже стояли в исходном тексте, не выдаются заново: литерал не подменяется."""

    def __init__(self, reserved: frozenset[str] = frozenset()) -> None:
        super().__init__()
        self._reserved = reserved

    def hide(self, kind: str, value: str) -> str:
        known = self._by_value.get((kind, value))
        if known is not None:
            return known
        while True:
            self._counters[kind] = self._counters.get(kind, 0) + 1
            token = f"[{kind}-{self._counters[kind]}]"
            if token not in self._reserved:
                break
        self._by_value[(kind, value)] = token
        self[token] = value
        return token


def literal_tokens(content: str | Sequence[Mapping[str, Any]]) -> frozenset[str]:
    """Метки вида `[вид-N]`, уже написанные в исходном тексте (в любом написании)."""
    texts = [content] if isinstance(content, str) else [p["text"] for p in content if isinstance(p.get("text"), str)]
    return frozenset(_norm(m) for text in texts for m in _LOOSE_TOKEN.finditer(text))


def restore_loose(text: str, tokens: Mapping[str, str]) -> str:
    """Токены вызова — обратно в значения; терпимо к искажениям модели: регистр, `_` вместо `-`, нули, пробелы."""
    if not tokens:
        return text
    return _LOOSE_TOKEN.sub(lambda m: tokens.get(_norm(m), m.group(0)), text)


def _mask_part(part: Any, policy: str, tokens: TokenMap) -> Any:
    if isinstance(part, str):
        return mask_for_model_reversible(part, policy, tokens)  # type: ignore[arg-type]
    if isinstance(part, Mapping) and part.get("type") == "text" and isinstance(part.get("text"), str):
        return {**part, "text": mask_for_model_reversible(part["text"], policy, tokens)}  # type: ignore[arg-type]
    return part  # файл и картинка (data:-URL) не текст: их маска — на шлюзе и в журнале


def mask_user_content(
    content: str | Sequence[Mapping[str, Any]], passport: Passport, tokens: TokenMap
) -> str | list[Any]:
    """Текст пользователя по политике паспорта; `not_applicable` — без маски (в модель не идут данные людей)."""
    if passport.pii_policy == "not_applicable":
        return content if isinstance(content, str) else [dict(p) for p in content]
    if isinstance(content, str):
        return str(_mask_part(content, passport.pii_policy, tokens))
    return [_mask_part(part, passport.pii_policy, tokens) for part in content]


def build_body(
    passport: Passport,
    *,
    system: str,
    user_content: str | Sequence[Mapping[str, Any]],
    schema: Mapping[str, Any],
    max_tokens: int,
    tokens: TokenMap,
) -> dict[str, Any]:
    return {
        "model": passport.model_alias,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": mask_user_content(user_content, passport, tokens)},
        ],
        "max_tokens": max_tokens,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": passport.prompt.name, "schema": dict(schema), "strict": True},
        },
        "metadata": {"passport": passport.as_metadata()},
    }


def _usage(response: httpx.Response, payload: Mapping[str, Any]) -> Usage:
    raw = payload.get("usage") or {}
    header = response.headers.get(COST_HEADER)
    try:
        cost = Decimal(header) if header else None
    except InvalidOperation:
        cost = None
    return Usage(int(raw.get("prompt_tokens") or 0), int(raw.get("completion_tokens") or 0), cost)


def _strip_fences(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.split("\n", 1)[1] if "\n" in stripped else ""
        stripped = stripped.rsplit("```", 1)[0]
    return stripped.strip()


def _restore_value(value: Any, tokens: Mapping[str, str]) -> Any:
    if isinstance(value, str):
        return restore_loose(value, tokens)
    if isinstance(value, list):
        return [_restore_value(v, tokens) for v in value]
    if isinstance(value, dict):
        return {k: _restore_value(v, tokens) for k, v in value.items()}
    return value


def interpret(
    response: httpx.Response, tokens: Mapping[str, str] | None = None, keep_masked: frozenset[str] = frozenset()
) -> Result:
    """Ответ шлюза → результат; токены маски в строках ответа заменяются исходными значениями. Без исключений.

    `keep_masked` — поля верхнего уровня, где метки не раскрываются (по смыслу в них нет персональных данных).
    """
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        return Result("error", error_code="bad_response")
    usage = _usage(response, payload)
    error = payload.get("error")
    if response.status_code >= 400:
        kind = str(error.get("type") or "") if isinstance(error, dict) else ""
        status = "budget" if kind.lower() == "budget_exceeded" else "error"
        return Result(status, error_code=f"http_{response.status_code}", usage=usage)
    try:
        choice = payload["choices"][0]
        message = choice.get("message") or {}
    except (KeyError, IndexError, TypeError, AttributeError):
        return Result("invalid", error_code="no_choice", usage=usage)
    if message.get("refusal") or choice.get("finish_reason") == "content_filter":
        return Result("refusal", usage=usage)
    try:
        data = json.loads(_strip_fences(message.get("content") or ""))
    except (json.JSONDecodeError, TypeError):
        return Result("invalid", error_code="not_json", usage=usage)
    if not isinstance(data, dict):
        return Result("invalid", error_code="not_object", usage=usage)
    if tokens:
        data = {k: v if k in keep_masked else _restore_value(v, tokens) for k, v in data.items()}
    return Result("ok", data=data, usage=usage)


class GatewayClient:
    """Клиент шлюза одной системы. Транспорты — для тестов (`httpx.MockTransport`); в работе не задаются."""

    def __init__(
        self,
        config: GatewayConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sync_transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.config = config
        self._transport = transport
        self._sync_transport = sync_transport

    @property
    def url(self) -> str:
        return f"{self.config.base_url.rstrip('/')}{CHAT_PATH}"

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.config.api_key}"}

    def _prepare(
        self,
        passport: Passport,
        system: str,
        user_content: str | Sequence[Mapping[str, Any]],
        schema: Mapping[str, Any],
        max_tokens: int,
    ) -> tuple[dict[str, Any], TokenMap]:
        tokens = CallTokens(literal_tokens(user_content))
        return build_body(
            passport, system=system, user_content=user_content, schema=schema, max_tokens=max_tokens, tokens=tokens
        ), tokens

    async def call_json(
        self,
        passport: Passport,
        *,
        system: str,
        user_content: str | Sequence[Mapping[str, Any]],
        schema: Mapping[str, Any],
        max_tokens: int,
        keep_masked: frozenset[str] = frozenset(),
    ) -> Result:
        """Один структурный вызов (`response_format: json_schema`). Сеть недоступна — `error`, исключений нет.

        Все попытки и паузы между ними укладываются в `config.timeout_s`: повтор делается только в остаток времени.
        """
        body, tokens = self._prepare(passport, system, user_content, schema, max_tokens)
        deadline = time.monotonic() + self.config.timeout_s
        attempts = self.config.retries + 1
        held: httpx.Response | None = None  # последний ответ 5xx: если на повтор нет времени — он и есть итог
        for attempt in range(attempts):
            left = deadline - time.monotonic()
            if left <= 0:
                break
            last = attempt == attempts - 1
            try:
                async with httpx.AsyncClient(transport=self._transport, timeout=left) as client:
                    response = await client.post(self.url, json=body, headers=self.headers)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                pass
            except httpx.HTTPError:
                return Result("error", error_code="unavailable")  # ответ мог начаться — повтор удвоил бы расход
            else:
                if response.status_code not in RETRY_STATUSES or last:
                    return interpret(response, tokens, keep_masked)
                held = response
            pause = self.config.retry_backoff_s * (attempt + 1)
            if last or deadline - time.monotonic() <= pause:
                break
            await asyncio.sleep(pause)
        return interpret(held, tokens, keep_masked) if held is not None else Result("error", error_code="unavailable")

    def call_json_sync(
        self,
        passport: Passport,
        *,
        system: str,
        user_content: str | Sequence[Mapping[str, Any]],
        schema: Mapping[str, Any],
        max_tokens: int,
        keep_masked: frozenset[str] = frozenset(),
    ) -> Result:
        """То же для синхронного кода (задачи, команды)."""
        body, tokens = self._prepare(passport, system, user_content, schema, max_tokens)
        deadline = time.monotonic() + self.config.timeout_s
        attempts = self.config.retries + 1
        held: httpx.Response | None = None  # последний ответ 5xx: если на повтор нет времени — он и есть итог
        for attempt in range(attempts):
            left = deadline - time.monotonic()
            if left <= 0:
                break
            last = attempt == attempts - 1
            try:
                with httpx.Client(transport=self._sync_transport, timeout=left) as client:
                    response = client.post(self.url, json=body, headers=self.headers)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                pass
            except httpx.HTTPError:
                return Result("error", error_code="unavailable")
            else:
                if response.status_code not in RETRY_STATUSES or last:
                    return interpret(response, tokens, keep_masked)
                held = response
            pause = self.config.retry_backoff_s * (attempt + 1)
            if last or deadline - time.monotonic() <= pause:
                break
            time.sleep(pause)
        return interpret(held, tokens, keep_masked) if held is not None else Result("error", error_code="unavailable")

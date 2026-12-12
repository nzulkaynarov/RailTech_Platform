"""Клиент шлюза ИИ (ADR-0035 п. 3): один на все домены, синхронный и асинхронный.

Зовёт LiteLLM Proxy (`POST {base_url}/v1/chat/completions`) своим виртуальным ключом системы по **алиасу** модели из
паспорта — SDK провайдеров и имён моделей в коде нет. Паспорт вызова уходит в `metadata.passport` тела запроса: именно
там его читает обработчик шлюза (`infra/ai/litellm/rt_ai_gateway/handler.py`), из паспорта он собирает трейс, сессию,
метки и автора журнала. Что клиент делает сам: применяет политику защиты данных до модели (обратимые токены `[вид-N]`,
значения возвращаются в ответе локально), ретраит сбой соединения и 502/503/504, разбирает ответ, расход и отказ шлюза.
Промпты, схемы ответа и решения остаются в доменах («код решает, модель предлагает»).

Ошибка — результат со статусом (`error`, `refusal`, `invalid`, `budget`), исключений наружу нет; исключение — только
неполный паспорт (`PassportError`): это ошибка кода вызывающего, а не состояние сети.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import httpx

from rt_ai.masking import TokenMap, mask_for_model_reversible, restore
from rt_ai.passport import Passport

CHAT_PATH: Final = "/v1/chat/completions"
COST_HEADER: Final = "x-litellm-response-cost"
RETRY_STATUSES: Final = frozenset({502, 503, 504})


@dataclass(frozen=True)
class GatewayConfig:
    base_url: str
    api_key: str
    timeout_s: float = 60.0
    retries: int = 1  # повторов после первой попытки; ретраится только то, что точно не дошло до модели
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
        return restore(value, tokens)
    if isinstance(value, list):
        return [_restore_value(v, tokens) for v in value]
    if isinstance(value, dict):
        return {k: _restore_value(v, tokens) for k, v in value.items()}
    return value


def interpret(response: httpx.Response, tokens: Mapping[str, str] | None = None) -> Result:
    """Ответ шлюза → результат; токены маски в строках ответа заменяются исходными значениями. Без исключений."""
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
    return Result("ok", data=_restore_value(data, tokens) if tokens else data, usage=usage)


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
        tokens = TokenMap()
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
    ) -> Result:
        """Один структурный вызов (`response_format: json_schema`). Сеть недоступна — `error`, исключений нет."""
        body, tokens = self._prepare(passport, system, user_content, schema, max_tokens)
        attempts = self.config.retries + 1
        async with httpx.AsyncClient(transport=self._transport, timeout=self.config.timeout_s) as client:
            for attempt in range(attempts):
                last = attempt == attempts - 1
                try:
                    response = await client.post(self.url, json=body, headers=self.headers)
                except (httpx.ConnectError, httpx.ConnectTimeout):
                    if last:
                        return Result("error", error_code="unavailable")
                except httpx.HTTPError:
                    return Result("error", error_code="unavailable")  # ответ мог начаться — повтор удвоил бы расход
                else:
                    if response.status_code not in RETRY_STATUSES or last:
                        return interpret(response, tokens)
                await asyncio.sleep(self.config.retry_backoff_s * (attempt + 1))
        return Result("error", error_code="unavailable")  # pragma: no cover

    def call_json_sync(
        self,
        passport: Passport,
        *,
        system: str,
        user_content: str | Sequence[Mapping[str, Any]],
        schema: Mapping[str, Any],
        max_tokens: int,
    ) -> Result:
        """То же для синхронного кода (задачи, команды)."""
        body, tokens = self._prepare(passport, system, user_content, schema, max_tokens)
        attempts = self.config.retries + 1
        with httpx.Client(transport=self._sync_transport, timeout=self.config.timeout_s) as client:
            for attempt in range(attempts):
                last = attempt == attempts - 1
                try:
                    response = client.post(self.url, json=body, headers=self.headers)
                except (httpx.ConnectError, httpx.ConnectTimeout):
                    if last:
                        return Result("error", error_code="unavailable")
                except httpx.HTTPError:
                    return Result("error", error_code="unavailable")
                else:
                    if response.status_code not in RETRY_STATUSES or last:
                        return interpret(response, tokens)
                time.sleep(self.config.retry_backoff_s * (attempt + 1))
        return Result("error", error_code="unavailable")  # pragma: no cover

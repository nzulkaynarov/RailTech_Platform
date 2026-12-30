"""LiteLLM Proxy — единственный шлюз к моделям (SPEC §1.6, ADR-0004, ADR-0035).

Код обращается только к алиасам (`dialog-model`, `qualifier-model`, `judge-model`,
`embed-model`, `fallback-model`); конкретные модели — в `infra/litellm.config.yaml`.
Сам вызов, паспорт, маску персональных данных и повторы делает общий пакет `packages/rt-ai`;
здесь — ключ CRM, таймаут, метки расхода и отказ шлюза в виде исключения.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

import httpx
from pydantic import AnyHttpUrl
from rt_ai.chat import ChatGateway, ChatReply, EmbeddingReply, Failure
from rt_ai.client import GatewayConfig

from app.config import Settings
from app.domain.embedding_profile import ACTIVE_PROFILE, EmbeddingProfile, l2_normalize
from app.integrations.ai_scope import build_passport
from app.integrations.llm_usage import (
    FEATURE_BY_PURPOSE,
    Purpose,
    UsageEvent,
    UsageSink,
    gateway_body,
)

Alias = Literal["dialog-model", "qualifier-model", "judge-model", "fallback-model"]
EMBED_ALIAS: Final = "embed-model"
EMBED_BATCH: Final = 64
RETRIES: Final = 1


class GatewayError(Exception):
    """Шлюз не дал ответа; `message` — его текст для журнала и подсказки администратору."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class GatewayStatusError(GatewayError):
    """Шлюз ответил отказом (ключ, квота, бюджет, паспорт)."""


class GatewayRefusedError(GatewayStatusError):
    """Отказ по паспорту вызова окончательный: ни резервная модель, ни повтор задачи не помогут."""


class GatewayConnectionError(GatewayError):
    """До шлюза не достучались по сети."""


class GatewayTimeoutError(GatewayConnectionError):
    """Ответа не дождались за `llm_timeout_s`."""


_ERRORS: Final[dict[str, type[GatewayError]]] = {
    "status": GatewayStatusError,
    "connection": GatewayConnectionError,
    "timeout": GatewayTimeoutError,
}


def gateway_error(failure: Failure) -> GatewayError:
    error = _ERRORS.get(failure.kind, GatewayError)
    if failure.passport_refused:
        error = GatewayRefusedError
    return error(failure.message, failure.http_status)


async def ping(client: httpx.AsyncClient, base_url: AnyHttpUrl) -> None:
    """Liveness прокси. Доступность конкретных моделей здесь не проверяется."""
    response = await client.get(f"{str(base_url).rstrip('/')}/health/liveliness")
    response.raise_for_status()


@dataclass(frozen=True, slots=True)
class Usage:
    model: str
    tokens_in: int
    tokens_out: int


class LlmGateway:
    """Вызовы моделей CRM: каждый — с паспортом (`ai_scope`) и метками расхода."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        timeout_s: float,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        config = GatewayConfig(base_url, api_key, timeout_s=timeout_s, retries=RETRIES)
        self._gateway = ChatGateway(config, transport=transport)

    async def chat(
        self,
        alias: str,
        messages: Sequence[Mapping[str, Any]],
        *,
        purpose: Purpose,
        max_tokens: int,
        step: str,
        tools: Sequence[Mapping[str, Any]] | None = None,
        response_format: Mapping[str, Any] | None = None,
        **proxy: Any,
    ) -> ChatReply:
        """`step` — шаг для журнала; `proxy` — параметры прокси (`disable_fallbacks`)."""
        reply = await self._gateway.chat(
            build_passport(FEATURE_BY_PURPOSE[purpose], alias),
            messages,
            max_tokens=max_tokens,
            tools=tools,
            response_format=response_format,
            metadata=_metadata(purpose, alias, step),
            extra=proxy,
        )
        if reply.failure is not None:
            raise gateway_error(reply.failure)
        return reply

    async def embed(
        self, inputs: Sequence[str], *, purpose: Purpose, dimensions: int | None = None
    ) -> EmbeddingReply:
        reply = await self._gateway.embeddings(
            build_passport(FEATURE_BY_PURPOSE[purpose], EMBED_ALIAS),
            inputs,
            dimensions=dimensions,
            metadata=_metadata(purpose, EMBED_ALIAS, "embed"),
        )
        if reply.failure is not None:
            raise gateway_error(reply.failure)
        return reply

    async def close(self) -> None:
        await self._gateway.close()


def _metadata(purpose: Purpose, alias: str, step: str) -> dict[str, Any]:
    """Метки расхода и шаг; сессию, пользователя и трейс журнала шлюз берёт из паспорта."""
    return {**gateway_body(purpose, alias)["metadata"], "step": step}


def make_client(settings: Settings, timeout_s: float | None = None) -> LlmGateway:
    return LlmGateway(
        str(settings.litellm_base_url),
        settings.litellm_api_key.get_secret_value() or "unset",
        timeout_s or settings.llm_timeout_s,
    )


class Embedder:
    """Embeddings через `embed-model` с префиксами задачи и L2-нормализацией (ADR-0004)."""

    def __init__(
        self,
        client: LlmGateway,
        profile: EmbeddingProfile = ACTIVE_PROFILE,
        usage: UsageSink | None = None,
    ) -> None:
        self._client = client
        self._profile = profile
        self._usage = usage

    @property
    def dimensions(self) -> int:
        return self._profile.dimensions

    async def embed_query(self, text: str) -> list[float]:
        (vector,) = await self._embed([self._profile.format_query(text)], "embed_query")
        return vector

    async def embed_documents(self, texts: Sequence[tuple[str, str | None]]) -> list[list[float]]:
        """`texts` — пары (текст чанка, заголовок документа)."""
        formatted = [self._profile.format_document(text, title) for text, title in texts]
        vectors: list[list[float]] = []
        for start in range(0, len(formatted), EMBED_BATCH):
            batch = formatted[start : start + EMBED_BATCH]
            vectors.extend(await self._embed(batch, "embed_ingest"))
        return vectors

    async def _embed(self, inputs: list[str], purpose: Purpose) -> list[list[float]]:
        reply = await self._client.embed(
            inputs, purpose=purpose, dimensions=self._profile.dimensions
        )
        if self._usage is not None:
            await self._usage.record(
                UsageEvent(
                    purpose=purpose,
                    alias=EMBED_ALIAS,
                    model=reply.model,
                    input_tokens=reply.usage.input_tokens,
                    output_tokens=0,
                    cost_usd=_cost(reply.usage.cost_usd),
                )
            )
        vectors = [l2_normalize(vector) for vector in reply.vectors]
        if len(vectors) != len(inputs) or any(len(v) != self._profile.dimensions for v in vectors):
            raise ValueError("embedding dimension mismatch with the active profile")
        return vectors


def _cost(value: Any) -> float | None:
    return float(value) if value is not None else None

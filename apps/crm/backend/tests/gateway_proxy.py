"""Подставной LiteLLM Proxy для тестов: настоящий клиент CRM, подменена только сеть."""

import json
from collections.abc import Callable
from typing import Any

import httpx

from app.integrations.litellm import LlmGateway

Answer = Callable[[str, dict[str, Any]], httpx.Response]
DIMENSIONS = 1536


def chat_answer(text: str = "ok", *, model: str = "served", **message: Any) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": model,
            "choices": [{"message": {"content": text, **message}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        },
        headers={"x-litellm-response-cost": "0.0012"},
    )


def refusal(status: int = 422, detail: str = "passport_incomplete") -> httpx.Response:
    """Отказ шлюза: паспорт, бюджет, ключ."""
    return httpx.Response(status, json={"error": {"message": detail}}, headers={"retry-after": "0"})


class Proxy:
    """Запоминает запросы; отвечает `answer(путь, тело)`, по умолчанию — «ok» и эмбеддинги."""

    def __init__(self, answer: Answer | None = None) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []
        self.answer = answer

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.sent.append((request.url.path, body))
        if self.answer is not None:
            return self.answer(request.url.path, body)
        if request.url.path.endswith("/embeddings"):
            data = [
                {"index": i, "embedding": [1.0] * DIMENSIONS} for i in range(len(body["input"]))
            ]
            return httpx.Response(200, json={"model": "embed", "data": data})
        return chat_answer()

    def client(self) -> LlmGateway:
        return LlmGateway(
            "http://litellm.test", "sk-test", 5, transport=httpx.MockTransport(self.handle)
        )

    @property
    def bodies(self) -> list[dict[str, Any]]:
        return [body for _, body in self.sent]

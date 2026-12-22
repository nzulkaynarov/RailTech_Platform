"""Клиент и обработчик шлюза маскируют по очереди: каждый получает назад своё значение, чужое — никогда (ADR-0035)."""

import json
import random
import sys
import types
from pathlib import Path
from typing import Any

import httpx
import pytest

from rt_ai.chat import ChatGateway
from rt_ai.client import GatewayClient, GatewayConfig
from rt_ai.passport import Author, Passport, PromptRef, RecordRef

sys.path.append(str(Path(__file__).resolve().parents[3] / "infra" / "ai" / "litellm"))

from rt_ai_gateway.handler import RtAiHandler

CONFIG = GatewayConfig("http://gw:4000", "sk-test", timeout_s=5, retries=0)
JOINED = [
    "AA1234567AB7654321",
    "39625788672944 3 2857 6388 5455 2",
    "директора: 3 1234 5678 9012 3 4 2345 6789 0123 4",
]
ATOMS = [
    "AA1234567",
    "AB7654321",
    "31234567890123",
    "39625788672944",
    "3 1234 5678 9012 3",
    "4 2345 6789 0123 4",
    "3 2857 6388 5455 2",
    "4111111111111111",
    "4111 1111 1111 1111",
    "+998901234567",
    "a@b.uz",
    "д.р. 12.03.1985",
    "1990 г.р.",
    "[passport-1]",
    "[pinfl-1]",
    "[card-1]",
    "[number-1]",
    "директор",
    " ",
    "",
    ", ",
    "-",
]


def passport(policy: str) -> Passport:
    return Passport(
        system="crm",
        function="dialog",
        model_alias="dialog-model",
        prompt=PromptRef("dialog", "1"),
        session_id="s",
        trace_id="t",
        author=Author("external_sender", id="lead-1"),
        record=RecordRef("lead", "1"),
        pii_policy=policy,  # type: ignore[arg-type]
    )


class Gateway:
    """Обработчик шлюза вокруг модели-эха: отвечает тем, что увидела (текст — пользователя, аргументы — того же)."""

    def __init__(self) -> None:
        self.handler = RtAiHandler({})
        self.seen: list[str] = []
        self.calls = 0

    async def serve(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        data = json.loads(request.content) | {"litellm_call_id": f"call-{self.calls}"}
        data = await self.handler.async_pre_call_hook(None, None, data, "acompletion")
        content = data["messages"][-1]["content"]
        self.seen.append(content)
        message: dict[str, Any] = {"content": content}
        if "response_format" in data:
            message["content"] = json.dumps({"v": content}, ensure_ascii=False)
        else:
            arguments = json.dumps({"v": content}, ensure_ascii=False)
            message["tool_calls"] = [{"id": "1", "function": {"name": "f", "arguments": arguments}}]
        response = await self.handler.async_post_call_success_hook(
            data, None, types.SimpleNamespace(choices=[{"message": message}])
        )
        return httpx.Response(200, json={"choices": response.choices})


async def chat_round(text: str, policy: str, gateway: Gateway) -> tuple[str, str]:
    client = ChatGateway(CONFIG, transport=httpx.MockTransport(gateway.serve))
    reply = await client.chat(passport(policy), [{"role": "user", "content": text}], max_tokens=5)
    await client.close()
    return reply.text, json.loads(reply.tool_calls[0].arguments)["v"]


@pytest.mark.parametrize("policy", ["business", "strict"])
@pytest.mark.parametrize("text", JOINED)
async def test_joined_values_come_back_each_as_itself(text: str, policy: str) -> None:
    gateway = Gateway()
    answer, argument = await chat_round(text, policy, gateway)
    assert answer == text
    assert argument == text
    for value in ("1234567", "7654321", "39625788672944", "5678 9012", "6789 0123", "6388 5455"):
        assert value not in gateway.seen[0]


@pytest.mark.parametrize("policy", ["business", "strict"])
async def test_random_joins_never_return_a_wrong_value(policy: str) -> None:
    rnd = random.Random(20261222)  # noqa: S311 — воспроизводимый перебор, не криптография
    gateway = Gateway()
    client = ChatGateway(CONFIG, transport=httpx.MockTransport(gateway.serve))
    structured = GatewayClient(CONFIG, transport=httpx.MockTransport(gateway.serve))
    wrong: list[str] = []
    for _ in range(3000):
        text = "".join(rnd.choice(ATOMS) for _ in range(rnd.randint(2, 6))) or "x"
        history = [{"role": "tool", "content": rnd.choice(ATOMS)}, {"role": "user", "content": text}]
        reply = await client.chat(passport(policy), history, max_tokens=5)
        argument = json.loads(reply.tool_calls[0].arguments)["v"]
        result = await structured.call_json(
            passport(policy), system=rnd.choice(ATOMS), user_content=text, schema={}, max_tokens=5
        )
        if not (reply.text == argument == text and result.data == {"v": text}):
            wrong.append(text)
    await client.close()
    assert wrong == []

"""promptfoo ходит в шлюз клиентом CRM: у каждого вызова оценки полный паспорт (AI-REJECT-1).

Шлюз в `reject` отвечает вызову без паспорта 422: провайдеры `openai:` здесь не годятся.
"""

import json
from pathlib import Path
from typing import Any

import httpx
import jsonschema  # type: ignore[import-untyped]
import pytest
import yaml

from promptfoo import provider
from tests.gateway_proxy import chat_answer, refusal

ROOT = Path(__file__).parents[6]
SCHEMA = json.loads(
    (ROOT / "packages/contracts/ai/call-passport.schema.json").read_text(encoding="utf-8")
)
CONFIG = yaml.safe_load(
    (ROOT / "apps/crm/backend/promptfoo/promptfooconfig.yaml").read_text(encoding="utf-8")
)
PROVIDERS = [*CONFIG["providers"], CONFIG["defaultTest"]["options"]["provider"]]


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LITELLM_API_KEY", "sk-test")
    monkeypatch.setenv("PROMPTFOO_LITELLM_URL", "http://litellm.test/v1")


def proxy(monkeypatch: pytest.MonkeyPatch, answer: httpx.Response) -> list[httpx.Request]:
    sent: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return answer

    monkeypatch.setattr(provider, "TRANSPORT", httpx.MockTransport(handle))
    return sent


@pytest.mark.parametrize("entry", PROVIDERS, ids=lambda p: p["config"]["alias"])
async def test_every_evaluation_call_carries_a_full_passport(
    entry: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert entry["id"] == "file://provider.py", "провайдер мимо клиента CRM ходит без паспорта"
    sent = proxy(monkeypatch, chat_answer("ответ"))
    prompt = json.dumps([{"role": "system", "content": "s"}, {"role": "user", "content": "u"}])

    result = await provider.call_api(prompt, {"config": entry["config"]})

    (request,) = sent
    assert str(request.url) == "http://litellm.test/v1/chat/completions"
    body = json.loads(request.content)
    passport = body["metadata"]["passport"]
    jsonschema.Draft202012Validator(SCHEMA).validate(passport)
    assert (passport["system"], passport["function"]) == ("crm", "test")
    assert passport["model_alias"] == body["model"] == entry["config"]["alias"]
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert result == {
        "output": "ответ",
        "tokenUsage": {"prompt": 10, "completion": 5, "total": 15},
        "cost": 0.0012,
    }


async def test_plain_prompt_and_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = proxy(monkeypatch, refusal(422))

    result = await provider.call_api("просто текст", {"config": {"alias": "judge-model"}})

    assert json.loads(sent[0].content)["messages"] == [{"role": "user", "content": "просто текст"}]
    assert len(sent) == 1
    assert "passport_incomplete" in result["error"]

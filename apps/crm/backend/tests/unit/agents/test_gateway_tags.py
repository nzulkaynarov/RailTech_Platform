"""Каждый вызов модели из CRM несёт теги журнала расходов LiteLLM (M3-CRM-09).

`system=crm`, `feature=<функция>`, `model=<алиас>` в `metadata.tags` тела запроса — по ним строится
экран «Расходы» (`domain/ai_spend`). Единственный путь к шлюзу — `integrations/litellm.LlmGateway`
(обход ловит счётчик `ai-clients` в `scripts/ratchets`), теги и паспорт ставит он.
"""

from typing import Any, cast, get_args

import httpx
import pytest

from app.agents.llm import ChatModel
from app.integrations.litellm import EMBED_ALIAS, Embedder
from app.integrations.llm_usage import FEATURE_BY_PURPOSE, Purpose, gateway_body
from app.services import models_status
from tests.gateway_proxy import Proxy, chat_answer


def tags(feature: str, alias: str) -> list[str]:
    return ["system=crm", f"feature={feature}", f"model={alias}"]


def sent_tags(proxy: Proxy) -> list[list[str]]:
    return [body["metadata"]["tags"] for body in proxy.bodies]


@pytest.mark.parametrize(
    ("alias", "purpose", "feature"),
    [
        ("dialog-model", None, "dialog"),
        ("qualifier-model", None, "qualifier"),
        ("judge-model", None, "judge"),
        ("dialog-model", "assist_draft", "assist-draft"),
        ("fallback-model", "assist_improve", "assist-improve"),
    ],
)
async def test_chat_call_carries_tags(alias: str, purpose: Purpose | None, feature: str) -> None:
    proxy = Proxy()
    model = ChatModel(proxy.client(), cast(Any, alias), purpose=purpose)
    await model.complete([{"role": "user", "content": "hi"}])
    assert sent_tags(proxy) == [tags(feature, alias)]


async def test_fallback_retry_keeps_feature_and_tags_served_alias() -> None:
    def answer(_path: str, body: dict[str, Any]) -> httpx.Response:
        if body["model"] == "dialog-model":
            return httpx.Response(400, json={"error": "bad"})
        return chat_answer()

    proxy = Proxy(answer)
    await ChatModel(proxy.client(), "dialog-model").complete([])
    assert sent_tags(proxy) == [
        tags("dialog", "dialog-model"),
        tags("dialog", "fallback-model"),
    ]


@pytest.mark.parametrize(("call", "feature"), [("query", "kb-search"), ("documents", "kb-ingest")])
async def test_embedding_call_carries_tags(call: str, feature: str) -> None:
    proxy = Proxy()
    embedder = Embedder(proxy.client())
    if call == "query":
        await embedder.embed_query("где счёт")
    else:
        await embedder.embed_documents([("текст", "заголовок")])
    assert sent_tags(proxy) == [tags(feature, EMBED_ALIAS)]


@pytest.mark.parametrize("alias", ["dialog-model", "embed-model"])
async def test_probe_carries_tags(alias: str) -> None:
    proxy = Proxy()
    await models_status.ping(proxy.client(), alias, None)
    assert sent_tags(proxy) == [tags("probe", alias)]


def test_every_purpose_has_a_feature() -> None:
    assert set(FEATURE_BY_PURPOSE) == set(get_args(Purpose))
    assert gateway_body("dialog", "dialog-model", disable_fallbacks=True) == {
        "metadata": {"tags": tags("dialog", "dialog-model")},
        "disable_fallbacks": True,
    }

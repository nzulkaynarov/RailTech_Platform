"""ChatModel: стоимость из заголовка LiteLLM и откат на fallback-model."""

from typing import Any

import httpx
import pytest

from app.agents.llm import ChatModel, LlmUnavailableError
from app.integrations.llm_usage import UsageEvent, current_lead_id, lead_scope
from tests.gateway_proxy import Proxy, chat_answer


def proxy(failing: set[str], cost: bool = True) -> Proxy:
    def answer(_path: str, body: dict[str, Any]) -> httpx.Response:
        alias = body["model"]
        if alias in failing:
            raise httpx.ConnectError("down")
        response = chat_answer("ok", model=f"{alias}-served")
        if not cost:
            del response.headers["x-litellm-response-cost"]
        return response

    return Proxy(answer)


async def test_cost_is_read_from_litellm_header() -> None:
    model = ChatModel(proxy(set()).client(), "dialog-model")
    result = await model.complete([{"role": "user", "content": "hi"}])
    assert result.cost_usd == pytest.approx(0.0012)
    assert (result.text, result.used_fallback) == ("ok", False)


async def test_falls_back_when_primary_fails() -> None:
    gateway = proxy({"dialog-model"}, cost=False)
    result = await ChatModel(gateway.client(), "dialog-model").complete([])
    # один повтор на сбое соединения, затем запасная модель
    assert [b["model"] for b in gateway.bodies] == ["dialog-model"] * 2 + ["fallback-model"]
    assert result.used_fallback
    assert result.cost_usd is None


async def test_raises_when_both_fail() -> None:
    client = proxy({"dialog-model", "fallback-model"}).client()
    with pytest.raises(LlmUnavailableError):
        await ChatModel(client, "dialog-model").complete([])


class Sink:
    def __init__(self) -> None:
        self.events: list[UsageEvent] = []

    async def record(self, event: UsageEvent) -> None:
        self.events.append(event)


async def test_every_call_is_recorded_with_purpose_and_lead() -> None:
    sink = Sink()
    client = proxy({"dialog-model"}).client()
    model = ChatModel(client, "dialog-model", usage=sink)
    with lead_scope(42):
        assert current_lead_id() == 42
        await model.complete([])
    (event,) = sink.events
    assert (event.purpose, event.alias) == ("dialog", "fallback-model")
    assert event.model == "fallback-model-served"
    assert (event.input_tokens, event.output_tokens) == (10, 5)
    assert event.cost_usd == pytest.approx(0.0012)
    assert current_lead_id() is None


@pytest.mark.parametrize(
    ("alias", "purpose"),
    [
        ("dialog-model", "dialog"),
        ("qualifier-model", "qualifier"),
        ("judge-model", "judge"),
        ("fallback-model", "fallback"),
    ],
)
async def test_purpose_follows_alias(alias: Any, purpose: str) -> None:
    sink = Sink()
    await ChatModel(proxy(set()).client(), alias, usage=sink).complete([])
    assert sink.events[0].purpose == purpose


async def test_finish_reason_and_max_tokens_are_passed_through() -> None:
    """Оборванный лимитом ответ виден вызывающему (квалификатор не парсит обрезанный JSON)."""

    def truncated(_path: str, _body: dict[str, Any]) -> httpx.Response:
        payload = {"message": {"content": '{"intent": "pri'}, "finish_reason": "length"}
        return httpx.Response(200, json={"model": "served", "choices": [payload]})

    gateway = Proxy(truncated)
    model = ChatModel(gateway.client(), "qualifier-model", max_tokens=4096)
    result = await model.complete([{"role": "user", "content": "hi"}])
    assert result.finish_reason == "length"
    assert gateway.bodies[0]["max_tokens"] == 4096


async def test_model_call_writes_no_generation_of_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    """Запись вызова модели — у шлюза (ADR-0035, ИИ-1): CRM не пишет вторую; иначе шлюзу пришлось бы
    отключать вызов целиком (`no-log`), а с ним выпадает учёт расхода и дневной предел."""
    from app.integrations import langfuse

    opened: list[dict[str, Any]] = []

    class Recorder:
        def get_current_trace_id(self) -> None:
            return None

        def start_as_current_observation(self, **kwargs: Any) -> Any:
            opened.append(kwargs)
            raise AssertionError("CRM opened a Langfuse observation for a model call")

    monkeypatch.setattr(langfuse, "client", lambda: Recorder())
    result = await ChatModel(proxy(set()).client(), "dialog-model").complete([])
    assert result.text == "ok"
    assert opened == []

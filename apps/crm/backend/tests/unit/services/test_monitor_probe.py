"""Часовая проверка моделей монитором: каждый платный запрос — в учёт `llm_usage` (purpose
`probe`), провайдер сверх лимита BudgetGuard не проверяется (отложено из PR #21)."""

from typing import Any

import httpx

from app.domain.budget import Route
from app.integrations.llm_usage import UsageEvent
from app.services import models_status
from tests.gateway_proxy import Proxy, chat_answer


def llm(errors: dict[str, httpx.Response | Exception] | None = None) -> Proxy:
    """Шлюз, отвечающий по алиасу отказом или сетевым сбоем; остальным — ответ с ценой."""

    def answer(_path: str, body: dict[str, Any]) -> httpx.Response:
        error = (errors or {}).get(body["model"])
        if isinstance(error, Exception):
            raise error
        if error is not None:
            return error
        response = chat_answer(model="served")
        response.headers["x-litellm-response-cost"] = "0.00002"
        return response

    return Proxy(answer)


class Sink:
    def __init__(self) -> None:
        self.events: list[UsageEvent] = []

    async def record(self, event: UsageEvent) -> None:
        self.events.append(event)


class Guard:
    def __init__(self, over: set[str] | None = None) -> None:
        self.over = over or set()

    async def route(self, alias: str, *, allows_fallback: bool) -> Route:
        assert allows_fallback is False  # проверка идёт мимо резерва — резерв не подменяет
        return Route.UNAVAILABLE if alias in self.over else Route.PRIMARY


def _status_error(code: int, text: str) -> httpx.Response:
    return httpx.Response(code, json={"error": text}, headers={"retry-after": "0"})


ALIASES = ("dialog-model", "fallback-model")


async def test_every_probe_call_is_recorded_as_probe() -> None:
    proxy, sink = llm(), Sink()
    result = await models_status.monitor_probe(proxy.client(), ALIASES, sink, Guard())
    assert result == {"dialog-model": None, "fallback-model": None}
    assert [(e.purpose, e.alias, e.cost_usd) for e in sink.events] == [
        ("probe", "dialog-model", 0.00002),
        ("probe", "fallback-model", 0.00002),
    ]
    assert all(c["max_tokens"] == 1 for c in proxy.bodies)
    # Без резерва LiteLLM (иначе сбой Claude скрыт ответом Gemini) и с тегами журнала расходов.
    assert [(c["metadata"]["tags"], c["disable_fallbacks"]) for c in proxy.bodies] == [
        (["system=crm", "feature=probe", f"model={alias}"], True) for alias in ALIASES
    ]


async def test_provider_over_limit_is_not_probed() -> None:
    proxy, sink = llm(), Sink()
    guard = Guard(over={"dialog-model"})
    result = await models_status.monitor_probe(proxy.client(), ALIASES, sink, guard)
    assert [c["model"] for c in proxy.bodies] == ["fallback-model"]
    assert "dialog-model" not in result  # состояние алерта не меняем — неизвестно
    assert [e.alias for e in sink.events] == ["fallback-model"]


async def test_provider_problem_reported_network_error_skipped() -> None:
    proxy = llm(
        {
            "dialog-model": _status_error(400, "Your credit balance is too low"),
            "fallback-model": httpx.ConnectError("down"),
        }
    )
    sink = Sink()
    result = await models_status.monitor_probe(proxy.client(), ALIASES, sink, Guard())
    assert result["dialog-model"]  # «нет кредитов» — алерт
    assert "fallback-model" not in result
    assert sink.events == []  # ошибка LiteLLM не тарифицируется — строки учёта нет

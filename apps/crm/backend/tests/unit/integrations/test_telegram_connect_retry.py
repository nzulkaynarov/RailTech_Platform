"""Повтор отправки в Telegram только до установки соединения (TG-CONNECT-RETRY)."""

from typing import Any

import httpx
import pytest
import respx
import structlog
from aiogram.exceptions import TelegramNetworkError
from aiohttp import (
    ClientConnectionError,
    ClientConnectorError,
    ConnectionTimeoutError,
    ServerDisconnectedError,
)
from aiohttp.client_proto import ResponseHandler  # noqa: F401

from app.integrations import external_probes as probes
from app.integrations.telegram import ConnectRetrySession, make_bot

TOKEN = "123456:fake-test-token"  # фиктивный


class _Resp:
    status = 200

    async def __aenter__(self) -> "_Resp":
        return self

    async def __aexit__(self, *a: object) -> None:
        return None

    async def text(self) -> str:
        chat = '{"id": 1, "type": "private"}'
        return '{"ok": true, "result": {"message_id": 1, "date": 0, "chat": ' + chat + "}}"


class _FakeSession:
    def __init__(self, errors: list[BaseException]) -> None:
        self.errors = errors
        self.posts = 0
        self.timeouts: list[Any] = []

    def post(self, url: str, data: Any, timeout: Any) -> _Resp:
        self.posts += 1
        self.timeouts.append(timeout)
        if self.errors:
            raise self.errors.pop(0)
        return _Resp()


def _connect_error() -> ClientConnectorError:
    key = type("K", (), {"ssl": None, "host": "h", "port": 443})()
    return ClientConnectorError(key, OSError("refused"))


def _bot(errors: list[BaseException]) -> tuple[Any, _FakeSession]:
    bot = make_bot(None, TOKEN)
    assert isinstance(bot.session, ConnectRetrySession)
    fake = _FakeSession(errors)

    async def create_session() -> _FakeSession:
        return fake

    bot.session.create_session = create_session  # type: ignore[method-assign,assignment]
    return bot, fake


async def _send(bot: Any, timeout: int = 10) -> Any:  # noqa: ASYNC109
    return await bot.send_message(1, "x", request_timeout=timeout)


async def test_two_connect_failures_then_success() -> None:
    bot, fake = _bot([_connect_error(), ConnectionTimeoutError("connect")])
    with structlog.testing.capture_logs() as logs:
        msg = await _send(bot)
    assert msg.message_id == 1
    assert fake.posts == 3
    retries = [e for e in logs if e["event"] == "telegram_connect_retry"]
    assert [(e["attempt"], e["error"]) for e in retries] == [
        (1, "ClientConnectorError"),
        (2, "ConnectionTimeoutError"),
    ]
    assert TOKEN not in str(logs)
    assert fake.timeouts[0].sock_connect == 3.0


async def test_three_connect_failures_raise_network_error() -> None:
    bot, fake = _bot([_connect_error(), _connect_error(), _connect_error()])
    with pytest.raises(TelegramNetworkError):
        await _send(bot)
    assert fake.posts == 3


@pytest.mark.parametrize(
    "error",
    [ServerDisconnectedError(), TimeoutError(), ClientConnectionError("reset")],
)
async def test_failure_after_send_is_not_retried(error: BaseException) -> None:
    bot, fake = _bot([error])
    with pytest.raises(TelegramNetworkError):
        await _send(bot)
    assert fake.posts == 1


async def test_small_caller_budget_is_respected() -> None:
    bot, fake = _bot([_connect_error(), _connect_error(), _connect_error()])
    with pytest.raises(TelegramNetworkError):
        await _send(bot, timeout=4)
    assert all(t.total <= 4 for t in fake.timeouts)


@respx.mock
async def test_probe_survives_one_connect_failure() -> None:
    url = f"https://api.telegram.org/bot{TOKEN}"
    respx.get(f"{url}/getMe").mock(
        side_effect=[
            httpx.ConnectTimeout("t"),
            httpx.Response(200, json={"ok": True, "result": {"username": "b"}}),
        ]
    )
    respx.get(f"{url}/getWebhookInfo").mock(
        return_value=httpx.Response(200, json={"ok": True, "result": {}})
    )
    async with httpx.AsyncClient() as client:
        p = await probes.telegram(client, TOKEN)
    assert p.error is None
    assert p.username == "b"


@respx.mock
async def test_probe_does_not_retry_read_timeout() -> None:
    route = respx.get(f"https://api.telegram.org/bot{TOKEN}/getMe").mock(
        side_effect=httpx.ReadTimeout("r")
    )
    async with httpx.AsyncClient() as client:
        p = await probes.telegram(client, TOKEN)
    assert p.error == "timeout"
    assert route.call_count == 1


@respx.mock
async def test_probe_gives_up_after_three_connects() -> None:
    route = respx.get(f"https://api.telegram.org/bot{TOKEN}/getMe").mock(
        side_effect=httpx.ConnectTimeout("t")
    )
    async with httpx.AsyncClient() as client:
        p = await probes.telegram(client, TOKEN)
    assert p.error == "timeout"
    assert route.call_count == 3

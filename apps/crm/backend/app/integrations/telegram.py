"""Telegram Bot API вне диалога: проверка токена (`getMe`) и выбор действующего токена.

Порядок выбора токена (аудит 2026-10-12 §3): секрет в БД («Подключения»), иначе
`TELEGRAM_BOT_TOKEN` из `.env`. Значение токена не логируется.
"""

import time
from dataclasses import dataclass
from typing import Any, Literal, Protocol, cast

import structlog
from aiogram import Bot
from aiogram.client.bot import Bot as _Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramNetworkError,
    TelegramNotFound,
    TelegramUnauthorizedError,
)
from aiogram.methods import TelegramMethod
from aiogram.utils.token import TokenValidationError
from aiohttp import ClientConnectorError, ClientTimeout, ConnectionTimeoutError

from app.config import Settings
from app.security.secrets_store import TELEGRAM_BOT_TOKEN, SecretsStore

logger = structlog.get_logger(__name__)

TokenSource = Literal["db", "env", "none"]


class InvalidBotTokenError(Exception):
    """Telegram не принял токен (формат или `getMe` → 401/404)."""


class TelegramUnavailableError(Exception):
    """Telegram не ответил (сеть, 5xx) — токен не проверен."""


@dataclass(frozen=True, slots=True)
class BotIdentity:
    id: int
    username: str


class TelegramProbe(Protocol):
    async def get_me(self, token: str) -> BotIdentity: ...


CONNECT_ATTEMPTS = 3
CONNECT_TIMEOUT_S = 3.0
DEFAULT_TOTAL_S = 60.0  # как в aiogram: запрос без своего `request_timeout`

# Соединение с Telegram не установлено, запрос на сервер не уходил — повтор не дублирует сообщение:
# `ClientConnectorError` (отказ, сброс на connect, DNS, TLS-рукопожатие — подклассы) и
# `ConnectionTimeoutError` (`sock_connect`). Чтение, обрыв после отправки, 5xx — не здесь.
NOT_CONNECTED_ERRORS: tuple[type[BaseException], ...] = (
    ClientConnectorError,
    ConnectionTimeoutError,
)


class ConnectRetrySession(AiohttpSession):
    """Сессия aiogram: до 3 попыток, только пока соединение не установлено.

    Бюджет всех попыток — `request_timeout` вызывающего (иначе 60 с aiogram): повтор не удлиняет
    запрос. Отдельный короткий таймаут connect (3 с) отсекает «зависший» SYN. Исчерпание попыток —
    тот же `TelegramNetworkError`, что и раньше.
    """

    async def make_request(
        self,
        bot: _Bot,
        method: TelegramMethod[Any],
        timeout: int | None = None,  # noqa: ASYNC109 — сигнатура aiogram
    ) -> Any:
        budget = float(self.timeout if timeout is None else timeout) or DEFAULT_TOTAL_S
        deadline = time.monotonic() + budget
        attempt = 1
        while True:
            remaining = max(deadline - time.monotonic(), 0.1)
            attempt_timeout = ClientTimeout(
                total=remaining, sock_connect=min(CONNECT_TIMEOUT_S, remaining)
            )
            try:
                return await super().make_request(bot, method, cast(int, attempt_timeout))
            except TelegramNetworkError as exc:
                cause = exc.__cause__
                if (
                    not isinstance(cause, NOT_CONNECTED_ERRORS)
                    or attempt >= CONNECT_ATTEMPTS
                    or deadline - time.monotonic() <= 0.2
                ):
                    raise
                logger.warning(
                    "telegram_connect_retry",
                    attempt=attempt,
                    max_attempts=CONNECT_ATTEMPTS,
                    error=type(cause).__name__,
                )
                attempt += 1


def make_bot(
    config: Settings | None, token: str, *, default: DefaultBotProperties | None = None
) -> Bot:
    """`Bot` с адресом Bot API из `TELEGRAM_API_BASE_URL` (пусто — официальный сервер).

    Единая точка создания: сессия с повтором только до установки соединения.
    """
    base = config.telegram_api_base_url.strip() if config is not None else ""
    api = TelegramAPIServer.from_base(base) if base else None
    session = ConnectRetrySession(api=api) if api else ConnectRetrySession()
    return Bot(token, session=session, default=default)


class AiogramProbe:
    """`getMe` отдельным клиентом: токен проверяется до сохранения и до перезапуска бота."""

    def __init__(self, config: Settings | None = None) -> None:
        self._config = config

    async def get_me(self, token: str) -> BotIdentity:
        try:
            bot = make_bot(self._config, token)
        except TokenValidationError as exc:
            raise InvalidBotTokenError("malformed token") from exc
        try:
            me = await bot.get_me()
        except (TelegramUnauthorizedError, TelegramNotFound) as exc:
            raise InvalidBotTokenError(type(exc).__name__) from exc
        except TelegramAPIError as exc:
            raise TelegramUnavailableError(type(exc).__name__) from exc
        finally:
            await bot.session.close()
        return BotIdentity(id=me.id, username=me.username or "")


async def resolve_token(store: SecretsStore, config: Settings) -> tuple[str, TokenSource]:
    """Действующий токен и откуда он; сбой БД → токен из env (бот не должен падать)."""
    if store.enabled:
        try:
            stored = await store.get(TELEGRAM_BOT_TOKEN)
        except Exception:
            logger.warning("bot_token_db_unavailable", exc_info=True)
            stored = None
        if stored:
            return stored, "db"
    env = config.telegram_bot_token.get_secret_value()
    return (env, "env") if env else ("", "none")

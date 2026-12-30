"""Клиент бэкенда (CRM, ERP или EDS): таймаут 3 с (у CRM — 5 с, настройка), X-Request-Id из запроса.

Вызовы идут от имени сотрудника (его токен), сервисных токенов у BFF нет (ADR-0011): токен
передаётся в каждый вызов, клиент общий на всех сотрудников и ничего о них не помнит — в том числе
cookie: ответы CRM и ERP ставят refresh-cookie, но cookie-jar клиента их не хранит (иначе токен
одного сотрудника ушёл бы в запросы другого). BFF читает `Set-Cookie` сам и держит токен в сессии.
"""

from http.cookiejar import CookieJar
from http.cookies import CookieError, SimpleCookie
from typing import Any, Literal

import httpx

from app.request_id import HEADER, request_id_var

TIMEOUT_SECONDS = 3.0
# Проба внешнего сервиса через CRM («Проверить связь», сопряжение, тестовое письмо, проба модели)
# идёт дольше обычного вызова: у самой CRM таймаут пробы до 10 с (SMTP) плюс запас на очередь.
PROBE_TIMEOUT_SECONDS = 30.0
# CRM: вход (хеш пароля) под нагрузкой не укладывался в 3 с; `PLATFORM_CRM_TIMEOUT_SECONDS`.
CRM_TIMEOUT_SECONDS = 5.0
# Создание первого администратора: хеш пароля и вход под нагрузкой дольше 5 с (гейт W15: CRM создала
# администратора, а BFF уже не ждал). Как у остальных долгих операций (проба — 30 с).
SETUP_TIMEOUT_SECONDS = 30.0

# An idle connection is dropped here well before the service drops it: uvicorn closes after 5 s and
# the httpx default is the same 5 s. With equal times a request could go out on a connection that is
# being closed and come back as «service unavailable» although the service is fine.
IDLE_CONNECTION_SECONDS = 2.0
# The pool sizes are the httpx defaults; `httpx.Limits` without them would lift both ceilings.
POOL_LIMITS = httpx.Limits(
    max_connections=100,
    max_keepalive_connections=20,
    keepalive_expiry=IDLE_CONNECTION_SECONDS,
)

Backend = Literal["crm", "erp", "eds"]


class _NoStoreJar(CookieJar):
    """Cookie-jar, который ничего не запоминает."""

    def extract_cookies(self, response: Any, request: Any) -> None:
        return None


class BackendUnavailableError(Exception):
    """Бэкенд не ответил (сеть, таймаут) или ответил 5xx: для сотрудника это «недоступен»."""

    def __init__(self, source: Backend, reason: str, *, status: int | None = None) -> None:
        super().__init__(f"{source}: {reason}")
        self.source = source
        self.reason = reason
        self.status = status


async def _forward_request_id(request: httpx.Request) -> None:
    request_id = request_id_var.get()
    if request_id:
        request.headers[HEADER] = request_id


def _is_app_error(response: httpx.Response) -> bool:
    """502 — ответ самой CRM (тело `{code, ...}`), а не прокси (у прокси HTML или пусто)."""
    try:
        body = response.json()
    except ValueError:
        return False
    return isinstance(body, dict) and isinstance(body.get("code"), str)


def cookie_value(response: httpx.Response, name: str) -> str | None:
    """Значение cookie `name` из `Set-Cookie`; удаление cookie (пусто, Max-Age=0) — `None`."""
    for header in response.headers.get_list("set-cookie"):
        jar: SimpleCookie = SimpleCookie()
        try:
            jar.load(header)
        except CookieError:
            continue
        morsel = jar.get(name)
        if morsel is None:
            continue
        if not morsel.value or morsel["max-age"] == "0":
            return None
        return morsel.value
    return None


class BackendClient:
    def __init__(
        self,
        name: Backend,
        base_url: str,
        health_path: str,
        *,
        timeout: float = TIMEOUT_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.name = name
        self.health_path = health_path
        self.http = httpx.AsyncClient(
            base_url=base_url,
            timeout=httpx.Timeout(timeout),
            limits=POOL_LIMITS,
            event_hooks={"request": [_forward_request_id]},
            transport=transport,
        )
        self.http.cookies.jar = _NoStoreJar()

    async def is_healthy(self) -> bool:
        """Бэкенд жив, если его health отвечает 200 за таймаут; любая ошибка — «не жив»."""
        try:
            response = await self.http.get(self.health_path)
        except httpx.HTTPError:
            return False
        return response.status_code == httpx.codes.OK

    async def health_info(self) -> tuple[bool, str | None]:
        """Жив ли бэкенд и его версия, если health её сообщает (W-REL).

        Версия — поле `version` ответа health (как у EDS); нет — None.
        """
        try:
            response = await self.http.get(self.health_path)
        except httpx.HTTPError:
            return False, None
        version: str | None = None
        try:
            body = response.json()
        except ValueError:
            body = None
        if isinstance(body, dict) and isinstance(body.get("version"), str):
            version = body["version"][:64] or None
        return response.status_code == httpx.codes.OK, version

    async def send(
        self,
        method: str,
        path: str,
        *,
        access: str | None = None,
        cookies: dict[str, str] | None = None,
        json: Any = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        probe: bool = False,
        content: bytes | None = None,
        stream: bool = False,
        wait_seconds: float | None = None,
    ) -> httpx.Response:
        """Вызов бэкенда от имени сотрудника. 2xx и 4xx возвращаются как есть (решает вызывающий),
        сеть, таймаут и 5xx — `BackendUnavailableError`. `content` — готовое тело (загрузка файла
        `multipart/form-data` целиком, с `Content-Type` в `headers`).

        `probe` — проба внешнего сервиса через бэкенд: таймаут `PROBE_TIMEOUT_SECONDS`, а 502 CRM
        («сервис за мной не ответил: ERP, SMTP, Telegram») с JSON-телом приложения идёт как
        есть — причина в теле, это результат проверки, а не сбой бэкенда. 502 прокси (HTML,
        пустое тело) и сетевой сбой остаются `BackendUnavailableError`.

        `stream` — ответ не читается целиком: вызывающий обязан закрыть его (`aclose`), тело отдаёт
        `aiter_bytes` (выгрузка CSV потоком, W13-A5); таймаут — как у пробы (CRM собирает выборку до
        первого байта)."""
        headers = dict(headers or {})
        if access:
            headers["Authorization"] = f"Bearer {access}"
        if cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
        try:
            request = self.http.build_request(
                method,
                path,
                headers=headers,
                json=json,
                params=params,
                content=content,
                timeout=httpx.Timeout(wait_seconds)
                if wait_seconds is not None
                else httpx.Timeout(PROBE_TIMEOUT_SECONDS)
                if probe or stream
                else httpx.USE_CLIENT_DEFAULT,
            )
            response = await self.http.send(request, stream=stream)
        except httpx.HTTPError as exc:
            raise BackendUnavailableError(self.name, type(exc).__name__) from exc
        if stream:
            if response.status_code >= 500:
                await response.aclose()
                raise BackendUnavailableError(
                    self.name, f"HTTP {response.status_code}", status=response.status_code
                )
            return response
        if probe and response.status_code == httpx.codes.BAD_GATEWAY and _is_app_error(response):
            return response
        if response.status_code >= 500:
            raise BackendUnavailableError(
                self.name, f"HTTP {response.status_code}", status=response.status_code
            )
        return response

    async def aclose(self) -> None:
        await self.http.aclose()

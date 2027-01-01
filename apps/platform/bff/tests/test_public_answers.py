"""SRV-LIMITS-1: публичный маршрут без сессии не вызывает бэкенд на каждый запрос.

Название и логотип для экрана входа живут в памяти BFF; одновременные запросы делят один вызов.
"""

import asyncio
from collections import Counter
from collections.abc import Iterator

import httpx
import pytest
import respx
from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

from app.deps import get_authed, get_redis
from tests.consts import CRM_URL, ERP_URL
from tests.fakes import Clock, FakeRedis

LOGO_URL = "/api/portal/v1/operator/logo?v=a1b2c3"
WEBP = b"RIFFwebp"

# Все GET-маршруты без сессии: каждый проверяется тридцатью запросами.
PUBLIC_READS = {
    "/api/v1/health": "/api/v1/health",
    "/api/v1/setup/state": "/api/v1/setup/state",
    "/api/v1/setup/logo": "/api/v1/setup/logo",
    "/api/v1/calendar/{name}": "/api/v1/calendar/unknown.ics",
}
# Изменяющие маршруты без сессии: у каждого своя защита BFF (лимит попыток или подпись).
PUBLIC_WRITES = {
    "/api/v1/auth/login",
    "/api/v1/auth/login/second-factor",
    "/api/v1/auth/login/enroll/setup",
    "/api/v1/auth/login/enroll",
    "/api/v1/auth/forgot-password",
    "/api/v1/auth/reset-password",
    "/api/v1/setup/admin",
    "/bus/v1/events",
}


@pytest.fixture
def timer(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock(1000.0)
    monkeypatch.setattr("app.kept.monotonic", clock)
    return clock


@pytest.fixture
def upstream(app: FastAPI) -> Iterator[respx.MockRouter]:
    redis = FakeRedis(Clock())
    app.dependency_overrides[get_redis] = lambda: redis
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{CRM_URL}/health", name="crm_health").respond(200)
        router.get(f"{ERP_URL}/health/", name="erp_health").respond(200)
        router.get(f"{CRM_URL}/api/v1/setup/state", name="state").respond(
            200, json={"needs_setup": False, "company_name": "Demo Company"}
        )
        router.get(f"{ERP_URL}/api/portal/v1/operator", name="operator").respond(
            200, json={"name": "Demo Company", "bot_username": None, "logo_url": LOGO_URL}
        )
        router.get(f"{ERP_URL}{LOGO_URL}", name="logo").respond(
            200, content=WEBP, headers={"content-type": "image/webp"}
        )
        yield router


def _calls(upstream: respx.MockRouter) -> Counter[str]:
    return Counter(f"{call.request.method} {call.request.url}" for call in upstream.calls)


def _depends_on_session(dependant: Dependant) -> bool:
    return dependant.call is get_authed or any(map(_depends_on_session, dependant.dependencies))


def _routes(routes: list, prefix: str = "") -> Iterator[tuple[str, APIRoute]]:  # type: ignore[type-arg]
    for route in routes:
        if isinstance(route, APIRoute):
            yield prefix + route.path, route
        else:
            included = getattr(route, "original_router", None)
            if included is not None:
                inner = getattr(route.include_context, "prefix", "")
                yield from _routes(included.routes, prefix + inner)


def test_every_route_without_a_session_is_listed_here(app: FastAPI) -> None:
    reads: set[str] = set()
    writes: set[str] = set()
    for path, route in _routes(app.routes):
        if not _depends_on_session(route.dependant):
            (reads if route.methods == {"GET"} else writes).add(path)

    assert reads == set(PUBLIC_READS), "новый публичный GET: добавьте его и держите ответ в памяти"
    assert writes == PUBLIC_WRITES, "новый публичный изменяющий маршрут: нужна защита BFF"


@pytest.mark.parametrize("path", PUBLIC_READS.values())
async def test_thirty_public_reads_make_at_most_one_upstream_call_each(
    client: httpx.AsyncClient, upstream: respx.MockRouter, timer: Clock, path: str
) -> None:
    together = await asyncio.gather(*(client.get(path) for _ in range(15)))
    one_by_one = [await client.get(path) for _ in range(15)]

    assert len({r.status_code for r in [*together, *one_by_one]}) == 1
    assert all(count == 1 for count in _calls(upstream).values()), _calls(upstream)


async def test_a_found_logo_is_read_again_after_its_time(
    client: httpx.AsyncClient, upstream: respx.MockRouter, timer: Clock
) -> None:
    first = await client.get("/api/v1/setup/logo")
    timer.advance(299)
    kept = await client.get("/api/v1/setup/logo")
    assert upstream["operator"].call_count == 1
    assert kept.content == first.content == WEBP
    assert kept.headers["cache-control"] == "public, max-age=600"
    assert "sandbox" in kept.headers["content-security-policy"]

    upstream["operator"].respond(200, json={"name": None, "logo_url": None})
    timer.advance(2)
    removed = await client.get("/api/v1/setup/logo")

    assert removed.status_code == 204
    assert removed.headers["cache-control"] == "public, max-age=60"


@pytest.mark.parametrize("failure", ["network", "status"])
async def test_a_failed_logo_read_is_kept_for_a_minute_only(
    client: httpx.AsyncClient, upstream: respx.MockRouter, timer: Clock, failure: str
) -> None:
    operator = upstream["operator"]
    good = operator.return_value
    if failure == "network":
        operator.mock(side_effect=httpx.ConnectError("down"))
    else:
        operator.mock(return_value=httpx.Response(429))

    for _ in range(3):
        assert (await client.get("/api/v1/setup/logo")).status_code == 204
    assert operator.call_count == 1

    operator.mock(side_effect=None, return_value=good)
    timer.advance(61)

    assert (await client.get("/api/v1/setup/logo")).status_code == 200


async def test_company_name_is_read_again_after_a_minute(
    client: httpx.AsyncClient, upstream: respx.MockRouter, timer: Clock
) -> None:
    await client.get("/api/v1/setup/state")
    upstream["state"].respond(200, json={"needs_setup": False, "company_name": "New Name"})
    timer.advance(61)

    response = await client.get("/api/v1/setup/state")

    assert response.json()["company_name"] == "New Name"


async def test_a_state_failure_is_shared_and_retried_after_seconds(
    client: httpx.AsyncClient, upstream: respx.MockRouter, timer: Clock
) -> None:
    state = upstream["state"]
    good = state.return_value
    state.mock(side_effect=httpx.ConnectError("down"))

    for _ in range(3):
        response = await client.get("/api/v1/setup/state")
        assert response.status_code == 503
        assert response.json()["source"] == "crm"
    assert state.call_count == 1

    state.mock(side_effect=None, return_value=good)
    timer.advance(6)

    assert (await client.get("/api/v1/setup/state")).status_code == 200

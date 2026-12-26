"""SEC-CODE-1: second-step tries are counted per account, never in one counter for everyone."""

import json

import httpx
import respx

from tests.backends import PASSWORD
from tests.conftest import Web
from tests.consts import CRM_URL

URL = "/api/v1/auth/login/second-factor"
PER_MINUTE = 10


def _crm(web: Web) -> respx.Route:
    """Every password sign-in issues a new challenge; `123456` is the right code."""
    issued: list[str] = []

    def login(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["password"] == PASSWORD
        issued.append(f"{body['email']}#{len(issued)}")
        return httpx.Response(202, json={"second_factor_required": True, "challenge": issued[-1]})

    def second(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["challenge"].removesuffix("=") not in issued:
            return httpx.Response(401, json={"code": "auth_failed", "message": "x", "details": {}})
        if body["code"] != "123456":
            return httpx.Response(
                401, json={"code": "second_factor_invalid", "message": "x", "details": {}}
            )
        return web.be._token_response()

    web.be.crm_login.mock(side_effect=login)
    return web.be.router.post(f"{CRM_URL}{URL}").mock(side_effect=second)


async def _challenge(web: Web, email: str, ip: str) -> str:
    response = await web.login(["MANAGER"], email=email, ip=ip)
    assert response.status_code == 202, response.text
    return str(response.json()["challenge"])


async def _try(web: Web, challenge: str, code: str, ip: str) -> int:
    response = await web.client.post(
        URL, json={"challenge": challenge, "code": code}, headers={"X-Forwarded-For": ip}
    )
    return response.status_code


async def test_one_account_out_of_tries_does_not_stop_another(web: Web) -> None:
    _crm(web)
    first = await _challenge(web, "first@example.org", "198.51.100.1")
    for number in range(PER_MINUTE):
        assert await _try(web, first, "000000", f"203.0.113.{number + 1}") == 401
    assert await _try(web, first, "000000", "203.0.113.50") == 429

    second = await _challenge(web, "second@example.org", "198.51.100.2")

    assert await _try(web, second, "123456", "203.0.113.60") == 200


async def test_a_new_password_step_does_not_give_tries_back(web: Web) -> None:
    _crm(web)
    challenge = await _challenge(web, "first@example.org", "198.51.100.1")
    for number in range(PER_MINUTE):
        assert await _try(web, challenge, "000000", f"203.0.113.{number + 1}") == 401

    again = await _challenge(web, "first@example.org", "198.51.100.2")

    assert await _try(web, again, "123456", "203.0.113.60") == 429
    web.clock.t += 61
    assert await _try(web, again, "123456", "203.0.113.61") == 200


async def test_an_unknown_challenge_is_not_forwarded(web: Web) -> None:
    """Every sign-in starts at the password step, so a challenge the BFF did not issue is not
    a sign-in in progress: it gets the usual «sign in again» and CRM is not asked."""
    route = _crm(web)
    for number in range(PER_MINUTE + 5):
        response = await web.client.post(
            URL, json={"challenge": f"made-up-{number}", "code": "000000"}
        )
        assert response.status_code == 401
        assert response.json()["code"] == "SECOND_FACTOR_EXPIRED"
    assert route.call_count == 0
    assert not [k for k in web.redis.values if k.startswith("rl:login:factor:")]
    challenge = await _challenge(web, "first@example.org", "198.51.100.1")

    assert await _try(web, challenge, "123456", "203.0.113.60") == 200


async def test_another_spelling_of_a_challenge_gets_no_tries(web: Web) -> None:
    route = _crm(web)
    challenge = await _challenge(web, "first@example.org", "198.51.100.1")
    for number in range(PER_MINUTE):
        assert await _try(web, challenge, "000000", f"203.0.113.{number + 1}") == 401

    assert await _try(web, f"{challenge}=", "000000", "203.0.113.50") == 401

    assert route.call_count == PER_MINUTE

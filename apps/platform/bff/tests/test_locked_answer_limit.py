"""SEC-CRM-3: a person never sees a shorter wait than the real one.

Once CRM has answered «locked» for an account, the per-minute bound of sign-in answers the lock with
the time left instead of its own «wait a minute», for as long as the lock lasts.
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx

from tests.backends import PASSWORD
from tests.conftest import Web
from tests.consts import CRM_URL

SIGN_IN = "/api/v1/auth/login"
SECOND = f"{SIGN_IN}/second-factor"
ENROLL = f"{SIGN_IN}/enroll"
EMAIL = "first@example.org"
PER_MINUTE = 10
LOCK_SECONDS = 15 * 60


@dataclass
class Crm:
    """The tenth wrong code locks the account, as in CRM; `locked` can be lifted by hand."""

    locked: bool = False
    locked_at: float = 0.0
    wrong: int = 0


def _refused(status: int, code: str, **details: str) -> httpx.Response:
    return httpx.Response(status, json={"code": code, "message": "x", "details": details})


def _crm(web: Web) -> Crm:
    state = Crm()

    def locked() -> httpx.Response:
        left = LOCK_SECONDS - (web.clock.t - state.locked_at)
        until = datetime.now(UTC) + timedelta(seconds=left)
        return _refused(423, "account_locked", until=until.isoformat())

    def login(request: httpx.Request) -> httpx.Response:
        if state.locked:
            return locked()
        if json.loads(request.content)["password"] != PASSWORD:
            return _refused(401, "auth_failed")
        return httpx.Response(202, json={"second_factor_required": True, "challenge": "ch-1"})

    def second(_: httpx.Request) -> httpx.Response:
        if state.locked:
            return locked()
        state.wrong += 1
        if state.wrong == PER_MINUTE:
            state.locked, state.locked_at = True, web.clock.t
            return locked()
        return _refused(401, "second_factor_invalid")

    web.be.crm_login.mock(side_effect=login)
    web.be.router.post(f"{CRM_URL}{SECOND}").mock(side_effect=second)
    web.be.router.post(f"{CRM_URL}{ENROLL}").mock(side_effect=second)
    return state


async def _code(web: Web, number: int, url: str = SECOND) -> httpx.Response:
    return await web.client.post(
        url,
        json={"challenge": "ch-1", "code": "000000"},
        headers={"X-Forwarded-For": f"203.0.113.{number}"},
    )


async def _until_locked(web: Web, url: str = SECOND) -> None:
    assert (await web.login(["MANAGER"], email=EMAIL, ip="198.51.100.1")).status_code == 202
    answers = [(await _code(web, number, url)).status_code for number in range(1, PER_MINUTE + 1)]
    assert answers == [401] * (PER_MINUTE - 1) + [423]


def _wait(response: httpx.Response) -> int:
    return int(response.headers["Retry-After"])


async def test_bound_answers_the_lock_on_both_steps(web: Web) -> None:
    _crm(web)
    await _until_locked(web)

    code = await _code(web, 50)
    password = await web.login(email=EMAIL, ip="198.51.100.2")

    for response in (code, password):
        assert response.status_code == 423, response.text
        assert response.json()["code"] == "ACCOUNT_LOCKED"
        assert LOCK_SECONDS - 10 < _wait(response) <= LOCK_SECONDS


async def test_the_wait_shrinks_and_outlives_the_minute_window(web: Web) -> None:
    _crm(web)
    await _until_locked(web)
    web.clock.t += 300

    for number in range(1, PER_MINUTE + 1):
        assert (await _code(web, 100 + number)).status_code == 423
    beyond = await _code(web, 150)

    assert beyond.status_code == 423
    assert LOCK_SECONDS - 310 < _wait(beyond) <= LOCK_SECONDS - 300


async def test_after_the_lock_the_minute_bound_works_as_before(web: Web) -> None:
    crm = _crm(web)
    await _until_locked(web)
    web.clock.t += LOCK_SECONDS + 1
    crm.locked, crm.wrong = False, -100

    assert (await web.login(email=EMAIL, ip="198.51.100.2")).status_code == 202
    for number in range(1, PER_MINUTE + 1):
        assert (await _code(web, 100 + number)).status_code == 401
    beyond = await _code(web, 150)

    assert beyond.status_code == 429
    assert beyond.json()["code"] == "TOO_MANY_REQUESTS"


async def test_a_lock_lifted_early_is_forgotten_at_the_next_answer(web: Web) -> None:
    crm = _crm(web)
    await _until_locked(web)
    crm.locked, crm.wrong = False, -100
    web.clock.t += 61

    for number in range(1, PER_MINUTE + 1):
        assert (await _code(web, 100 + number)).status_code == 401

    assert (await _code(web, 150)).status_code == 429


async def test_the_lock_of_one_account_is_not_told_to_another(web: Web) -> None:
    crm = _crm(web)
    await _until_locked(web)
    crm.locked = False  # the next account is not locked in CRM

    async def wrong_password(number: int) -> int:
        response = await web.login(
            email="second@example.org", password="not-it", ip=f"198.51.100.{number}"
        )
        return response.status_code

    assert [await wrong_password(n) for n in range(1, PER_MINUTE + 2)] == [401] * PER_MINUTE + [429]


async def test_bound_answers_the_lock_at_enrollment(web: Web) -> None:
    _crm(web)
    await _until_locked(web, ENROLL)

    beyond = await _code(web, 50, ENROLL)

    assert beyond.status_code == 423, beyond.text
    assert LOCK_SECONDS - 10 < _wait(beyond) <= LOCK_SECONDS


async def test_the_password_step_tells_a_lock_of_the_code_step_at_once(web: Web) -> None:
    """One person behind one address: the address is over its minute bound, and the password step
    still says the lock learned on the code step, with the same minutes."""
    _crm(web)
    here = "198.51.100.1"
    assert (await web.login(["MANAGER"], email=EMAIL, ip=here)).status_code == 202
    for _ in range(PER_MINUTE):
        code = await web.client.post(
            SECOND,
            json={"challenge": "ch-1", "code": "000000"},
            headers={"X-Forwarded-For": here},
        )
    assert code.status_code == 423

    password = await web.login(email=EMAIL, ip=here)

    assert password.status_code == 423, password.text
    assert password.json()["code"] == "ACCOUNT_LOCKED"
    assert _wait(password) == _wait(code)


async def test_the_code_step_tells_a_lock_of_the_password_step(web: Web) -> None:
    crm = _crm(web)
    assert (await web.login(["MANAGER"], email=EMAIL, ip="198.51.100.1")).status_code == 202
    crm.locked, crm.locked_at = True, web.clock.t
    assert (await web.login(email=EMAIL, ip="198.51.100.2")).status_code == 423
    crm.locked = False
    busy = "198.51.100.3"
    for _ in range(PER_MINUTE):
        await web.login(email="second@example.org", password="not-it", ip=busy)

    code = await web.client.post(
        SECOND, json={"challenge": "ch-1", "code": "000000"}, headers={"X-Forwarded-For": busy}
    )

    assert code.status_code == 423, code.text
    assert LOCK_SECONDS - 10 < _wait(code) <= LOCK_SECONDS


async def test_the_bound_without_a_lock_asks_to_wait_a_minute(web: Web) -> None:
    _crm(web)
    busy = "198.51.100.3"
    for _ in range(PER_MINUTE):
        await web.login(email=EMAIL, password="not-it", ip=busy)

    beyond = await web.login(email=EMAIL, ip=busy)

    assert beyond.status_code == 429, beyond.text
    assert "через минуту" in beyond.json()["message"]

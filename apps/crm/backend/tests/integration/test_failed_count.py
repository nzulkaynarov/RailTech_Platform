"""The counts of failed attempts inside an open session (SEC-CRM-2, SEC-CRM-3).

A right password given by an already signed-in employee leaves the count of wrong passwords as it
is; only a password change that really happened starts it over. Every wrong code adds to the count
of wrong codes, and a right code starts that one over.
"""

from collections.abc import Iterator

import pyotp
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.main import create_app
from app.models.auth import User
from app.security import second_factor
from tests.integration.crm_helpers import PASSWORD, login, make_user

pytestmark = pytest.mark.integration

FACTOR = "/api/v1/me/second-factor"
WRONG = "000000"
NEW_PASSWORD = "An0ther-password-77"


@pytest.fixture
def client(
    sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> Iterator[TestClient]:
    settings = live_settings.model_copy(update={"secrets_key": SecretStr("s" * 64)})
    with TestClient(create_app(settings)) as test_client:
        yield test_client


async def signed_in(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], email: str
) -> tuple[int, dict[str, str]]:
    account, _ = await make_user(sessions, email, ["manager"])
    return account.id, login(client, account.email, PASSWORD)


def start_factor(client: TestClient, headers: dict[str, str]) -> str:
    setup = client.post(f"{FACTOR}/setup", json={"issuer": "RT"}, headers=headers)
    assert setup.status_code == 200, setup.text
    return str(setup.json()["secret"])


def enable_factor(client: TestClient, headers: dict[str, str]) -> list[str]:
    secret = start_factor(client, headers)
    done = client.post(f"{FACTOR}/enable", json={"code": pyotp.TOTP(secret).now()}, headers=headers)
    assert done.status_code == 200, done.text
    codes: list[str] = done.json()["backup_codes"]
    return codes


def send(
    client: TestClient, headers: dict[str, str], action: str, code: str, times: int = 1
) -> list[int]:
    return [
        client.post(f"{FACTOR}/{action}", json={"code": code}, headers=headers).status_code
        for _ in range(times)
    ]


def change_password(client: TestClient, headers: dict[str, str], current: str, new: str) -> int:
    return client.post(
        "/api/v1/auth/change-password",
        json={"current_password": current, "new_password": new},
        headers=headers,
    ).status_code


async def count(sessions: async_sessionmaker[AsyncSession], user_id: int) -> int:
    """Wrong passwords."""
    async with sessions() as session:
        return (await session.get_one(User, user_id)).failed_logins


async def code_count(sessions: async_sessionmaker[AsyncSession], user_id: int) -> int:
    async with sessions() as session:
        return (await session.get_one(User, user_id)).failed_codes


async def test_right_password_in_session_keeps_the_count(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    user_id, headers = await signed_in(client, sessions, "fc1@railtech.uz")
    enable_factor(client, headers)
    assert send(client, headers, "step-up", WRONG, 3) == [422] * 3

    assert change_password(client, headers, PASSWORD, PASSWORD) == 422  # same password
    assert await code_count(sessions, user_id) == 3
    assert change_password(client, headers, PASSWORD, "short") == 422  # weak password
    assert await code_count(sessions, user_id) == 3

    assert send(client, headers, "step-up", WRONG, 7) == [422] * 6 + [423]


async def test_real_password_change_clears_the_count(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    user_id, headers = await signed_in(client, sessions, "fc2@railtech.uz")
    assert change_password(client, headers, "not-the-password-1", NEW_PASSWORD) == 422
    assert await count(sessions, user_id) == 1
    assert change_password(client, headers, PASSWORD, NEW_PASSWORD) == 200
    assert await count(sessions, user_id) == 0


async def test_right_step_up_code_clears_the_count_of_codes(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    user_id, headers = await signed_in(client, sessions, "fc3@railtech.uz")
    backup = enable_factor(client, headers)
    assert send(client, headers, "step-up", WRONG, 6) == [422] * 6
    assert send(client, headers, "step-up", backup[0]) == [200]
    assert await code_count(sessions, user_id) == 0
    assert send(client, headers, "step-up", WRONG, 10) == [422] * 9 + [423]


async def test_switching_off_counts_wrong_codes(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id, headers = await signed_in(client, sessions, "fc4@railtech.uz")
    backup = enable_factor(client, headers)
    assert send(client, headers, "disable", WRONG, 2) == [422] * 2
    assert await code_count(sessions, user_id) == 2
    assert send(client, headers, "disable", WRONG, 8) == [422] * 7 + [423]

    def compared(*_: object) -> None:
        raise AssertionError("a code was compared for a locked account")

    monkeypatch.setattr(second_factor, "accept_code", compared)
    monkeypatch.setattr(second_factor, "consume_backup_code", compared)
    refused = client.post(f"{FACTOR}/disable", json={"code": backup[0]}, headers=headers)
    assert refused.status_code == 423
    assert refused.json()["code"] == "account_locked"
    assert refused.json()["details"]["until"]
    assert client.get(FACTOR, headers=headers).json()["enabled"] is True


async def test_right_code_switches_off_an_unlocked_account_and_clears_the_count(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    user_id, headers = await signed_in(client, sessions, "fc5@railtech.uz")
    backup = enable_factor(client, headers)
    assert send(client, headers, "disable", WRONG, 2) == [422] * 2
    assert send(client, headers, "disable", backup[0]) == [204]
    assert await code_count(sessions, user_id) == 0


async def test_switching_on_counts_wrong_codes(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id, headers = await signed_in(client, sessions, "fc6@railtech.uz")
    secret = start_factor(client, headers)
    assert send(client, headers, "enable", WRONG) == [422]
    assert await code_count(sessions, user_id) == 1
    assert send(client, headers, "enable", WRONG, 9) == [422] * 8 + [423]

    def compared(*_: object) -> None:
        raise AssertionError("a code was compared for a locked account")

    monkeypatch.setattr(second_factor, "accept_code", compared)
    assert send(client, headers, "enable", pyotp.TOTP(secret).now()) == [423]
    assert client.get(FACTOR, headers=headers).json()["enabled"] is False

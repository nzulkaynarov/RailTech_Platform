"""ДВ-4: второй фактор входа на реальном Postgres — настройка, вход с кодом, резервный код,
«запомнить устройство», блокировка за неверные коды, отключение."""

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta

import pyotp
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.main import create_app
from app.models.auth import User
from app.security import second_factor
from tests.integration.crm_helpers import PASSWORD, login, make_user

pytestmark = pytest.mark.integration


@pytest.fixture
def client(
    sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> Iterator[TestClient]:
    settings = live_settings.model_copy(update={"secrets_key": SecretStr("s" * 64)})
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def enable(client: TestClient, headers: dict[str, str]) -> tuple[str, list[str]]:
    setup = client.post(
        "/api/v1/me/second-factor/setup", json={"issuer": "RailTech"}, headers=headers
    )
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    assert setup.json()["otpauth_uri"].startswith("otpauth://totp/RailTech:")
    enabled = client.post(
        "/api/v1/me/second-factor/enable",
        json={"code": pyotp.TOTP(secret).now()},
        headers=headers,
    )
    assert enabled.status_code == 200, enabled.text
    return secret, enabled.json()["backup_codes"]


def password_step(client: TestClient, email: str, **extra: object) -> dict[str, object]:
    response = client.post(
        "/api/v1/auth/login", json={"email": email, "password": PASSWORD, **extra}
    )
    assert response.status_code == 202, response.text
    body: dict[str, object] = response.json()
    assert body["second_factor_required"] is True
    return body


async def test_enable_then_login_needs_a_code(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    account, _ = await make_user(sessions, "tf1@railtech.uz", ["admin"])
    headers = login(client, account.email, PASSWORD)
    secret, backup = enable(client, headers)
    assert len(backup) == 8
    status = client.get("/api/v1/me/second-factor", headers=headers).json()
    assert status["enabled"] is True
    assert status["backup_codes_left"] == 8

    challenge = password_step(client, account.email)["challenge"]
    # тот же код, что включил фактор, второй раз не проходит; ждать шага не нужно — берём следующий
    later = pyotp.TOTP(secret).at(datetime.now(UTC).timestamp() + 30)
    ok = client.post(
        "/api/v1/auth/login/second-factor",
        json={"challenge": challenge, "code": later, "remember_device": True},
    )
    assert ok.status_code == 200, ok.text
    device = ok.json()["device_token"]
    assert device
    assert ok.json()["access_token"]

    remembered = client.post(
        "/api/v1/auth/login",
        json={"email": account.email, "password": PASSWORD, "device_token": device},
    )
    assert remembered.status_code == 200
    assert remembered.json()["device_token"] is None


async def test_backup_code_works_once(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    account, _ = await make_user(sessions, "tf2@railtech.uz", ["manager"])
    _, backup = enable(client, login(client, account.email, PASSWORD))

    challenge = password_step(client, account.email)["challenge"]
    used = client.post(
        "/api/v1/auth/login/second-factor", json={"challenge": challenge, "code": backup[0]}
    )
    assert used.status_code == 200
    challenge = password_step(client, account.email)["challenge"]
    again = client.post(
        "/api/v1/auth/login/second-factor", json={"challenge": challenge, "code": backup[0]}
    )
    assert again.status_code == 401
    assert again.json()["code"] == "second_factor_invalid"


async def test_wrong_codes_lock_the_account(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    account, _ = await make_user(sessions, "tf3@railtech.uz", ["manager"])
    enable(client, login(client, account.email, PASSWORD))
    challenge = password_step(client, account.email)["challenge"]
    codes = [
        client.post(
            "/api/v1/auth/login/second-factor", json={"challenge": challenge, "code": "000000"}
        ).status_code
        for _ in range(10)
    ]
    assert codes == [401] * 9 + [423]


async def test_disable_with_a_code(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    account, _ = await make_user(sessions, "tf4@railtech.uz", ["viewer"])
    headers = login(client, account.email, PASSWORD)
    _, backup = enable(client, headers)
    wrong = client.post(
        "/api/v1/me/second-factor/disable", json={"code": "000000"}, headers=headers
    )
    assert wrong.status_code == 422
    off = client.post("/api/v1/me/second-factor/disable", json={"code": backup[1]}, headers=headers)
    assert off.status_code == 204
    assert client.get("/api/v1/me/second-factor", headers=headers).json()["enabled"] is False
    login(client, account.email, PASSWORD)  # снова без кода


# --- the count of failed attempts protects the whole sign-in (SEC-CRM-1) ----------------------


def wrong_codes(client: TestClient, challenge: object, times: int) -> list[int]:
    return [
        client.post(
            "/api/v1/auth/login/second-factor", json={"challenge": challenge, "code": "000000"}
        ).status_code
        for _ in range(times)
    ]


async def failures(sessions: async_sessionmaker[AsyncSession], user_id: int) -> int:
    async with sessions() as session:
        return (await session.scalars(select(User.failed_logins).where(User.id == user_id))).one()


async def code_failures(sessions: async_sessionmaker[AsyncSession], user_id: int) -> int:
    async with sessions() as session:
        return (await session.scalars(select(User.failed_codes).where(User.id == user_id))).one()


def next_code(secret: str) -> str:
    """The next 30 s step: the step that enabled the factor is not accepted again."""
    return pyotp.TOTP(secret).at(datetime.now(UTC).timestamp() + 30)


def wrong_password(client: TestClient, email: str) -> int:
    return client.post(
        "/api/v1/auth/login", json={"email": email, "password": "not-the-password-1"}
    ).status_code


async def test_wrong_codes_accumulate_across_password_sign_ins(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    account, _ = await make_user(sessions, "tf5@railtech.uz", ["manager"])
    enable(client, login(client, account.email, PASSWORD))

    answers: list[int] = []
    for _ in range(3):
        challenge = password_step(client, account.email)["challenge"]
        answers += wrong_codes(client, challenge, 3)
    answers += wrong_codes(client, password_step(client, account.email)["challenge"], 1)

    assert answers == [401] * 9 + [423]
    refused = client.post("/api/v1/auth/login", json={"email": account.email, "password": PASSWORD})
    assert refused.status_code == 423
    assert refused.json()["code"] == "account_locked"


async def test_complete_sign_in_clears_the_count(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    account, _ = await make_user(sessions, "tf6@railtech.uz", ["manager"])
    secret, _ = enable(client, login(client, account.email, PASSWORD))

    challenge = password_step(client, account.email)["challenge"]
    assert wrong_codes(client, challenge, 2) == [401] * 2
    password_step(client, account.email)
    assert await code_failures(sessions, account.id) == 2
    done = client.post(
        "/api/v1/auth/login/second-factor",
        json={"challenge": challenge, "code": next_code(secret), "remember_device": True},
    )
    assert done.status_code == 200, done.text
    assert await code_failures(sessions, account.id) == 0
    assert await failures(sessions, account.id) == 0

    # a remembered device issues a session by the password alone, so it clears the count too
    assert wrong_password(client, account.email) == 401
    assert await failures(sessions, account.id) == 1
    remembered = client.post(
        "/api/v1/auth/login",
        json={
            "email": account.email,
            "password": PASSWORD,
            "device_token": done.json()["device_token"],
        },
    )
    assert remembered.status_code == 200, remembered.text
    assert await failures(sessions, account.id) == 0


async def test_sign_in_without_a_second_factor_clears_the_count(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    account, _ = await make_user(sessions, "tf7@railtech.uz", ["manager"])
    assert wrong_password(client, account.email) == 401
    assert await failures(sessions, account.id) == 1
    login(client, account.email, PASSWORD)
    assert await failures(sessions, account.id) == 0


async def test_locked_account_is_answered_before_the_code_is_compared(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    account, _ = await make_user(sessions, "tf8@railtech.uz", ["manager"])
    secret, backup = enable(client, login(client, account.email, PASSWORD))
    challenge = password_step(client, account.email)["challenge"]
    async with sessions() as session, session.begin():
        await session.execute(
            update(User)
            .where(User.id == account.id)
            .values(locked_until=datetime.now(UTC) + timedelta(minutes=5))
        )

    def compared(*_: object) -> None:
        raise AssertionError("a code was compared for a locked account")

    monkeypatch.setattr(second_factor, "accept_code", compared)
    monkeypatch.setattr(second_factor, "consume_backup_code", compared)
    for code in (next_code(secret), backup[0]):
        answer = client.post(
            "/api/v1/auth/login/second-factor", json={"challenge": challenge, "code": code}
        )
        assert answer.status_code == 423
        assert answer.json()["code"] == "account_locked"
        assert answer.json()["details"]["until"]


@pytest.mark.parametrize("spelling", [lambda t: t + "=", lambda t: t + " ", lambda t: " " + t])
async def test_challenge_is_accepted_only_as_issued(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    spelling: Callable[[str], str],
) -> None:
    account, _ = await make_user(sessions, "tf9@railtech.uz", ["manager"])
    secret, _ = enable(client, login(client, account.email, PASSWORD))
    challenge = str(password_step(client, account.email)["challenge"])

    other = client.post(
        "/api/v1/auth/login/second-factor",
        json={"challenge": spelling(challenge), "code": next_code(secret)},
    )
    assert other.status_code == 401
    assert other.json()["code"] == "auth_failed"
    as_issued = client.post(
        "/api/v1/auth/login/second-factor",
        json={"challenge": challenge, "code": next_code(secret)},
    )
    assert as_issued.status_code == 200, as_issued.text


async def test_a_right_code_in_the_profile_clears_the_count(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    account, _ = await make_user(sessions, "tf10@railtech.uz", ["manager"])
    headers = login(client, account.email, PASSWORD)
    setup = client.post(
        "/api/v1/me/second-factor/setup", json={"issuer": "RailTech"}, headers=headers
    )
    enable_url = "/api/v1/me/second-factor/enable"
    for _ in range(5):
        wrong = client.post(enable_url, json={"code": "000000"}, headers=headers)
        assert wrong.status_code == 422
    assert await code_failures(sessions, account.id) == 5

    code = pyotp.TOTP(setup.json()["secret"]).now()
    assert client.post(enable_url, json={"code": code}, headers=headers).status_code == 200

    assert await code_failures(sessions, account.id) == 0

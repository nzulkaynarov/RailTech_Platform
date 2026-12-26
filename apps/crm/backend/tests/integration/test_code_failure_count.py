"""Wrong codes and wrong passwords are counted separately (SEC-CRM-3).

A proof clears only failures of its own kind: a right code starts the count of wrong codes over,
a right password never does.
"""

from collections.abc import Iterator

import pyotp
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.main import create_app
from app.models.auth import AuditLog, User
from app.repositories import platform_roles as prepo
from app.security.audit import Actor
from app.services.users import UserPatch, UserService
from tests.integration.crm_helpers import PASSWORD, login, make_user

pytestmark = pytest.mark.integration

FACTOR = "/api/v1/me/second-factor"
SIGN_IN = "/api/v1/auth/login"
WRONG = "000000"
NEW_PASSWORD = "An0ther-password-77"


@pytest.fixture
def client(
    sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> Iterator[TestClient]:
    settings = live_settings.model_copy(update={"secrets_key": SecretStr("s" * 64)})
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def employee(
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


def challenge_for(client: TestClient, email: str) -> str:
    step = client.post(SIGN_IN, json={"email": email, "password": PASSWORD})
    assert step.status_code == 202, step.text
    return str(step.json()["challenge"])


def second_step(client: TestClient, challenge: str, code: str, **extra: object) -> tuple[int, str]:
    response = client.post(
        f"{SIGN_IN}/second-factor", json={"challenge": challenge, "code": code, **extra}
    )
    device = response.json().get("device_token") if response.status_code == 200 else None
    return response.status_code, str(device or "")


def change_password(
    client: TestClient, headers: dict[str, str], current: str, new: str
) -> tuple[int, dict[str, str]]:
    response = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": current, "new_password": new},
        headers=headers,
    )
    if response.status_code != 200:
        return response.status_code, headers
    return response.status_code, bearer(response.json()["access_token"])


async def counts(sessions: async_sessionmaker[AsyncSession], user_id: int) -> tuple[int, int]:
    """(wrong codes, wrong passwords)."""
    async with sessions() as session:
        user = await session.get_one(User, user_id)
        return user.failed_codes, user.failed_logins


async def audited(sessions: async_sessionmaker[AsyncSession], action: str, user_id: int) -> int:
    async with sessions() as session:
        stmt = select(AuditLog).where(AuditLog.action == action, AuditLog.entity_id == str(user_id))
        return len(list((await session.scalars(stmt)).all()))


@pytest.mark.parametrize("between", ["password_change", "remembered_device", "right_password"])
async def test_wrong_codes_keep_adding_up_whatever_the_password_does(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], between: str
) -> None:
    email = f"cc-{between.replace('_', '-')}@railtech.uz"
    user_id, headers = await employee(client, sessions, email)
    backup = enable_factor(client, headers)
    status, device = second_step(
        client, challenge_for(client, email), backup[0], remember_device=True
    )
    assert status == 200
    assert device

    for round_number in range(1, 4):
        assert send(client, headers, "step-up", WRONG, 3) == [422] * 3
        if between == "password_change":
            status, headers = change_password(client, headers, PASSWORD, NEW_PASSWORD)
            assert status == 200
            status, headers = change_password(client, headers, NEW_PASSWORD, PASSWORD)
            assert status == 200
        elif between == "remembered_device":
            remembered = client.post(
                SIGN_IN, json={"email": email, "password": PASSWORD, "device_token": device}
            )
            assert remembered.status_code == 200, remembered.text
        else:
            assert change_password(client, headers, PASSWORD, PASSWORD)[0] == 422
        assert (await counts(sessions, user_id))[0] == 3 * round_number

    assert send(client, headers, "step-up", WRONG) == [423]
    assert await counts(sessions, user_id) == (0, 0)  # the lock restarts the count


async def test_right_code_at_sign_in_clears_the_count_of_codes(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    user_id, headers = await employee(client, sessions, "cc-signin@railtech.uz")
    backup = enable_factor(client, headers)
    challenge = challenge_for(client, "cc-signin@railtech.uz")
    for _ in range(3):
        assert second_step(client, challenge, WRONG)[0] == 401
    assert await counts(sessions, user_id) == (3, 0)

    assert second_step(client, challenge, backup[0])[0] == 200
    assert await counts(sessions, user_id) == (0, 0)


@pytest.mark.parametrize("action", ["step-up", "disable"])
async def test_right_code_in_session_clears_codes_only(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], action: str
) -> None:
    user_id, headers = await employee(client, sessions, f"cc-{action}@railtech.uz")
    backup = enable_factor(client, headers)
    assert change_password(client, headers, "not-the-password-1", NEW_PASSWORD)[0] == 422
    assert send(client, headers, action, WRONG, 3) == [422] * 3
    assert await counts(sessions, user_id) == (3, 1)

    assert send(client, headers, action, backup[0])[0] in (200, 204)
    assert await counts(sessions, user_id) == (0, 1)


async def test_right_password_leaves_the_count_of_codes(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    user_id, headers = await employee(client, sessions, "cc-password@railtech.uz")
    enable_factor(client, headers)
    assert send(client, headers, "step-up", WRONG, 2) == [422] * 2

    challenge_for(client, "cc-password@railtech.uz")  # the right password, second step pending
    assert await counts(sessions, user_id) == (2, 0)
    assert change_password(client, headers, PASSWORD, NEW_PASSWORD)[0] == 200
    assert await counts(sessions, user_id) == (2, 0)


async def test_passwords_and_codes_do_not_add_up(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    user_id, headers = await employee(client, sessions, "cc-apart@railtech.uz")
    enable_factor(client, headers)
    assert send(client, headers, "step-up", WRONG, 9) == [422] * 9
    for _ in range(9):
        status, _ = change_password(client, headers, "not-the-password-1", NEW_PASSWORD)
        assert status == 422
    assert await counts(sessions, user_id) == (9, 9)
    assert (
        client.post(
            SIGN_IN, json={"email": "cc-apart@railtech.uz", "password": PASSWORD}
        ).status_code
        == 202
    )


async def test_switching_on_in_session_keeps_the_count_of_codes(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    user_id, headers = await employee(client, sessions, "cc-enable@railtech.uz")
    secret = start_factor(client, headers)
    assert send(client, headers, "enable", WRONG, 4) == [422] * 4
    assert send(client, headers, "enable", pyotp.TOTP(secret).now()) == [200]
    assert await counts(sessions, user_id) == (4, 0)


async def test_wrong_codes_on_switching_are_written_to_the_journal(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    action = "auth.factor_change_failed"
    user_id, headers = await employee(client, sessions, "cc-journal@railtech.uz")
    secret = start_factor(client, headers)
    assert send(client, headers, "enable", WRONG, 2) == [422] * 2
    assert await audited(sessions, action, user_id) == 2
    assert send(client, headers, "enable", pyotp.TOTP(secret).now()) == [200]
    assert await audited(sessions, action, user_id) == 2
    assert send(client, headers, "disable", WRONG) == [422]
    assert await audited(sessions, action, user_id) == 3
    assert send(client, headers, "disable", WRONG, 8) == [422] * 6 + [423] * 2
    # the attempt that locks is written; one answered by the lock compares nothing
    assert await audited(sessions, action, user_id) == 10


async def test_reset_by_an_administrator_clears_the_count_of_codes(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    user_id, headers = await employee(client, sessions, "cc-reset@railtech.uz")
    enable_factor(client, headers)
    assert send(client, headers, "step-up", WRONG, 5) == [422] * 5
    boss, _ = await make_user(sessions, "cc-boss@railtech.uz", ["admin"])
    reset = client.post(
        f"/api/v1/users/{user_id}/second-factor/reset",
        json={"reason": "phone lost"},
        headers=login(client, boss.email, PASSWORD),
    )
    assert reset.status_code == 204, reset.text
    assert await counts(sessions, user_id) == (0, 0)


async def test_wrong_codes_at_enrollment_are_written_to_the_journal(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    account, _ = await make_user(sessions, "cc-enroll@railtech.uz", ["viewer"])
    async with sessions() as session:
        roles = [r.id for r in await prepo.by_codes(session, ["DIRECTOR"])]
    await UserService(sessions).update(
        Actor.system(), account.id, UserPatch(platform_role_ids=roles)
    )
    first = client.post(SIGN_IN, json={"email": account.email, "password": PASSWORD})
    assert first.status_code == 202, first.text
    challenge = first.json()["challenge"]
    setup = client.post(f"{SIGN_IN}/enroll/setup", json={"challenge": challenge})
    assert setup.status_code == 200, setup.text

    answers = [
        client.post(f"{SIGN_IN}/enroll", json={"challenge": challenge, "code": WRONG}).status_code
        for _ in range(11)
    ]

    assert answers == [401] * 9 + [423] * 2
    # the attempt that locks is written; one answered by the lock compares nothing
    assert await audited(sessions, "auth.second_factor_failed", account.id) == 10

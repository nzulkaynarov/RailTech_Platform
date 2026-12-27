"""Выдача чужого средства входа и возврат доступа требуют свежего кода; сотрудник узнаёт об этом
(SEC-CRM-5)."""

import datetime
from collections.abc import Iterator

import pyotp
import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.main import create_app
from app.models.staff_tickets import StaffNotification
from app.security.audit import Actor
from app.services.users import UserPatch, UserService
from tests.integration.crm_helpers import login, make_user
from tests.integration.test_second_factor_required import admin_with_factor, next_code

pytestmark = pytest.mark.integration


@pytest.fixture
def client(
    sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> Iterator[TestClient]:
    settings = live_settings.model_copy(update={"secrets_key": SecretStr("s" * 64)})
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def fresh(client: TestClient, headers: dict[str, str], secret: str) -> dict[str, str]:
    issued = client.post(
        "/api/v1/me/second-factor/step-up", json={"code": next_code(secret)}, headers=headers
    )
    assert issued.status_code == 200, issued.text
    return {**headers, "X-Step-Up-Token": issued.json()["token"]}


async def notices(sessions: async_sessionmaker[AsyncSession], user_id: int) -> list[str]:
    async with sessions() as session:
        stmt = (
            select(StaffNotification.subtitle)
            .where(StaffNotification.user_id == user_id, StaffNotification.kind == "access_changed")
            .order_by(StaffNotification.id)
        )
        return [s or "" for s in (await session.scalars(stmt)).all()]


def assert_refused(response: Response) -> None:
    assert response.status_code == 403, response.text
    assert response.json()["code"] == "step_up_required"


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("reset-password", None),
        ("invite", None),
        ("reset-password/email", None),
        ("second-factor/reset", {"reason": "lost phone"}),
    ],
)
async def test_handing_out_a_means_of_sign_in_needs_a_fresh_code(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    path: str,
    body: dict[str, str] | None,
) -> None:
    headers, secret = await admin_with_factor(client, sessions, "root@railtech.uz")
    target, _ = await make_user(sessions, "staff@railtech.uz", ["viewer"])
    url = f"/api/v1/users/{target.id}/{path}"
    assert_refused(client.post(url, json=body, headers=headers))
    assert await notices(sessions, target.id) == []

    done = client.post(url, json=body, headers=fresh(client, headers, secret))
    if path == "reset-password":
        assert done.status_code == 200, done.text
        assert done.json()["temporary_password"]
        [text] = await notices(sessions, target.id)
        assert text.startswith("Ваш пароль сброшен администратором")
    elif path == "second-factor/reset":
        # the target has no factor yet: past the proof, the rule of the action itself answers
        assert done.status_code == 422, done.text
    else:
        # no mail connector in this stand: past the proof, the action answers as before
        assert done.status_code == 409, done.text
        assert done.json()["details"]["reason"] == "smtp_not_configured"


async def test_a_factor_reset_ends_the_sessions_at_once(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    headers, secret = await admin_with_factor(client, sessions, "root@railtech.uz")
    other, password = await make_user(sessions, "second@railtech.uz", ["viewer"])
    await UserService(sessions).update(Actor.system(), other.id, UserPatch(roles=["admin"]))
    signed = login(client, other.email, password)
    setup = client.post("/api/v1/me/second-factor/setup", json={}, headers=signed)
    assert setup.status_code == 200, setup.text
    code = pyotp.TOTP(setup.json()["secret"]).now()
    enabled = client.post("/api/v1/me/second-factor/enable", json={"code": code}, headers=signed)
    assert enabled.status_code == 200, enabled.text
    assert client.get("/api/v1/me", headers=signed).status_code == 200

    reset = client.post(
        f"/api/v1/users/{other.id}/second-factor/reset",
        json={"reason": "lost phone"},
        headers=fresh(client, headers, secret),
    )
    assert reset.status_code == 204, reset.text
    assert client.get("/api/v1/me", headers=signed).status_code == 401
    [text] = await notices(sessions, other.id)
    assert "второй фактор" in text


async def test_giving_access_back_needs_a_fresh_code_and_taking_it_does_not(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    headers, secret = await admin_with_factor(client, sessions, "root@railtech.uz")
    target, _ = await make_user(sessions, "staff@railtech.uz", ["viewer"])
    url = f"/api/v1/users/{target.id}"
    off = client.patch(url, json={"is_active": False}, headers=headers)
    assert off.status_code == 200, off.text

    assert_refused(client.patch(url, json={"is_active": True}, headers=headers))
    assert client.get(url, headers=headers).json()["is_active"] is False
    on = client.patch(url, json={"is_active": True}, headers=fresh(client, headers, secret))
    assert on.status_code == 200, on.text
    [text] = await notices(sessions, target.id)
    assert "восстановил вам доступ" in text
    # already active: nothing is given back
    again = client.patch(url, json={"is_active": True}, headers=headers)
    assert again.status_code == 200, again.text


async def test_a_deputy_for_another_employee_needs_a_fresh_code(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    headers, secret = await admin_with_factor(client, sessions, "root@railtech.uz")
    me = client.get("/api/v1/me", headers=headers).json()["id"]
    target, _ = await make_user(sessions, "staff@railtech.uz", ["viewer"])
    today = datetime.date.today()
    period = {
        "deputy_from": today.isoformat(),
        "deputy_to": (today + datetime.timedelta(7)).isoformat(),
    }
    url = f"/api/v1/users/{target.id}"
    body = {"deputy_user_id": me, **period}
    assert_refused(client.patch(url, json=body, headers=headers))
    assert client.get(url, headers=headers).json()["deputy_user_id"] is None
    done = client.patch(url, json=body, headers=fresh(client, headers, secret))
    assert done.status_code == 200, done.text
    assert done.json()["deputy_user_id"] == me
    [text] = await notices(sessions, target.id)
    assert "назначил вам заместителя" in text
    # taking the deputy away and appointing one's own need no code
    cleared = client.patch(url, json={"clear_deputy": True}, headers=headers)
    assert cleared.status_code == 200, cleared.text
    own = client.patch(
        f"/api/v1/users/{me}", json={"deputy_user_id": target.id, **period}, headers=headers
    )
    assert own.status_code == 200, own.text


async def test_an_employee_without_a_required_factor_is_not_asked(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    boss, password = await make_user(sessions, "boss@railtech.uz", ["admin"])
    target, _ = await make_user(sessions, "staff@railtech.uz", ["viewer"])
    headers = login(client, boss.email, password)
    done = client.post(f"/api/v1/users/{target.id}/reset-password", headers=headers)
    assert done.status_code == 200, done.text

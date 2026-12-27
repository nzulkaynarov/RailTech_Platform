"""КАН-1: the web form says where to answer; the bot link goes only to a NEW lead submitter.

Security rule under test: `telegram_url` is a signed link that glues a Telegram chat to the card.
A repeat request (the card belongs to whoever owns the matched phone/e-mail), a known client
contact, a dropped request and an e-mail choice must not receive it.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.domain.start_link import link_key, verify_lead_link
from app.main import create_app
from app.models.leads import Lead
from app.services.client_notices import ClientNoticeService
from app.services.lead_intake import LeadIntakeService
from tests.integration.test_lead_intake import web_body
from tests.integration.test_lead_repeat_requests import seed_client

pytestmark = pytest.mark.integration

BOT = "railtech_test_bot"


def _wire(container: Any, settings: Settings, username: Any) -> None:
    key = settings.jwt_secret.get_secret_value().encode("utf-8")

    async def no_bot() -> None:
        return None

    notices = ClientNoticeService(
        container.session_factory,
        container.settings_service,
        container.mail_service,
        no_bot,
        username,
        link_key(key),
        settings,
    )
    container.__dict__["lead_intake"] = LeadIntakeService(
        container.session_factory, container.settings_service, key, notices=notices
    )


@pytest.fixture
def client(
    sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> Iterator[TestClient]:
    app = create_app(live_settings)
    with TestClient(app) as test_client:

        async def username() -> str:
            return BOT

        _wire(app.state.container, live_settings, username)
        yield test_client


def post(client: TestClient, settings: Settings, **patch: Any) -> dict[str, Any]:
    response = client.post("/api/v1/leads/web", json=web_body(settings, **patch))
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    return body


def test_new_lead_choosing_telegram_gets_a_signed_link_to_that_lead_only(
    client: TestClient, live_settings: Settings
) -> None:
    accepted = post(client, live_settings, reply_to="telegram")
    url = accepted["telegram_url"]
    assert url.startswith(f"https://t.me/{BOT}?start=lead_")
    key = link_key(live_settings.jwt_secret.get_secret_value().encode("utf-8"))
    assert verify_lead_link(key, url.split("?start=")[1], datetime.now(UTC)) == accepted["lead_id"]


@pytest.mark.parametrize("reply_to", ["email", None])
def test_no_link_unless_telegram_was_chosen(
    client: TestClient, live_settings: Settings, reply_to: str | None
) -> None:
    assert post(client, live_settings, reply_to=reply_to)["telegram_url"] is None


def test_repeat_request_gets_no_link_even_when_it_asks_for_telegram(
    client: TestClient, live_settings: Settings
) -> None:
    first = post(client, live_settings, reply_to="telegram")
    assert first["telegram_url"] is not None
    repeat = post(client, live_settings, reply_to="telegram")
    assert repeat["lead_id"] == first["lead_id"]
    assert repeat["telegram_url"] is None


async def test_known_client_contact_gets_a_neutral_answer_without_link(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    await seed_client(sessions, "ООО Клиент", email="buyer@client.uz")
    receipt = post(
        client,
        live_settings,
        email="buyer@client.uz",
        phone=None,
        form="site-customer",
        reply_to="telegram",
    )
    assert receipt["lead_id"] is None
    assert receipt["telegram_url"] is None


@pytest.mark.parametrize(
    ("form", "open_lead", "second_client"),
    [
        ("site-customer", False, False),
        ("site-partner", True, False),
        ("site-customer", True, True),
    ],
)
async def test_new_lead_that_names_a_company_gets_the_link_like_anyone(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    form: str,
    open_lead: bool,
    second_client: bool,
) -> None:
    await seed_client(sessions, "ООО Клиент", email="buyer@client.uz", open_lead=open_lead)
    if second_client:
        await seed_client(sessions, "ООО Второй", email="buyer@client.uz", open_lead=open_lead)
    receipt = post(
        client,
        live_settings,
        email="buyer@client.uz",
        phone=None,
        form=form,
        reply_to="telegram",
    )
    # The outward answer does not tell whether a company matched (SEC-CRM-4).
    assert receipt["telegram_url"] is not None
    async with sessions() as session:
        lead = await session.get(Lead, receipt["lead_id"])
    assert lead is not None
    assert lead.client_id is None


def test_honeypot_gets_no_link(client: TestClient, live_settings: Settings) -> None:
    receipt = post(client, live_settings, website="http://spam", reply_to="telegram")
    assert receipt["lead_id"] is None
    assert receipt["telegram_url"] is None


def test_without_bot_username_there_is_no_link_but_the_request_is_accepted(
    sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    app = create_app(live_settings)
    with TestClient(app) as test_client:

        async def unnamed() -> None:
            return None

        _wire(app.state.container, live_settings, unnamed)
        accepted = post(test_client, live_settings, reply_to="telegram")
    assert isinstance(accepted["lead_id"], int)
    assert accepted["telegram_url"] is None


async def test_choice_is_stored_on_a_new_lead_only(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    lead_id = post(client, live_settings, reply_to="email")["lead_id"]
    post(client, live_settings, reply_to="telegram")  # repeat: must not rewrite the choice
    async with sessions() as session:
        lead = (await session.scalars(select(Lead).where(Lead.id == lead_id))).one()
    assert lead.reply_to == "email"


def test_email_choice_without_email_is_422_email_required(
    client: TestClient, live_settings: Settings
) -> None:
    response = client.post(
        "/api/v1/leads/web", json=web_body(live_settings, reply_to="email", email=None)
    )
    assert response.status_code == 422
    assert response.json()["details"]["reason"] == "email_required"

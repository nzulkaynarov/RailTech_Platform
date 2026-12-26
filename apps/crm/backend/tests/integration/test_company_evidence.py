"""A company is attached to a request only by evidence the system checked itself (SEC-CRM-4).

Demo data, fictional.
"""

from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bus.notice_mail import client_chats
from app.config import Settings
from app.domain.company_conversation import CLAIM_KEY, MARK_KEY
from app.domain.start_link import issue_lead_link
from app.models.clients import Client, ClientContact
from app.models.leads import Lead, TelegramIdentity
from app.repositories import leads as repo
from app.security.principal import Principal
from app.services.erp_handoff import ErpHandoffService
from app.services.portal_invites import telegram_of_contact
from app.services.start_links import StartLinkService
from tests.integration.crm_helpers import login, make_user
from tests.integration.test_client_requests import _body as request_body
from tests.integration.test_client_requests import _service as request_service
from tests.integration.test_handoff import FakeErpClient, Queue, _service
from tests.integration.test_lead_intake import web_body
from tests.integration.test_start_links import KEY, USER, telegram_lead, web_lead
from tests.integration.test_web_lead_followup import (
    Harness,
    client,
    connect_smtp,
    harness,
    notice_of,
)

pytestmark = pytest.mark.integration
__all__ = ["client", "harness"]

PHONE = "+998900000111"
EMAIL = "buyer@client.example.uz"


@pytest.fixture
def links(sessions: async_sessionmaker[AsyncSession]) -> StartLinkService:
    return StartLinkService(sessions, KEY)


async def company(
    sessions: async_sessionmaker[AsyncSession], owner: int, *, email: str | None = None
) -> int:
    async with sessions() as session, session.begin():
        row = Client(name="Демо Партнёр", owner_user_id=owner)
        session.add(row)
        await session.flush()
        session.add(
            ClientContact(
                client_id=row.id,
                full_name="Демо Контакт",
                phone_e164=PHONE,
                email=email,
                is_primary=True,
            )
        )
        return row.id


def post(test: TestClient, settings: Settings, **patch: Any) -> dict[str, Any]:
    response = test.post("/api/v1/leads/web", json=web_body(settings, **patch))
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    return body


async def lead_by_id(sessions: async_sessionmaker[AsyncSession], lead_id: int) -> Lead:
    async with sessions() as session:
        return (await session.scalars(select(Lead).where(Lead.id == lead_id))).one()


def bot_links(harness: Harness) -> list[str]:
    return [line for _, _, body in harness.transport.sent for line in body.splitlines()
            if line.startswith("https://t.me/")]  # fmt: skip


@pytest.mark.parametrize(
    "typed",
    [
        {"phone": PHONE, "email": "other@sender.example.uz"},
        {"phone": PHONE, "email": EMAIL},  # both match one contact: still only typed
    ],
)
async def test_typed_contacts_only_route_the_request_and_give_no_link(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    harness: Harness,
    typed: dict[str, str],
) -> None:
    await connect_smtp(sessions, client)
    owner, password = await make_user(sessions, "owner@example.test", ["manager"])
    client_id = await company(sessions, owner.id, email=EMAIL)

    body = post(client, live_settings, reply_to="telegram", **typed)

    assert body["telegram_url"] is None
    lead = await lead_by_id(sessions, body["lead_id"])
    assert lead.client_id is None
    assert lead.assigned_user_id == owner.id
    assert MARK_KEY not in lead.qualification
    assert lead.qualification[CLAIM_KEY]["client_id"] == client_id
    assert "contact_id" not in lead.qualification[CLAIM_KEY]
    assert lead.qualification["possible_duplicates"][-1]["client_ids"] == [client_id]
    assert harness.notices is not None
    notice = await notice_of(sessions, lead.id)
    await harness.notices.deliver(notice.id)
    await harness.deliver_mail()
    assert len(harness.transport.sent) == 1
    assert bot_links(harness) == []
    auth = login(client, owner.email, password)
    card = client.get(f"/api/v1/leads/{lead.id}", headers=auth).json()
    assert card["unconfirmed_company"] == "Демо Партнёр"
    assert card["client_id"] is None
    inbox = client.get("/api/v1/inbox", headers=auth).json()
    assert lead.id in [row["id"] for row in inbox["mine"]]


async def test_a_new_person_gets_the_bot_link_in_the_answer_and_in_the_letter(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    harness: Harness,
) -> None:
    await connect_smtp(sessions, client)
    body = post(client, live_settings, reply_to="telegram")

    assert parse_qs(urlparse(body["telegram_url"]).query)["start"]
    assert harness.notices is not None
    notice = await notice_of(sessions, body["lead_id"])
    await harness.notices.deliver(notice.id)
    await harness.deliver_mail()
    assert len(bot_links(harness)) == 1


async def test_the_employee_confirms_by_creating_the_request_for_the_company(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    account, _ = await make_user(sessions, "owner@example.test", ["manager"])
    who = Principal(account.id, "Менеджер", ("manager",))
    client_id = await company(sessions, account.id)
    lead_id = post(client, live_settings, phone=PHONE)["lead_id"]
    claimed = await lead_by_id(sessions, lead_id)
    assert claimed.client_id is None
    assert claimed.qualification[CLAIM_KEY]["client_id"] == client_id
    async with sessions() as session, session.begin():
        session.add(TelegramIdentity(tg_user_id=8801, lead_id=lead_id))
    contact = (await contacts(sessions, client_id))[0]

    await request_service(sessions).create_from_lead(
        who,
        lead_id,
        request_body(company=None, client_id=client_id, contact={"contact_id": contact.id}),
    )

    assert (await lead_by_id(sessions, lead_id)).client_id == client_id
    async with sessions() as session:
        identity = await repo.get_identity(session, 8801)
    assert identity is not None
    assert (identity.client_id, identity.verified_at is not None) == (client_id, True)


async def contacts(
    sessions: async_sessionmaker[AsyncSession], client_id: int
) -> list[ClientContact]:
    async with sessions() as session:
        return list(
            await session.scalars(
                select(ClientContact)
                .where(ClientContact.client_id == client_id)
                .order_by(ClientContact.id)
            )
        )


async def test_a_link_never_joins_a_request_of_a_company(
    sessions: async_sessionmaker[AsyncSession], links: StartLinkService
) -> None:
    owner, _ = await make_user(sessions, "owner@example.test", ["manager"])
    client_id = await company(sessions, owner.id)
    web_id = await web_lead(sessions)
    async with sessions() as session, session.begin():
        target = await repo.get_lead(session, web_id)
        assert target is not None
        target.client_id = client_id
    await telegram_lead(sessions)

    result = await links.apply(USER, issue_lead_link(KEY, web_id, datetime.now(UTC)))

    assert result.bound is False
    assert "устарела" in result.texts[0]
    async with sessions() as session:
        identity = await repo.get_identity(session, USER)
        assert identity is not None
        assert identity.lead_id != web_id
        assert USER not in await client_chats(session, client_id, with_leads=True)


async def test_a_telegram_bound_to_the_contact_is_recognised_at_once(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    owner, _ = await make_user(sessions, "owner@example.test", ["manager"])
    client_id = await company(sessions, owner.id)
    async with sessions() as session, session.begin():
        identity = TelegramIdentity(tg_user_id=USER, client_id=client_id)
        session.add(identity)
        await session.flush()
        contact = (await session.scalars(select(ClientContact))).one()
        contact.telegram_identity_id = identity.id
    from tests.integration.test_known_contact import lead_of, write

    await write(sessions, tg=USER)

    lead = await lead_of(sessions, tg=USER)
    assert (lead.client_id, lead.assigned_user_id) == (client_id, owner.id)
    assert MARK_KEY in lead.qualification
    assert CLAIM_KEY not in lead.qualification


@pytest.mark.parametrize(
    ("tg_phone", "handed"),
    [(None, False), ("+998901119999", False), (PHONE, True)],
)
async def test_only_a_checked_telegram_of_the_lead_stands_in_for_the_primary_contact(
    sessions: async_sessionmaker[AsyncSession], tg_phone: str | None, handed: bool
) -> None:
    account, _ = await make_user(sessions, "owner@example.test", ["manager"])
    who = Principal(account.id, "Менеджер", ("manager",))
    client_id = await company(sessions, account.id)
    async with sessions() as session, session.begin():
        lead = Lead(
            display_name="Демо",
            stage="in_progress",
            owner_mode="human",
            assigned_user_id=account.id,
            client_id=client_id,
            consent_given_at=datetime.now(UTC),
            consent_version="v3",
        )
        session.add(lead)
        await session.flush()
        session.add(TelegramIdentity(tg_user_id=8802, lead_id=lead.id, phone_e164=tg_phone))
        lead_id = lead.id
    async with sessions() as session:
        row = await session.get(Client, client_id)
        assert row is not None
        primary = (await contacts(sessions, client_id))[0]
        assert await telegram_of_contact(session, row, primary) == (8802 if handed else None)
    await _service(sessions, Queue(sessions)).make_customer(who, lead_id, client_id, None)
    async with sessions() as session, session.begin():
        # the hand-over itself, without the employee's binding of the lead's Telegram
        identity = await repo.get_identity(session, 8802)
        assert identity is not None
        identity.client_id, identity.verified_at = None, None
    fake = FakeErpClient()

    assert await ErpHandoffService(sessions, fake).run(client_id, lead_id, who.user_id) == "done"

    (call,) = fake.calls
    assert call.contacts[0].telegram_user_id == (8802 if handed else None)

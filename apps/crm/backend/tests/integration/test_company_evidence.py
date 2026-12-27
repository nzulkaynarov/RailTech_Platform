"""A company is attached to a request only by evidence the system checked itself (SEC-CRM-4).

Demo data, fictional.
"""

import re
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bus import snapshots
from app.bus.notice_mail import client_chats
from app.config import Settings
from app.domain.company_conversation import CLAIM_KEY, MARK_KEY
from app.domain.start_link import issue_lead_link
from app.models.auth import AuditLog
from app.models.clients import Client, ClientContact, Document
from app.models.leads import Lead, TelegramIdentity
from app.repositories import leads as repo
from app.security.principal import Principal
from app.services.client_bot import ClientBotService
from app.services.erp_acceptance_code import contact_telegram
from app.services.erp_handoff import ErpHandoffService
from app.services.lead_merge import merge_by_phone
from app.services.settings import SettingsService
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
TYPED = "+998900000222"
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
async def test_typed_contacts_only_route_the_request(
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

    assert body["telegram_url"] is not None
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
    assert len(bot_links(harness)) == 1
    auth = login(client, owner.email, password)
    card = client.get(f"/api/v1/leads/{lead.id}", headers=auth).json()
    assert card["unconfirmed_company"] == "Демо Партнёр"
    assert card["client_id"] is None
    inbox = client.get("/api/v1/inbox", headers=auth).json()
    assert lead.id in [row["id"] for row in inbox["mine"]]


@pytest.mark.parametrize("reply_to", ["telegram", "email"])
async def test_the_answer_and_the_letter_do_not_depend_on_a_named_company(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    harness: Harness,
    reply_to: str,
) -> None:
    await connect_smtp(sessions, client)
    owner, _ = await make_user(sessions, "owner@example.test", ["manager"])
    await company(sessions, owner.id, email=EMAIL)
    assert harness.notices is not None
    answers, letters = [], []
    for phone, email in (("+998907770001", "a@sender.example.uz"), (PHONE, "b@sender.example.uz")):
        body = post(client, live_settings, reply_to=reply_to, phone=phone, email=email)
        harness.transport.sent.clear()
        harness.queued_mail.clear()
        notice = await notice_of(sessions, body["lead_id"])
        await harness.notices.deliver(notice.id)
        await harness.deliver_mail()
        link = body.pop("telegram_url")
        answers.append((set(body), bool(link), body.get("status")))
        letters.append(
            [
                (subject, re.sub(r"start=\S+|\d+", "*", text))
                for _, subject, text in harness.transport.sent
            ]
        )

    assert answers[0] == answers[1]
    assert letters[0] == letters[1]


@pytest.mark.parametrize(
    ("tick", "tg_phone", "verified"),
    [(False, None, False), (False, TYPED, False), (True, None, True), (False, PHONE, True)],
    ids=["no-basis", "other-number", "employee-tick", "companys-number"],
)
async def test_the_request_opens_company_documents_only_on_a_basis(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    tick: bool,
    tg_phone: str | None,
    verified: bool,
) -> None:
    account, _ = await make_user(sessions, "owner@example.test", ["manager"])
    who = Principal(account.id, "Менеджер", ("manager",))
    client_id = await company(sessions, account.id)
    lead_id = post(client, live_settings, phone=PHONE)["lead_id"]
    claimed = await lead_by_id(sessions, lead_id)
    assert claimed.client_id is None
    assert claimed.qualification[CLAIM_KEY]["client_id"] == client_id
    async with sessions() as session, session.begin():
        session.add(TelegramIdentity(tg_user_id=8801, lead_id=lead_id, phone_e164=tg_phone))
        session.add(
            Document(
                client_id=client_id,
                title="Договор",
                type="contract",
                mime="application/pdf",
                size_bytes=1,
                is_visible_to_client=True,
                filename="a.pdf",
                storage_key="demo",
            )
        )
    contact = (await contacts(sessions, client_id))[0]
    bot = ClientBotService(sessions, SettingsService(sessions, ttl_s=0))
    assert await bot.documents(8801) is None

    await request_service(sessions).create_from_lead(
        who,
        lead_id,
        request_body(
            company=None,
            client_id=client_id,
            contact={"contact_id": contact.id, "use_lead_telegram": tick},
        ),
    )

    assert (await lead_by_id(sessions, lead_id)).client_id == client_id
    async with sessions() as session:
        identity = await repo.get_identity(session, 8801)
    assert identity is not None
    assert (identity.client_id, identity.verified_at is not None) == (
        (client_id, True) if verified else (None, False)
    )
    assert (await bot.documents(8801) is not None) is verified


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


async def confirmed_lead(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    tg_phone: str | None,
    second: bool = False,
) -> tuple[Principal, int, int]:
    """A request that names the company by a typed phone, with the sender's Telegram on it."""
    account, _ = await make_user(sessions, "owner@example.test", ["manager"])
    who = Principal(account.id, "Менеджер", ("manager",))
    client_id = await company(sessions, account.id)
    if second:
        async with sessions() as session, session.begin():
            session.add(ClientContact(client_id=client_id, full_name="Второй", email=EMAIL))
    lead_id = post(client, settings, phone=PHONE)["lead_id"]
    async with sessions() as session, session.begin():
        session.add(TelegramIdentity(tg_user_id=8802, lead_id=lead_id, phone_e164=tg_phone))
    return who, client_id, lead_id


async def handed_over(
    sessions: async_sessionmaker[AsyncSession], who: Principal, client_id: int, lead_id: int
) -> dict[str, int | None]:
    """Contact name → Telegram, as the hand-over to ERP and the invitations see it."""
    fake = FakeErpClient()
    assert await ErpHandoffService(sessions, fake).run(client_id, lead_id, who.user_id) == "done"
    (call,) = fake.calls
    result = {c.name: c.telegram_user_id for c in call.contacts}
    async with sessions() as session:
        for row in await contacts(sessions, client_id):
            assert await contact_telegram(session, row) == result[row.full_name]
    return result


async def create(
    sessions: async_sessionmaker[AsyncSession],
    who: Principal,
    client_id: int,
    lead_id: int,
    contact: dict[str, Any],
) -> None:
    body = request_body(company=None, client_id=client_id, contact=contact)
    await request_service(sessions).create_from_lead(who, lead_id, body)


@pytest.mark.parametrize(
    ("tg_phone", "handed"),
    [(None, None), ("+998901119999", None), (PHONE, 8802)],
)
async def test_the_company_alone_gives_no_contact_the_leads_telegram(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    tg_phone: str | None,
    handed: int | None,
) -> None:
    who, client_id, lead_id = await confirmed_lead(
        client, sessions, live_settings, tg_phone=tg_phone
    )
    primary = (await contacts(sessions, client_id))[0]

    await create(sessions, who, client_id, lead_id, {"contact_id": primary.id})

    assert await handed_over(sessions, who, client_id, lead_id) == {"Демо Контакт": handed}


@pytest.mark.parametrize("tick", [False, True])
async def test_only_the_tick_gives_the_chosen_contact_the_leads_telegram(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    tick: bool,
) -> None:
    who, client_id, lead_id = await confirmed_lead(
        client, sessions, live_settings, tg_phone=None, second=True
    )
    chosen = (await contacts(sessions, client_id))[1]

    await create(
        sessions,
        who,
        client_id,
        lead_id,
        {"contact_id": chosen.id, "use_lead_telegram": tick},
    )

    assert await handed_over(sessions, who, client_id, lead_id) == {
        "Демо Контакт": None,
        "Второй": 8802 if tick else None,
    }
    async with sessions() as session:
        entry = await session.scalar(
            select(AuditLog).where(AuditLog.action == "contact.lead_telegram_confirmed")
        )
    assert (entry is not None) is tick
    if entry is not None:
        assert (entry.actor_user_id, entry.entity_id) == (who.user_id, str(chosen.id))


@pytest.mark.parametrize("tick", [False, True])
async def test_the_leads_telegram_goes_to_one_new_person_at_most(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    tick: bool,
) -> None:
    # The number Telegram gave is also the primary contact's: the new contact still keeps it alone.
    who, client_id, lead_id = await confirmed_lead(
        client, sessions, live_settings, tg_phone=PHONE if tick else None
    )
    contact = {"full_name": "Новый", "new_person": True, "use_lead_telegram": tick}
    contact["email"] = "new@client.example.uz"

    await create(sessions, who, client_id, lead_id, contact)

    assert await handed_over(sessions, who, client_id, lead_id) == {
        "Демо Контакт": None,
        "Новый": 8802 if tick else None,
    }


@pytest.mark.parametrize("source", ["web", "telegram"])
@pytest.mark.parametrize(("tg_phone", "handed"), [(None, None), (PHONE, 8802)])
async def test_a_company_with_no_contacts_takes_a_leads_telegram_by_its_own_number_only(
    sessions: async_sessionmaker[AsyncSession],
    source: str,
    tg_phone: str | None,
    handed: int | None,
) -> None:
    account, _ = await make_user(sessions, "owner@example.test", ["manager"])
    who = Principal(account.id, "Менеджер", ("manager",))
    async with sessions() as session, session.begin():
        row = Client(name="Демо Без Контактов", owner_user_id=account.id)
        session.add(row)
        await session.flush()
        lead = Lead(
            display_name="Демо",
            source=source,
            stage="in_progress",
            owner_mode="human",
            assigned_user_id=account.id,
            client_id=row.id,
            consent_given_at=datetime.now(UTC),
            consent_version="v3",
        )
        session.add(lead)
        await session.flush()
        session.add(TelegramIdentity(tg_user_id=8802, lead_id=lead.id, phone_e164=tg_phone))
        client_id, lead_id = row.id, lead.id
    await _service(sessions, Queue(sessions)).make_customer(who, lead_id, client_id, None)

    assert await handed_over(sessions, who, client_id, lead_id) == {"Демо": handed}


@pytest.mark.parametrize(("shared", "joined"), [(TYPED, False), (PHONE, True)])
async def test_a_shared_number_joins_a_companys_request_only_if_a_contact_has_it(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    shared: str,
    joined: bool,
) -> None:
    account, _ = await make_user(sessions, "owner@example.test", ["manager"])
    who = Principal(account.id, "Менеджер", ("manager",))
    client_id = await company(sessions, account.id, email=EMAIL)
    lead_id = post(client, live_settings, phone=shared, email=EMAIL)["lead_id"]
    primary = (await contacts(sessions, client_id))[0]
    await create(sessions, who, client_id, lead_id, {"contact_id": primary.id})
    await telegram_lead(sessions)

    async with sessions() as session, session.begin():
        identity = await repo.get_identity(session, USER)
        assert identity is not None
        identity.phone_e164 = shared
        merged = await merge_by_phone(session, identity, shared)

    assert (merged is not None) is joined
    async with sessions() as session:
        assert (USER in await client_chats(session, client_id, with_leads=True)) is joined


async def test_no_link_is_offered_for_a_request_of_a_company(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    account, password = await make_user(sessions, "owner@example.test", ["manager"])
    client_id = await company(sessions, account.id)
    lead_id = post(client, live_settings)["lead_id"]
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        lead.client_id = client_id
    auth = login(client, account.email, password)

    refused = client.post(f"/api/v1/leads/{lead_id}/bot_link", headers=auth)

    assert refused.status_code == 409
    assert refused.json()["details"]["reason"] == "company_lead_no_link"


async def test_the_card_names_who_already_holds_the_leads_telegram(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    owner, password = await make_user(sessions, "owner@example.test", ["manager"])
    client_id = await company(sessions, owner.id)
    lead_id = post(client, live_settings, phone=TYPED)["lead_id"]
    async with sessions() as session, session.begin():
        identity = TelegramIdentity(tg_user_id=8803, lead_id=lead_id)
        session.add(identity)
    auth = login(client, owner.email, password)
    assert client.get(f"/api/v1/leads/{lead_id}", headers=auth).json()["messenger_holder"] is None
    contact = (await contacts(sessions, client_id))[0]
    async with sessions() as session, session.begin():
        row = await session.get(ClientContact, contact.id)
        assert row is not None
        row.telegram_identity_id = identity.id

    card = client.get(f"/api/v1/leads/{lead_id}", headers=auth).json()

    assert card["messenger_holder"] == {
        "contact_id": contact.id,
        "contact_name": "Демо Контакт",
        "client_name": "Демо Партнёр",
    }


@pytest.mark.parametrize(("tg_phone", "verified"), [(None, False), (PHONE, True)])
async def test_making_a_lead_a_client_of_an_existing_company_needs_the_same_basis(
    sessions: async_sessionmaker[AsyncSession], tg_phone: str | None, verified: bool
) -> None:
    account, _ = await make_user(sessions, "owner@example.test", ["manager"])
    who = Principal(account.id, "Менеджер", ("manager",))
    client_id = await company(sessions, account.id)
    async with sessions() as session, session.begin():
        lead = Lead(
            display_name="Демо",
            source="web",
            stage="won",
            owner_mode="human",
            assigned_user_id=account.id,
            consent_given_at=datetime.now(UTC),
            consent_version="v3",
        )
        session.add(lead)
        await session.flush()
        session.add(TelegramIdentity(tg_user_id=8804, lead_id=lead.id, phone_e164=tg_phone))
        lead_id = lead.id

    await _service(sessions, Queue(sessions)).make_customer(who, lead_id, client_id, None)

    async with sessions() as session:
        identity = await repo.get_identity(session, 8804)
    assert identity is not None
    assert (identity.client_id is not None, identity.verified_at is not None) == (
        verified,
        verified,
    )


async def lead_with_chat(
    sessions: async_sessionmaker[AsyncSession], owner: int, tg_user_id: int
) -> int:
    """A lead writing from a chat whose number Telegram never gave."""
    async with sessions() as session, session.begin():
        lead = Lead(
            display_name="Демо",
            source="telegram",
            stage="won",
            owner_mode="human",
            assigned_user_id=owner,
            consent_given_at=datetime.now(UTC),
            consent_version="v3",
        )
        session.add(lead)
        await session.flush()
        session.add(TelegramIdentity(tg_user_id=tg_user_id, lead_id=lead.id))
        return lead.id


async def add_document(sessions: async_sessionmaker[AsyncSession], client_id: int) -> None:
    async with sessions() as session, session.begin():
        session.add(
            Document(
                client_id=client_id,
                title="Договор",
                type="contract",
                mime="application/pdf",
                size_bytes=1,
                is_visible_to_client=True,
                filename="a.pdf",
                storage_key="demo",
            )
        )


async def test_a_company_made_from_a_lead_does_not_open_its_documents_to_that_chat(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """Another person who types the same name joins the card; its documents are not the first
    chat's by the mere fact that the card began with it."""
    account, _ = await make_user(sessions, "owner@example.test", ["manager"])
    who = Principal(account.id, "Менеджер", ("manager",))
    first = await lead_with_chat(sessions, account.id, 8805)
    made = await _service(sessions, Queue(sessions)).make_customer(who, first, None, "Демо Партнёр")
    second = await lead_with_chat(sessions, account.id, 8806)
    result = await request_service(sessions).create_from_lead(
        who,
        second,
        request_body(
            company={"name": "Демо Партнёр", "inn": "301234567"},
            contact={"full_name": "Демо Другой", "phone": TYPED},
        ),
    )
    assert result.client_id == made
    await add_document(sessions, made)

    bot = ClientBotService(sessions, SettingsService(sessions, ttl_s=0))
    assert await bot.documents(8805) is None


async def test_the_tick_verifies_the_chat_of_a_lead_that_is_already_the_companys(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    account, _ = await make_user(sessions, "owner@example.test", ["manager"])
    who = Principal(account.id, "Менеджер", ("manager",))
    lead_id = await lead_with_chat(sessions, account.id, 8807)
    made = await _service(sessions, Queue(sessions)).make_customer(who, lead_id, None, "Демо Новая")
    await add_document(sessions, made)
    bot = ClientBotService(sessions, SettingsService(sessions, ttl_s=0))
    assert await bot.documents(8807) is None

    await request_service(sessions).create_from_lead(
        who,
        lead_id,
        request_body(
            company=None,
            client_id=made,
            contact={"full_name": "Демо Контакт", "use_lead_telegram": True},
        ),
    )

    assert await bot.documents(8807) is not None


async def test_a_contact_known_by_the_number_alone_keeps_its_messenger_in_erp(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    account, _ = await make_user(sessions, "owner@example.test", ["manager"])
    client_id = await company(sessions, account.id)
    async with sessions() as session, session.begin():
        session.add(
            TelegramIdentity(
                tg_user_id=8808,
                client_id=client_id,
                verified_at=datetime.now(UTC),
                phone_e164=PHONE,
            )
        )
    contact = (await contacts(sessions, client_id))[0]
    async with sessions() as session:
        row = await session.get(ClientContact, contact.id)
        assert row is not None
        snapshot = await snapshots.contact_snapshot(session, row)

    assert snapshot["telegram_user_id"] == 8808

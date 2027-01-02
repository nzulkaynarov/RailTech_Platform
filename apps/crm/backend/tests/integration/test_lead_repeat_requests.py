"""PL-3: a repeat request does not lose data; channels are glued only by exact matches.

Items: G3 (repeat web request fills empty fields, keeps differing ones as a fact), bot phone merge
carries origin and consent facts, «Новый лид» checks the client's e-mail, a web request from a
client contact attaches to the client's open lead.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.domain.stages import lead_number
from app.main import create_app
from app.models.auth import AuditLog
from app.models.clients import Client, ClientContact
from app.models.leads import Conversation, Lead, LeadNote, TelegramIdentity
from app.models.notices import ClientNotice
from app.services.client_bot import ClientBotService
from app.services.settings import SettingsService
from tests.integration.crm_helpers import escalated_lead, login, make_user
from tests.integration.test_lead_intake import PHONE, web_body

pytestmark = pytest.mark.integration


@pytest.fixture
def client(live_settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(live_settings)) as test_client:
        yield test_client


def post_web(client: TestClient, settings: Settings, **patch: Any) -> int:
    response = client.post("/api/v1/leads/web", json=web_body(settings, **patch))
    assert response.status_code == 202, response.text
    return int(response.json()["lead_id"])


def post_raw(client: TestClient, settings: Settings, **patch: Any) -> dict[str, Any]:
    response = client.post("/api/v1/leads/web", json=web_body(settings, **patch))
    assert response.status_code == 202, response.text
    result: dict[str, Any] = response.json()
    return result


async def one_lead(sessions: async_sessionmaker[AsyncSession], lead_id: int) -> Lead:
    async with sessions() as session:
        return (await session.scalars(select(Lead).where(Lead.id == lead_id))).one()


async def test_repeat_request_never_writes_contacts_and_keeps_them_as_unverified_fact(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    first = post_web(client, live_settings, email=None, company=None)
    assert (await one_lead(sessions, first)).email is None

    second = post_web(
        client,
        live_settings,
        email="Boss@Rail.uz",
        company="ООО Рельс",
        form="Pricing",
        page="/pos?utm_source=tg",
        utm={"utm_source": "tg", "utm_campaign": "nov"},
        landing_language="en",
    )
    assert second == first
    lead = await one_lead(sessions, first)
    # Matched by phone: the e-mail is unverified and is NOT written; the empty company is.
    assert (lead.email, lead.company_name) == (None, "ООО Рельс")
    fact = lead.qualification["repeat_requests"][-1]
    assert fact["kind"] == "repeat"
    assert fact["filled"] == ["company_name"]
    assert fact["new_contacts"] == {"email": "boss@rail.uz"}
    assert fact["unverified"] is True
    assert fact["form"] == "pricing"
    assert fact["page"] == "/pos"
    assert fact["utm"] == {"utm_source": "tg", "utm_campaign": "nov"}
    assert fact["landing_language"] == "en"
    assert fact["consent_version"] == "web-form"

    # Third request: stored company differs — not overwritten, kept as a fact and in the note.
    third = post_web(client, live_settings, email="other@rail.uz", company="Другая", text="Ещё раз")
    assert third == first
    lead = await one_lead(sessions, first)
    assert (lead.email, lead.company_name) == (None, "ООО Рельс")
    fact = lead.qualification["repeat_requests"][-1]
    assert fact["new_contacts"] == {"email": "other@rail.uz", "company_name": "Другая"}
    assert fact["filled"] == []
    async with sessions() as session:
        notes = (await session.scalars(select(LeadNote).order_by(LeadNote.id))).all()
        audit = (
            await session.scalars(
                select(AuditLog).where(AuditLog.action == "lead.web_request").order_by(AuditLog.id)
            )
        ).all()
    assert "other@rail.uz" in notes[-1].text
    assert "Ещё раз" not in notes[-1].text  # the text is the message, not repeated in the note
    assert notes[-1].visible_to_bot is False
    assert audit[0].after is not None
    assert audit[0].after["filled"] == {"company_name": "ООО Рельс"}
    assert audit[1].after is not None
    assert audit[1].after["new_contacts"] == {"email": "other@rail.uz", "company_name": "Другая"}

    manager, password = await make_user(sessions, "pl3-mgr@railtech.uz", ["manager"])
    detail = client.get(
        f"/api/v1/leads/{first}", headers=login(client, manager.email, password)
    ).json()
    assert len(detail["qualification"]["repeat_requests"]) == 2


ATTACKER_PHONE = "+998935557777"


async def test_phone_not_written_by_email_match_and_bot_share_does_not_merge(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    """Hostile: knows the victim's e-mail, adds his own phone, then shares it in the bot."""
    victim = post_raw(
        client, live_settings, name="Victim", email="victim@corp.uz", phone=None, text="secret"
    )
    again = post_raw(
        client, live_settings, name="X", email="victim@corp.uz", phone=ATTACKER_PHONE, text="hi"
    )
    assert again["lead_id"] == victim["lead_id"]
    lead = await one_lead(sessions, victim["lead_id"])
    assert lead.phone_e164 is None
    assert lead.qualification["repeat_requests"][-1]["new_contacts"] == {
        "phone_e164": ATTACKER_PHONE
    }
    attacker_lead = await escalated_lead(sessions, tg_user_id=6101)
    await ClientBotService(sessions, SettingsService(sessions, ttl_s=0)).save_phone(
        6101, ATTACKER_PHONE
    )
    async with sessions() as session:
        ident = (
            await session.scalars(
                select(TelegramIdentity).where(TelegramIdentity.tg_user_id == 6101)
            )
        ).one()
    assert ident.lead_id == attacker_lead != victim["lead_id"]


async def test_email_not_written_by_phone_match_and_no_confirmation_to_it(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    victim = post_raw(client, live_settings, name="Victim", email=None, phone="+998901112233")
    post_raw(
        client,
        live_settings,
        name="X",
        email="evil@attacker.uz",
        phone="+998901112233",
        company="Evil LLC",
    )
    async with sessions() as session:
        lead = (await session.scalars(select(Lead).where(Lead.id == victim["lead_id"]))).one()
        notices = (
            await session.scalars(select(ClientNotice).where(ClientNotice.lead_id == lead.id))
        ).all()
        mails = await session.scalar(
            text("SELECT count(*) FROM email_log WHERE to_email = 'evil@attacker.uz'")
        )
    assert lead.email is None
    assert not [n for n in notices if n.channel in ("email", "both") and n.status == "queued"]
    assert not mails


async def test_client_phone_with_foreign_email_is_not_attached_and_reveals_nothing(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    cid, client_lead = await seed_client(sessions, "ООО Жертва", phone="+998937770001")
    assert client_lead is not None
    receipt = post_raw(
        client, live_settings, name="X", phone="+998937770001", email="evil@attacker.uz", text="hi"
    )
    # Phone matches the client contact, e-mail does not belong to it: no attach, new lead.
    assert receipt["lead_id"] not in (None, client_lead)
    victim_lead = await one_lead(sessions, client_lead)
    assert (victim_lead.email, victim_lead.phone_e164) == (None, None)
    assert "repeat_requests" not in victim_lead.qualification
    fresh = await one_lead(sessions, receipt["lead_id"])
    dup = fresh.qualification["possible_duplicates"][-1]
    assert dup["client_ids"] == [cid]


async def test_bot_phone_merge_carries_origin_and_consent_facts(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """The survivor (earlier card) has no origin and no consent version; the absorbed Telegram
    card has them — they are carried, not dropped."""
    async with sessions() as session, session.begin():
        survivor = Lead(
            display_name="Звонок",
            source="phone",
            stage="in_progress",
            owner_mode="human",
            phone_e164=PHONE,
        )
        session.add(survivor)
        await session.flush()
        survivor_id = survivor.id
    tg_id = await escalated_lead(sessions, tg_user_id=5101)
    async with sessions() as session, session.begin():
        tg = (await session.scalars(select(Lead).where(Lead.id == tg_id))).one()
        tg.source_form, tg.source_page = "bot-start", "/pos"
        tg.source_utm = {"utm_source": "tg"}
        tg.source_lang = "ru"
        tg.consent_version, tg.consent_method = "v3", None
    await ClientBotService(sessions, SettingsService(sessions, ttl_s=0)).save_phone(5101, PHONE)

    lead = await one_lead(sessions, survivor_id)
    assert (lead.source_form, lead.source_page, lead.source_lang) == ("bot-start", "/pos", "ru")
    assert lead.source_utm == {"utm_source": "tg"}
    assert lead.consent_given_at is not None
    assert lead.consent_version == "v3"


async def test_manual_lead_conflicts_with_client_by_email(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    manager, password = await make_user(sessions, "pl3-new@railtech.uz", ["manager"])
    async with sessions() as session, session.begin():
        row = Client(name="ООО Почта")
        session.add(row)
        await session.flush()
        session.add(ClientContact(client_id=row.id, full_name="К", email="Buyer@Client.uz"))
        client_id = row.id
    response = client.post(
        "/api/v1/leads",
        json={"source": "email", "name": "Новый", "email": "buyer@client.uz"},
        headers=login(client, manager.email, password),
    )
    assert response.status_code == 409
    assert response.json()["details"] == {
        "reason": "client_exists",
        "client_id": client_id,
        "client_name": "ООО Почта",
        "field": "email",
    }


async def seed_client(
    sessions: async_sessionmaker[AsyncSession],
    name: str,
    *,
    phone: str | None = None,
    email: str | None = None,
    open_lead: bool = True,
) -> tuple[int, int | None]:
    async with sessions() as session, session.begin():
        row = Client(name=name)
        session.add(row)
        await session.flush()
        session.add(ClientContact(client_id=row.id, full_name="К", phone_e164=phone, email=email))
        lead_id = None
        if open_lead:
            lead = Lead(display_name=name, source="phone", stage="in_progress", client_id=row.id)
            session.add(lead)
            await session.flush()
            lead_id = lead.id
        return row.id, lead_id


async def lead_count(sessions: async_sessionmaker[AsyncSession]) -> int:
    async with sessions() as session:
        return len((await session.scalars(select(Lead.id))).all())


async def test_web_request_from_client_contact_attaches_to_open_lead(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    _, lead_id = await seed_client(sessions, "ООО Клиент", email="buyer@client.uz")
    assert lead_id is not None
    receipt = post_raw(
        client, live_settings, email="Buyer@Client.uz", phone=None, form="site-customer"
    )
    # The anonymous answer does not reveal the client's lead.
    assert receipt["lead_id"] is None
    assert receipt["request_number"] is None
    assert await lead_count(sessions) == 1
    lead = await one_lead(sessions, lead_id)
    fact = lead.qualification["repeat_requests"][-1]
    assert (fact["kind"], fact["form"]) == ("client_contact", "site-customer")
    assert "possible_duplicates" not in lead.qualification
    async with sessions() as session:
        notes = (await session.scalars(select(LeadNote).where(LeadNote.lead_id == lead_id))).all()
    # Only the contacts new to the card are noted, not a second copy of the request text.
    assert [n.text for n in notes] == ["[web] [new contacts — email: buyer@client.uz]"]
    manager, password = await make_user(sessions, "client-msg-mgr@railtech.uz", ["manager"])
    me = login(client, manager.email, password)
    feed = client.get(f"/api/v1/leads/{lead_id}/messages", headers=me).json()
    assert [(m["role"], m["channel"]) for m in feed] == [("lead", "web")]  # bot/manager sent none
    # Nobody leads this client's lead: it waits in "No manager", not nowhere.
    inbox = client.get("/api/v1/inbox", headers=me).json()
    assert [row["id"] for row in inbox["unassigned"]] == [lead_id]
    assert (await one_lead(sessions, lead_id)).last_lead_msg_at is not None


async def test_web_request_from_client_contact_not_attached_when_not_exact(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    # Other role (partner form): lead is created, possible duplicate recorded.
    cid, existing = await seed_client(sessions, "ООО Один", email="one@client.uz")
    partner = post_web(
        client, live_settings, email="one@client.uz", phone=None, form="site-partner"
    )
    assert partner != existing
    lead = await one_lead(sessions, partner)
    dup = lead.qualification["possible_duplicates"][-1]
    assert (dup["reason"], dup["client_ids"]) == ("other_role", [cid])

    # Client without an open lead: lead is created, suggestion recorded.
    cid2, _ = await seed_client(sessions, "ООО Два", email="two@client.uz", open_lead=False)
    created = post_web(client, live_settings, email="two@client.uz", phone=None)
    dup2 = (await one_lead(sessions, created)).qualification["possible_duplicates"][-1]
    assert (dup2["reason"], dup2["client_ids"]) == ("no_open_lead", [cid2])

    # Phone belongs to one client, e-mail to another: ambiguous, never attached.
    a, a_lead = await seed_client(sessions, "ООО А", phone="+998935550001")
    b, b_lead = await seed_client(sessions, "ООО Б", email="b@client.uz")
    mixed = post_web(client, live_settings, phone="+998935550001", email="b@client.uz")
    assert mixed not in (a_lead, b_lead)
    dup3 = (await one_lead(sessions, mixed)).qualification["possible_duplicates"][-1]
    assert (dup3["reason"], dup3["client_ids"]) == ("ambiguous", [a, b])


async def _last_note_text(sessions: async_sessionmaker[AsyncSession], lead_id: int) -> str:
    async with sessions() as session:
        return str(
            await session.scalar(
                text(
                    "SELECT text FROM lead_notes "
                    "WHERE lead_id = :i AND user_id IS NULL ORDER BY id DESC LIMIT 1"
                ),
                {"i": lead_id},
            )
        )


async def _set_stage(sessions: async_sessionmaker[AsyncSession], lead_id: int, stage: str) -> None:
    async with sessions() as session, session.begin():
        await session.execute(
            text("UPDATE leads SET stage = :s WHERE id = :i"), {"s": stage, "i": lead_id}
        )


@pytest.mark.parametrize("stage", ["lost", "unresponsive", "won", "customer"])
async def test_web_request_after_closed_lead_creates_new_lead_linked_to_previous(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    stage: str,
) -> None:
    closed = post_web(client, live_settings)
    await _set_stage(sessions, closed, stage)

    second = post_web(client, live_settings, email=None)

    assert second != closed
    lead = await one_lead(sessions, second)
    assert (lead.stage, lead.owner_mode) == ("new", "paused")
    fact = lead.qualification["previous_leads"][-1]
    assert (fact["lead_id"], fact["stage"]) == (closed, stage)
    labels = {
        "lost": "Отказ",
        "unresponsive": "Без ответа",
        "won": "Клиент",
        "customer": "Клиент",
    }
    note = await _last_note_text(sessions, second)
    assert (
        note
        == f"Этот человек уже обращался: прежний лид L-{closed:04d} (стадия «{labels[stage]}»)."
    )
    # The closed card gets no note and no repeat fact: the request is not lost in it.
    old = await one_lead(sessions, closed)
    assert old.notes_count == 0
    assert "repeat_requests" not in (old.qualification or {})


async def test_web_request_goes_to_open_lead_even_when_older_one_is_closed(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    closed = post_web(client, live_settings)
    await _set_stage(sessions, closed, "lost")
    open_lead = post_web(client, live_settings)
    assert open_lead != closed

    again = post_web(client, live_settings)

    assert again == open_lead
    assert await lead_count(sessions) == 2
    # Only the link note to the closed lead: the repeat request is a message, not a note.
    assert (await one_lead(sessions, open_lead)).notes_count == 1


async def test_web_request_to_open_lead_has_no_previous_link(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    first = post_web(client, live_settings)
    assert post_web(client, live_settings) == first
    assert "previous_leads" not in ((await one_lead(sessions, first)).qualification or {})


async def test_web_request_goes_to_newest_of_two_open_leads(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    older = post_web(client, live_settings)
    await _set_stage(sessions, older, "customer")
    newer = post_web(client, live_settings)
    await _set_stage(sessions, newer, "engaged")
    newest = post_web(client, live_settings)  # goes to the open one, not to the old customer
    assert newest == newer
    third_old = post_web(client, live_settings)
    assert third_old == newer
    assert (await one_lead(sessions, older)).notes_count == 0


async def test_web_request_goes_to_younger_of_two_open_leads(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    older = post_web(client, live_settings)
    await _set_stage(sessions, older, "customer")
    younger = post_web(client, live_settings)  # a new lead: the older one is closed
    assert younger != older
    await _set_stage(sessions, older, "new")  # both open now: older `new`, younger `engaged`
    await _set_stage(sessions, younger, "engaged")
    assert post_web(client, live_settings) == younger
    assert (await one_lead(sessions, older)).notes_count == 0


async def test_web_request_after_closed_lead_leaves_a_note_with_the_link(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    closed = post_web(client, live_settings)
    await _set_stage(sessions, closed, "won")
    second = post_web(client, live_settings)
    lead = await one_lead(sessions, second)
    async with sessions() as session:
        notes = (await session.scalars(select(LeadNote).where(LeadNote.lead_id == second))).all()
    assert lead.notes_count == len(notes) == 1
    assert f"{lead_number(closed)} (стадия «Клиент»)" in notes[0].text
    assert notes[0].user_id is None
    assert notes[0].visible_to_bot is False


async def test_web_request_from_client_contact_skips_closed_lead_of_client(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    _, lead_id = await seed_client(sessions, "ООО Клиент", email="buyer@client.uz")
    assert lead_id is not None
    await _set_stage(sessions, lead_id, "customer")
    new_id = post_web(
        client, live_settings, email="buyer@client.uz", phone=None, form="site-customer"
    )
    assert new_id != lead_id
    assert (await one_lead(sessions, lead_id)).notes_count == 0


async def test_repeat_web_request_is_an_incoming_message_and_lead_waits_for_reply(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    lead_id = post_web(client, live_settings)
    manager, password = await make_user(sessions, "repeat-msg-mgr@railtech.uz", ["manager"])
    me = login(client, manager.email, password)
    # The manager took the lead and answered: nothing waits for a reply.
    async with sessions() as session, session.begin():
        await session.execute(
            text(
                "UPDATE leads SET owner_mode = 'human', assigned_user_id = :u,"
                " last_lead_msg_at = now() - interval '2 hours',"
                " last_human_msg_at = now() - interval '1 hour' WHERE id = :i"
            ),
            {"u": manager.id, "i": lead_id},
        )
    assert client.get("/api/v1/inbox", headers=me).json()["mine"][0]["unread"] is False

    assert post_web(client, live_settings, text="Нужна ещё партия") == lead_id
    assert post_web(client, live_settings, text="И третий вопрос") == lead_id

    mine = client.get("/api/v1/inbox", headers=me).json()["mine"]
    assert [row["id"] for row in mine] == [lead_id]
    assert mine[0]["unread"] is True
    lead = await one_lead(sessions, lead_id)
    assert lead.last_human_msg_at is not None
    assert lead.last_lead_msg_at is not None
    assert lead.last_lead_msg_at > lead.last_human_msg_at
    feed = client.get(f"/api/v1/leads/{lead_id}/messages", headers=me).json()
    assert [(m["role"], m["channel"], m["text"]) for m in feed] == [
        ("lead", "web", "Нужна интеграция POS с 1С"),
        ("lead", "web", "Нужна ещё партия"),
        ("lead", "web", "И третий вопрос"),
    ]
    async with sessions() as session:
        web_chats = (
            await session.scalars(select(Conversation).where(Conversation.lead_id == lead_id))
        ).all()
    assert [(c.channel, c.tg_chat_id) for c in web_chats] == [("web", None)]


async def test_repeat_web_request_to_bot_lead_without_manager_goes_to_no_manager(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    lead_id = post_web(client, live_settings)
    manager, password = await make_user(sessions, "bot-lead-mgr@railtech.uz", ["manager"])
    me = login(client, manager.email, password)
    # Telegram-like lead: the bot leads, nobody is assigned, no web first-response deadline (a bot
    # lead with a live deadline is a web request the bot answers by the link — it stays in the
    # manager views, WEB-LEAD-TG-BOT).
    async with sessions() as session, session.begin():
        await session.execute(
            text(
                "UPDATE leads SET owner_mode = 'bot', assigned_user_id = NULL, "
                "first_response_due_at = NULL WHERE id = :i"
            ),
            {"i": lead_id},
        )
    empty: dict[str, list[object]] = {"escalations": [], "mine": [], "unassigned": []}
    assert client.get("/api/v1/inbox", headers=me).json() == empty

    assert post_web(client, live_settings, text="Повтор для бота") == lead_id

    inbox = client.get("/api/v1/inbox", headers=me).json()
    assert [row["id"] for row in inbox["unassigned"]] == [lead_id]
    lead = await one_lead(sessions, lead_id)
    assert lead.owner_mode == "paused"
    assert lead.last_lead_msg_at is not None
    assert lead.last_human_msg_at is None
    feed = client.get(f"/api/v1/leads/{lead_id}/messages", headers=me).json()
    assert [(m["role"], m["channel"], m["text"]) for m in feed] == [
        ("lead", "web", "Нужна интеграция POS с 1С"),
        ("lead", "web", "Повтор для бота"),
    ]  # the bot did not answer the web channel
    notes = client.get(f"/api/v1/leads/{lead_id}/notes", headers=me).json()
    assert notes == []  # no second copy of the text

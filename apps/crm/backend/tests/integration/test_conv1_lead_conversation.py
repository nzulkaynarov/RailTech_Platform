"""CONV-1: the letters of a client are one conversation with the lead.

The lead «Переписка» shows every inbound letter linked to the lead (a view over `inbound_mail`);
a later letter of an open lead joins it at ingest; the reply goes where the client wrote last and
keeps the Cc participants. Addresses, texts and names are made up.
"""

from email.message import EmailMessage
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.domain.inbound_folders import FolderSetting
from app.integrations.imap import FetchedMessage
from app.models.email import EmailLog
from app.models.inbound_mail import InboundMail
from app.models.leads import Conversation, Lead, Message
from app.security.principal import Principal
from app.security.secrets_store import SecretCipher, SecretsStore
from app.services.inbound_mail_ingest import InboundMailIngest
from app.services.lead_thread import MAIL_ITEM_BASE
from tests.fake_imap import PlainClient
from tests.integration.crm_helpers import make_user
from tests.integration.test_ch1_reply_channel import client as ch1_client  # noqa: F401
from tests.integration.test_ch1_reply_channel import connect_smtp, taken_web_lead

pytestmark = pytest.mark.integration

PDF = b"%PDF-1.4 conv1"
FOLDER = FolderSetting("INBOX")
CLIENT = "a@rail.uz"  # the address of the web lead made by `taken_web_lead`


def letter(
    msg_id: str,
    *,
    sender: str = CLIENT,
    subject: str = "Запрос КП на шпалы",
    body: str = "Просим КП на шпалы, 200 шт.",
    reply_to: str | None = None,
    cc: str | None = None,
    attach: bool = False,
) -> bytes:
    msg = EmailMessage()
    msg["From"] = f"Покупатель <{sender}>"
    msg["To"] = "crm@railtech.test"  # our own address: the SMTP sender of `connect_smtp`
    if cc:
        msg["Cc"] = cc
    msg["Subject"] = subject
    msg["Message-ID"] = f"<{msg_id}>"
    if reply_to:
        msg["In-Reply-To"] = f"<{reply_to}>"
        msg["References"] = f"<{reply_to}>"
    msg.set_content(body)
    if attach:
        msg.add_attachment(PDF, maintype="application", subtype="pdf", filename="счёт.pdf")
    return msg.as_bytes().replace(b"\n", b"\r\n")


class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    async def put(self, bucket: str, key: str, data: bytes, content_type: str) -> None:
        self.objects[f"{bucket}/{key}"] = data

    async def get(self, bucket: str, key: str) -> bytes:
        return self.objects[f"{bucket}/{key}"]


class Env:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], client: TestClient) -> None:
        self.sessions = sessions
        self.http = client
        container = client.app.state.container  # type: ignore[attr-defined]
        self.container = container
        self.storage = FakeStorage()
        container.__dict__["storage"] = self.storage
        self.told: list[int] = []
        self._uid = 0

        async def told(lead_id: int) -> None:
            self.told.append(lead_id)

        self.ingest = InboundMailIngest(
            sessions,
            SecretsStore(sessions, SecretCipher("k" * 64)),
            container.settings_service,
            PlainClient(),
            self.storage,
            container.settings.s3_bucket_attachments,
            on_lead_message=told,
        )

    async def store(self, raw: bytes, *, folder: FolderSetting = FOLDER) -> int:
        self._uid += 1
        mail_id = await self.ingest.store(folder, 1, FetchedMessage(self._uid, raw))
        assert mail_id is not None
        return mail_id

    async def mail(self, mail_id: int) -> InboundMail:
        async with self.sessions() as session:
            row = await session.get(InboundMail, mail_id)
        assert row is not None
        return row

    async def lead(self, lead_id: int) -> Lead:
        async with self.sessions() as session:
            row = await session.get(Lead, lead_id)
        assert row is not None
        return row

    def thread(self, lead_id: int, headers: dict[str, str]) -> list[dict[str, Any]]:
        response = self.http.get(f"/api/v1/leads/{lead_id}/messages", headers=headers)
        assert response.status_code == 200, response.text
        return list(response.json())

    def card(self, lead_id: int, headers: dict[str, str]) -> dict[str, Any]:
        response = self.http.get(f"/api/v1/leads/{lead_id}", headers=headers)
        assert response.status_code == 200, response.text
        return dict(response.json())


@pytest.fixture
def env(request: pytest.FixtureRequest, sessions: async_sessionmaker[AsyncSession]) -> Env:
    return Env(sessions, request.getfixturevalue("ch1_client"))


async def mail_lead(env: Env, sender: str, name: str) -> tuple[int, dict[str, str], int]:
    """A letter from `sender` made into a lead by a clerk, then taken by a manager: (lead id,
    manager headers, id of the root letter)."""
    from tests.integration.crm_helpers import login

    root_id = await env.store(letter(f"root-{name}@client.test", sender=sender, attach=True))
    clerk, _ = await make_user(env.sessions, f"clerk-{name}@railtech.uz", ["viewer"])
    who = Principal(clerk.id, "Делопроизводитель", ("viewer",))
    created = await env.container.inbound_mail.create_lead(who, root_id)
    manager, password = await make_user(env.sessions, f"mgr-{name}@railtech.uz", ["manager"])
    me = login(env.http, manager.email, password)
    taken = env.http.post(f"/api/v1/leads/{created.lead_id}/actions/take", headers=me)
    assert taken.status_code == 200, taken.text
    return created.lead_id, me, root_id


async def test_lead_made_from_a_letter_shows_the_letter_once_with_its_text(
    env: Env, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id, me, root_id = await mail_lead(env, "buyer1@client.test", "once")

    items = env.thread(lead_id, me)

    assert len(items) == 1, "the subject-only message must not make a second item"
    (item,) = items
    assert item["id"] == MAIL_ITEM_BASE + root_id
    assert (item["role"], item["channel"]) == ("lead", "email")
    assert item["text"] == "Просим КП на шпалы, 200 шт."
    letter_meta = item["meta"]["letter"]
    assert letter_meta["subject"] == "Запрос КП на шпалы"
    assert letter_meta["from_email"] == "buyer1@client.test"
    assert [a["name"] for a in item["attachments"]] == ["счёт.pdf"]
    # The file is the stored object of the mail, served through the lead route.
    file = env.http.get(f"/api/v1/leads/{lead_id}/messages/{item['id']}/attachments/0", headers=me)
    assert (file.status_code, file.content) == (200, PDF)
    async with sessions() as session:
        stored = (await session.scalars(select(Message))).all()
    assert len(stored) == 1, "the reference message of «Создать лид» stays; only the view merges"


async def test_old_lead_without_any_message_shows_root_and_thread_children(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    """A lead made by hand or before 2026-12-04 has no letter message: the letters still show
    (root with `lead_id`, a child written before the link rule has no `lead_id` of its own)."""
    lead_id, me = await taken_web_lead(sessions, env.http, live_settings, "old")
    async with sessions() as session, session.begin():
        root = InboundMail(
            message_id="old-root@client.test",
            mailbox="INBOX",
            uidvalidity=1,
            uid=900,
            from_email=CLIENT,
            subject="Прайс на болты",
            text="Нужен прайс.",
            lead_id=lead_id,
        )
        session.add(root)
        await session.flush()
        session.add(
            InboundMail(
                message_id="old-child@client.test",
                mailbox="INBOX",
                uidvalidity=1,
                uid=901,
                from_email=CLIENT,
                subject="Re: Прайс на болты",
                text="И ещё срок поставки.",
                thread_root_id=root.id,
                status="done",
            )
        )
    items = env.thread(lead_id, me)

    texts = [i["text"] for i in items if i["id"] > MAIL_ITEM_BASE]
    assert texts == ["Нужен прайс.", "И ещё срок поставки."]


async def test_threaded_reply_to_a_lead_letter_joins_the_lead_and_wakes_the_manager(
    env: Env, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id, me, root_id = await mail_lead(env, "buyer2@client.test", "thread")
    before = await env.lead(lead_id)

    child_id = await env.store(
        letter(
            "thread-2@client.test",
            sender="buyer2@client.test",
            subject="Re: Запрос КП на шпалы",
            body="Уточняем: нужна доставка.",
            reply_to="root-thread@client.test",
        )
    )

    child, root, after = await env.mail(child_id), await env.mail(root_id), await env.lead(lead_id)
    assert (child.lead_id, child.thread_root_id, child.status) == (lead_id, root_id, "done")
    assert root.status == "done", "the root is not reopened: the lead holds the conversation"
    assert after.last_lead_msg_at is not None
    assert before.last_lead_msg_at is not None
    assert after.last_lead_msg_at > before.last_lead_msg_at
    assert env.told == [lead_id], "the owner is told like after any client message"
    texts = [i["text"] for i in env.thread(lead_id, me)]
    assert texts == ["Просим КП на шпалы, 200 шт.", "Уточняем: нужна доставка."]


async def test_unthreaded_letter_from_the_address_of_one_open_lead_joins_it(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    lead_id, me = await taken_web_lead(sessions, env.http, live_settings, "addr")

    mail_id = await env.store(letter("addr-1@client.test", body="Добрый день, как КП?"))

    row = await env.mail(mail_id)
    assert (row.lead_id, row.status, row.outcome) == (lead_id, "done", "lead")
    assert env.told == [lead_id]
    assert [i["text"] for i in env.thread(lead_id, me)] == ["Добрый день, как КП?"]


async def test_two_open_leads_of_the_address_keep_the_letter_in_the_queue(
    env: Env, sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with sessions() as session, session.begin():
        for name in ("Первый", "Второй"):
            session.add(
                Lead(
                    display_name=name,
                    language="ru",
                    stage="new",
                    owner_mode="paused",
                    source="email",
                    email=CLIENT,
                )
            )

    mail_id = await env.store(letter("amb-1@client.test"))

    row = await env.mail(mail_id)
    assert (row.lead_id, row.status) == (None, "new"), "ambiguous: a clerk decides"
    assert row.matched_lead_id is not None
    assert env.told == []


async def test_closed_lead_keeps_the_letter_in_the_queue(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    lead_id, _ = await taken_web_lead(sessions, env.http, live_settings, "closed")
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        lead.stage = "lost"

    mail_id = await env.store(letter("closed-1@client.test"))

    row = await env.mail(mail_id)
    assert (row.lead_id, row.status) == (None, "new")
    assert env.told == []


async def test_forged_sender_is_not_linked_by_the_address_alone(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    from app.services import inbound_mail_lead as link

    lead_id, _ = await taken_web_lead(sessions, env.http, live_settings, "forged")
    async with sessions() as session, session.begin():
        assert await link.resolve(session, CLIENT, [], None, sender_forged=True) is None
        found = await link.resolve(session, CLIENT, [], None)
        assert found is not None
        assert (found.lead.id, found.how) == (lead_id, "address")


async def test_answer_to_our_own_letter_joins_the_lead_even_from_another_address(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    """Our Message-ID lives in `email_log` only: the client's colleague answers our letter."""
    await connect_smtp(sessions, env.http)
    lead_id, me = await taken_web_lead(sessions, env.http, live_settings, "sent")
    sent = env.http.post(
        f"/api/v1/leads/{lead_id}/messages", json={"text": "Пришлём КП сегодня"}, headers=me
    )
    assert sent.status_code == 200, sent.text
    async with sessions() as session, session.begin():
        log = (await session.scalars(select(EmailLog).where(EmailLog.ref_kind == "lead"))).one()
        log.message_id = "ours-1@company.test"

    mail_id = await env.store(
        letter(
            "ours-answer@client.test",
            sender="colleague@client.test",
            subject="Re: Нужна интеграция",
            body="Спасибо, ждём.",
            reply_to="ours-1@company.test",
        )
    )

    row = await env.mail(mail_id)
    assert (row.lead_id, row.status) == (lead_id, "done")
    assert env.told == [lead_id]
    assert "Спасибо, ждём." in [i["text"] for i in env.thread(lead_id, me)]


async def test_reply_follows_the_channel_the_client_wrote_last(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    """ADR-0023 §1: a lead with a live Telegram chat answers by e-mail after a letter, and goes
    back to Telegram after a newer Telegram message."""
    lead_id, me = await taken_web_lead(sessions, env.http, live_settings, "via")
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        chat = Conversation(lead_id=lead_id, channel="telegram", tg_chat_id=777001)
        session.add(chat)
        await session.flush()
        session.add(Message(conversation_id=chat.id, role="lead", text="Здравствуйте", meta={}))
    assert env.card(lead_id, me)["reply_via"] == "telegram"

    await env.store(letter("via-1@client.test", body="Пишу письмом."))
    assert env.card(lead_id, me)["reply_via"] == "email"

    async with sessions() as session, session.begin():
        chat_row = (
            await session.scalars(select(Conversation).where(Conversation.channel == "telegram"))
        ).one()
        session.add(Message(conversation_id=chat_row.id, role="lead", text="А теперь тут", meta={}))
    assert env.card(lead_id, me)["reply_via"] == "telegram"


async def test_reply_threads_into_the_latest_letter_and_keeps_the_original_cc(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    await connect_smtp(sessions, env.http)
    lead_id, me = await taken_web_lead(sessions, env.http, live_settings, "cc")
    await env.store(letter("cc-1@client.test", subject="Первое", cc="boss@client.test"))
    await env.store(
        letter(
            "cc-2@client.test",
            subject="Второе: уточнение",
            cc="boss@client.test, buh@client.test, crm@railtech.test",
        )
    )
    card = env.card(lead_id, me)
    assert card["reply_via"] == "email"
    assert card["reply_cc"] == ["boss@client.test", "buh@client.test"], "ours is not a copy"

    sent = env.http.post(
        f"/api/v1/leads/{lead_id}/messages",
        json={"text": "Ответ", "cc": ["boss@client.test"]},
        headers=me,
    )
    assert sent.status_code == 200, sent.text

    async with sessions() as session:
        log = (await session.scalars(select(EmailLog).where(EmailLog.ref_kind == "lead"))).one()
    assert log.subject == "Re: Второе: уточнение", "answers the latest letter"
    assert log.thread_headers is not None
    assert log.thread_headers["In-Reply-To"] == "<cc-2@client.test>"
    assert log.thread_headers["Cc"] == "boss@client.test", "the manager removed the others"


async def test_reply_copy_defaults_to_the_original_and_refuses_strangers(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    await connect_smtp(sessions, env.http)
    lead_id, me = await taken_web_lead(sessions, env.http, live_settings, "cc2")
    await env.store(letter("cc2-1@client.test", cc="boss@client.test"))

    stranger = env.http.post(
        f"/api/v1/leads/{lead_id}/messages",
        json={"text": "Ответ", "cc": ["spy@evil.test"]},
        headers=me,
    )
    assert stranger.status_code == 422, stranger.text
    plain = env.http.post(f"/api/v1/leads/{lead_id}/messages", json={"text": "Ответ"}, headers=me)
    assert plain.status_code == 200, plain.text

    async with sessions() as session:
        log = (await session.scalars(select(EmailLog).where(EmailLog.ref_kind == "lead"))).one()
    assert log.thread_headers is not None
    assert log.thread_headers["Cc"] == "boss@client.test", "no `cc` in the request keeps the copy"

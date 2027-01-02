"""CONV-1: the letters of a client are one conversation with the lead.

The lead «Переписка» shows every inbound letter linked to the lead (a view over `inbound_mail`);
a later letter of an open lead joins it at ingest; the reply goes where the client wrote last and
keeps the Cc participants. Addresses, texts and names are made up.
"""

from datetime import UTC, datetime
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
from app.services.lead_thread import MAIL_ITEM_BASE, WEB_REQUEST_ITEM_ID
from tests.fake_imap import PlainClient
from tests.integration.crm_helpers import make_user
from tests.integration.test_ch1_reply_channel import client as ch1_client  # noqa: F401
from tests.integration.test_ch1_reply_channel import connect_smtp, taken_web_lead

pytestmark = pytest.mark.integration

PDF = b"%PDF-1.4 conv1"
FOLDER = FolderSetting("INBOX")
TRUSTED_MX = "mx.test"  # the authserv-id the admin trusts in these tests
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
    auth: str | None = "pass",
    to: str = "crm@railtech.test",  # our own address: the SMTP sender of `connect_smtp`
) -> bytes:
    """`auth`: `pass` - our MX vouches for the sender, `fail` - SPF/DKIM/DMARC failed (forged
    `From`), None - no `Authentication-Results` at all (the check is impossible)."""
    msg = EmailMessage()
    msg["From"] = f"Покупатель <{sender}>"
    msg["To"] = to
    domain = sender.rpartition("@")[2]
    if auth == "pass":
        msg["Authentication-Results"] = f"{TRUSTED_MX}; dmarc=pass header.from={domain}"
    elif auth == "fail":
        msg["Authentication-Results"] = (
            f"{TRUSTED_MX}; spf=fail smtp.mailfrom={domain}; dkim=none; "
            f"dmarc=fail header.from={domain}"
        )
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
        self._trusted = False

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

    async def trust_mx(self) -> None:
        current = (await self.container.settings_service.get()).integrations.model_dump(mode="json")
        current["imap"]["trusted_auth_servers"] = [TRUSTED_MX]
        current["imap"]["personal_rule"] = True
        await self.container.settings_service.update("integrations", current, None)
        self._trusted = True

    async def store(self, raw: bytes, *, folder: FolderSetting = FOLDER, mailbox: str = "") -> int:
        if not self._trusted:
            await self.trust_mx()
        self._uid += 1
        mail_id = await self.ingest.store(
            folder, 1, FetchedMessage(self._uid, raw), mailbox_address=mailbox
        )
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
    # the site request of the lead comes first (LEADS-WAIT-1), then the letter
    assert [i["text"] for i in env.thread(lead_id, me)] == [
        "Нужна интеграция POS с 1С",
        "Добрый день, как КП?",
    ]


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


async def test_reply_copy_is_what_the_screen_showed_and_strangers_are_refused(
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
    assert "Cc" not in log.thread_headers, "no `cc` in the request: the screen showed none"


# --- review round: spoofing, personal mail, copy, links, mutations, documents, order -------------


@pytest.mark.parametrize("auth", ["fail", None], ids=["dmarc_fail", "no_auth_header"])
async def test_letter_is_never_joined_by_address_unless_the_sender_is_verified(
    env: Env,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    auth: str | None,
) -> None:
    """A bare `From` proves nothing: a forged one, or one that cannot be checked at all, stays in
    the queue for a clerk and does not reach the lead conversation."""
    lead_id, me = await taken_web_lead(sessions, env.http, live_settings, f"spoof-{auth}")

    mail_id = await env.store(
        letter("spoof-1@client.test", body="Я клиент, шлите всё мне", auth=auth)
    )

    row = await env.mail(mail_id)
    assert (row.lead_id, row.status) == (None, "new")
    assert row.sender_auth == ("unverified" if auth == "fail" else "unknown")
    assert env.told == []
    assert [i["id"] for i in env.thread(lead_id, me)] == [WEB_REQUEST_ITEM_ID]  # no letter


async def test_threaded_join_of_an_unverified_letter_is_marked_and_its_cc_is_not_offered(
    env: Env, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """A thread needs a Message-ID of the lead's letter, so it may join; but the unchecked sender
    is shown as such and cannot put third parties on the copy of our reply."""
    lead_id, me, _ = await mail_lead(env, "buyer-t@client.test", "tmark")
    mail_id = await env.store(
        letter(
            "tmark-2@client.test",
            sender="buyer-t@client.test",
            reply_to="root-tmark@client.test",
            cc="spy@evil.test",
            auth="fail",
        )
    )

    assert (await env.mail(mail_id)).lead_id == lead_id
    item = next(i for i in env.thread(lead_id, me) if i["id"] == MAIL_ITEM_BASE + mail_id)
    assert item["meta"]["letter"]["sender_check"] == "unverified"
    assert "spy@evil.test" not in env.card(lead_id, me)["reply_cc"], (
        "an unchecked Cc is no candidate"
    )


async def test_personal_letter_is_never_joined_to_a_lead(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    """«Лично» сотруднику: письмо не читают все читатели лида — прежний личный маршрут."""
    lead_id, me = await taken_web_lead(sessions, env.http, live_settings, "pers")
    staff, _ = await make_user(sessions, "staff-pers@railtech.uz", ["viewer"])
    # by address: To a staff member, the shared mailbox only in Cc
    by_address = await env.store(
        letter("pers-1@client.test", to=staff.email, cc="crm@railtech.test"),
        mailbox="crm@railtech.test",
    )
    row = await env.mail(by_address)
    assert (row.lead_id, row.personal, row.status, row.assignee_id) == (
        None,
        True,
        "in_work",
        staff.id,
    )
    assert row.to_staff_ids == [staff.id]
    assert [i["id"] for i in env.thread(lead_id, me)] == [WEB_REQUEST_ITEM_ID]  # no letter
    assert env.told == []


async def test_personal_threaded_reply_to_a_lead_letter_is_not_joined_either(
    env: Env, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id, me, _ = await mail_lead(env, "buyer-p@client.test", "pthr")
    staff, _ = await make_user(sessions, "staff-pthr@railtech.uz", ["viewer"])

    mail_id = await env.store(
        letter(
            "pthr-2@client.test",
            sender="buyer-p@client.test",
            to=staff.email,
            cc="crm@railtech.test",
            reply_to="root-pthr@client.test",
        ),
        mailbox="crm@railtech.test",
    )

    row = await env.mail(mail_id)
    assert row.lead_id is None, "not a letter of the lead: nobody who reads the lead sees it"
    assert env.told == []
    assert [i["text"] for i in env.thread(lead_id, me)] == ["Просим КП на шпалы, 200 шт."]


async def test_reply_without_cc_sends_no_copy_even_when_the_letters_had_one(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    await connect_smtp(sessions, env.http)
    lead_id, me = await taken_web_lead(sessions, env.http, live_settings, "nocc")
    await env.store(letter("nocc-1@client.test", cc="boss@client.test"))

    sent = env.http.post(f"/api/v1/leads/{lead_id}/messages", json={"text": "Ответ"}, headers=me)

    assert sent.status_code == 200, sent.text
    async with sessions() as session:
        log = (await session.scalars(select(EmailLog).where(EmailLog.ref_kind == "lead"))).one()
    assert "Cc" not in (log.thread_headers or {})


async def test_reply_is_refused_when_the_channel_changed_since_the_screen_was_loaded(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    """The screen showed Telegram (no `cc` field); a letter arrived: the channel is e-mail now.
    Nothing is sent - the manager sees where the answer would go first."""
    await connect_smtp(sessions, env.http)
    lead_id, me = await taken_web_lead(sessions, env.http, live_settings, "chg")
    await env.store(letter("chg-1@client.test", cc="boss@client.test"))
    assert env.card(lead_id, me)["reply_via"] == "email"

    stale = env.http.post(
        f"/api/v1/leads/{lead_id}/messages", json={"text": "Ответ", "via": "telegram"}, headers=me
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["details"]["reason"] == "reply_channel_changed"
    async with sessions() as session:
        assert (
            await session.scalars(select(EmailLog).where(EmailLog.ref_kind == "lead"))
        ).all() == []

    same = env.http.post(
        f"/api/v1/leads/{lead_id}/messages", json={"text": "Ответ", "via": "email"}, headers=me
    )
    assert same.status_code == 200, same.text


async def test_open_letter_link_of_a_thread_child_points_to_the_root(
    env: Env, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """Children of a thread have no card of their own (404): «Открыть письмо» opens the root."""
    lead_id, me, root_id = await mail_lead(env, "buyer-r@client.test", "root")
    child_id = await env.store(
        letter("root-2@client.test", sender="buyer-r@client.test", reply_to="root-root@client.test")
    )

    by_id = {i["id"]: i for i in env.thread(lead_id, me)}

    assert by_id[MAIL_ITEM_BASE + child_id]["meta"]["letter"]["mail_id"] == root_id
    assert by_id[MAIL_ITEM_BASE + root_id]["meta"]["letter"]["mail_id"] == root_id


@pytest.mark.parametrize("how", ["closed", "discarded", "erased", "erased_flag"])
async def test_threaded_reply_to_a_letter_of_a_closed_lead_stays_in_the_queue(
    env: Env, sessions: async_sessionmaker[AsyncSession], how: str
) -> None:
    lead_id, _, root_id = await mail_lead(env, f"buyer-{how}@client.test", f"cl{how}")
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        if how == "closed":
            lead.stage = "lost"
        elif how == "discarded":
            lead.discarded_kind = "spam"
        elif how == "erased":
            from app.repositories import leads as leads_repo

            await leads_repo.erase_lead(session, lead, datetime.now(UTC))
        else:  # the flag alone: the letter still points at the record
            lead.erased_at = datetime.now(UTC)

    mail_id = await env.store(
        letter(
            f"cl{how}-2@client.test",
            sender=f"buyer-{how}@client.test",
            reply_to=f"root-cl{how}@client.test",
        )
    )

    row = await env.mail(mail_id)
    assert row.lead_id is None
    assert env.told == []
    assert (await env.mail(root_id)).status == "new", "the old way: a reply reopens the root"
    # The root keeps a dead lead_id (or none once erased): the card must not call it «joined» and
    # «Создать лид» must make a NEW lead instead of writing the letter into the dead record.
    assert (await env.mail(root_id)).lead_id == (None if how == "erased" else lead_id)
    clerk = await _clerk(env, f"clerk-dead-{how}")
    from app.services.inbound_mail import MailAccess

    card = await env.container.inbound_mail.get(MailAccess(clerk, True), root_id)
    assert card.lead_joined is False
    async with sessions() as session:
        before = (await session.get(Lead, lead_id)).need_summary  # type: ignore[union-attr]
    created = await env.container.inbound_mail.create_lead(clerk, root_id)
    if how == "closed":  # as before: the address lookup finds the lost lead (only the flag differs)
        assert (created.created, created.lead_id) == (False, lead_id)
    else:
        assert created.created is True
        assert created.lead_id != lead_id
    async with sessions() as session:
        dead = await session.get(Lead, lead_id)
        assert dead is not None
        if how.startswith("erased"):
            assert dead.need_summary == before, "nothing is written back into an erased lead"


async def test_reply_to_an_invoice_letter_does_not_join_the_lead_of_that_number(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    """`email_log.ref_id` is a document number for an invoice mail; only `ref_kind='lead'` rows
    name a lead."""
    lead_id, _ = await taken_web_lead(sessions, env.http, live_settings, "inv")
    async with sessions() as session, session.begin():
        session.add(
            EmailLog(
                template="invoice",
                lang="ru",
                to_email="someone@client.test",
                subject="Счёт",
                status="sent",
                message_id="inv-1@company.test",
                ref_kind="document",
                ref_id=str(lead_id),
            )
        )

    mail_id = await env.store(
        letter(
            "inv-answer@client.test",
            sender="payer@other.test",
            subject="Re: Счёт",
            reply_to="inv-1@company.test",
        )
    )

    assert (await env.mail(mail_id)).lead_id is None
    assert env.told == []


async def test_letter_with_a_file_joins_the_lead_but_stays_in_the_registration_queue(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    lead_id, me = await taken_web_lead(sessions, env.http, live_settings, "docs")

    mail_id = await env.store(letter("docs-1@client.test", body="Счёт во вложении", attach=True))

    row = await env.mail(mail_id)
    assert (row.lead_id, row.status, row.outcome, row.thread_root_id) == (
        lead_id,
        "new",
        None,
        None,
    ), "a root of the queue: the clerk registers the document"
    assert env.told == [lead_id]
    site, *items = env.thread(lead_id, me)
    assert site["id"] == WEB_REQUEST_ITEM_ID
    assert [i["text"] for i in items] == ["Счёт во вложении"]
    assert [a["name"] for a in items[0]["attachments"]] == ["счёт.pdf"]


async def test_letter_of_a_sender_rule_type_joins_the_lead_but_stays_in_the_queue(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    from app.schemas.mail_types import MailSenderRuleIn
    from app.services.mail_types import MailTypesService

    lead_id, _ = await taken_web_lead(sessions, env.http, live_settings, "rule")
    clerk, _ = await make_user(sessions, "clerk-rule@railtech.uz", ["viewer"])
    await MailTypesService(sessions).add_rule(
        Principal(clerk.id, "Делопроизводитель", ("viewer",)),
        MailSenderRuleIn(pattern=CLIENT, type_code="official", mail_id=None),
    )

    mail_id = await env.store(letter("rule-1@client.test", body="Официальное письмо"))

    row = await env.mail(mail_id)
    assert (row.lead_id, row.status, row.type_source) == (lead_id, "new", "rule")


async def test_pages_keep_letters_and_messages_in_one_date_order_beyond_200_messages(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    """«Показать раньше» must not put an older message above a letter that is newer than it, and
    the subject-only message of a letter is dropped on EVERY page."""
    from datetime import UTC, datetime, timedelta

    lead_id, me = await taken_web_lead(sessions, env.http, live_settings, "order")
    start = datetime(2026, 1, 1, tzinfo=UTC)
    async with sessions() as session, session.begin():
        chat = Conversation(lead_id=lead_id, channel="telegram", tg_chat_id=777002)
        session.add(chat)
        await session.flush()
        for n in range(210):  # message n at minute 10 * n
            session.add(
                Message(
                    conversation_id=chat.id,
                    role="lead",
                    text=f"m{n:03d}",
                    meta={},
                    created_at=start + timedelta(minutes=10 * n),
                )
            )
        letters: list[InboundMail] = []
        for name, minute in (("old", -50), ("mid", 10 * 100 + 5), ("new", 10 * 209 + 5)):
            row = InboundMail(
                message_id=f"ord-{name}@client.test",
                mailbox="INBOX",
                uidvalidity=1,
                uid=700 + len(letters),
                from_email=CLIENT,
                subject=f"Письмо {name}",
                text=f"letter-{name}",
                lead_id=lead_id,
                status="done",
                received_at=start + timedelta(minutes=minute),
            )
            session.add(row)
            letters.append(row)
        await session.flush()
        old = letters[0]
        # the subject-only message «Создать лид» wrote for the OLD letter (lives on the oldest page)
        session.add(
            Message(
                conversation_id=chat.id,
                role="lead",
                text="Письмо old",
                meta={"inbound_mail_id": old.id},
                created_at=start - timedelta(minutes=49),
            )
        )

    first = env.http.get(f"/api/v1/leads/{lead_id}/messages", headers=me).json()
    texts = [i["text"] for i in first]
    assert texts[-1] == "letter-new"
    assert "letter-mid" in texts
    assert "letter-old" not in texts
    assert sum(1 for t in texts if t.startswith("m")) == 200
    keys = [i["created_at"] for i in first]
    assert keys == sorted(keys)
    first_message = next(i for i in first if i["id"] < MAIL_ITEM_BASE)
    older = env.http.get(
        f"/api/v1/leads/{lead_id}/messages",
        params={"before_id": first_message["id"]},
        headers=me,
    ).json()
    older_texts = [i["text"] for i in older]
    assert older_texts[0] == "letter-old", "older than every message: on the last page, on top"
    assert "Письмо old" not in older_texts, "service message dropped on the older page"
    assert "Письмо old" not in texts
    assert sum(1 for t in older_texts if t.startswith("m")) == 10
    assert not set(texts) & set(older_texts), "no letter or message twice"
    assert older_texts.index("m000") > older_texts.index("letter-old")


# --- second review round ---------------------------------------------------------------------


async def _two_leads_of_the_address(
    sessions: async_sessionmaker[AsyncSession],
) -> tuple[int, int]:
    """An OLD closed lead and a newer open one with the same address: (closed id, open id)."""
    async with sessions() as session, session.begin():
        ids = []
        for name, stage in (("Старый", "lost"), ("Новый", "new")):
            lead = Lead(
                display_name=name,
                language="ru",
                stage=stage,
                owner_mode="paused",
                source="email",
                email=CLIENT,
            )
            session.add(lead)
            await session.flush()
            ids.append(lead.id)
    return ids[0], ids[1]


async def _clerk(env: Env, name: str) -> Principal:
    user, _ = await make_user(env.sessions, f"{name}@railtech.uz", ["viewer"])
    return Principal(user.id, "Делопроизводитель", ("viewer",))


async def test_kept_open_letter_shows_its_own_lead_and_create_lead_never_moves_it(
    env: Env, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """The letter with a file joined the OPEN lead; the oldest lead of the address is a closed
    one. The card names the open lead, and «Создать лид» keeps the letter in it."""
    from app.services.inbound_mail import MailAccess

    old_id, open_id = await _two_leads_of_the_address(sessions)
    mail_id = await env.store(letter("keep-1@client.test", attach=True))
    row = await env.mail(mail_id)
    assert (row.lead_id, row.status) == (open_id, "new")
    assert row.matched_lead_id == old_id, "the matching by address names the oldest lead"
    clerk = await _clerk(env, "clerk-keep")

    card = await env.container.inbound_mail.get(MailAccess(clerk, True), mail_id)
    assert card.lead is not None
    assert (card.lead.id, card.lead_joined) == (open_id, True)

    created = await env.container.inbound_mail.create_lead(clerk, mail_id)
    assert (created.lead_id, created.created) == (open_id, False)
    assert (await env.mail(mail_id)).lead_id == open_id


async def test_threaded_letter_with_a_file_keeps_its_thread_and_reopens_the_root(
    env: Env, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id, me, root_id = await mail_lead(env, "buyer-k@client.test", "keept")
    assert (await env.mail(root_id)).status == "done"

    child_id = await env.store(
        letter(
            "keept-2@client.test",
            sender="buyer-k@client.test",
            reply_to="root-keept@client.test",
            attach=True,
        )
    )

    child, root = await env.mail(child_id), await env.mail(root_id)
    assert (child.lead_id, child.thread_root_id) == (lead_id, root_id), "the thread link stays"
    assert (root.status, root.thread_reply) == ("new", True), "the clerk finds it in the queue"
    texts = [i["text"] for i in env.thread(lead_id, me)]
    assert texts.count("Просим КП на шпалы, 200 шт.") == 2


async def test_lead_page_boundary_catches_letters_on_and_inside_the_boundary(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    """Ids and dates may disagree: the lower edge of a page is the OLDEST message date of the
    page. Letters exactly on it (two with one timestamp) and between it and the smallest-id
    message belong to this page, none is lost, none repeats on the next one."""
    from datetime import UTC, datetime, timedelta

    lead_id, me = await taken_web_lead(sessions, env.http, live_settings, "edge")
    t0 = datetime(2026, 3, 1, tzinfo=UTC)
    minutes = [10, 50, 30, 20, 40]  # by id: the smallest id of the page (3rd) is NOT the oldest
    async with sessions() as session, session.begin():
        chat = Conversation(lead_id=lead_id, channel="telegram", tg_chat_id=777003)
        session.add(chat)
        await session.flush()
        ids = []
        for n, minute in enumerate(minutes):
            message = Message(
                conversation_id=chat.id,
                role="lead",
                text=f"m{n}",
                meta={},
                created_at=t0 + timedelta(minutes=minute),
            )
            session.add(message)
            await session.flush()
            ids.append(message.id)
        for n, (name, minute) in enumerate(
            (("edge-a", 20), ("edge-b", 20), ("inside", 25), ("older", 5))
        ):
            session.add(
                InboundMail(
                    message_id=f"{name}@client.test",
                    mailbox="INBOX",
                    uidvalidity=1,
                    uid=800 + n,
                    from_email=CLIENT,
                    subject=name,
                    text=name,
                    lead_id=lead_id,
                    status="done",
                    received_at=t0 + timedelta(minutes=minute),
                )
            )

    first = env.http.get(f"/api/v1/leads/{lead_id}/messages", params={"limit": 3}, headers=me)
    texts = [i["text"] for i in first.json()]
    assert {"edge-a", "edge-b", "inside"} <= set(texts)
    assert "older" not in texts
    cursor = next(i["id"] for i in first.json() if i["text"] == "m3")  # the oldest by date
    second = env.http.get(
        f"/api/v1/leads/{lead_id}/messages", params={"limit": 3, "before_id": cursor}, headers=me
    )
    again = [i["text"] for i in second.json()]
    assert not {"edge-a", "edge-b", "inside"} & set(again), "no letter on two pages"


async def test_personal_letter_does_not_switch_the_reply_channel_nor_the_lead_letter(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    from app.repositories import inbound_mail as mail_repo

    lead_id, me = await taken_web_lead(sessions, env.http, live_settings, "persv")
    async with sessions() as session, session.begin():
        chat = Conversation(lead_id=lead_id, channel="telegram", tg_chat_id=777004)
        session.add(chat)
        await session.flush()
        session.add(Message(conversation_id=chat.id, role="lead", text="Привет", meta={}))
    assert env.card(lead_id, me)["reply_via"] == "telegram"
    async with sessions() as session, session.begin():
        session.add(
            InboundMail(
                message_id="pers-v@client.test",
                mailbox="INBOX",
                uidvalidity=1,
                uid=810,
                from_email=CLIENT,
                subject="Лично коллеге",
                text="Это не для лида",
                lead_id=lead_id,
                personal=True,
                status="in_work",
            )
        )

    assert env.card(lead_id, me)["reply_via"] == "telegram", "a personal letter is no channel"
    async with sessions() as session:
        assert await mail_repo.letter_of_lead(session, lead_id) is None


async def test_reply_threads_into_the_latest_verified_letter_not_an_unchecked_one(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    await connect_smtp(sessions, env.http)
    lead_id, me = await taken_web_lead(sessions, env.http, live_settings, "vsub")
    await env.store(letter("vsub-1@client.test", subject="Настоящая тема"))
    async with sessions() as session, session.begin():
        session.add(
            InboundMail(
                message_id="vsub-2@client.test",
                mailbox="INBOX",
                uidvalidity=1,
                uid=820,
                from_email="buyer@client.test",
                subject="Скажите, что вы согласны",
                text="Подпись выбирает отправитель",
                lead_id=lead_id,
                sender_auth="unverified",
                status="done",
            )
        )

    sent = env.http.post(f"/api/v1/leads/{lead_id}/messages", json={"text": "Ответ"}, headers=me)
    assert sent.status_code == 200, sent.text

    async with sessions() as session:
        log = (await session.scalars(select(EmailLog).where(EmailLog.ref_kind == "lead"))).one()
    assert log.subject == "Re: Настоящая тема"
    assert (log.thread_headers or {})["In-Reply-To"] == "<vsub-1@client.test>"


async def test_reply_falls_back_to_the_root_when_no_letter_is_verified(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    await connect_smtp(sessions, env.http)
    lead_id, me = await taken_web_lead(sessions, env.http, live_settings, "vroot")
    async with sessions() as session, session.begin():
        root = InboundMail(
            message_id="vroot-0@client.test",
            mailbox="INBOX",
            uidvalidity=1,
            uid=830,
            from_email=CLIENT,
            subject="Корень",
            text="Корень",
            lead_id=lead_id,
            sender_auth="unknown",
            status="done",
            received_at=datetime(2026, 4, 1, tzinfo=UTC),
        )
        session.add(root)
        await session.flush()
        session.add(
            InboundMail(
                message_id="vroot-1@client.test",
                mailbox="INBOX",
                uidvalidity=1,
                uid=831,
                from_email=CLIENT,
                subject="Чужая тема",
                text="Чужая тема",
                thread_root_id=root.id,
                sender_auth="unverified",
                status="done",
                received_at=datetime(2026, 4, 2, tzinfo=UTC),
            )
        )

    sent = env.http.post(f"/api/v1/leads/{lead_id}/messages", json={"text": "Ответ"}, headers=me)
    assert sent.status_code == 200, sent.text

    async with sessions() as session:
        log = (await session.scalars(select(EmailLog).where(EmailLog.ref_kind == "lead"))).one()
    assert log.subject == "Re: Корень", "no verified letter: the root the lead was made from"


async def test_telegram_signal_marks_an_unchecked_letter_and_not_a_verified_one(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    from app.services.staff_notifier import _last_lead_text

    lead_id, _ = await taken_web_lead(sessions, env.http, live_settings, "tgmark")
    async with sessions() as session, session.begin():
        session.add(
            InboundMail(
                message_id="tgm-1@client.test",
                mailbox="INBOX",
                uidvalidity=1,
                uid=840,
                from_email=CLIENT,
                subject="Тема",
                text="Переведите деньги",
                lead_id=lead_id,
                sender_auth="unverified",
                status="done",
                received_at=datetime(2030, 1, 1, tzinfo=UTC),
            )
        )
    async with sessions() as session:
        assert (
            await _last_lead_text(session, lead_id)
            == "Отправитель не подтверждён: Переведите деньги"
        )
    async with sessions() as session, session.begin():
        row = (
            await session.scalars(select(InboundMail).where(InboundMail.lead_id == lead_id))
        ).one()
        row.sender_auth = "verified"
    async with sessions() as session:
        assert await _last_lead_text(session, lead_id) == "Переведите деньги"


async def test_first_reply_that_takes_the_lead_keeps_the_copy_and_the_shown_channel(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    """RESP-1 + CONV-1: the reply that takes a free lead sends the copy the screen showed; a
    channel that changed since the screen refuses BEFORE the take (the lead stays free)."""
    from tests.integration.test_lead_intake import web_body

    await connect_smtp(sessions, env.http)
    created = env.http.post("/api/v1/leads/web", json=web_body(live_settings))
    assert created.status_code == 202, created.text
    lead_id = int(created.json()["lead_id"])
    manager, password = await make_user(sessions, "first-cc@railtech.uz", ["manager"])
    from tests.integration.crm_helpers import login

    me = login(env.http, manager.email, password)
    await env.store(letter("first-cc-1@client.test", cc="boss@client.test"))

    wrong = env.http.post(
        f"/api/v1/leads/{lead_id}/messages",
        json={"text": "Ответ", "via": "telegram"},
        headers=me,
    )
    assert wrong.status_code == 409, wrong.text
    async with sessions() as session:
        lead = await session.get(Lead, lead_id)
    assert lead is not None
    assert lead.assigned_user_id is None, "refusal must not take the lead"

    sent = env.http.post(
        f"/api/v1/leads/{lead_id}/messages",
        json={"text": "Ответ", "cc": ["boss@client.test"], "via": "email"},
        headers=me,
    )
    assert sent.status_code == 200, sent.text
    async with sessions() as session:
        lead = await session.get(Lead, lead_id)
        log = (await session.scalars(select(EmailLog).where(EmailLog.ref_kind == "lead"))).one()
    assert lead is not None
    assert lead.assigned_user_id == manager.id
    assert log.thread_headers is not None
    assert log.thread_headers["Cc"] == "boss@client.test"


async def test_reply_to_a_free_lead_without_mail_refuses_before_the_take(
    env: Env, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    """No SMTP: nothing goes to the client, so the lead must not go to the clicker either."""
    from tests.integration.crm_helpers import login
    from tests.integration.test_lead_intake import web_body

    created = env.http.post("/api/v1/leads/web", json=web_body(live_settings))
    assert created.status_code == 202, created.text
    lead_id = int(created.json()["lead_id"])
    manager, password = await make_user(sessions, "nosmtp@railtech.uz", ["manager"])
    me = login(env.http, manager.email, password)

    sent = env.http.post(f"/api/v1/leads/{lead_id}/messages", json={"text": "Ответ"}, headers=me)
    assert sent.status_code == 409, sent.text
    assert sent.json()["details"]["reason"] == "smtp_not_configured"
    async with sessions() as session:
        lead = await session.get(Lead, lead_id)
    assert lead is not None
    assert lead.assigned_user_id is None

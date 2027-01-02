"""CH-1: поле ответа по каналу. Канал ответа решает CRM (`reply_via` карточки и очереди), ответ
уходит туда же: письмо с почты компании для лида с адресом, 409 `no_reply_channel` для лида без
канала (а не 502 «Telegram не ответил»), «Вернуть боту» — только лиду с чатом Telegram."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.domain.errors import ConflictError
from app.integrations.smtp import SmtpCheck, SmtpConnection
from app.main import create_app
from app.models.auth import AuditLog, User
from app.models.email import EmailLog, EmailUndeliverable
from app.models.leads import Conversation, Lead, Message
from app.models.letterhead import CompanyLetterhead
from app.security.secrets_store import SecretCipher
from app.services import lead_email_reply
from app.services.mail import MailService
from tests.integration.crm_helpers import escalated_lead, login, make_user
from tests.integration.test_lead_intake import web_body

pytestmark = pytest.mark.integration

SECRETS_KEY = "k" * 64


class FakeTransport:
    async def check(self, connection: SmtpConnection) -> SmtpCheck:
        return SmtpCheck("relay.test", False, 1)

    async def send(self, connection: SmtpConnection, to: str, subject: str, body: str) -> None:
        return None


@pytest.fixture
def client(live_settings: Settings) -> Iterator[TestClient]:
    settings = live_settings.model_copy(update={"secrets_key": SecretStr(SECRETS_KEY)})
    with TestClient(create_app(settings)) as test_client:
        container = test_client.app.state.container  # type: ignore[attr-defined]

        async def enqueue(email_log_id: int) -> int:
            return email_log_id

        container.__dict__["mail_service"] = MailService(
            container.session_factory,
            container.secrets_store,
            SecretCipher(SECRETS_KEY),
            settings,
            container.settings_service,
            FakeTransport(),
            enqueue,
        )
        container.__dict__.pop("lead_service", None)
        yield test_client


async def connect_smtp(sessions: async_sessionmaker[AsyncSession], client: TestClient) -> None:
    admin, password = await make_user(sessions, "ch1-smtp@railtech.uz", ["admin"])
    response = client.put(
        "/api/v1/integrations/smtp",
        json={
            "host": "smtp.test",
            "port": 587,
            "security": "starttls",
            "from_email": "crm@railtech.test",
            "from_name": "RailTech",
            "username": "crm",
            "smtp_password": "relay-password-Ab12-test",
            "password": password,
        },
        headers=login(client, admin.email, password),
    )
    assert response.status_code == 200, response.text


async def taken_web_lead(
    sessions: async_sessionmaker[AsyncSession],
    client: TestClient,
    live_settings: Settings,
    name: str,
    **patch: Any,
) -> tuple[int, dict[str, str]]:
    response = client.post("/api/v1/leads/web", json=web_body(live_settings, **patch))
    assert response.status_code == 202, response.text
    lead_id = int(response.json()["lead_id"])
    manager, password = await make_user(sessions, f"{name}@railtech.uz", ["manager"])
    me = login(client, manager.email, password)
    assert client.post(f"/api/v1/leads/{lead_id}/actions/take", headers=me).status_code == 200
    return lead_id, me


async def count(sessions: async_sessionmaker[AsyncSession], model: Any) -> int:
    async with sessions() as session:
        return int(await session.scalar(select(func.count()).select_from(model)) or 0)


async def test_web_lead_with_phone_only_gets_a_refusal_not_a_telegram_error(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    lead_id, me = await taken_web_lead(sessions, client, live_settings, "ch1-phone", email=None)

    card = client.get(f"/api/v1/leads/{lead_id}", headers=me).json()
    sent = client.post(
        f"/api/v1/leads/{lead_id}/messages", json={"text": "Здравствуйте"}, headers=me
    )

    assert (card["reply_via"], card["reply_blocked"]) == (None, "phone_only")
    assert card["can_return_to_bot"] is False
    assert sent.status_code == 409
    assert sent.json()["details"] == {"reason": "no_reply_channel", "blocked": "phone_only"}
    assert await count(sessions, Message) == 1  # the site request only: no reply left


async def test_web_lead_with_email_is_answered_by_one_letter_and_a_repeat_sends_no_second(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    await connect_smtp(sessions, client)
    lead_id, me = await taken_web_lead(sessions, client, live_settings, "ch1-mail")
    assert client.get(f"/api/v1/leads/{lead_id}", headers=me).json()["reply_via"] == "email"
    letters_before = await count(sessions, EmailLog)
    body = {"text": "Добрый день, КП пришлём сегодня", "client_message_id": "mail-key-1"}

    first = client.post(f"/api/v1/leads/{lead_id}/messages", json=body, headers=me)
    again = client.post(f"/api/v1/leads/{lead_id}/messages", json=body, headers=me)

    assert first.status_code == again.status_code == 200, first.text
    assert first.json()["id"] == again.json()["id"]
    async with sessions() as session:
        letters = (await session.scalars(select(EmailLog).where(EmailLog.ref_kind == "lead"))).all()
        message = await session.get(Message, first.json()["id"])
        assert message is not None
        conversation = await session.get(Conversation, message.conversation_id)
        lead = await session.get(Lead, lead_id)
    assert len(letters) == 1
    assert await count(sessions, EmailLog) == letters_before + 1
    assert (letters[0].to_email, letters[0].ref_id, letters[0].status) == (
        "a@rail.uz",
        str(lead_id),
        "queued",
    )
    assert "L-" not in letters[0].subject  # SIG-1: no number in the subject
    assert conversation is not None
    assert conversation.channel == "email"
    assert message.meta["channel"] == "email"
    assert message.meta["email_log_id"] == letters[0].id
    assert lead is not None
    assert lead.last_human_msg_at is not None


async def test_reply_to_a_lead_made_from_a_letter_goes_into_the_letter_thread(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    """«Re: <subject>» with In-Reply-To/References of the client's last letter, not «L-0001»."""
    from app.models.inbound_mail import InboundMail

    await connect_smtp(sessions, client)
    lead_id, me = await taken_web_lead(sessions, client, live_settings, "ch1-thread")
    async with sessions() as session, session.begin():
        session.add(
            InboundMail(
                message_id="first@client.test",
                mailbox="INBOX",
                uidvalidity=1,
                uid=1,
                from_email="a@rail.uz",
                subject="Запрос КП на шпалы",
                lead_id=lead_id,
                references="<older@client.test>",
            )
        )
    sent = client.post(
        f"/api/v1/leads/{lead_id}/messages", json={"text": "Пришлём сегодня"}, headers=me
    )
    assert sent.status_code == 200, sent.text
    async with sessions() as session:
        letter = (await session.scalars(select(EmailLog).where(EmailLog.ref_kind == "lead"))).one()
    assert letter.subject == "Re: Запрос КП на шпалы"
    assert letter.thread_headers is not None
    assert letter.thread_headers["In-Reply-To"] == "<first@client.test>"
    assert "<first@client.test>" in letter.thread_headers["References"]
    assert "<older@client.test>" in letter.thread_headers["References"]


async def test_structured_body_goes_out_as_html_and_text_parts_and_the_log_keeps_the_text(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    """MAIL-ED2: ответ лиду по почте — тот же редактор, что у письма: оформление доходит."""
    await connect_smtp(sessions, client)
    lead_id, me = await taken_web_lead(sessions, client, live_settings, "ch1-rich")
    link = {"type": "link", "attrs": {"href": "https://rail.example/kp"}}
    doc = {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": "КП "},
                    {"type": "text", "text": "здесь", "marks": [link]},
                    {"type": "text", "text": " <b>", "marks": [{"type": "bold"}]},
                ],
            }
        ],
    }
    body = {"version": 1, "lang": "ru", "doc": doc}

    sent = client.post(
        f"/api/v1/leads/{lead_id}/messages",
        json={"body": body, "client_message_id": "mail-rich-1"},
        headers=me,
    )

    assert sent.status_code == 200, sent.text
    async with sessions() as session:
        letter = (await session.scalars(select(EmailLog).where(EmailLog.ref_kind == "lead"))).one()
        message = await session.get(Message, sent.json()["id"])
    assert letter.html_ciphertext is not None
    html = SecretCipher(SECRETS_KEY).decrypt(letter.html_ciphertext)
    assert '<a href="https://rail.example/kp">здесь</a>' in html
    assert "&lt;b&gt;" in html
    assert message is not None
    assert message.text == "КП здесь (https://rail.example/kp) <b>"


async def test_reply_without_text_and_body_is_rejected(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    lead_id, me = await taken_web_lead(sessions, client, live_settings, "ch1-empty")
    sent = client.post(f"/api/v1/leads/{lead_id}/messages", json={}, headers=me)
    assert sent.status_code == 422


async def test_without_the_mail_connector_the_reply_is_refused_and_leaves_no_trace(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    lead_id, me = await taken_web_lead(sessions, client, live_settings, "ch1-nosmtp")
    body = {"text": "Здравствуйте", "client_message_id": "nosmtp-key-1"}

    for _ in range(2):  # повтор тоже не оставляет строк
        sent = client.post(f"/api/v1/leads/{lead_id}/messages", json=body, headers=me)
        assert sent.status_code == 409
        assert sent.json()["details"]["reason"] == "smtp_not_configured"

    assert await count(sessions, Message) == 1  # the site request only: no reply left
    async with sessions() as session:
        rows = (await session.scalars(select(EmailLog).where(EmailLog.ref_kind == "lead"))).all()
        audited = await session.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.action == "lead.reply")
        )
    assert rows == []  # иначе «Отправить пропущенные» после подключения почты разошлёт их
    assert audited == 0  # отказ записью «ответил» не становится
    await connect_smtp(sessions, client)
    container = client.app.state.container  # type: ignore[attr-defined]
    assert await container.mail_service.missed_count() == 0


async def test_parallel_double_click_sends_one_letter_and_records_one_message(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    await connect_smtp(sessions, client)
    lead_id, me = await taken_web_lead(sessions, client, live_settings, "ch1-race")
    body = {"text": "Один клик — одно письмо", "client_message_id": "race-key-0001"}

    def post() -> int:
        return client.post(f"/api/v1/leads/{lead_id}/messages", json=body, headers=me).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(lambda _: post(), range(4)))

    assert set(codes) == {200}
    async with sessions() as session:
        letters = (await session.scalars(select(EmailLog).where(EmailLog.ref_kind == "lead"))).all()
        sent = (await session.scalars(select(Message).where(Message.role == "manager"))).all()
    assert len(letters) == 1
    assert len(sent) == 1


async def make_manual_lead(
    sessions: async_sessionmaker[AsyncSession], owner_id: int, source: str, **fields: Any
) -> int:
    async with sessions() as session, session.begin():
        lead = Lead(
            display_name="Ручной лид",
            language="ru",
            stage="in_progress",
            owner_mode="human",
            assigned_user_id=owner_id,
            source=source,
            **fields,
        )
        session.add(lead)
        await session.flush()
        return lead.id


@pytest.mark.parametrize("source", ["referral", "email"])
async def test_manual_lead_with_email_but_no_consent_says_so(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], source: str
) -> None:
    manager, password = await make_user(sessions, f"ch1-consent-{source}@railtech.uz", ["manager"])
    me = login(client, manager.email, password)
    lead_id = await make_manual_lead(
        sessions, manager.id, source, email="manual@rail.uz", phone_e164="+998900000001"
    )

    card = client.get(f"/api/v1/leads/{lead_id}", headers=me).json()
    sent = client.post(
        f"/api/v1/leads/{lead_id}/messages", json={"text": "Здравствуйте"}, headers=me
    )

    # «Почта», выбранная менеджером при создании, не значит «клиент написал первым»
    assert (card["reply_via"], card["reply_blocked"]) == (None, "no_email_consent")
    assert sent.status_code == 409
    assert sent.json()["details"]["reason"] == "no_email_consent"
    assert await count(sessions, EmailLog) == 0


async def test_undeliverable_address_blocks_the_reply_and_is_rechecked_under_the_lock(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    await connect_smtp(sessions, client)
    lead_id, me = await taken_web_lead(sessions, client, live_settings, "ch1-bounce")
    assert client.get(f"/api/v1/leads/{lead_id}", headers=me).json()["reply_via"] == "email"
    now = datetime.now(UTC)
    async with sessions() as session, session.begin():
        session.add(
            EmailUndeliverable(
                email="a@rail.uz",
                kind="permanent",
                reports=1,
                reason="mailbox_not_found",
                first_at=now,
                last_at=now,
            )
        )

    card = client.get(f"/api/v1/leads/{lead_id}", headers=me).json()
    sent = client.post(
        f"/api/v1/leads/{lead_id}/messages", json={"text": "Здравствуйте"}, headers=me
    )

    assert (card["reply_via"], card["reply_blocked"]) == (None, "email_undeliverable")
    assert sent.status_code == 409
    assert sent.json()["details"]["reason"] == "email_undeliverable"
    # адрес стал недоставляемым уже после выбора канала: письмо не ставится и под блокировкой лида
    container = client.app.state.container  # type: ignore[attr-defined]
    with pytest.raises(ConflictError) as raised:
        await lead_email_reply.send_reply(
            sessions, container.mail_service, lead_id, "x", None, sent_by_user_id=1
        )
    assert raised.value.details["reason"] == "email_undeliverable"
    assert await count(sessions, EmailLog) == 0
    assert await count(sessions, Message) == 1  # the site request only: no reply left


async def test_return_to_bot_is_refused_for_a_lead_without_telegram(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    lead_id, me = await taken_web_lead(sessions, client, live_settings, "ch1-bot")

    refused = client.post(f"/api/v1/leads/{lead_id}/actions/return_to_bot", json={}, headers=me)

    assert refused.status_code == 409
    assert refused.json()["details"]["reason"] == "no_bot_channel"
    async with sessions() as session:
        lead = await session.get(Lead, lead_id)
    assert lead is not None
    assert lead.owner_mode == "human"


async def test_inbox_tells_where_the_reply_goes(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id = await escalated_lead(sessions, tg_user_id=6301)
    manager, password = await make_user(sessions, "ch1-inbox@railtech.uz", ["manager"])
    me = login(client, manager.email, password)

    inbox = client.get("/api/v1/inbox", headers=me).json()

    [item] = [i for i in inbox["escalations"] if i["id"] == lead_id]
    assert (item["reply_via"], item["reply_blocked"], item["can_return_to_bot"]) == (
        "telegram",
        None,
        True,
    )


async def test_first_letter_is_signed_in_full_and_the_next_one_in_short(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    """MAIL-SIG-1: a new letter - full signature and footer; a reply in the thread - short ones."""
    await connect_smtp(sessions, client)
    async with sessions() as session, session.begin():
        await session.execute(delete(CompanyLetterhead))
        session.add(
            CompanyLetterhead(
                erp_company_id=1,
                event_at=datetime.now(UTC),
                letterhead={
                    "company_name": "ООО «Ромашка»",
                    "inn": "305123456",
                    "legal_address": "Ташкент",
                    "footer_text": "Конфиденциально",
                    "contacts": {"phone": "+998 71 200-00-00", "website": "https://co.test"},
                },
            )
        )
    lead_id, me = await taken_web_lead(sessions, client, live_settings, "sig-lead")
    container = client.app.state.container  # type: ignore[attr-defined]
    sent: list[str] = []
    real = container.mail_service.send_rendered

    async def spy(template: str, to: str, rendered: Any, **kw: Any) -> Any:
        sent.append(rendered.body)
        return await real(template, to, rendered, **kw)

    container.mail_service.send_rendered = spy

    for key, text in (("sig-key-1", "Здравствуйте"), ("sig-key-2", "Уточняем детали")):
        done = client.post(
            f"/api/v1/leads/{lead_id}/messages",
            json={"text": text, "client_message_id": key},
            headers=me,
        )
        assert done.status_code in (200, 201), done.text

    first, second = sent
    assert first.startswith("Здравствуйте\n\n-- \nsig-lead")
    assert "ООО «Ромашка»" in first
    assert "Конфиденциально" in first
    assert "305123456" in first
    assert second.startswith("Уточняем детали\n\n-- \nsig-lead")
    assert "Конфиденциально" not in second
    assert "305123456" not in second


async def test_first_reply_into_the_letter_thread_gets_the_short_signature_and_footer(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    """STAND21-FIX H9: a reply into the client's letter thread is a reply even as our first one."""
    from app.models.inbound_mail import InboundMail

    await connect_smtp(sessions, client)
    async with sessions() as session, session.begin():
        await session.execute(delete(CompanyLetterhead))
        session.add(
            CompanyLetterhead(
                erp_company_id=1,
                event_at=datetime.now(UTC),
                letterhead={
                    "company_name": "ООО «Ромашка»",
                    "inn": "305123456",
                    "legal_address": "Ташкент",
                    "footer_text": "Конфиденциально",
                    "contacts": {"phone": "+998 71 200-00-00", "website": "https://co.test"},
                },
            )
        )
    lead_id, me = await taken_web_lead(sessions, client, live_settings, "sig-thread")
    async with sessions() as session, session.begin():
        session.add(
            InboundMail(
                message_id="sig-first@client.test",
                mailbox="INBOX",
                uidvalidity=1,
                uid=1,
                from_email="a@rail.uz",
                subject="Запрос КП",
                lead_id=lead_id,
            )
        )
    container = client.app.state.container  # type: ignore[attr-defined]
    sent: list[str] = []
    real = container.mail_service.send_rendered

    async def spy(template: str, to: str, rendered: Any, **kw: Any) -> Any:
        sent.append(rendered.body)
        return await real(template, to, rendered, **kw)

    container.mail_service.send_rendered = spy
    done = client.post(f"/api/v1/leads/{lead_id}/messages", json={"text": "Отвечаем"}, headers=me)
    assert done.status_code in (200, 201), done.text

    (body,) = sent
    assert body.startswith("Отвечаем\n\n-- \nsig-thread")
    assert "Конфиденциально" not in body
    assert "305123456" not in body


async def free_mail_lead(
    sessions: async_sessionmaker[AsyncSession], client: TestClient, live_settings: Settings
) -> int:
    """A free lead (nobody leads it, waiting for a manager) with a linked client letter."""
    from app.models.inbound_mail import InboundMail

    response = client.post("/api/v1/leads/web", json=web_body(live_settings))
    assert response.status_code == 202, response.text
    lead_id = int(response.json()["lead_id"])
    async with sessions() as session, session.begin():
        session.add(
            InboundMail(
                message_id="owner1@client.test",
                mailbox="INBOX",
                uidvalidity=1,
                uid=7,
                from_email="a@rail.uz",
                subject="Нужны шпалы",
                lead_id=lead_id,
            )
        )
    return lead_id


async def leads_manager(
    sessions: async_sessionmaker[AsyncSession], client: TestClient, email: str
) -> dict[str, str]:
    from tests.integration.crm_helpers import PASSWORD
    from tests.integration.test_team_by_section import staff

    await staff(sessions, email, "Алия Каримова", ["tpl:MANAGER"])
    return login(client, email, PASSWORD)


async def test_first_reply_to_a_free_mail_lead_makes_the_sender_its_owner(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    """LEAD-OWNER-1 a) + d): no separate «Забрать»; the letter goes into the client's thread."""
    from tests.integration.crm_helpers import PASSWORD
    from tests.integration.test_team_by_section import staff

    await staff(sessions, "own1@railtech.uz", "Алия Каримова", ["tpl:MANAGER"])
    await connect_smtp(sessions, client)
    lead_id = await free_mail_lead(sessions, client, live_settings)
    me = login(client, "own1@railtech.uz", PASSWORD)

    sent = client.post(f"/api/v1/leads/{lead_id}/messages", json={"text": "Пришлём"}, headers=me)

    assert sent.status_code == 200, sent.text
    async with sessions() as session:
        lead = await session.get(Lead, lead_id)
        letter = (await session.scalars(select(EmailLog).where(EmailLog.ref_kind == "lead"))).one()
    assert lead is not None
    assert (lead.owner_mode, lead.assigned_user_id is not None) == ("human", True)
    assert letter.subject == "Re: Нужны шпалы"
    assert (letter.thread_headers or {})["In-Reply-To"] == "<owner1@client.test>"


async def test_lead_led_by_a_working_colleague_is_not_answered_by_a_stranger(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    from tests.integration.crm_helpers import PASSWORD
    from tests.integration.test_team_by_section import staff

    await staff(sessions, "own2@railtech.uz", "Алия Каримова", ["tpl:MANAGER"])
    await staff(sessions, "own3@railtech.uz", "Тимур Коллегин", ["tpl:MANAGER"])
    await connect_smtp(sessions, client)
    lead_id = await free_mail_lead(sessions, client, live_settings)
    owner, stranger = (login(client, f"own{n}@railtech.uz", PASSWORD) for n in (2, 3))
    assert client.post(f"/api/v1/leads/{lead_id}/actions/take", headers=owner).status_code == 200

    sent = client.post(
        f"/api/v1/leads/{lead_id}/messages", json={"text": "Привет"}, headers=stranger
    )

    assert sent.status_code == 403
    assert sent.json()["details"]["reason"] == "not_lead_owner"
    assert sent.json()["details"]["assigned_user_name"]


# --- SIG-1: the set of the signature by the recipient, the subject of the first letter ----------

LETTERHEAD = {
    "company_name": "ООО «Ромашка»",
    "brand_name": "Ромашка",
    "inn": "305123456",
    "legal_address": "Ташкент",
    "footer_text": "Конфиденциально",
    "contacts": {
        "phone": "+998 71 200-00-00",
        "email": "info@demo.example",
        "website": "https://co.test",
    },
}
LEAD_DOC = {
    "type": "doc",
    "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Добрый день"}]}],
}


class Spy:
    """The letters that leave: subject, text and HTML of what the mail service gets."""

    def __init__(self, client: TestClient) -> None:
        self.letters: list[Any] = []
        container = client.app.state.container  # type: ignore[attr-defined]
        real = container.mail_service.send_rendered

        async def spy(template: str, to: str, rendered: Any, **kw: Any) -> Any:
            self.letters.append(rendered)
            return await real(template, to, rendered, **kw)

        container.mail_service.send_rendered = spy


async def sig_lead(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    name: str,
    connect: bool = True,
    **patch: Any,
) -> tuple[int, dict[str, str], Spy]:
    """A taken web lead of the e-mail channel; the company letterhead, the phone of the manager."""
    if connect:
        await connect_smtp(sessions, client)
    async with sessions() as session, session.begin():
        await session.execute(delete(CompanyLetterhead))
        session.add(
            CompanyLetterhead(erp_company_id=1, event_at=datetime.now(UTC), letterhead=LETTERHEAD)
        )
    lead_id, me = await taken_web_lead(sessions, client, live_settings, name, **patch)
    async with sessions() as session, session.begin():
        user = (
            await session.scalars(select(User).where(User.email == f"{name}@railtech.uz"))
        ).one()
        user.position, user.phone = "Менеджер", "+998 90 111-22-33"
    return lead_id, me, Spy(client)


def send_html(client: TestClient, lead_id: int, me: dict[str, str], **extra: Any) -> None:
    body = {"version": 1, "lang": "ru", "doc": LEAD_DOC}
    done = client.post(
        f"/api/v1/leads/{lead_id}/messages", json={"body": body, **extra}, headers=me
    )
    assert done.status_code in (200, 201), done.text


async def test_a_lead_without_a_request_gets_the_face_of_the_company_and_no_number(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    """SIG-1: the common mailbox and the phone of the company, no mail of the person; the subject
    is «Ответ на ваш запрос — <brand>», no `L-NNNN` in the subject or in the header."""
    lead_id, me, spy = await sig_lead(client, sessions, live_settings, "sig-face", language="ru")

    send_html(client, lead_id, me)

    (letter,) = spy.letters
    assert letter.subject == "Ответ на ваш запрос — Ромашка"
    assert "L-" not in letter.subject + letter.body + letter.html
    assert "T: +998 71 200-00-00" in letter.body
    assert "E: info@demo.example" in letter.body
    assert "sig-face@railtech.uz" not in letter.body + letter.html
    assert "+998 90 111-22-33" not in letter.body + letter.html
    assert "-- \nsig-face" in letter.body


@pytest.mark.parametrize(
    ("language", "subject"),
    [
        ("uz", "Sörovingizga javob — Ромашка"),
        ("en", "Reply to your request — Ромашка"),
    ],
)
async def test_the_first_subject_is_in_the_language_of_the_lead(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    language: str,
    subject: str,
) -> None:
    lead_id, me, spy = await sig_lead(
        client, sessions, live_settings, f"sig-lang-{language}", language=language
    )

    send_html(client, lead_id, me)

    assert [letter.subject for letter in spy.letters] == [subject]


async def add_deal(sessions: async_sessionmaker[AsyncSession], lead_id: int) -> None:
    from app.models.deals import Deal

    async with sessions() as session, session.begin():
        session.add(Deal(lead_id=lead_id, title="Заявка", stage="open"))


async def test_a_lead_with_a_request_gets_a_direct_contact(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    lead_id, me, spy = await sig_lead(client, sessions, live_settings, "sig-direct")
    await add_deal(sessions, lead_id)

    send_html(client, lead_id, me)

    (letter,) = spy.letters
    assert "T: +998 90 111-22-33 · E: sig-direct@railtech.uz" in letter.body
    assert "info@demo.example" not in letter.body.split("-- ")[1].split("\n\n")[0]
    assert "L-" not in letter.subject + letter.html


async def test_the_set_does_not_depend_on_the_thread_only_the_footer_does(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    """SIG-1: the footer (full / one line) follows the thread, the set of the signature follows the
    recipient: a lead without a request keeps the face of the company in the second letter, a lead
    with a request has the direct contact already in the first one."""
    plain_id, plain_me, spy = await sig_lead(client, sessions, live_settings, "sig-axes-a")
    for text, key in (("Первое", "axes-a-1"), ("Второе", "axes-a-2")):
        done = client.post(
            f"/api/v1/leads/{plain_id}/messages",
            json={"text": text, "client_message_id": f"{key}-key"},
            headers=plain_me,
        )
        assert done.status_code in (200, 201), done.text
    first, second = spy.letters
    for letter in (first, second):
        assert "E: info@demo.example" in letter.body
        assert "sig-axes-a@railtech.uz" not in letter.body
    assert "305123456" in first.body
    assert "305123456" not in second.body  # one footer line

    deal_id, deal_me, deal_spy = await sig_lead(
        client,
        sessions,
        live_settings,
        "sig-axes-b",
        connect=False,
        email="b@rail.uz",
        phone="91 765 43 21",
    )
    await add_deal(sessions, deal_id)
    done = client.post(
        f"/api/v1/leads/{deal_id}/messages",
        json={"text": "Первое", "client_message_id": "axes-b-1-key"},
        headers=deal_me,
    )
    assert done.status_code in (200, 201), done.text
    (letter,) = deal_spy.letters
    assert "305123456" in letter.body  # the first letter: the full footer
    assert "E: sig-axes-b@railtech.uz" in letter.body  # and still the direct contact


async def test_the_choice_of_the_person_overrides_the_rule(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    plain_id, plain_me, spy = await sig_lead(client, sessions, live_settings, "sig-manual")

    send_html(client, plain_id, plain_me, signature_set="direct")
    deal_id, deal_me = await taken_web_lead(
        sessions, client, live_settings, "sig-manual-2", email="c@rail.uz", phone="93 111 22 33"
    )
    await add_deal(sessions, deal_id)
    send_html(client, deal_id, deal_me, signature_set="company")

    direct, company = spy.letters
    assert "E: sig-manual@railtech.uz" in direct.body  # a lead without a request, asked for direct
    assert (
        "sig-manual-2@railtech.uz" not in company.body
    )  # a lead with a request, asked for company
    assert "E: info@demo.example" in company.body


async def test_a_row_that_is_off_in_the_set_is_not_printed(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    lead_id, me, spy = await sig_lead(client, sessions, live_settings, "sig-off")
    container = client.app.state.container  # type: ignore[attr-defined]
    await container.settings_service.update(
        "mail_signature",
        {"company_rows": ["name", "position", "company", "company_phone"]},
        None,
    )

    send_html(client, lead_id, me)

    (letter,) = spy.letters
    assert "T: +998 71 200-00-00" in letter.body
    assert "info@demo.example" not in letter.body
    assert "co.test" not in letter.body.split("-- ")[1].split("\n\n")[0]  # the site row is off too


async def test_the_rules_and_the_rows_are_read_and_written_with_the_settings_right(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    admin, password = await make_user(sessions, "sig-admin@railtech.uz", ["admin"])
    boss = login(client, admin.email, password)
    clerk, clerk_password = await make_user(sessions, "sig-clerk@railtech.uz", ["manager"])
    plain = login(client, clerk.email, clerk_password)

    read = client.get("/api/v1/settings", headers=boss).json()
    assert read["values"]["mail_signature"]["rules"]["other"] == "company"
    assert "rules" in read["schemas"]["mail_signature"]["properties"]

    saved = client.put(
        "/api/v1/settings/mail_signature",
        json={
            "company_rows": ["name"],
            "direct_rows": ["name", "staff_email"],
            "rules": {"lead_plain": "direct", "other": "company"},
        },
        headers=boss,
    )
    assert saved.status_code == 200, saved.text
    again = client.get("/api/v1/settings", headers=boss).json()["values"]["mail_signature"]
    assert (again["company_rows"], again["rules"]["lead_plain"]) == (["name"], "direct")

    assert client.get("/api/v1/settings", headers=plain).status_code == 403
    assert client.put("/api/v1/settings/mail_signature", json={}, headers=plain).status_code == 403
    bad = client.put(
        "/api/v1/settings/mail_signature", json={"rules": {"other": "nobody"}}, headers=boss
    )
    assert bad.status_code == 422
    for row in ("staff_phone", "staff_email"):  # the face of the company has no personal contacts
        refused = client.put(
            "/api/v1/settings/mail_signature", json={"company_rows": ["name", row]}, headers=boss
        )
        assert refused.status_code == 422, refused.text


async def test_a_known_client_without_a_request_gets_the_same_set_in_the_lead_thread(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    """SIG-1: «known» is one rule on both paths: the address of the lead is a contact of a client
    of the base - the direct contact, as in the card of an incoming letter; no request needed."""
    from app.models.clients import Client, ClientContact

    async with sessions() as session, session.begin():
        known = Client(name="Rail Buyer")
        session.add(known)
        await session.flush()
        session.add(ClientContact(client_id=known.id, full_name="Buyer", email="known@rail.uz"))
    lead_id, me, spy = await sig_lead(
        client, sessions, live_settings, "sig-known", email="known@rail.uz"
    )

    send_html(client, lead_id, me)

    (letter,) = spy.letters
    assert "E: sig-known@railtech.uz" in letter.body
    assert "info@demo.example" not in letter.body.split("-- ")[1].split("\n\n")[0]


async def test_a_lead_whose_address_is_not_a_contact_stays_with_the_face_of_the_company(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    from app.models.clients import Client

    async with sessions() as session, session.begin():
        session.add(Client(name="Rail Buyer", inn="305123456"))
    lead_id, me, spy = await sig_lead(
        client, sessions, live_settings, "sig-unknown", text="Мы клиент, ИНН 305123456"
    )

    send_html(client, lead_id, me)

    (letter,) = spy.letters
    assert "sig-unknown@railtech.uz" not in letter.body
    assert "E: info@demo.example" in letter.body

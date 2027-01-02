"""Коннектор «Почта» (M3-CRM-08) на реальном Postgres: роли, секреты, журнал `email_log`,
приглашение без SMTP (409 и `skipped_no_smtp`, пароль цел) и с SMTP (письмо через очередь)."""

import asyncio
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.domain.errors import ConflictError, UpstreamUnavailableError
from app.domain.password_reset import hash_token
from app.integrations.erp import InviteResult
from app.integrations.smtp import SmtpCheck, SmtpConnection, SmtpProbeError
from app.main import create_app
from app.models.auth import AuditLog, PasswordResetToken, User
from app.models.clients import Client, ClientContact
from app.models.email import EmailLog
from app.models.integrations import IntegrationSecret
from app.security.principal import Principal
from app.security.secrets_store import SecretCipher
from app.services import portal_invites
from app.services.mail import MailService
from app.services.mail_content import MailContent, seal
from app.services.mail_requests import MailRequestService
from app.services.mail_templates import RenderedEmail
from app.services.portal_invites import PortalInviteService
from tests.integration.crm_helpers import PASSWORD, login, make_user

pytestmark = pytest.mark.integration

URL = "/api/v1/integrations/smtp"
RELAY_PASSWORD = "integration-relay-password-Ab12"  # фиктивный, в сеть не уходит
PAIR = "demo-pair-secret-erp-crm-0000001"
SECRETS_KEY = "k" * 64


class FakeTransport:
    def __init__(self) -> None:
        self.error: SmtpProbeError | None = None
        self.sent: list[tuple[str, str, str]] = []
        self.checked: list[SmtpConnection] = []

    async def check(self, connection: SmtpConnection) -> SmtpCheck:
        self.checked.append(connection)
        if self.error is not None:
            raise self.error
        return SmtpCheck("relay.test ESMTP", bool(connection.username), 3)

    async def send(self, connection: SmtpConnection, to: str, subject: str, body: str) -> None:
        if self.error is not None:
            raise self.error
        self.sent.append((to, subject, body))


class Harness:
    def __init__(self) -> None:
        self.transport = FakeTransport()
        self.queued: list[int] = []


@pytest.fixture
def harness() -> Harness:
    return Harness()


@pytest.fixture
def client(
    sessions: async_sessionmaker[AsyncSession], live_settings: Settings, harness: Harness
) -> Iterator[TestClient]:
    settings = live_settings.model_copy(
        update={
            "secrets_key": SecretStr(SECRETS_KEY),
            "platform_public_url": "https://platform.example.com",
        }
    )
    app = create_app(settings)
    with TestClient(app) as test_client:
        container = app.state.container

        async def enqueue(email_log_id: int) -> int:
            harness.queued.append(email_log_id)
            return email_log_id

        container.__dict__["mail_service"] = MailService(
            container.session_factory,
            container.secrets_store,
            SecretCipher(SECRETS_KEY),
            settings,
            container.settings_service,
            harness.transport,
            enqueue,
        )
        yield test_client


def waiting_ids(client: TestClient, auth: dict[str, str]) -> list[int]:
    listed = client.get(f"{URL}/missed", headers=auth)
    assert listed.status_code == 200, listed.text
    return [item["id"] for item in listed.json()["items"]]


# --- MAIL-MISSED-LIST-1: the person sees what waits and names what goes -------------------------


async def _accept(
    sessions: async_sessionmaker[AsyncSession],
    client: TestClient,
    purpose: str,
    key: str,
    *,
    source: str = "erp",
    to: str = "client@example.test",
    subject: str = "Счёт",
    text: str = "Текст письма",
    ref: dict[str, str] | None = None,
) -> int:
    """A letter of ERP / EDS taken by the real intake (`MailRequestService`)."""
    mail: MailService = client.app.state.container.mail_service  # type: ignore[attr-defined]
    intake = MailRequestService(sessions, mail, lambda _a, _b: [PAIR])
    data = {
        "request_key": key,
        "purpose": purpose,
        "to": [to],
        "subject": subject,
        "notify": False,
        "ref": ref,
        "content": {"alg": "fernet-pair-v1", "ciphertext": seal(PAIR, MailContent(text, None, ()))},
    }
    event = SimpleNamespace(
        id=str(uuid.uuid4()), type=f"uz.railtech.{source}.mail.requested.v1", data=data
    )
    async with sessions() as session, session.begin():
        row_id = await intake.accept(session, event)  # type: ignore[arg-type]
    assert row_id is not None
    return row_id


class Erp:
    """ERP as the invitation path sees it: issues a letter key or does not answer. With `gate` set
    the answer is delayed until the test opens it."""

    def __init__(self) -> None:
        self.calls: list[tuple[int, str, int | None]] = []
        self.down = False
        self.issued = 0
        self.gate: asyncio.Event | None = None
        self.called = asyncio.Event()

    async def invite_client(
        self, client_id: int, channel: str, contact_id: int | None
    ) -> InviteResult:
        self.calls.append((client_id, channel, contact_id))
        self.called.set()
        if self.gate is not None:
            await self.gate.wait()
        if self.down:
            raise UpstreamUnavailableError("erp is down")
        self.issued += 1
        return InviteResult(["email"], None, email_key=f"erp:email_log:{client_id}:{self.issued}")


def _erp(client: TestClient) -> Erp:
    erp = Erp()
    client.app.state.container.portal_invites._erp = erp  # type: ignore[attr-defined]
    return erp


@dataclass
class Invited:
    row_id: int
    client_id: int
    contact_id: int


async def _invite_from_card(
    sessions: async_sessionmaker[AsyncSession],
    client: TestClient,
    auth: dict[str, str],
    erp: Erp,
    client_id: int,
    contact_id: int,
) -> int:
    """«Пригласить» in the client card, then ERP's letter arrives by the bus."""
    sent = client.post(
        f"/api/v1/clients/{client_id}/invitation",
        json={"channel": "email", "contact_id": contact_id},
        headers=auth,
    )
    assert sent.status_code == 200, sent.text
    return await _accept(
        sessions,
        client,
        "portal_invitation",
        f"erp:email_log:{client_id}:{erp.issued}",
        to="buyer@example.test",
        subject="Приглашение в кабинет",
        text="Вход: https://cabinet.example.com/auth/magic#token=demo код 123456",
        ref={"kind": "invitation", "id": "1:"},
    )


async def _invited(
    sessions: async_sessionmaker[AsyncSession],
    client: TestClient,
    auth: dict[str, str],
    erp: Erp,
    company: str,
) -> Invited:
    async with sessions() as session, session.begin():
        firm = Client(name=company, erp_company_id=70 + erp.issued)
        session.add(firm)
        await session.flush()
        person = ClientContact(
            client_id=firm.id, full_name="Demo Person", email="buyer@example.test", is_primary=True
        )
        session.add(person)
        await session.flush()
        client_id, contact_id = firm.id, person.id
    row_id = await _invite_from_card(sessions, client, auth, erp, client_id, contact_id)
    return Invited(row_id, client_id, contact_id)


async def test_the_waiting_batch_is_listed_and_only_the_named_letters_go(
    sessions: async_sessionmaker[AsyncSession], client: TestClient, harness: Harness
) -> None:
    auth = await headers(sessions, client, "admin")
    erp = _erp(client)
    first = await _accept(sessions, client, "payment_received", "erp-w-1")
    second = await _accept(sessions, client, "payment_reminder", "erp-w-2")
    third = await _accept(sessions, client, "payment_reminder", "erp-w-3")
    invite = await _invited(sessions, client, auth, erp, "Buyer Demo")
    other = await _invited(sessions, client, auth, erp, "Second Demo")
    erp.calls.clear()
    saved = client.put(URL, json=connector_body(), headers=auth).json()

    listed = client.get(f"{URL}/missed", headers=auth).json()
    assert saved["missed"] == len(listed["items"]) == 5, "the count is the length of the list"
    assert [i["id"] for i in listed["items"]] == [
        first,
        second,
        third,
        invite.row_id,
        other.row_id,
    ]
    assert listed["kinds"] == [
        {"kind": "payment_received", "count": 1},
        {"kind": "payment_reminder", "count": 2},
        {"kind": "portal_invitation", "count": 2},
    ]
    assert listed["items"][3]["to_email"] == "buyer@example.test"
    assert listed["items"][3]["to_name"] == "Buyer Demo"
    assert listed["items"][0]["subject"] == "Счёт"
    assert listed["items"][0]["created_at"]

    # nothing goes without names: no body, an empty list
    assert client.post(f"{URL}/missed", headers=auth).status_code == 422
    assert client.post(f"{URL}/missed", json={"ids": []}, headers=auth).status_code == 422
    assert harness.queued == []
    assert erp.calls == []

    sent = client.post(f"{URL}/missed", json={"ids": [second, invite.row_id]}, headers=auth)
    assert sent.json() == {"queued": 2, "failed": []}
    assert harness.queued == [second]
    assert erp.calls == [(invite.client_id, "email", invite.contact_id)], "the other one waits"
    assert waiting_ids(client, auth) == [first, third, other.row_id], "the rest still waits"

    again = client.post(f"{URL}/missed", json={"ids": [second, invite.row_id]}, headers=auth)
    assert again.json() == {"queued": 0, "failed": []}
    assert (harness.queued, len(erp.calls)) == ([second], 1), "a second press sends nothing"


async def test_a_waiting_invitation_goes_only_by_a_new_issue(
    sessions: async_sessionmaker[AsyncSession], client: TestClient, harness: Harness
) -> None:
    auth = await headers(sessions, client, "admin")
    erp = _erp(client)
    invite = await _invited(sessions, client, auth, erp, "Buyer Demo")
    async with sessions() as session:
        row = await session.get(EmailLog, invite.row_id)
        assert row is not None
        assert row.body_ciphertext is None, "the link and code are not kept"
    # a row written before the table of kinds: the text is there and still must not go
    async with sessions() as session, session.begin():
        row = await session.get(EmailLog, invite.row_id)
        assert row is not None
        row.body_ciphertext = SecretCipher(SECRETS_KEY).encrypt("old link")
    saved = client.put(URL, json=connector_body(), headers=auth).json()
    assert saved["missed"] == len(waiting_ids(client, auth)) == 1

    again = client.post(f"/api/v1/mail/sent/{invite.row_id}/resend", headers=auth)
    assert again.status_code == 409, again.text
    erp.calls.clear()
    sent = client.post(f"{URL}/missed", json={"ids": [invite.row_id]}, headers=auth)
    assert sent.json() == {"queued": 1, "failed": []}
    assert len(erp.calls) == 1
    assert harness.queued == [], "the old letter never went"


async def test_an_invitation_erp_did_not_take_stays_and_is_reported(
    sessions: async_sessionmaker[AsyncSession], client: TestClient
) -> None:
    auth = await headers(sessions, client, "admin")
    erp = _erp(client)
    invite = await _invited(sessions, client, auth, erp, "Buyer Demo")
    client.put(URL, json=connector_body(), headers=auth)
    erp.down = True

    out = client.post(f"{URL}/missed", json={"ids": [invite.row_id]}, headers=auth)
    assert out.json() == {
        "queued": 0,
        "failed": [
            {"id": invite.row_id, "to_email": "buyer@example.test", "reason": "erp_unavailable"}
        ],
    }
    assert waiting_ids(client, auth) == [invite.row_id]
    assert client.get(URL, headers=auth).json()["missed"] == 1

    erp.down = False
    out = client.post(f"{URL}/missed", json={"ids": [invite.row_id]}, headers=auth)
    assert out.json() == {"queued": 1, "failed": []}
    assert waiting_ids(client, auth) == []


async def test_a_claim_left_by_a_dead_process_expires(
    sessions: async_sessionmaker[AsyncSession],
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth = await headers(sessions, client, "admin")
    erp = _erp(client)
    invite = await _invited(sessions, client, auth, erp, "Buyer Demo")
    client.put(URL, json=connector_body(), headers=auth)
    portal: PortalInviteService = client.app.state.container.portal_invites  # type: ignore[attr-defined]
    assert await portal._claim(invite.row_id)  # the process dies before ERP answers

    assert waiting_ids(client, auth) == [], "a claim in progress is not offered twice"
    monkeypatch.setattr(portal_invites, "CLAIM_TTL", timedelta(0))
    assert waiting_ids(client, auth) == [invite.row_id]
    erp.calls.clear()
    out = client.post(f"{URL}/missed", json={"ids": [invite.row_id]}, headers=auth)
    assert out.json()["queued"] == 1
    assert len(erp.calls) == 1


async def test_invitations_beyond_the_time_budget_keep_waiting(
    sessions: async_sessionmaker[AsyncSession],
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth = await headers(sessions, client, "admin")
    erp = _erp(client)
    invite = await _invited(sessions, client, auth, erp, "Buyer Demo")
    client.put(URL, json=connector_body(), headers=auth)
    monkeypatch.setattr(portal_invites, "SEND_BUDGET", timedelta(0))
    erp.calls.clear()

    out = client.post(f"{URL}/missed", json={"ids": [invite.row_id]}, headers=auth).json()
    assert [f["reason"] for f in out["failed"]] == ["not_reached"]
    assert erp.calls == []
    assert waiting_ids(client, auth) == [invite.row_id]


async def test_the_window_shows_the_address_the_new_invitation_goes_to(
    sessions: async_sessionmaker[AsyncSession], client: TestClient
) -> None:
    auth = await headers(sessions, client, "admin")
    erp = _erp(client)
    invite = await _invited(sessions, client, auth, erp, "Buyer Demo")
    async with sessions() as session, session.begin():
        person = await session.get(ClientContact, invite.contact_id)
        assert person is not None
        person.email = "new@example.test"
    client.put(URL, json=connector_body(), headers=auth)

    (item,) = client.get(f"{URL}/missed", headers=auth).json()["items"]
    assert (item["to_email"], item["previous_email"]) == ("new@example.test", "buyer@example.test")


async def test_an_invitation_sent_again_from_the_card_replaces_the_waiting_one(
    sessions: async_sessionmaker[AsyncSession], client: TestClient
) -> None:
    auth = await headers(sessions, client, "admin")
    erp = _erp(client)
    invite = await _invited(sessions, client, auth, erp, "Buyer Demo")
    newer = await _invite_from_card(
        sessions, client, auth, erp, invite.client_id, invite.contact_id
    )
    client.put(URL, json=connector_body(), headers=auth)

    assert waiting_ids(client, auth) == [newer]
    assert client.get(URL, headers=auth).json()["missed"] == 1


async def test_a_cancelled_invitation_says_so_in_the_client_card(
    sessions: async_sessionmaker[AsyncSession], client: TestClient
) -> None:
    auth = await headers(sessions, client, "admin")
    erp = _erp(client)
    invite = await _invited(sessions, client, auth, erp, "Buyer Demo")
    client.put(URL, json=connector_body(), headers=auth)
    client.post(f"{URL}/missed/cancel", json={"ids": [invite.row_id]}, headers=auth)

    portal: PortalInviteService = client.app.state.container.portal_invites  # type: ignore[attr-defined]
    async with sessions() as session:
        card = await portal.current(session, invite.client_id)
    assert card is not None
    assert (card.status, card.error) == ("failed", "cancelled_by_staff")
    assert "отменили" in (card.error_text or "")


async def test_a_letter_sent_again_by_hand_no_longer_waits(
    sessions: async_sessionmaker[AsyncSession], client: TestClient, harness: Harness
) -> None:
    auth = await headers(sessions, client, "admin")
    row_id = await _accept(sessions, client, "payment_received", "erp-h-1")
    client.put(URL, json=connector_body(), headers=auth)

    copy = client.post(f"/api/v1/mail/sent/{row_id}/resend", headers=auth)
    assert copy.status_code == 201, copy.text
    assert waiting_ids(client, auth) == []
    assert client.get(URL, headers=auth).json()["missed"] == 0
    out = client.post(f"{URL}/missed", json={"ids": [row_id]}, headers=auth)
    assert out.json()["queued"] == 0
    assert len(harness.queued) == 1, "the client gets one letter"


async def test_a_send_sees_the_copy_written_while_it_waited(
    sessions: async_sessionmaker[AsyncSession], client: TestClient, harness: Harness
) -> None:
    auth = await headers(sessions, client, "admin")
    row_id = await _accept(sessions, client, "payment_received", "erp-h-2")
    client.put(URL, json=connector_body(), headers=auth)
    mail: MailService = client.app.state.container.mail_service  # type: ignore[attr-defined]

    async with sessions() as holder, holder.begin():
        row = await holder.get(EmailLog, row_id, with_for_update=True)
        assert row is not None
        holder.add(
            EmailLog(
                to_email=row.to_email,
                subject=row.subject,
                template=row.template,
                lang=row.lang,
                status="queued",
                attempts=0,
                resent_from=row.id,
            )
        )
        await holder.flush()
        sending = asyncio.create_task(mail.send_missed([row_id], None))
        await asyncio.sleep(0.5)

    assert await asyncio.wait_for(sending, 10) == 0
    assert harness.queued == []


@pytest.mark.parametrize(
    "purpose", ["account_created_by_operator", "portal_magic_link", "a_kind_nobody_described"]
)
async def test_a_letter_with_a_secret_is_not_kept_and_does_not_wait(
    sessions: async_sessionmaker[AsyncSession], client: TestClient, purpose: str
) -> None:
    auth = await headers(sessions, client, "admin")
    row_id = await _accept(sessions, client, purpose, "erp-s-1", text="https://x.example/s#t=1")
    client.put(URL, json=connector_body(), headers=auth)

    assert waiting_ids(client, auth) == []
    async with sessions() as session:
        row = await session.get(EmailLog, row_id)
        assert row is not None
        assert row.body_ciphertext is None
    assert client.post(f"/api/v1/mail/sent/{row_id}/resend", headers=auth).status_code == 409


async def test_a_bot_link_that_stopped_working_is_said(
    sessions: async_sessionmaker[AsyncSession], client: TestClient
) -> None:
    auth = await headers(sessions, client, "admin")
    mail: MailService = client.app.state.container.mail_service  # type: ignore[attr-defined]
    letter = RenderedEmail(
        subject="Запрос принят", body="https://t.me/demo_bot?start=abc", lang="ru"
    )
    plain = RenderedEmail(subject="Запрос принят", body="Мы получили запрос", lang="ru")
    for body in (letter, letter, plain):
        with pytest.raises(ConflictError):
            await mail.send_rendered("web_confirmation", "lead@example.test", body)
    async with sessions() as session, session.begin():
        rows = (await session.scalars(select(EmailLog).order_by(EmailLog.id))).all()
        old, fresh, without = rows
        old.created_at = without.created_at = datetime.now(UTC) - timedelta(days=15)
        ids = [old.id, fresh.id, without.id]
    client.put(URL, json=connector_body(), headers=auth)

    listed = client.get(f"{URL}/missed", headers=auth).json()["items"]
    assert {i["id"]: i["link_expired"] for i in listed} == {
        ids[0]: True,
        ids[1]: False,
        ids[2]: False,
    }


async def test_a_dropped_letter_never_goes_and_the_journal_says_who_dropped_it(
    sessions: async_sessionmaker[AsyncSession], client: TestClient, harness: Harness
) -> None:
    auth = await headers(sessions, client, "admin")
    erp = _erp(client)
    dropped = await _accept(sessions, client, "payment_received", "erp-c-1")
    kept = await _accept(sessions, client, "payment_reminder", "erp-c-2")
    invite = (await _invited(sessions, client, auth, erp, "Buyer Demo")).row_id
    erp.calls.clear()
    client.put(URL, json=connector_body(), headers=auth)

    out = client.post(f"{URL}/missed/cancel", json={"ids": [dropped, invite]}, headers=auth)
    assert out.status_code == 200, out.text
    assert out.json() == {"cancelled": 2}
    assert waiting_ids(client, auth) == [kept]
    assert client.get(URL, headers=auth).json()["missed"] == 1
    again = client.post(f"{URL}/missed/cancel", json={"ids": [dropped, invite]}, headers=auth)
    assert again.json() == {"cancelled": 0}

    sent = client.post(f"{URL}/missed", json={"ids": [dropped, kept, invite]}, headers=auth)
    assert sent.json() == {"queued": 1, "failed": []}
    assert (harness.queued, erp.calls) == ([kept], [])

    log = {row["id"]: row for row in client.get(f"{URL}/log", headers=auth).json()}
    for row_id in (dropped, invite):
        assert log[row_id]["status"] == "skipped_no_smtp"
        assert log[row_id]["cancelled_at"]
        assert log[row_id]["cancelled_by_name"]
    assert log[kept]["cancelled_at"] is None
    skipped = client.get(f"{URL}/log?status=skipped_no_smtp", headers=auth).json()
    assert dropped not in [row["id"] for row in skipped], "dropped is not «mail not set up»"
    journal = client.get("/api/v1/mail/sent", headers=auth).json()["items"]
    by_id = {row["id"]: row for row in journal}
    assert by_id[dropped]["cancelled_by_name"] == log[dropped]["cancelled_by_name"]
    assert by_id[dropped]["cancelled_at"]
    async with sessions() as session:
        actions = [a.action for a in (await session.scalars(select(AuditLog))).all()]
    assert "integrations.smtp.missed_cancelled" in actions


async def test_a_send_waits_for_a_cancel_in_progress_and_does_not_take_its_letter(
    sessions: async_sessionmaker[AsyncSession], client: TestClient, harness: Harness
) -> None:
    """«Отправить» pressed while another person's «Не отправлять» (or «Отправить») holds the row."""
    auth = await headers(sessions, client, "admin")
    container = client.app.state.container  # type: ignore[attr-defined]
    row_id = await _accept(sessions, client, "payment_received", "erp-p-1")
    client.put(URL, json=connector_body(), headers=auth)
    mail: MailService = container.mail_service

    async with sessions() as holder, holder.begin():
        row = await holder.get(EmailLog, row_id, with_for_update=True)
        assert row is not None
        row.error = "cancelled_by_staff"
        await holder.flush()
        sending = asyncio.create_task(mail.send_missed([row_id], None))
        await asyncio.sleep(0.5)  # the send reaches the row while it is still held

    assert await asyncio.wait_for(sending, 10) == 0
    assert harness.queued == []


async def test_a_resend_waits_for_a_send_in_progress_and_writes_no_second_letter(
    sessions: async_sessionmaker[AsyncSession], client: TestClient
) -> None:
    """«Отправить ещё раз» locks the original: «Отправить» of the waiting letters holds it."""
    auth = await headers(sessions, client, "admin")
    row_id = await _accept(sessions, client, "payment_received", "erp-p-2")
    client.put(URL, json=connector_body(), headers=auth)
    mail: MailService = client.app.state.container.mail_service  # type: ignore[attr-defined]

    async with sessions() as holder, holder.begin():
        row = await holder.get(EmailLog, row_id, with_for_update=True)
        assert row is not None
        row.status = "queued"
        await holder.flush()
        resending = asyncio.create_task(mail.resend(row_id, None))
        await asyncio.sleep(0.5)  # the repeat reaches the row while it is still held

    with pytest.raises(ConflictError):
        await asyncio.wait_for(resending, 10)
    async with sessions() as session:
        assert len((await session.scalars(select(EmailLog))).all()) == 1


async def test_a_letter_whose_text_no_longer_opens_is_shown_and_never_goes(
    sessions: async_sessionmaker[AsyncSession], client: TestClient, harness: Harness
) -> None:
    """The encryption key was changed: the list still opens, the row can only be dropped."""
    auth = await headers(sessions, client, "admin")
    mail: MailService = client.app.state.container.mail_service  # type: ignore[attr-defined]
    letter = RenderedEmail(subject="Запрос принят", body="https://t.me/d?start=a", lang="ru")
    with pytest.raises(ConflictError):
        await mail.send_rendered("web_confirmation", "lead@example.test", letter)
    async with sessions() as session, session.begin():
        row = (await session.scalars(select(EmailLog))).one()
        row.created_at = datetime.now(UTC) - timedelta(days=15)
        row.body_ciphertext = b"written with another key"
        row_id = row.id
    client.put(URL, json=connector_body(), headers=auth)

    listed = client.get(f"{URL}/missed", headers=auth)
    assert listed.status_code == 200, listed.text
    (item,) = listed.json()["items"]
    assert (item["id"], item["unreadable"], item["link_expired"]) == (row_id, True, False)
    out = client.post(f"{URL}/missed", json={"ids": [row_id]}, headers=auth)
    assert out.json() == {"queued": 0, "failed": []}
    assert harness.queued == []
    dropped = client.post(f"{URL}/missed/cancel", json={"ids": [row_id]}, headers=auth)
    assert dropped.json() == {"cancelled": 1}


async def _while_erp_is_silent(
    sessions: async_sessionmaker[AsyncSession], client: TestClient, first: str, second: str
) -> tuple[Any, Any, Erp]:
    """Start `first` («card» or «batch»), and `second` while ERP has not answered it yet."""
    auth = await headers(sessions, client, "admin")
    erp = _erp(client)
    invite = await _invited(sessions, client, auth, erp, "Buyer Demo")
    client.put(URL, json=connector_body(), headers=auth)
    async with sessions() as session:
        admin = (await session.scalars(select(User))).one()
    who = Principal(admin.id, admin.email, frozenset({"admin"}), "test")
    portal = PortalInviteService(sessions, erp)  # type: ignore[arg-type]
    erp.calls.clear()
    erp.called.clear()
    erp.gate = asyncio.Event()

    async def press(way: str) -> Any:
        if way == "card":
            return await portal.resend(who, invite.client_id, "email", invite.contact_id)
        return await portal.send_missed(who, {invite.row_id})

    running = asyncio.create_task(press(first))
    await asyncio.wait_for(erp.called.wait(), 10)
    other = asyncio.create_task(press(second))
    await asyncio.wait([other], timeout=1)
    erp.gate.set()
    results = await asyncio.wait_for(asyncio.gather(running, other, return_exceptions=True), 10)
    return results[0], results[1], erp


@pytest.mark.parametrize("first", ["card", "batch"])
async def test_the_card_and_the_batch_do_not_invite_one_client_at_once(
    sessions: async_sessionmaker[AsyncSession], client: TestClient, first: str
) -> None:
    second = "batch" if first == "card" else "card"
    done, refused_one, erp = await _while_erp_is_silent(sessions, client, first, second)

    assert len(erp.calls) == 1, "a second issue would kill the link of the first letter"
    if first == "batch":
        assert (done.accepted, done.failed) == (1, [])
        assert isinstance(refused_one, ConflictError)
        assert refused_one.details["reason"] == "invite_in_progress"
    else:
        assert done.sent_via == ["email"]
        assert refused_one.accepted == 0
        assert [f.reason for f in refused_one.failed] == ["invite_in_progress"]


async def test_two_repeats_from_the_card_at_once_make_one_invitation(
    sessions: async_sessionmaker[AsyncSession], client: TestClient
) -> None:
    done, refused_one, erp = await _while_erp_is_silent(sessions, client, "card", "card")

    assert len(erp.calls) == 1
    assert done.sent_via == ["email"]
    assert isinstance(refused_one, ConflictError)
    assert refused_one.details["reason"] == "invite_in_progress"


async def test_the_batch_is_for_the_administrator_only(
    sessions: async_sessionmaker[AsyncSession], client: TestClient
) -> None:
    auth = await headers(sessions, client, "manager")
    assert client.get(f"{URL}/missed", headers=auth).status_code == 403
    assert client.post(f"{URL}/missed", json={"ids": [1]}, headers=auth).status_code == 403
    assert client.post(f"{URL}/missed/cancel", json={"ids": [1]}, headers=auth).status_code == 403


async def headers(
    sessions: async_sessionmaker[AsyncSession], client: TestClient, role: str
) -> dict[str, str]:
    account, password = await make_user(sessions, f"{role}@railtech.uz", [role])
    return login(client, account.email, password)


def connector_body(**extra: Any) -> dict[str, Any]:
    return {
        "host": "smtp.test",
        "port": 587,
        "security": "starttls",
        "from_email": "crm@railtech.test",
        "from_name": "RailTech CRM",
        "username": "crm",
        "smtp_password": RELAY_PASSWORD,
        "password": PASSWORD,
        **extra,
    }


@pytest.mark.parametrize("role", ["manager", "viewer"])
async def test_non_admin_forbidden(
    sessions: async_sessionmaker[AsyncSession], client: TestClient, role: str
) -> None:
    auth = await headers(sessions, client, role)
    assert client.get(URL, headers=auth).status_code == 403
    assert client.put(URL, json=connector_body(), headers=auth).status_code == 403
    assert client.post(f"{URL}/check", headers=auth).status_code == 403
    assert client.post(f"{URL}/test-send", headers=auth).status_code == 403
    assert client.get(f"{URL}/log", headers=auth).status_code == 403


async def test_anonymous_unauthorized(client: TestClient) -> None:
    assert client.get(URL).status_code == 401
    assert client.get(f"{URL}/log").status_code == 401


async def test_invite_without_smtp_is_clear_error_and_password_survives(
    sessions: async_sessionmaker[AsyncSession], client: TestClient, harness: Harness
) -> None:
    auth = await headers(sessions, client, "admin")
    status = client.get(URL, headers=auth).json()
    assert (status["configured"], status["settings_source"]) == (False, "none")
    assert client.post(f"{URL}/check", headers=auth).json()["details"]["reason"] == (
        "smtp_not_configured"
    )

    manager, manager_password = await make_user(sessions, "m@railtech.uz", ["manager"])
    invite = client.post(f"/api/v1/users/{manager.id}/invite", headers=auth)
    assert invite.status_code == 409, invite.text
    assert invite.json()["details"]["reason"] == "smtp_not_configured"
    # Пароль не менялся: менеджер входит прежним (Q-010 остаётся рабочим путём).
    login(client, manager.email, manager_password)
    assert harness.queued == []
    # Тестовое письмо без коннектора — тоже 409, но строка журнала `skipped_no_smtp` появляется.
    test_send = client.post(f"{URL}/test-send", headers=auth)
    assert test_send.status_code == 409
    log = client.get(f"{URL}/log", headers=auth).json()
    assert [row["status"] for row in log] == ["skipped_no_smtp"]
    assert log[0]["to_email"] == "admin@railtech.uz"
    assert client.get(f"{URL}/log?status=sent", headers=auth).json() == []


async def test_connector_saved_checked_and_letters_flow_through_journal(
    sessions: async_sessionmaker[AsyncSession], client: TestClient, harness: Harness
) -> None:
    auth = await headers(sessions, client, "admin")
    wrong = client.put(URL, json=connector_body(password="nope"), headers=auth)
    assert wrong.json()["details"]["reason"] == "wrong_password"
    bad_host = client.put(URL, json=connector_body(host="smtp.test:587"), headers=auth)
    assert bad_host.status_code == 422
    assert bad_host.json()["details"] == {"reason": "smtp_invalid_host", "field": "host"}

    saved = client.put(URL, json=connector_body(), headers=auth)
    assert saved.status_code == 200, saved.text
    status = saved.json()
    assert (status["configured"], status["host"], status["settings_source"]) == (
        True,
        "smtp.test",
        "db",
    )
    assert (status["username"], status["password_last4"], status["password_source"]) == (
        "crm",
        "Ab12",
        "db",
    )
    assert RELAY_PASSWORD not in saved.text

    checked = client.post(f"{URL}/check", headers=auth)
    assert checked.status_code == 200, checked.text
    assert checked.json() == {"server": "relay.test ESMTP", "authenticated": True, "latency_ms": 3}
    assert harness.transport.checked[0].password == RELAY_PASSWORD

    harness.transport.error = SmtpProbeError("auth_failed", "SMTP 535")
    rejected = client.post(f"{URL}/check", headers=auth)
    assert rejected.status_code == 502
    assert rejected.json()["details"]["reason"] == "smtp_auth_failed"
    harness.transport.error = None

    # Приглашение: прежний пароль закрыт, письмо со ссылкой в очереди; доставка → `sent`.
    manager, old_password = await make_user(sessions, "m@railtech.uz", ["manager"])
    invite = client.post(f"/api/v1/users/{manager.id}/invite", headers=auth)
    assert invite.status_code == 200, invite.text
    assert invite.json()["status"] == "queued"
    email_log_id = invite.json()["email_log_id"]
    assert harness.queued == [email_log_id]
    old_login = client.post(
        "/api/v1/auth/login", json={"email": manager.email, "password": old_password}
    )
    assert old_login.status_code == 401

    container = client.app.state.container  # type: ignore[attr-defined]
    assert await container.mail_service.deliver(email_log_id) is True
    (to, subject, body) = harness.transport.sent[0]
    assert to == "m@railtech.uz"
    assert "RailTech" in subject
    # ДВ-7: в письме ссылка «Задайте пароль» на Платформу, пароля нет.
    assert "https://platform.example.com/reset-password?token=" in body
    assert "localhost" not in body
    assert "емпорар" not in body.lower()
    assert "temporary" not in body.lower()
    assert old_password not in body
    temporary = body.split("token=")[1].split()[0]  # токен ссылки: в базе его быть не должно
    new_password = "Fresh-secret-2026-x"
    set_password = client.post(
        "/api/v1/auth/reset-password", json={"token": temporary, "new_password": new_password}
    )
    assert set_password.status_code == 204, set_password.text
    login(client, manager.email, new_password)
    again = client.post(
        "/api/v1/auth/reset-password", json={"token": temporary, "new_password": new_password}
    )
    assert again.status_code == 422  # ссылка одноразовая
    assert again.json()["details"]["reason"] == "reset_token_invalid"

    # Сброс по почте и тестовое письмо — тоже в журнале; фильтр по статусу работает.
    reset = client.post(f"/api/v1/users/{manager.id}/reset-password/email", headers=auth)
    assert reset.status_code == 200
    test_send = client.post(f"{URL}/test-send", headers=auth)
    assert test_send.status_code == 200
    log = client.get(f"{URL}/log", headers=auth).json()
    assert [(row["template"], row["status"]) for row in log] == [
        ("test", "queued"),
        ("password_reset", "queued"),
        ("invite", "sent"),
    ]
    assert client.get(f"{URL}/log?status=sent", headers=auth).json()[0]["id"] == email_log_id
    assert all(temporary not in row["subject"] for row in log)

    async with sessions() as session:
        rows = (await session.execute(select(EmailLog))).scalars().all()
        secrets = (await session.execute(select(IntegrationSecret))).scalars().all()
        audits = (await session.execute(select(AuditLog))).scalars().all()
    sent_row = next(r for r in rows if r.id == email_log_id)
    assert (sent_row.status, sent_row.body_ciphertext, sent_row.attempts) == ("sent", None, 1)
    assert sent_row.sent_at is not None
    assert all(temporary.encode() not in (r.body_ciphertext or b"") for r in rows)
    async with sessions() as session:
        stored = (await session.execute(select(PasswordResetToken))).scalars().all()
    assert {t.token_hash for t in stored} >= {hash_token(temporary)}
    assert all(t.token_hash != temporary for t in stored)
    assert {s.key for s in secrets} >= {"smtp_username", "smtp_password"}
    assert all(RELAY_PASSWORD.encode() not in s.ciphertext for s in secrets)
    actions = [a.action for a in audits]
    assert actions.count("integrations.smtp") == 1
    assert {"user.invite", "user.reset_password_email"} <= set(actions)
    assert all(RELAY_PASSWORD not in repr((a.before, a.after)) for a in audits)
    assert all(temporary not in repr((a.before, a.after)) for a in audits)


# --- СЦ-3: письма, не ушедшие без почты, уходят после её подключения ----------------------------


async def test_missed_letters_go_out_after_mail_is_connected(
    sessions: async_sessionmaker[AsyncSession], client: TestClient, harness: Harness
) -> None:
    from app.services.mail_templates import RenderedEmail

    auth = await headers(sessions, client, "admin")
    container = client.app.state.container  # type: ignore[attr-defined]
    mail: MailService = container.mail_service
    text = RenderedEmail(subject="Ответ клиенту", body="Здравствуйте", lang="ru")

    # Без почты: своё письмо без секрета хранит текст, приглашение со входом — нет.
    with pytest.raises(ConflictError):
        await mail.send_rendered("access_changed", "client@example.test", text)
    with pytest.raises(ConflictError):
        await mail.send_rendered("invite", "staff@example.test", text)
    erp_id = await _accept(sessions, client, "payment_received", "erp-key-1")
    eds_id = await _accept(sessions, client, "outgoing_letter", "eds-key-1", source="eds")
    async with sessions() as session:
        rows = {r.template: r for r in (await session.scalars(select(EmailLog))).all()}
    own_id = rows["access_changed"].id
    assert rows["access_changed"].body_ciphertext is not None
    assert rows["invite"].body_ciphertext is None

    before = client.get(URL, headers=auth).json()
    assert before["configured"] is False
    assert before["missed"] == 0, "без почты отправлять нечем — счётчика нет"

    saved = client.put(URL, json=connector_body(), headers=auth)
    assert saved.json()["missed"] == 2, (
        "своё письмо и письмо ERP; EDS и приглашение со входом — нет"
    )

    assert waiting_ids(client, auth) == [own_id, erp_id]
    sent = client.post(f"{URL}/missed", json={"ids": [own_id, erp_id, eds_id]}, headers=auth)
    assert sent.status_code == 200, sent.text
    assert sent.json() == {"queued": 2, "failed": []}
    assert sorted(harness.queued) == sorted([own_id, erp_id]), "та же строка журнала, не копия"
    assert client.get(URL, headers=auth).json()["missed"] == 0

    async with sessions() as session:
        after = {r.id: r for r in (await session.scalars(select(EmailLog))).all()}
        audits = [a.action for a in (await session.scalars(select(AuditLog))).all()]
    assert (after[erp_id].status, after[erp_id].error, after[erp_id].request_key) == (
        "queued",
        None,
        "erp-key-1",
    )
    assert after[eds_id].status == "skipped_no_smtp", "письма EDS уходят из документа"
    assert "integrations.smtp.missed_sent" in audits

    assert await mail.deliver(erp_id) is True
    async with sessions() as session:
        delivered = await session.get(EmailLog, erp_id)
    assert delivered is not None
    assert delivered.status == "sent"


async def test_document_letters_are_left_out_of_the_missed_batch(
    sessions: async_sessionmaker[AsyncSession], client: TestClient, harness: Harness
) -> None:
    """Письма документов ERP (КП, документ по ссылке, заказ поставщику, с вложением) не уходят
    пачкой «Отправить» без окна: в пачку не входят, считаются отдельно (`documents_missed`) и ждут
    отправки из карточки документа. Отбор — по `ref_kind`, вложение — запасной признак."""
    auth = await headers(sessions, client, "admin")
    plain_id = await _accept(sessions, client, "payment_received", "erp-key-2")

    async def document(purpose: str, key: str, kind: str) -> int:
        return await _accept(sessions, client, purpose, key, ref={"kind": kind, "id": "1"})

    # Шаблоны вне `DOCUMENT_TEMPLATES`: документ узнаётся только по `ref_kind`
    quote_id = await document("price_request", "erp-quote-1", "quote")
    link_id = await document("payment_reminder", "erp-doc-1", "invoice")
    order_id = await document("new_rfq_seller", "erp-order-1", "supplier_order")
    async with sessions() as session, session.begin():
        attached = EmailLog(
            to_email="client@example.test",
            subject="Документ",
            template="generated_document",
            lang="ru",
            status="skipped_no_smtp",
            error="smtp_not_configured",
            attempts=0,
            source="erp",
            purpose="generated_document",
            request_key="erp-key-3",
            body_ciphertext=SecretCipher(SECRETS_KEY).encrypt("Текст письма"),
            links_ciphertext=SecretCipher(SECRETS_KEY).encrypt("[]"),
            links_expire_at=datetime.now(UTC) + timedelta(days=30),
        )
        session.add(attached)
        await session.flush()
        attached_id = attached.id

    saved = client.put(URL, json=connector_body(), headers=auth).json()
    assert saved["missed"] == 1
    assert saved["documents_missed"] == 4

    assert waiting_ids(client, auth) == [plain_id]
    every = [plain_id, quote_id, link_id, order_id, attached_id]
    sent = client.post(f"{URL}/missed", json={"ids": every}, headers=auth)
    assert sent.json() == {"queued": 1, "failed": []}
    assert harness.queued == [plain_id], "в пачке письма без документа"
    async with sessions() as session:
        rows = {r.id: r for r in (await session.scalars(select(EmailLog))).all()}
    for document_id in (quote_id, link_id, order_id, attached_id):
        assert rows[document_id].status == "skipped_no_smtp"


async def test_missed_letters_wait_while_mail_is_paused(
    sessions: async_sessionmaker[AsyncSession], client: TestClient, harness: Harness
) -> None:
    auth = await headers(sessions, client, "admin")
    container = client.app.state.container  # type: ignore[attr-defined]
    erp_id = await _accept(sessions, client, "payment_received", "erp-key-2")
    client.put(URL, json=connector_body(), headers=auth)

    async def paused() -> bool:
        return True

    container.mail_service._paused = paused  # пауза почты: строки ждут `resume_queued`
    assert await container.mail_service.send_missed([erp_id], None) == 1
    assert harness.queued == []
    async with sessions() as session:
        row = await session.get(EmailLog, erp_id)
    assert row is not None
    assert row.status == "queued"

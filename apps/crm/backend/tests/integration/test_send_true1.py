"""SEND-TRUE-1: a letter is only queued at the click. The item carries its final state, a refusal of
the mail server reaches the author in the bell and the letter can be sent again."""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.domain.bounce import Bounce
from app.domain.errors import ConflictError
from app.domain.mail_delivery import RESENDS_PER_HOUR
from app.integrations.smtp import SmtpCheck, SmtpConnection, SmtpProbeError
from app.main import create_app
from app.models.auth import PasswordResetToken
from app.models.email import EmailLog, EmailUndeliverable
from app.models.leads import Lead, Message
from app.models.staff_tickets import StaffNotification
from app.security.secrets_store import SecretCipher
from app.services import bounces
from app.services.mail import MailService
from tests.integration.crm_helpers import PASSWORD, login, make_user

pytestmark = pytest.mark.integration

SECRETS_KEY = "k" * 64


class FakeTransport:
    def __init__(self) -> None:
        self.error: SmtpProbeError | None = None
        self.sent: list[str] = []

    async def check(self, connection: SmtpConnection) -> SmtpCheck:
        return SmtpCheck("relay.test", False, 1)

    async def send(self, connection: SmtpConnection, to: str, subject: str, body: str) -> str:
        if self.error is not None:
            raise self.error
        self.sent.append(to)
        return f"<{len(self.sent)}@relay.test>"


#: The password of the administrator of the current test.
admin_password: dict[str, str] = {}


def refused() -> SmtpProbeError:
    return SmtpProbeError("rejected", "SMTP 550", permanent=True)


@pytest.fixture
def transport() -> FakeTransport:
    return FakeTransport()


@pytest.fixture
def client(live_settings: Settings, transport: FakeTransport) -> Iterator[TestClient]:
    settings = live_settings.model_copy(
        update={
            "secrets_key": SecretStr(SECRETS_KEY),
            "platform_public_url": "https://platform.example.com",
        }
    )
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
            transport,
            enqueue,
        )
        container.__dict__.pop("lead_service", None)
        container.__dict__.pop("user_invites", None)
        yield test_client


def mail_of(client: TestClient) -> MailService:
    return client.app.state.container.mail_service  # type: ignore[attr-defined,no-any-return]


async def admin_headers(
    sessions: async_sessionmaker[AsyncSession], client: TestClient
) -> tuple[int, dict[str, str]]:
    admin, password = await make_user(sessions, "st1-admin@example.com", ["admin"])
    admin_password["value"] = password
    me = login(client, admin.email, password)
    response = client.put(
        "/api/v1/integrations/smtp",
        json={
            "host": "smtp.test",
            "port": 587,
            "security": "starttls",
            "from_email": "crm@example.com",
            "from_name": "Company",
            "username": "crm",
            "smtp_password": "relay-password-Ab12-test",
            "password": password,
        },
        headers=me,
    )
    assert response.status_code == 200, response.text
    return admin.id, me


async def replied_lead(
    sessions: async_sessionmaker[AsyncSession], client: TestClient, live_settings: Settings
) -> tuple[int, int, dict[str, str], dict[str, str]]:
    """(lead id, author id, author headers, admin headers) of a lead answered by e-mail."""
    from tests.integration.test_lead_intake import web_body

    _, admin = await admin_headers(sessions, client)
    response = client.post("/api/v1/leads/web", json=web_body(live_settings))
    lead_id = int(response.json()["lead_id"])
    manager, password = await make_user(sessions, "st1-manager@example.com", ["manager"])
    me = login(client, manager.email, password)
    assert client.post(f"/api/v1/leads/{lead_id}/actions/take", headers=me).status_code == 200
    sent = client.post(
        f"/api/v1/leads/{lead_id}/messages",
        json={"text": "Добрый день", "client_message_id": "st1-key-01"},
        headers=me,
    )
    assert sent.status_code == 200, sent.text
    return lead_id, manager.id, me, admin


def reply_of(client: TestClient, lead_id: int, headers: dict[str, str]) -> dict[str, Any]:
    items = client.get(f"/api/v1/leads/{lead_id}/messages", headers=headers).json()
    return next(m for m in items if m["role"] == "manager")


async def letter_id(sessions: async_sessionmaker[AsyncSession], template: str) -> int:
    async with sessions() as session:
        found = await session.scalars(
            select(EmailLog.id).where(EmailLog.template == template).order_by(EmailLog.id.desc())
        )
        return int(found.first() or 0)


async def notices(
    sessions: async_sessionmaker[AsyncSession], user_id: int
) -> list[StaffNotification]:
    async with sessions() as session:
        rows = await session.scalars(
            select(StaffNotification)
            .where(
                StaffNotification.user_id == user_id,
                StaffNotification.kind == "mail_refused",
            )
            .order_by(StaffNotification.id)
        )
        return list(rows.all())


async def test_refused_reply_shows_on_the_message_and_rings_the_author(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    transport: FakeTransport,
) -> None:
    lead_id, author, me, _ = await replied_lead(sessions, client, live_settings)
    assert reply_of(client, lead_id, me)["mail"]["state"] == "queued"
    assert await notices(sessions, author) == []

    transport.error = refused()
    assert await mail_of(client).deliver(await letter_id(sessions, "lead_reply")) is False

    mail = reply_of(client, lead_id, me)["mail"]
    assert (mail["state"], mail["reason"], mail["can_resend"]) == ("failed", "refused", True)
    [notice] = await notices(sessions, author)
    assert (notice.tab, notice.object_kind, notice.object_id) == ("decisions", "lead", str(lead_id))
    assert "не дошло" in notice.title
    assert notice.read_at is None


async def test_temporary_trouble_keeps_the_letter_queued_and_success_says_sent(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    transport: FakeTransport,
) -> None:
    lead_id, author, me, _ = await replied_lead(sessions, client, live_settings)
    row = await letter_id(sessions, "lead_reply")
    transport.error = SmtpProbeError("unavailable", "TimeoutError")
    with pytest.raises(SmtpProbeError):
        await mail_of(client).deliver(row)
    assert reply_of(client, lead_id, me)["mail"]["state"] == "queued"
    assert await notices(sessions, author) == []

    transport.error = None
    assert await mail_of(client).deliver(row) is True

    mail = reply_of(client, lead_id, me)["mail"]
    assert (mail["state"], mail["reason"], mail["can_resend"]) == ("sent", None, False)


async def test_resend_moves_the_message_to_the_new_letter_once_and_reads_the_notice(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    transport: FakeTransport,
) -> None:
    lead_id, author, me, _ = await replied_lead(sessions, client, live_settings)
    transport.error = refused()
    await mail_of(client).deliver(await letter_id(sessions, "lead_reply"))
    failed = reply_of(client, lead_id, me)["mail"]["email_log_id"]

    again = client.post(f"/api/v1/mail/sent/{failed}/resend", headers=me)
    assert again.status_code == 201, again.text

    mail = reply_of(client, lead_id, me)["mail"]
    assert (mail["email_log_id"], mail["state"]) == (again.json()["id"], "queued")
    [notice] = await notices(sessions, author)
    assert notice.read_at is not None
    assert client.post(f"/api/v1/mail/sent/{failed}/resend", headers=me).status_code == 409
    listed = {r["id"]: r for r in client.get("/api/v1/mail/sent", headers=me).json()["items"]}
    assert (listed[failed]["resent"], listed[failed]["resendable"]) == (True, False)
    assert listed[again.json()["id"]]["resent"] is False


async def test_two_resends_at_once_make_one_letter(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    transport: FakeTransport,
) -> None:
    _, author, _, _ = await replied_lead(sessions, client, live_settings)
    transport.error = refused()
    failed = await letter_id(sessions, "lead_reply")
    await mail_of(client).deliver(failed)
    mail = MailService(
        sessions,
        mail_of(client)._store,
        SecretCipher(SECRETS_KEY),
        mail_of(client)._config,
        mail_of(client)._settings,
        transport,
        mail_of(client)._enqueue,
    )

    async def holder() -> None:
        # Both resends are inside the race window: the row of the message is held until both wait
        async with sessions() as session, session.begin():
            await session.execute(
                select(Message)
                .where(Message.meta["email_log_id"].astext == str(failed))
                .with_for_update()
            )
            locked.set()
            await asyncio.sleep(0.5)

    locked = asyncio.Event()
    held = asyncio.create_task(holder())
    await locked.wait()
    results = await asyncio.gather(
        mail.resend(failed, author), mail.resend(failed, author), return_exceptions=True
    )
    await held

    assert sum(isinstance(r, ConflictError) for r in results) == 1, results
    async with sessions() as session:
        letters = await session.scalars(select(EmailLog).where(EmailLog.template == "lead_reply"))
        assert len(letters.all()) == 2


async def test_a_resend_of_a_reply_waits_for_whoever_holds_the_original(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    transport: FakeTransport,
) -> None:
    """«Отправить» of the waiting letters holds the row: the repeat waits and is then refused."""
    _, author, _, _ = await replied_lead(sessions, client, live_settings)
    transport.error = refused()
    failed = await letter_id(sessions, "lead_reply")
    await mail_of(client).deliver(failed)
    mail = MailService(
        sessions,
        mail_of(client)._store,
        SecretCipher(SECRETS_KEY),
        mail_of(client)._config,
        mail_of(client)._settings,
        transport,
        mail_of(client)._enqueue,
    )

    async with sessions() as holder, holder.begin():
        row = await holder.get(EmailLog, failed, with_for_update=True)
        assert row is not None
        row.status = "queued"
        await holder.flush()
        resending = asyncio.create_task(mail.resend(failed, author))
        await asyncio.sleep(0.5)  # the repeat reaches the row while it is still held

    with pytest.raises(ConflictError):
        await asyncio.wait_for(resending, 10)
    async with sessions() as session:
        letters = await session.scalars(select(EmailLog).where(EmailLog.template == "lead_reply"))
        assert len(letters.all()) == 1


async def test_a_bounce_after_acceptance_is_a_refusal_too(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    transport: FakeTransport,
) -> None:
    lead_id, author, me, _ = await replied_lead(sessions, client, live_settings)
    row = await letter_id(sessions, "lead_reply")
    await mail_of(client).deliver(row)
    async with sessions() as session, session.begin():
        letter = await session.get(EmailLog, row)
        assert letter is not None
        report = Bounce(
            recipients=(letter.to_email,),
            severity="permanent",
            reason="mailbox_not_found",
            status="5.1.1",
            diagnostic="user unknown",
            original_message_id=letter.message_id,
            reply_ids=(),
        )
        await bounces.apply(session, report, "report-1@relay.test")

    mail = reply_of(client, lead_id, me)["mail"]
    assert (mail["state"], mail["reason"]) == ("failed", "mailbox_not_found")
    # the address is marked undeliverable: sending to it again cannot help
    assert mail["can_resend"] is False
    assert len(await notices(sessions, author)) == 1


async def invited(
    sessions: async_sessionmaker[AsyncSession], client: TestClient
) -> tuple[int, int, dict[str, str]]:
    admin_id, admin = await admin_headers(sessions, client)
    employee, _ = await make_user(sessions, "st1-new@example.com", ["manager"])
    proof = client.post("/api/v1/auth/reauth", json={"password": PASSWORD}, headers=admin)
    headers = {**admin}
    if proof.status_code == 200:
        headers["X-Step-Up-Token"] = proof.json().get("token", "")
    response = client.post(f"/api/v1/users/{employee.id}/invite", headers=headers)
    assert response.status_code == 200, response.text
    return employee.id, admin_id, admin


def access_mail(client: TestClient, user_id: int, headers: dict[str, str]) -> Any:
    one = client.get(f"/api/v1/users/{user_id}", headers=headers).json()
    listed = client.get("/api/v1/users", headers=headers).json()
    assert next(u for u in listed if u["id"] == user_id)["access_mail"] == one["access_mail"]
    return one["access_mail"]


async def test_refused_invitation_shows_on_the_employee_and_rings_the_admin(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    transport: FakeTransport,
) -> None:
    employee, admin_id, admin = await invited(sessions, client)
    assert access_mail(client, employee, admin) == {
        "kind": "invite",
        "state": "queued",
        "reason": None,
        "link_expired": False,
    }

    transport.error = refused()
    await mail_of(client).deliver(await letter_id(sessions, "invite"))

    assert access_mail(client, employee, admin) == {
        "kind": "invite",
        "state": "failed",
        "reason": "refused",
        "link_expired": False,
    }
    [notice] = await notices(sessions, admin_id)
    assert (notice.object_kind, notice.object_id) == ("employee", str(employee))
    assert "Приглашение не дошло" in notice.title

    again = client.post(f"/api/v1/users/{employee}/invite", headers=admin)
    assert again.status_code == 200, again.text
    assert access_mail(client, employee, admin)["state"] == "queued"
    [notice] = await notices(sessions, admin_id)
    assert notice.read_at is not None


async def test_temporary_password_replaces_the_letter_state(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    transport: FakeTransport,
) -> None:
    employee, admin_id, admin = await invited(sessions, client)
    transport.error = refused()
    await mail_of(client).deliver(await letter_id(sessions, "invite"))

    assert client.post(f"/api/v1/users/{employee}/reset-password", headers=admin).status_code == 200

    # the password was handed over on screen: the refused letter no longer matters
    assert access_mail(client, employee, admin) is None
    [notice] = await notices(sessions, admin_id)
    assert notice.read_at is not None


async def test_an_expired_link_is_not_shown_as_a_working_one(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    transport: FakeTransport,
) -> None:
    employee, _, admin = await invited(sessions, client)
    await mail_of(client).deliver(await letter_id(sessions, "invite"))
    assert access_mail(client, employee, admin)["link_expired"] is False

    async with sessions() as session, session.begin():
        await session.execute(
            update(PasswordResetToken)
            .where(PasswordResetToken.user_id == employee)
            .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )

    mail = access_mail(client, employee, admin)
    assert (mail["state"], mail["link_expired"]) == ("sent", True)


async def sent_reply(
    sessions: async_sessionmaker[AsyncSession],
    client: TestClient,
    live_settings: Settings,
) -> tuple[int, int, int, dict[str, str], EmailLog]:
    """(lead, author, row id, headers, row) of a reply the mail server accepted."""
    lead_id, author, me, _ = await replied_lead(sessions, client, live_settings)
    row_id = await letter_id(sessions, "lead_reply")
    await mail_of(client).deliver(row_id)
    async with sessions() as session:
        row = await session.get(EmailLog, row_id)
        assert row is not None
    return lead_id, author, row_id, me, row


def report(row: EmailLog, address: str, status: str, reason: Any, *, own_id: bool = True) -> Bounce:
    return Bounce(
        recipients=(address,),
        severity="permanent" if status.startswith("5") else "soft",
        reason=reason,
        status=status,
        diagnostic=reason,
        original_message_id=row.message_id if own_id else None,
        reply_ids=(),
    )


async def arrive(
    sessions: async_sessionmaker[AsyncSession], bounce: Bounce, report_id: str
) -> None:
    async with sessions() as session, session.begin():
        await bounces.apply(session, bounce, report_id)


def assert_still_accepted(
    client: TestClient, lead_id: int, headers: dict[str, str], row_id: int
) -> None:
    mail = reply_of(client, lead_id, headers)["mail"]
    assert (mail["state"], mail["can_resend"]) == ("sent", False)
    # a forged POST makes no letter
    forged = client.post(f"/api/v1/mail/sent/{row_id}/resend", headers=headers)
    assert forged.status_code == 409, forged.text


def journal_rows(client: TestClient, row_id: int) -> tuple[dict[str, Any], dict[str, Any]]:
    """The letter as the delivery journal and «Sent mail» give it to the administrator."""
    admin = login(client, "st1-admin@example.com", admin_password["value"])
    log = client.get("/api/v1/integrations/smtp/log", headers=admin).json()
    sent = client.get("/api/v1/mail/sent", headers=admin).json()["items"]
    return (
        next(r for r in log if r["id"] == row_id),
        next(r for r in sent if r["id"] == row_id),
    )


async def reply_letters(sessions: async_sessionmaker[AsyncSession]) -> int:
    async with sessions() as session:
        rows = await session.scalars(select(EmailLog).where(EmailLog.template == "lead_reply"))
        return len(rows.all())


async def test_a_report_about_a_copy_address_does_not_change_the_letter(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
) -> None:
    lead_id, author, row_id, me, row = await sent_reply(sessions, client, live_settings)
    async with sessions() as session, session.begin():
        await session.execute(
            update(EmailLog)
            .where(EmailLog.id == row_id)
            .values(thread_headers={"Cc": "st1-copy@example.com"})
        )
    await arrive(
        sessions,
        report(row, "st1-copy@example.com", "5.1.1", "mailbox_not_found"),
        "copy-1@relay.test",
    )

    assert_still_accepted(client, lead_id, me, row_id)
    assert await notices(sessions, author) == []
    assert await reply_letters(sessions) == 1
    for seen in journal_rows(client, row_id):
        assert (seen["status"], seen["refusal_reason"]) == ("sent", None)
    assert journal_rows(client, row_id)[0]["bounce_address"] == "st1-copy@example.com"

    # the same letter then comes back for the recipient: both journals say it, like the thread
    await arrive(
        sessions,
        report(row, row.to_email, "5.1.1", "mailbox_not_found"),
        "main-1@relay.test",
    )
    for seen in journal_rows(client, row_id):
        assert seen["refusal_reason"] == "mailbox_not_found"
    assert journal_rows(client, row_id)[0]["bounce_address"] == row.to_email.lower()
    assert reply_of(client, lead_id, me)["mail"]["state"] == "failed"


async def test_soft_reports_refuse_the_letter_once_the_address_is_blocked(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
) -> None:
    lead_id, author, _, me, row = await sent_reply(sessions, client, live_settings)
    soft = report(row, row.to_email, "4.2.2", "mailbox_full")
    for n in range(bounces.SOFT_LIMIT - 1):
        await arrive(sessions, soft, f"soft-{n}@relay.test")
    assert reply_of(client, lead_id, me)["mail"]["state"] == "sent"
    assert await notices(sessions, author) == []

    await arrive(sessions, soft, "soft-last@relay.test")

    mail = reply_of(client, lead_id, me)["mail"]
    assert (mail["state"], mail["reason"]) == ("failed", "mailbox_full")
    assert len(await notices(sessions, author)) == 1


async def test_a_later_soft_report_does_not_lift_a_refusal(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
) -> None:
    lead_id, author, _, me, row = await sent_reply(sessions, client, live_settings)
    await arrive(
        sessions, report(row, row.to_email, "5.1.1", "mailbox_not_found"), "hard@relay.test"
    )
    await arrive(sessions, report(row, row.to_email, "4.4.1", "other"), "late@relay.test")

    mail = reply_of(client, lead_id, me)["mail"]
    assert (mail["state"], mail["reason"]) == ("failed", "mailbox_not_found")
    assert len(await notices(sessions, author)) == 1


async def test_a_report_without_our_identifier_does_not_change_the_letter(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
) -> None:
    lead_id, author, row_id, me, row = await sent_reply(sessions, client, live_settings)
    await arrive(
        sessions,
        report(row, row.to_email, "5.1.1", "mailbox_not_found", own_id=False),
        "address-only@relay.test",
    )

    assert_still_accepted(client, lead_id, me, row_id)
    assert await notices(sessions, author) == []


async def refused_reply(
    sessions: async_sessionmaker[AsyncSession],
    client: TestClient,
    live_settings: Settings,
    transport: FakeTransport,
) -> tuple[int, dict[str, str], int]:
    lead_id, _, me, _ = await replied_lead(sessions, client, live_settings)
    transport.error = refused()
    row_id = await letter_id(sessions, "lead_reply")
    await mail_of(client).deliver(row_id)
    return lead_id, me, row_id


@pytest.mark.parametrize(
    ("change", "reason"),
    [("address", "mail_not_resendable"), ("block", "email_undeliverable")],
)
async def test_resend_conditions_are_checked_by_the_server(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    transport: FakeTransport,
    change: str,
    reason: str,
) -> None:
    lead_id, me, row_id = await refused_reply(sessions, client, live_settings, transport)
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        assert lead.email is not None
        if change == "address":
            lead.email = "st1-other@example.com"
        else:
            now = datetime.now(UTC)
            session.add(
                EmailUndeliverable(
                    email=lead.email.lower(),
                    kind="permanent",
                    reason="mailbox_not_found",
                    first_at=now,
                    last_at=now,
                )
            )
    assert reply_of(client, lead_id, me)["mail"]["can_resend"] is False

    forged = client.post(f"/api/v1/mail/sent/{row_id}/resend", headers=me)

    assert forged.status_code == 409, forged.text
    assert forged.json()["details"]["reason"] == reason
    assert await reply_letters(sessions) == 1


async def test_resends_to_one_address_are_limited_per_hour(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    transport: FakeTransport,
) -> None:
    _, me, row_id = await refused_reply(sessions, client, live_settings, transport)
    for _ in range(RESENDS_PER_HOUR):
        again = client.post(f"/api/v1/mail/sent/{row_id}/resend", headers=me)
        assert again.status_code == 201, again.text
        row_id = int(again.json()["id"])
        await mail_of(client).deliver(row_id)

    over = client.post(f"/api/v1/mail/sent/{row_id}/resend", headers=me)

    assert over.status_code == 429, over.text
    assert over.json()["details"]["reason"] == "rate_limited"
    assert await reply_letters(sessions) == 1 + RESENDS_PER_HOUR

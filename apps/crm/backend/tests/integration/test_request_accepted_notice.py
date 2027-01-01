"""«Заявка принята» по событию ERP `request.created` (D1-9, SPEC-v3 §3.1 шаг 2, §8).

Бот, а клиенту без Telegram — письмо; повторная доставка того же события второго сообщения не
даёт (inbox шины и ключи в `erp_event_notices`); заявка сотрудника в ERP клиенту не объявляется;
итог — в `client_notices`.
"""

import asyncio
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.errors import ConflictError, Reason, UpstreamUnavailableError
from app.integrations.erp_contacts import ErpContactLink
from app.models.auth import User
from app.models.clients import Client, ClientContact
from app.models.deals import Deal
from app.models.integrations import ErpEventNotice
from app.models.leads import Lead, TelegramIdentity
from app.models.notices import ClientNotice
from app.models.staff_tickets import StaffNotification
from app.services import contact_master
from app.services.mail_templates import RenderedEmail
from app.services.settings import SettingsService
from tests.bus_events import envelope_for
from tests.integration.bus_harness import ERP_DEAL, T0, Harness, data_for, event_type_of
from tests.integration.crm_helpers import make_user
from tests.waits import reached

pytestmark = pytest.mark.integration

CABINET = "https://cabinet.example.com"


class FakeMail:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, RenderedEmail]] = []
        self.error: Exception | None = None

    async def is_undeliverable(self, email: str | None) -> bool:
        return False

    async def send_rendered(self, template: str, to: str, rendered: RenderedEmail, **_: Any) -> Any:
        if self.error is not None:
            raise self.error
        self.sent.append((template, to, rendered))
        return type("Log", (), {"id": len(self.sent)})()


@pytest.fixture
def harness(sessions: async_sessionmaker[AsyncSession]) -> Iterator[Harness]:
    stand = Harness(sessions)
    yield stand
    stand.close()


@pytest.fixture
def mail(harness: Harness) -> FakeMail:
    fake = FakeMail()
    harness.notices._mail = fake  # type: ignore[assignment]
    return fake


async def set_cabinet(sessions: async_sessionmaker[AsyncSession]) -> None:
    await SettingsService(sessions, ttl_s=0).update(
        "company",
        {"crm_base_url": "http://x", "cabinet_url": CABINET},
        None,
        None,
    )


async def add_email(harness: Harness, client_id: int, email: str) -> None:
    """The client's contact with this address, in CRM and, as after a hand-over, in ERP."""
    async with harness.sessions() as session, session.begin():
        contact = ClientContact(
            client_id=client_id, full_name="Порядок", email=email, is_primary=True
        )
        session.add(contact)
        await session.flush()
        contact_id = contact.id
    harness.erp_contacts.links = [_link(contact_id, email)]


async def notice_rows(sessions: async_sessionmaker[AsyncSession]) -> list[ClientNotice]:
    async with sessions() as session:
        return list((await session.scalars(select(ClientNotice).order_by(ClientNotice.id))).all())


async def test_client_in_telegram_gets_the_message_with_the_open_cabinet_button(
    harness: Harness, mail: FakeMail, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await set_cabinet(sessions)
    client_id, _ = await harness.seed_client()
    event_id = await harness.store("request.created", client_id)

    assert await harness.process(event_id) == "processed"

    [(chat, text)] = harness.bot.sent
    assert chat == 777
    assert text.startswith(f"Заявка D-{ERP_DEAL} принята. Готовим КП")
    button = harness.bot.markups[0].inline_keyboard[0][0]
    assert (button.text, button.url) == ("Открыть кабинет", CABINET)
    assert mail.sent == [], "бот ушёл — письмо не нужно"
    [row] = await notice_rows(sessions)
    assert (row.kind, row.client_id, row.channel, row.status) == (
        "request_accepted",
        client_id,
        "telegram",
        "sent",
    )


async def test_redelivery_of_the_same_event_does_not_duplicate_the_message(
    harness: Harness, mail: FakeMail, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await set_cabinet(sessions)
    client_id, _ = await harness.seed_client()
    envelope_id = await harness.store("request.created", client_id, event_id=str(uuid.uuid4()))
    assert await harness.process(envelope_id) == "processed"

    # ERP не получила ответ и шлёт то же событие снова; сборщик тоже пробует досыпать.
    envelope = envelope_for(
        event_type_of("request.created"),
        data_for("request.created", client_id),
        time=T0,
        event_id=envelope_id,
    )
    repeat = await harness.post(envelope)
    assert repeat.body["status"] == "duplicate"
    assert await harness.notices.deliver(envelope_id) == 0

    assert len(harness.bot.sent) == 1
    assert len(await notice_rows(sessions)) == 1


async def test_client_without_telegram_gets_a_letter_once(
    harness: Harness, mail: FakeMail, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await set_cabinet(sessions)
    client_id, _ = await harness.seed_client(tg_user_id=None)
    await add_email(harness, client_id, "ivan@client.uz")
    event_id = await harness.store("request.created", client_id)

    assert await harness.process(event_id) == "processed"
    assert await harness.notices.deliver(event_id) == 0

    [(template, to, rendered)] = mail.sent
    assert (template, to) == ("request_accepted", "ivan@client.uz")
    assert rendered.subject == f"Заявка D-{ERP_DEAL} принята"
    assert CABINET in rendered.body
    assert f"D-{ERP_DEAL}" in rendered.body
    assert harness.bot.sent == []
    [row] = await notice_rows(sessions)
    assert (row.channel, row.status) == ("email", "queued")


async def test_telegram_of_the_clients_lead_counts_even_if_not_linked_to_the_client(
    harness: Harness, mail: FakeMail, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """Лид только с Telegram: аккаунт привязан к лиду клиента, к клиенту — ещё нет (D1-2 свяжет)."""
    await set_cabinet(sessions)
    client_id, _ = await harness.seed_client()
    async with sessions() as session, session.begin():
        await session.execute(update(TelegramIdentity).values(client_id=None))
    event_id = await harness.store("request.created", client_id)

    assert await harness.process(event_id) == "processed"

    assert [chat for chat, _ in harness.bot.sent] == [777]
    assert mail.sent == []


async def test_no_channel_at_all_is_quiet_and_not_retried(
    harness: Harness, mail: FakeMail, sessions: async_sessionmaker[AsyncSession]
) -> None:
    client_id, _ = await harness.seed_client(tg_user_id=None)
    event_id = await harness.store("request.created", client_id)

    assert await harness.process(event_id) == "processed"

    assert harness.bot.sent == []
    assert mail.sent == []
    notice = await harness.notice(event_id)
    assert notice is not None
    assert notice.notified_at is not None


async def test_staff_request_in_erp_is_not_announced_to_the_client(
    harness: Harness, mail: FakeMail
) -> None:
    client_id, _ = await harness.seed_client()
    event_id = await harness.store(
        "request.created", client_id, payload={"source": "erp", "erp_request_id": ERP_DEAL}
    )

    assert await harness.process(event_id) == "processed"

    assert harness.bot.sent == []
    assert mail.sent == []


async def test_request_from_the_cabinet_is_confirmed_too(harness: Harness, mail: FakeMail) -> None:
    client_id, _ = await harness.seed_client()
    event_id = await harness.store(
        "request.created", client_id, payload={"source": "cabinet", "erp_request_id": ERP_DEAL}
    )
    assert await harness.process(event_id) == "processed"
    assert len(harness.bot.sent) == 1


async def test_mail_not_configured_is_recorded_and_not_retried_forever(
    harness: Harness, mail: FakeMail, sessions: async_sessionmaker[AsyncSession]
) -> None:
    client_id, _ = await harness.seed_client(tg_user_id=None)
    await add_email(harness, client_id, "ivan@client.uz")
    mail.error = ConflictError("no smtp", reason=Reason.SMTP_NOT_CONFIGURED)
    event_id = await harness.store("request.created", client_id)

    assert await harness.process(event_id) == "processed"

    [row] = await notice_rows(sessions)
    assert (row.channel, row.status, row.error) == ("email", "skipped", "smtp_not_configured")
    notice = await harness.notice(event_id)
    assert notice is not None
    assert notice.notified_at is not None


async def test_unexpected_mail_failure_is_retried_by_the_sweeper(
    harness: Harness, mail: FakeMail, sessions: async_sessionmaker[AsyncSession]
) -> None:
    client_id, _ = await harness.seed_client(tg_user_id=None)
    await add_email(harness, client_id, "ivan@client.uz")
    mail.error = RuntimeError("queue is down")
    event_id = await harness.store("request.created", client_id)

    assert await harness.process(event_id) == "processed"
    pending = await harness.notice(event_id)
    assert pending is not None
    assert pending.notified_at is None, "письмо ещё не ушло — ждёт повтора"

    mail.error = None
    assert await harness.notices.deliver(event_id) == 1
    assert await harness.notices.deliver(event_id) == 0
    assert len(mail.sent) == 1


async def test_notice_items_carry_the_texts_in_the_leads_language(
    harness: Harness, sessions: async_sessionmaker[AsyncSession]
) -> None:
    client_id, lead_id = await harness.seed_client()
    async with sessions() as session, session.begin():
        from app.models.leads import Lead

        await session.execute(update(Lead).where(Lead.id == lead_id).values(language="uz"))
    event_id = await harness.store("request.created", client_id)
    await harness.process(event_id)

    [(_, text)] = harness.bot.sent
    assert text.startswith("Ariza D-9001 qabul qilindi")
    stored: ErpEventNotice | None = await harness.notice(event_id)
    assert stored is not None
    assert stored.items[0]["email"]["lang"] == "uz"


async def test_letter_goes_even_when_the_bot_is_down_and_the_telegram_part_waits(
    harness: Harness, mail: FakeMail, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """Письмо не ждёт бота, а сообщение сотруднику в Telegram не теряется: уйдёт сборщиком."""
    client_id, _ = await harness.seed_client(tg_user_id=None)
    await add_email(harness, client_id, "ivan@client.uz")
    staff, _ = await make_user(sessions, "wait@railtech.uz", ["manager"])
    async with sessions() as session, session.begin():
        await session.execute(update(User).where(User.id == staff.id).values(tg_user_id=9001))
    event_id = uuid.uuid4()
    items = [
        {
            "kind": "client",
            "client_id": client_id,
            "text": "Заявка принята",
            "buttons": [],
            "track": "request_accepted",
            "email": {"subject": "Заявка принята", "body": "Текст", "lang": "ru"},
        },
        {"kind": "staff", "user_id": staff.id, "text": "Клиент принял КП"},
    ]
    async with sessions() as session, session.begin():
        session.add(ErpEventNotice(event_id=event_id, items=items, sent=[]))
    harness.bot_available = False

    assert await harness.notices.deliver(str(event_id)) == 1
    waiting = await harness.notice(str(event_id))
    assert waiting is not None
    assert waiting.notified_at is None, "Telegram-часть ещё не ушла — строка остаётся для сборщика"
    assert len(mail.sent) == 1

    harness.bot_available = True
    assert await harness.notices.deliver(str(event_id)) == 1
    assert [chat for chat, _ in harness.bot.sent] == [9001]
    assert len(mail.sent) == 1, "письмо второй раз не уходит"
    done = await harness.notice(str(event_id))
    assert done is not None
    assert done.notified_at is not None


async def _local_deal(harness: Harness, client_id: int, lead_id: int, *, invite: bool) -> None:
    async with harness.sessions() as session, session.begin():
        session.add(
            Deal(client_id=client_id, lead_id=lead_id, title="Локальная", request_invite=invite)
        )


async def test_invite_switch_off_sends_acceptance_to_telegram_without_the_cabinet_button(
    harness: Harness, mail: FakeMail, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """PARTNER-GUARD: приглашение выключено — «Заявка принята» есть, кнопки кабинета нет."""
    await set_cabinet(sessions)
    client_id, lead_id = await harness.seed_client()
    await _local_deal(harness, client_id, lead_id, invite=False)
    event_id = await harness.store("request.created", client_id)

    assert await harness.process(event_id) == "processed"

    [(chat, text)] = harness.bot.sent
    assert chat == 777
    assert text.startswith(f"Заявка D-{ERP_DEAL} принята")
    assert harness.bot.markups[0] is None or not harness.bot.markups[0].inline_keyboard
    assert CABINET not in text
    assert mail.sent == []


async def test_invite_switch_off_sends_acceptance_letter_without_the_cabinet_link(
    harness: Harness, mail: FakeMail, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await set_cabinet(sessions)
    client_id, lead_id = await harness.seed_client(tg_user_id=None)
    await add_email(harness, client_id, "ivan@client.uz")
    await _local_deal(harness, client_id, lead_id, invite=False)
    event_id = await harness.store("request.created", client_id)

    assert await harness.process(event_id) == "processed"

    [(_, to, rendered)] = mail.sent
    assert to == "ivan@client.uz"
    assert f"D-{ERP_DEAL}" in rendered.body
    assert CABINET not in rendered.body
    assert CABINET not in rendered.subject
    assert harness.bot.sent == []


async def test_invite_switch_on_keeps_the_cabinet_link_in_the_letter(
    harness: Harness, mail: FakeMail, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """Парный случай: приглашение включено — ссылка на кабинет на месте."""
    await set_cabinet(sessions)
    client_id, lead_id = await harness.seed_client(tg_user_id=None)
    await add_email(harness, client_id, "ivan@client.uz")
    await _local_deal(harness, client_id, lead_id, invite=True)
    event_id = await harness.store("request.created", client_id)

    assert await harness.process(event_id) == "processed"

    [(_, _, rendered)] = mail.sent
    assert CABINET in rendered.body


# --- DM-PERSON-3C: адрес переданного клиента ведёт ERP ----------------------------------------


async def _linked(
    sessions: async_sessionmaker[AsyncSession], client_id: int, *emails: str
) -> list[int]:
    async with sessions() as session, session.begin():
        rows = [
            ClientContact(client_id=client_id, full_name="Тест", email=email, is_primary=i == 0)
            for i, email in enumerate(emails)
        ]
        session.add_all(rows)
        await session.flush()
        return [row.id for row in rows]


def _link(contact_id: int, email: str | None, *, archived: bool = False) -> ErpContactLink:
    return ErpContactLink(
        erp_contact_id=contact_id + 100,
        crm_contact_id=contact_id,
        name="Тест",
        email=email,
        archived=archived,
        updated_at=T0,
    )


async def _deliver_letter(harness: Harness, client_id: int) -> str:
    event_id = await harness.store("request.created", client_id)
    assert await harness.process(event_id) == "processed"
    return event_id


async def _age(sessions: async_sessionmaker[AsyncSession], event_id: str, ago: timedelta) -> None:
    async with sessions() as session, session.begin():
        await session.execute(
            update(ErpEventNotice)
            .where(ErpEventNotice.event_id == uuid.UUID(event_id))
            .values(created_at=datetime.now(UTC) - ago, lease_until=None)
        )


async def _bells(sessions: async_sessionmaker[AsyncSession]) -> list[StaffNotification]:
    async with sessions() as session:
        stmt = select(StaffNotification).order_by(StaffNotification.id)
        return list((await session.scalars(stmt)).all())


async def _owner(sessions: async_sessionmaker[AsyncSession], client_id: int) -> int:
    account, _ = await make_user(sessions, "owner@example.com", ["manager"])
    user_id = account.id
    async with sessions() as session, session.begin():
        await session.execute(
            update(Client).where(Client.id == client_id).values(owner_user_id=user_id)
        )
    return user_id


async def test_letter_goes_to_the_address_erp_holds_not_to_the_crm_copy(
    harness: Harness, mail: FakeMail, sessions: async_sessionmaker[AsyncSession]
) -> None:
    client_id, _ = await harness.seed_client(tg_user_id=None)
    [contact] = await _linked(sessions, client_id, "old@client.uz")
    harness.erp_contacts.links = [_link(contact, "new@client.uz")]

    await _deliver_letter(harness, client_id)

    assert [to for _, to, _ in mail.sent] == ["new@client.uz"]


@pytest.mark.parametrize(("erp_email", "archived"), [("ivan@client.uz", True), (None, False)])
async def test_contact_archived_or_without_address_in_erp_is_passed_over(
    harness: Harness,
    mail: FakeMail,
    sessions: async_sessionmaker[AsyncSession],
    erp_email: str | None,
    archived: bool,
) -> None:
    client_id, _ = await harness.seed_client(tg_user_id=None)
    first, second = await _linked(sessions, client_id, "ivan@client.uz", "second@client.uz")
    harness.erp_contacts.links = [
        _link(first, erp_email, archived=archived),
        _link(second, "second@client.uz"),
    ]

    await _deliver_letter(harness, client_id)

    assert [to for _, to, _ in mail.sent] == ["second@client.uz"]


async def test_address_erp_replaced_is_not_taken_back_from_the_lead(
    harness: Harness, mail: FakeMail, sessions: async_sessionmaker[AsyncSession]
) -> None:
    client_id, lead_id = await harness.seed_client(tg_user_id=None)
    [contact] = await _linked(sessions, client_id, "old@client.uz")
    async with sessions() as session, session.begin():
        await session.execute(update(Lead).where(Lead.id == lead_id).values(email="Old@client.uz"))
    harness.erp_contacts.links = [_link(contact, None)]

    await _deliver_letter(harness, client_id)

    assert mail.sent == []


async def test_erp_silent_sends_nothing_and_sends_once_erp_answers(
    harness: Harness, mail: FakeMail, sessions: async_sessionmaker[AsyncSession]
) -> None:
    client_id, _ = await harness.seed_client(tg_user_id=None)
    await _owner(sessions, client_id)
    [contact] = await _linked(sessions, client_id, "old@client.uz")
    harness.erp_contacts.error = UpstreamUnavailableError("erp is down")

    event_id = await _deliver_letter(harness, client_id)

    assert mail.sent == [], "the CRM copy may be outdated: nothing is sent"
    pending = await harness.notice(event_id)
    assert pending is not None
    assert pending.notified_at is None
    [row] = await notice_rows(sessions)
    assert (row.status, row.error) == ("queued", "erp_unavailable")
    assert await _bells(sessions) == [], "a short outage does not ring the bell"

    harness.erp_contacts.error = None
    harness.erp_contacts.links = [_link(contact, "new@client.uz")]
    assert await harness.notices.deliver(event_id) == 1

    assert [to for _, to, _ in mail.sent] == ["new@client.uz"]
    [row] = await notice_rows(sessions)
    assert (row.status, row.error) == ("queued", None)


async def test_employee_learns_of_a_waiting_letter_and_of_a_given_up_one(
    harness: Harness, mail: FakeMail, sessions: async_sessionmaker[AsyncSession]
) -> None:
    client_id, _ = await harness.seed_client(tg_user_id=None)
    owner = await _owner(sessions, client_id)
    await _linked(sessions, client_id, "old@client.uz")
    harness.erp_contacts.error = UpstreamUnavailableError("erp is down")
    event_id = await _deliver_letter(harness, client_id)

    await _age(sessions, event_id, timedelta(minutes=20))
    await harness.notices.sweep()
    await _age(sessions, event_id, timedelta(minutes=21))
    await harness.notices.sweep()

    [waiting] = await _bells(sessions)
    assert (waiting.user_id, waiting.object_kind, waiting.object_id) == (
        owner,
        "client",
        str(client_id),
    )

    await _age(sessions, event_id, timedelta(hours=25))
    await harness.notices.sweep()

    [_, given_up] = await _bells(sessions)
    assert "не отправлено" in given_up.title
    [row] = await notice_rows(sessions)
    assert (row.status, row.error) == ("failed", "erp_unavailable")
    assert mail.sent == []
    closed = await harness.notice(event_id)
    assert closed is not None
    assert closed.notified_at is not None


async def test_waiting_letter_with_no_address_left_in_erp_is_closed_and_said(
    harness: Harness, mail: FakeMail, sessions: async_sessionmaker[AsyncSession]
) -> None:
    client_id, _ = await harness.seed_client(tg_user_id=None)
    await _owner(sessions, client_id)
    [contact] = await _linked(sessions, client_id, "old@client.uz")
    harness.erp_contacts.error = UpstreamUnavailableError("erp is down")
    event_id = await _deliver_letter(harness, client_id)

    harness.erp_contacts.error = None
    harness.erp_contacts.links = [_link(contact, None)]
    await harness.notices.deliver(event_id)

    assert mail.sent == []
    [row] = await notice_rows(sessions)
    assert (row.status, row.error) == ("skipped", "CONTACT_CHANNEL_REQUIRED")
    [bell] = await _bells(sessions)
    assert "не отправлено" in bell.title


async def test_waiting_letter_of_a_test_company_rings_only_those_who_see_test_records(
    harness: Harness, mail: FakeMail, sessions: async_sessionmaker[AsyncSession]
) -> None:
    client_id, _ = await harness.seed_client(tg_user_id=None)
    await _owner(sessions, client_id)
    async with sessions() as session, session.begin():
        await session.execute(update(Client).where(Client.id == client_id).values(is_test=True))
    await _linked(sessions, client_id, "old@client.uz")
    harness.erp_contacts.error = UpstreamUnavailableError("erp is down")
    event_id = await _deliver_letter(harness, client_id)

    await _age(sessions, event_id, timedelta(minutes=20))
    await harness.notices.sweep()

    assert await _bells(sessions) == []


# --- the lead's e-mail and the CRM copy are never a way around ERP ---------------------------


async def _lead_email(sessions: async_sessionmaker[AsyncSession], lead_id: int, email: str) -> None:
    async with sessions() as session, session.begin():
        await session.execute(update(Lead).where(Lead.id == lead_id).values(email=email))


async def _platform_owner(sessions: async_sessionmaker[AsyncSession]) -> int:
    account, _ = await make_user(sessions, "boss@example.com", ["manager"])
    async with sessions() as session, session.begin():
        await session.execute(
            update(User).where(User.id == account.id).values(is_platform_owner=True)
        )
    return account.id


@pytest.mark.parametrize(
    ("copy", "lead", "erp", "archived", "deleted"),
    [
        ("gone@client.uz", "gone@client.uz", "gone@client.uz", True, True),
        ("old@client.uz", "new@client.uz", "new@client.uz", True, False),
        (None, "old@client.uz", None, False, False),
    ],
    ids=["deleted-in-crm", "archived-copy-lags", "erased-in-erp-and-copy"],
)
async def test_lead_address_is_no_way_around_erp(
    harness: Harness,
    mail: FakeMail,
    sessions: async_sessionmaker[AsyncSession],
    copy: str | None,
    lead: str,
    erp: str | None,
    archived: bool,
    deleted: bool,
) -> None:
    client_id, lead_id = await harness.seed_client(tg_user_id=None)
    [contact] = await _linked(sessions, client_id, "x@client.uz")
    async with sessions() as session, session.begin():
        if deleted:
            await session.execute(delete(ClientContact).where(ClientContact.id == contact))
        else:
            await session.execute(update(ClientContact).values(email=copy))
    await _lead_email(sessions, lead_id, lead)
    harness.erp_contacts.links = [_link(contact, erp, archived=archived)]

    await _deliver_letter(harness, client_id)

    assert mail.sent == []


async def test_lead_address_serves_a_company_erp_keeps_no_contacts_of(
    harness: Harness, mail: FakeMail, sessions: async_sessionmaker[AsyncSession]
) -> None:
    client_id, lead_id = await harness.seed_client(tg_user_id=None)
    await _lead_email(sessions, lead_id, "lead@client.uz")

    await _deliver_letter(harness, client_id)

    assert [to for _, to, _ in mail.sent] == ["lead@client.uz"]


@pytest.mark.parametrize(
    ("links", "why"),
    [(None, "нет компании"), ([], "не связаны с контактами в ERP")],
    ids=["no-such-company", "no-link-for-the-contact"],
)
async def test_the_copy_is_never_a_source_and_the_refusal_is_said_once(
    harness: Harness,
    mail: FakeMail,
    sessions: async_sessionmaker[AsyncSession],
    links: list[ErpContactLink] | None,
    why: str,
) -> None:
    client_id, _ = await harness.seed_client(tg_user_id=None)
    owner = await _owner(sessions, client_id)
    await _linked(sessions, client_id, "old@client.uz")
    harness.erp_contacts.links = links

    event_id = await _deliver_letter(harness, client_id)
    await harness.notices.deliver(event_id)

    assert mail.sent == []
    [row] = await notice_rows(sessions)
    assert (row.status, row.error) == ("skipped", "CONTACT_CHANNEL_REQUIRED")
    [bell] = await _bells(sessions)
    assert (bell.user_id, bell.object_kind, bell.object_id) == (owner, "client", str(client_id))
    assert why in (bell.subtitle or "")
    assert "@" not in f"{bell.title} {bell.subtitle}"


@pytest.mark.parametrize("disabled", [True, False], ids=["disabled-responsible", "no-responsible"])
async def test_one_active_person_is_told_when_there_is_no_active_responsible(
    harness: Harness,
    mail: FakeMail,
    sessions: async_sessionmaker[AsyncSession],
    disabled: bool,
) -> None:
    client_id, _ = await harness.seed_client(tg_user_id=None)
    if disabled:
        owner = await _owner(sessions, client_id)
        async with sessions() as session, session.begin():
            await session.execute(update(User).where(User.id == owner).values(is_active=False))
    fallback = await _platform_owner(sessions)
    await make_user(sessions, "other@example.com", ["manager"])
    await _linked(sessions, client_id, "old@client.uz")
    harness.erp_contacts.error = UpstreamUnavailableError("erp is down")
    event_id = await _deliver_letter(harness, client_id)

    await _age(sessions, event_id, timedelta(minutes=20))
    await harness.notices.sweep()

    assert [bell.user_id for bell in await _bells(sessions)] == [fallback]


async def test_telegram_linked_while_waiting_closes_the_letter(
    harness: Harness, mail: FakeMail, sessions: async_sessionmaker[AsyncSession]
) -> None:
    client_id, lead_id = await harness.seed_client(tg_user_id=None)
    await _linked(sessions, client_id, "old@client.uz")
    harness.erp_contacts.error = UpstreamUnavailableError("erp is down")
    event_id = await _deliver_letter(harness, client_id)
    async with sessions() as session, session.begin():
        session.add(
            TelegramIdentity(
                tg_user_id=778, client_id=client_id, lead_id=lead_id, tg_first_name="A"
            )
        )

    await harness.notices.deliver(event_id)

    assert len(harness.bot.sent) == 1
    rows = {(row.channel, row.status, row.error) for row in await notice_rows(sessions)}
    assert rows == {("email", "skipped", None), ("telegram", "sent", None)}


async def test_giving_up_does_not_cross_a_letter_being_sent(
    harness: Harness,
    mail: FakeMail,
    sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A day has passed while a worker holds the lease and sends: sent, not «not sent» too."""
    client_id, _ = await harness.seed_client(tg_user_id=None)
    await _owner(sessions, client_id)
    [contact] = await _linked(sessions, client_id, "old@client.uz")
    harness.erp_contacts.error = UpstreamUnavailableError("erp is down")
    event_id = await _deliver_letter(harness, client_id)
    await _age(sessions, event_id, timedelta(hours=24, minutes=1))
    harness.erp_contacts.error = None
    harness.erp_contacts.links = [_link(contact, "new@client.uz")]
    asked, answer = asyncio.Event(), asyncio.Event()
    read = harness.erp_contacts.company_contacts

    async def slow(company_id: int) -> list[ErpContactLink] | None:
        asked.set()
        await answer.wait()
        return await read(company_id)

    monkeypatch.setattr(harness.erp_contacts, "company_contacts", slow)
    sending = asyncio.create_task(harness.notices.deliver(event_id))
    await asked.wait()
    await harness.notices.sweep()
    answer.set()
    await sending

    assert [to for _, to, _ in mail.sent] == ["new@client.uz"]
    assert await _bells(sessions) == []


async def _row_with_a_staff_message(
    harness: Harness, sessions: async_sessionmaker[AsyncSession], client_id: int, owner: int
) -> str:
    """A client letter and an employee's Telegram message in one row; the bot is down."""
    staff, _ = await make_user(sessions, "wait@example.com", ["manager"])
    async with sessions() as session, session.begin():
        await session.execute(update(User).where(User.id == staff.id).values(tg_user_id=9001))
    event_id = uuid.uuid4()
    items = [
        {
            "kind": "client",
            "client_id": client_id,
            "text": "t",
            "buttons": [],
            "track": "request_accepted",
            "email": {"subject": "s", "body": "b", "lang": "ru"},
            "staff_user_id": owner,
        },
        {"kind": "staff", "user_id": staff.id, "text": "t"},
    ]
    async with sessions() as session, session.begin():
        session.add(ErpEventNotice(event_id=event_id, items=items, sent=[]))
    harness.bot_available = False
    return str(event_id)


async def test_a_letter_reported_as_not_sent_never_goes_later(
    harness: Harness, mail: FakeMail, sessions: async_sessionmaker[AsyncSession]
) -> None:
    client_id, _ = await harness.seed_client(tg_user_id=None)
    owner = await _owner(sessions, client_id)
    [contact] = await _linked(sessions, client_id, "old@client.uz")
    harness.erp_contacts.links = [_link(contact, None)]
    event_id = await _row_with_a_staff_message(harness, sessions, client_id, owner)
    assert await harness.notices.deliver(event_id) == 0
    assert len(await _bells(sessions)) == 1

    harness.erp_contacts.links = [_link(contact, "new@client.uz")]
    await harness.notices.deliver(event_id)

    assert mail.sent == []
    pending = await harness.notice(event_id)
    assert pending is not None
    assert pending.notified_at is None, "the employee's message still waits for the bot"


@pytest.mark.parametrize(
    ("case", "why"),
    [
        ("no-company", "нет компании"),
        ("only-in-erp", "не связаны с контактами в ERP"),
        ("empty-address", "из карточки в ERP нет действующего адреса"),
        ("archived", "в архиве"),
        ("silent", "ERP не отвечает"),
    ],
)
async def test_the_bell_names_the_reason_erp_gave(
    harness: Harness,
    mail: FakeMail,
    sessions: async_sessionmaker[AsyncSession],
    case: str,
    why: str,
) -> None:
    client_id, _ = await harness.seed_client(tg_user_id=None)
    await _owner(sessions, client_id)
    if case == "only-in-erp":
        harness.erp_contacts.links = [_link(999, "only@client.uz")]
    else:
        [contact] = await _linked(sessions, client_id, "old@client.uz")
        if case == "no-company":
            harness.erp_contacts.links = None
        elif case == "empty-address":
            harness.erp_contacts.links = [_link(contact, None)]
        elif case == "archived":
            async with sessions() as session, session.begin():
                await session.execute(delete(ClientContact))
            harness.erp_contacts.links = [_link(contact, "old@client.uz", archived=True)]
        else:
            harness.erp_contacts.error = UpstreamUnavailableError("erp is down")

    event_id = await _deliver_letter(harness, client_id)
    await _age(sessions, event_id, timedelta(minutes=20))
    await harness.notices.sweep()

    assert mail.sent == []
    [bell] = await _bells(sessions)
    assert why in (bell.subtitle or "")
    assert "@" not in f"{bell.title} {bell.subtitle}"


@pytest.mark.parametrize("answer", ["linked", "no-link", "no-company", "after-a-short-outage"])
async def test_a_phone_only_client_gets_no_letter_and_no_bell(
    harness: Harness,
    mail: FakeMail,
    sessions: async_sessionmaker[AsyncSession],
    answer: str,
) -> None:
    client_id, _ = await harness.seed_client(tg_user_id=None)
    await _owner(sessions, client_id)
    async with sessions() as session, session.begin():
        contact = ClientContact(client_id=client_id, full_name="Тест", phone_e164="+998900000000")
        session.add(contact)
        await session.flush()
        contact_id = contact.id
    if answer == "no-company":
        harness.erp_contacts.links = None
    elif answer != "no-link":
        harness.erp_contacts.links = [_link(contact_id, None)]
    if answer == "after-a-short-outage":
        harness.erp_contacts.error = UpstreamUnavailableError("erp is down")

    event_id = await _deliver_letter(harness, client_id)
    harness.erp_contacts.error = None
    await harness.notices.deliver(event_id)

    assert mail.sent == []
    assert await _bells(sessions) == []
    closed = await harness.notice(event_id)
    assert closed is not None
    assert closed.notified_at is not None
    assert [row.status for row in await notice_rows(sessions) if row.status == "queued"] == []


async def test_two_workers_send_the_letter_once(
    harness: Harness,
    mail: FakeMail,
    sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client_id, _ = await harness.seed_client(tg_user_id=None)
    [contact] = await _linked(sessions, client_id, "old@client.uz")
    harness.erp_contacts.error = UpstreamUnavailableError("erp is down")
    event_id = await _deliver_letter(harness, client_id)
    harness.erp_contacts.error = None
    harness.erp_contacts.links = [_link(contact, "new@client.uz")]
    read = harness.erp_contacts.company_contacts

    asked, answer = asyncio.Event(), asyncio.Event()

    async def first_is_slow(company_id: int) -> list[ErpContactLink] | None:
        if not asked.is_set():
            asked.set()
            await answer.wait()
        return await read(company_id)

    monkeypatch.setattr(harness.erp_contacts, "company_contacts", first_is_slow)
    first = asyncio.create_task(harness.notices.deliver(event_id))
    await reached(asked, first)
    assert await harness.notices.deliver(event_id) == 0, "the row is leased"
    answer.set()
    assert await first == 1

    assert [to for _, to, _ in mail.sent] == ["new@client.uz"]


async def test_erp_slower_than_the_limit_counts_as_silent(
    harness: Harness,
    mail: FakeMail,
    sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client_id, _ = await harness.seed_client(tg_user_id=None)
    await _linked(sessions, client_id, "old@client.uz")

    given_up = asyncio.Event()

    async def hang(company_id: int) -> list[ErpContactLink] | None:
        try:
            await asyncio.Event().wait()
        finally:
            given_up.set()
        return []

    monkeypatch.setattr(contact_master, "ERP_READ_TIMEOUT_S", 0.05)
    monkeypatch.setattr(harness.erp_contacts, "company_contacts", hang)

    delivering = asyncio.create_task(_deliver_letter(harness, client_id))
    await reached(given_up, delivering)
    await delivering

    assert mail.sent == []
    [row] = await notice_rows(sessions)
    assert (row.status, row.error) == ("queued", "erp_unavailable")

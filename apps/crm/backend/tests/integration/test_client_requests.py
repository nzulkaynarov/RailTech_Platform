"""«Создать заявку» (CRM-03, W16-D1-2) и статус лида для Платформы (CRM-02) на настоящей БД.

Действие из разных стадий лида и из клиента, без e-mail, без согласия — отказ, контакт без канала —
отказ; задача после коммита передаёт клиента в ERP (если его там нет) и создаёт заявку с полями
«Создать заявку»; событие `request.created` связывает зеркало с заявкой CRM по `crm_request_id`;
фильтр `platform_status` в SQL совпадает с доменной функцией.
"""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.backoffice import BackofficeMode
from app.domain.errors import (
    ConflictError,
    ForbiddenError,
    InvalidTransitionError,
    NotFoundError,
    Reason,
    UpstreamUnavailableError,
    ValidationFailedError,
)
from app.domain.lead_sources import normalize_phone_e164
from app.integrations.erp import (
    HandoffPayload,
    HandoffResult,
    InviteResult,
    handoff_payload_to_dict,
)
from app.integrations.erp_requests import (
    ClientRequestPayload,
    ClientRequestResult,
    payload_to_dict,
)
from app.models.clients import Client, ClientContact
from app.models.deals import Deal
from app.models.leads import Lead, LeadNote, TelegramIdentity
from app.models.notices import ClientNotice
from app.models.qualification import Escalation
from app.repositories import crm
from app.schemas.client_requests import InviteTargetIn, RequestCreate
from app.security.principal import Principal
from app.services.client_requests import ClientRequestService
from app.services.erp_handoff import ErpHandoffService
from app.services.erp_requests import ErpRequestService
from app.services.portal_invites import invite_channels, primary_contact, reach_of
from app.services.request_contacts import lead_person_contact
from tests.integration.crm_helpers import make_user
from tests.integration.roles_helpers import audit_rows

pytestmark = pytest.mark.integration

CONSENT_AT = datetime(2026, 10, 8, 9, 30, tzinfo=UTC)
LETTER = uuid.UUID("3f2c1a7e-5b9d-4c8e-9a1f-0d2e3c4b5a69")


class Queue:
    def __init__(self) -> None:
        self.calls: list[tuple[int, int, int]] = []

    async def __call__(self, deal_id: int, client_id: int, user_id: int) -> None:
        self.calls.append((deal_id, client_id, user_id))


class FakeHandoff:
    def __init__(self, company_id: int = 501) -> None:
        self.company_id = company_id
        self.calls: list[HandoffPayload] = []

    async def handoff_client(
        self, payload: HandoffPayload, *, idempotency_key: str | None = None
    ) -> HandoffResult:
        self.calls.append(payload)
        return HandoffResult(self.company_id, None, ["telegram"], "https://cabinet.example.test")

    async def invite_client(
        self, crm_client_id: int, channel: str, crm_contact_id: int | None
    ) -> InviteResult:
        raise AssertionError("«Создать заявку» не приглашает повторно")

    async def revoke_client_invite(
        self,
        crm_client_id: int,
        crm_contact_id: int | None,
        requested_by: str,
        issued_before: datetime | None = None,
    ) -> None:
        raise AssertionError("«Создать заявку» не отзывает приглашения")


class FakeRequests:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[ClientRequestPayload] = []

    async def create_client_request(self, payload: ClientRequestPayload) -> ClientRequestResult:
        self.calls.append(payload)
        if self.error is not None:
            raise self.error
        return ClientRequestResult(erp_company_id=501, erp_request_id=9001, number="ЗВ-2026-104")


async def _erp() -> BackofficeMode:
    return BackofficeMode.ERP


async def _local() -> BackofficeMode:
    return BackofficeMode.LOCAL


def _service(
    sessions: async_sessionmaker[AsyncSession], queue: Queue | None = None
) -> ClientRequestService:
    return ClientRequestService(sessions, backoffice_mode=_erp, enqueue=queue or Queue())


async def _lead(
    sessions: async_sessionmaker[AsyncSession],
    *,
    stage: str = "handoff",
    owner: int | None = None,
    consent: bool = True,
    source: str = "telegram",
    tg_user_id: int = 88001,
) -> int:
    async with sessions() as session, session.begin():
        lead = Lead(
            display_name="Алишер",
            stage=stage,
            owner_mode="paused" if stage == "handoff" else "bot",
            assigned_user_id=owner,
            need_summary="Нужны 20 комплектов",
            product_interest=[],
            language="ru",
            source=source,
            consent_given_at=CONSENT_AT if consent else None,
            consent_version="2026-10-08" if consent else None,
        )
        session.add(lead)
        await session.flush()
        session.add(
            TelegramIdentity(tg_user_id=tg_user_id, tg_first_name="Алишер", lead_id=lead.id)
        )
        if stage == "handoff":
            session.add(
                Escalation(
                    lead_id=lead.id,
                    reason_codes=["price_or_contract_asked"],
                    priority="hot",
                    status="open",
                    sla_due_at=datetime.now(UTC) + timedelta(minutes=30),
                )
            )
        return lead.id


async def _manager(
    sessions: async_sessionmaker[AsyncSession], email: str = "rq-manager@example.com"
) -> Principal:
    account, _ = await make_user(sessions, email, ["manager"])
    return Principal(account.id, "Менеджер Заявок", ("manager",))


def _body(**changes: object) -> RequestCreate:
    data: dict[str, object] = {
        "request_key": str(uuid.uuid4()),
        "company": {"name": "ООО Пример Логистик", "inn": "301234567"},
        "contact": {"full_name": "Алишер Каримов", "use_lead_telegram": True},
        "summary": "Нужны 20 комплектов, срок — ноябрь",
        "urgency": "urgent",
        "letter_file_id": str(LETTER),
    }
    data.update(changes)
    return RequestCreate.model_validate(data)


@pytest.mark.parametrize(
    "stage", ["new", "engaged", "qualified", "handoff", "in_progress", "unresponsive", "won"]
)
async def test_request_from_any_active_stage_makes_a_client_and_a_pending_request(
    sessions: async_sessionmaker[AsyncSession], stage: str
) -> None:
    who = await _manager(sessions)
    lead_id = await _lead(sessions, stage=stage)
    queue = Queue()

    created = await _service(sessions, queue).create_from_lead(who, lead_id, _body())

    assert queue.calls == [(created.deal_id, created.client_id, who.user_id)]
    async with sessions() as session:
        lead = await session.get(Lead, lead_id)
        deal = await session.get(Deal, created.deal_id)
        client = await session.get(Client, created.client_id)
        assert lead is not None
        assert deal is not None
        assert client is not None
        assert (lead.stage, lead.client_id, lead.owner_mode) == ("customer", client.id, "bot")
        assert lead.assigned_user_id == who.user_id, "менеджер — ответственный за переписку"
        assert (client.name, client.inn) == ("ООО Пример Логистик", "301234567")
        assert deal.request_summary == "Нужны 20 комплектов, срок — ноябрь"
        assert (deal.request_urgency, deal.request_letter_file_id) == ("urgent", LETTER)
        assert (deal.erp_request_status, deal.owner_user_id, deal.lead_id) == (
            "pending",
            who.user_id,
            lead_id,
        )
        contact = await session.get(ClientContact, deal.request_contact_id)
        assert contact is not None
        assert contact.email is None, "e-mail не обязателен"
        assert contact.telegram_identity_id is not None
        assert contact.is_primary
        escalation = await session.scalar(select(Escalation).where(Escalation.lead_id == lead_id))
        if escalation is not None:
            assert (escalation.status, escalation.outcome) == ("closed", "request_created")


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("90 123 45 67", "+998901234567"),
        ("+998 (90) 123-45-67", "+998901234567"),
        ("998901234567", "+998901234567"),
        ("+7 495 123-45-67", "+74951234567"),
    ],
)
async def test_contact_phone_of_the_form_is_stored_as_e164(
    sessions: async_sessionmaker[AsyncSession], typed: str, stored: str
) -> None:
    who = await _manager(sessions)
    lead_id = await _lead(sessions)

    created = await _service(sessions).create_from_lead(
        who,
        lead_id,
        _body(contact={"full_name": "Иван", "phone": typed, "email": " Ivan@Example.COM "}),
    )

    async with sessions() as session:
        deal = await session.get(Deal, created.deal_id)
        assert deal is not None
        contact = await session.get(ClientContact, deal.request_contact_id)
        assert contact is not None
        assert contact.phone_e164 == stored, "duplicate search by phone needs E.164"
        assert contact.email == "ivan@example.com"


@pytest.mark.parametrize("typed", ["abc", "8 90 123 45 67", "+998 90 123", "12"])
async def test_contact_phone_of_the_form_that_is_not_a_number_is_a_field_error(
    sessions: async_sessionmaker[AsyncSession], typed: str
) -> None:
    who = await _manager(sessions)
    lead_id = await _lead(sessions)

    with pytest.raises(ValidationFailedError) as caught:
        await _service(sessions).create_from_lead(
            who,
            lead_id,
            _body(contact={"full_name": "Иван", "phone": typed, "email": "ivan@example.com"}),
        )

    assert caught.value.details["reason"] == Reason.INVALID_PHONE
    async with sessions() as session:
        assert (await session.scalars(select(Client))).first() is None, "nothing is half-created"


async def test_contact_email_of_the_form_that_is_not_an_address_is_a_field_error(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)
    lead_id = await _lead(sessions)

    with pytest.raises(ValidationFailedError) as caught:
        await _service(sessions).create_from_lead(
            who, lead_id, _body(contact={"full_name": "Иван", "email": "not-an-address"})
        )

    assert caught.value.details["reason"] == Reason.INVALID_EMAIL
    assert caught.value.details["field"] == "contact.email"


async def test_lost_lead_cannot_get_a_request(sessions: async_sessionmaker[AsyncSession]) -> None:
    who = await _manager(sessions)
    lead_id = await _lead(sessions, stage="lost")
    with pytest.raises(InvalidTransitionError) as caught:
        await _service(sessions).create_from_lead(who, lead_id, _body())
    assert caught.value.details["reason"] == Reason.REQUEST_NOT_ALLOWED


async def test_without_consent_nothing_is_created(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)
    lead_id = await _lead(sessions, consent=False)
    queue = Queue()

    with pytest.raises(ValidationFailedError) as caught:
        await _service(sessions, queue).create_from_lead(who, lead_id, _body())

    assert caught.value.details["reason"] == Reason.HANDOFF_NO_CONSENT
    assert queue.calls == []
    async with sessions() as session:
        assert (await session.get(Lead, lead_id)).stage == "handoff"  # type: ignore[union-attr]
        assert (await session.scalars(select(Client))).first() is None


async def test_confirmed_invite_channel_that_matches_lets_the_request_through(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """OUTBOX-INVITE-2: подтверждён Telegram, у контакта лида только он — заявка создаётся."""
    who = await _manager(sessions)
    lead_id = await _lead(sessions)
    queue = Queue()

    created = await _service(sessions, queue).create_from_lead(
        who, lead_id, _body(invite_channel="telegram")
    )

    assert queue.calls == [(created.deal_id, created.client_id, who.user_id)]


@pytest.mark.parametrize("channel", ["email", "both"])
async def test_confirmed_invite_channel_without_an_address_creates_nothing(
    sessions: async_sessionmaker[AsyncSession], channel: str
) -> None:
    """Подтверждён канал без адреса у контакта (у него только Telegram): ничего не создано."""
    who = await _manager(sessions)
    lead_id = await _lead(sessions)
    queue = Queue()

    with pytest.raises(ConflictError) as caught:
        await _service(sessions, queue).create_from_lead(
            who, lead_id, _body(invite_channel=channel)
        )

    assert caught.value.details["reason"] == Reason.CONTACT_CHANNEL_REQUIRED
    # Канал сейчас — Telegram: по нему веб отличает «канал сменился» от «адреса нет» (None)
    assert caught.value.details["current_channel"] == "telegram"
    assert queue.calls == []
    async with sessions() as session:
        assert (await session.scalars(select(Client))).first() is None
        assert (await session.scalars(select(Deal))).first() is None


def _target(**changes: object) -> InviteTargetIn:
    data: dict[str, object] = {
        "company": {"name": "ООО Пример Логистик", "inn": "301234567"},
        "contact": {"full_name": "Алишер Каримов"},
    }
    data.update(changes)
    return InviteTargetIn.model_validate(data)


async def _rows(sessions: async_sessionmaker[AsyncSession]) -> tuple[int, int]:
    async with sessions() as session:
        clients = await session.scalar(select(func.count()).select_from(Client))
        deals = await session.scalar(select(func.count()).select_from(Deal))
    return clients or 0, deals or 0


async def test_telegram_lead_without_username_and_an_email_gets_both_and_no_409(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """OUTBOX-INVITE-2, раунд 2: у Telegram-лида нет @имени; сотрудник отметил «это его Telegram» и
    ввёл почту. Окно (то же правило, что у создания) показывает оба канала, подтверждённый `both`
    проходит, передача берёт оба. Без отметки лид контакту Telegram не отдаёт."""
    who = await _manager(sessions)
    lead_id = await _lead(sessions)
    queue = Queue()
    service = _service(sessions, queue)
    contact: dict[str, Any] = {"full_name": "Алишер Каримов", "email": "alisher@example.com"}
    unticked = await service.invite_target(who, _target(lead_id=lead_id, contact=contact))
    assert unticked.channel == "email"
    contact["use_lead_telegram"] = True

    shown = await service.invite_target(who, _target(lead_id=lead_id, contact=contact))

    assert (shown.channel, shown.email, shown.telegram, shown.name) == (
        "both",
        "alisher@example.com",
        None,
        "Алишер Каримов",
    )
    assert await _rows(sessions) == (0, 0)  # окно ничего не сохранило

    created = await service.create_from_lead(
        who, lead_id, _body(contact=contact, invite_channel=shown.channel)
    )

    assert queue.calls == [(created.deal_id, created.client_id, who.user_id)]
    async with sessions() as session:
        client = await session.get(Client, created.client_id)
        assert client is not None
        primary = await primary_contact(session, client.id)
        assert invite_channels(primary, await reach_of(session, client, primary)) == [
            "telegram",
            "email",
        ]


async def test_telegram_lead_with_a_phone_only_is_offered_telegram_and_the_invite_goes(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """Контакт только с телефоном, а сотрудник отметил «это его Telegram»: приглашение
    предлагается в Telegram, а не «нет адреса»."""
    who = await _manager(sessions)
    lead_id = await _lead(sessions)
    queue = Queue()
    service = _service(sessions, queue)
    contact = {
        "full_name": "Алишер Каримов",
        "phone": "+998901234567",
        "use_lead_telegram": True,
    }

    shown = await service.invite_target(who, _target(lead_id=lead_id, contact=contact))

    assert (shown.channel, shown.email, shown.applies) == ("telegram", None, True)
    created = await service.create_from_lead(
        who, lead_id, _body(contact=contact, invite=True, invite_channel=shown.channel)
    )
    assert queue.calls == [(created.deal_id, created.client_id, who.user_id)]
    async with sessions() as session:
        client = await session.get(Client, created.client_id)
        assert client is not None
        primary = await primary_contact(session, client.id)
        assert invite_channels(primary, await reach_of(session, client, primary)) == ["telegram"]


async def test_invite_target_of_a_client_shows_the_primary_contact_and_saves_nothing(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)
    lead_id = await _lead(sessions)
    service = _service(sessions, Queue())
    first = await service.create_from_lead(who, lead_id, _body())
    before = await _rows(sessions)

    async with sessions() as session:
        contact_id = (await session.scalars(select(ClientContact.id))).first()
    shown = await service.invite_target(
        who, _target(client_id=first.client_id, company=None, contact={"contact_id": contact_id})
    )

    assert shown.name == "Алишер Каримов"
    assert shown.channel == "telegram"
    assert await _rows(sessions) == before


async def _footprint(sessions: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    """Всё, что создание заявки оставляет вне ответа: строки CRM, события шины, задачи очереди."""
    tables = (
        "clients",
        "client_contacts",
        "deals",
        "leads",
        "client_notices",
        "audit_log",
        "rt_bus_outbox",
        "procrastinate_jobs",
    )
    async with sessions() as session:
        return {
            name: int(await session.scalar(text(f"SELECT count(*) FROM {name}")) or 0)  # noqa: S608 - fixed names
            for name in tables
        }


@pytest.mark.parametrize("path", ["lead", "client", "company"])
async def test_invite_target_leaves_no_trace_outside_the_rolled_back_transaction(
    sessions: async_sessionmaker[AsyncSession],
    caplog: pytest.LogCaptureFixture,
    path: str,
) -> None:
    """Окно «Проверка» гоняет путь создания с откатом: ни строк, ни события шины (outbox), ни задачи
    очереди, ни постановки в ERP, ни пробуждения шины (оно только после коммита). Письма и Telegram
    уходят из задач очереди и передачи в ERP, которых preview не ставит; файлов (S3) путь не пишет.
    Номер заявки выдаёт ERP после постановки в очередь, CRM его не резервирует."""
    who = await _manager(sessions)
    queue = Queue()
    service = _service(sessions, queue)
    lead_id = await _lead(sessions)
    request: dict[str, object] = {
        "contact": {"full_name": "Алишер Каримов", "email": "alisher@example.com"}
    }
    if path == "lead":
        request |= {"lead_id": lead_id, "company": {"name": "ООО Пример Логистик"}}
    elif path == "client":
        first = await service.create_from_lead(who, lead_id, _body())
        queue.calls.clear()
        async with sessions() as session:
            contact_id = (await session.scalars(select(ClientContact.id))).first()
        request = {
            "client_id": first.client_id,
            "company": None,
            "contact": {"contact_id": contact_id},
        }
    else:
        request |= {
            "company": {"name": "ООО Новая Компания", "inn": "309999999"},
            "consent": {"method": "email"},
        }
    before = await _footprint(sessions)
    caplog.clear()

    shown = await service.invite_target(who, _target(**request))

    assert shown.applies is True
    assert await _footprint(sessions) == before
    assert queue.calls == []
    assert "rt_bus_wakeup_failed" not in caplog.text
    assert "enqueue" not in caplog.text


async def test_confirmed_channel_is_checked_on_a_request_for_a_client_too(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """Проверка стоит и на «Новой заявке для клиента»: подтверждён `email`, у основного контакта
    только Telegram — 409 с `current_channel`, второй заявки нет."""
    who = await _manager(sessions)
    lead_id = await _lead(sessions)
    queue = Queue()
    service = _service(sessions, queue)
    first = await service.create_from_lead(who, lead_id, _body())
    deals = (await _rows(sessions))[1]
    async with sessions() as session:
        contact_id = (await session.scalars(select(ClientContact.id))).first()

    with pytest.raises(ConflictError) as caught:
        await service.create_for_client(
            who,
            first.client_id,
            _body(
                contact={"contact_id": contact_id},
                company=None,
                client_id=first.client_id,
                letter_file_id=str(uuid.uuid4()),  # тот же файл письма — повтор прежней заявки
                invite_channel="email",
            ),
        )

    assert caught.value.details["reason"] == Reason.CONTACT_CHANNEL_REQUIRED
    assert caught.value.details["current_channel"] == "telegram"
    assert (await _rows(sessions))[1] == deals
    assert len(queue.calls) == 1


async def test_invite_off_skips_the_channel_check(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)
    lead_id = await _lead(sessions)

    created = await _service(sessions).create_from_lead(
        who, lead_id, _body(invite=False, invite_channel="both")
    )

    async with sessions() as session:
        deal = await session.get(Deal, created.deal_id)
        assert deal is not None
        assert deal.request_invite is False


async def test_manual_lead_consent_marked_in_the_form_lets_the_request_through(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)
    lead_id = await _lead(
        sessions, stage="in_progress", owner=who.user_id, consent=False, source="phone"
    )

    created = await _service(sessions).create_from_lead(
        who,
        lead_id,
        _body(
            consent={"method": "phone", "comment": "по звонку"},
            contact={"full_name": "Иван", "phone": "+998901112233"},
        ),
    )

    async with sessions() as session:
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        assert lead.consent_given_at is not None
        assert lead.consent_method == "phone"
        assert lead.stage == "customer"
        assert created.lead_id == lead_id


async def test_telegram_lead_consent_cannot_be_marked_by_staff(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)
    lead_id = await _lead(sessions, consent=False)
    with pytest.raises(ConflictError) as caught:
        await _service(sessions).create_from_lead(who, lead_id, _body(consent={"method": "phone"}))
    assert caught.value.details["reason"] == Reason.CONSENT_VIA_BOT


async def test_contact_without_any_channel_is_rejected(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)
    lead_id = await _lead(sessions)
    with pytest.raises(ValidationFailedError) as caught:
        await _service(sessions).create_from_lead(
            who, lead_id, _body(contact={"full_name": "Без каналов"})
        )
    assert caught.value.details["reason"] == Reason.CONTACT_CHANNEL_REQUIRED


async def test_someone_elses_lead_is_forbidden(sessions: async_sessionmaker[AsyncSession]) -> None:
    owner = await _manager(sessions, "rq-owner@example.com")
    other = await _manager(sessions, "rq-other@example.com")
    lead_id = await _lead(sessions, stage="in_progress", owner=owner.user_id)
    with pytest.raises(ForbiddenError):
        await _service(sessions).create_from_lead(other, lead_id, _body())


async def test_without_erp_connector_the_request_is_refused(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)
    lead_id = await _lead(sessions)
    service = ClientRequestService(sessions, backoffice_mode=_local, enqueue=Queue())
    with pytest.raises(ConflictError) as caught:
        await service.create_from_lead(who, lead_id, _body())
    assert caught.value.details["reason"] == Reason.ERP_NOT_CONFIGURED


async def test_existing_client_and_contact_are_reused(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)
    async with sessions() as session, session.begin():
        client = Client(name="ООО Есть Уже", inn="309999999")
        session.add(client)
        await session.flush()
        contact = ClientContact(
            client_id=client.id, full_name="Бахтиёр", phone_e164="+998907770000"
        )
        session.add(contact)
        await session.flush()
        client_id, contact_id = client.id, contact.id
    lead_id = await _lead(sessions)

    created = await _service(sessions).create_from_lead(
        who, lead_id, _body(client_id=client_id, company=None, contact={"contact_id": contact_id})
    )

    assert created.client_id == client_id
    async with sessions() as session:
        deal = await session.get(Deal, created.deal_id)
        assert deal is not None
        assert deal.request_contact_id == contact_id
        assert len((await session.scalars(select(Client))).all()) == 1


async def _company_with(
    sessions: async_sessionmaker[AsyncSession], inn: str, contacts: list[dict[str, object]]
) -> tuple[int, list[int]]:
    async with sessions() as session, session.begin():
        client = Client(name="ООО Офис", inn=inn, erp_company_id=502)
        session.add(client)
        await session.flush()
        rows = [ClientContact(client_id=client.id, **c) for c in contacts]
        session.add_all(rows)
        await session.flush()
        return client.id, [r.id for r in rows]


async def _matched(
    sessions: async_sessionmaker[AsyncSession],
    who: Principal,
    client_id: int,
    contact: dict[str, object],
) -> dict[str, object]:
    """The 409 the server answers for a typed person that is already a contact of the company."""
    with pytest.raises(ConflictError) as raised:
        await _service(sessions).create_for_client(
            who, client_id, _body(client_id=client_id, company=None, contact=contact)
        )
    assert raised.value.details["reason"] == "contact_matches_existing"
    details = raised.value.details
    return {
        "id": details["contact_id"],
        "name": details["contact_name"],
        "channel": details["contact_channel"],
    }


@pytest.mark.parametrize(
    ("typed", "channel"),
    [
        ({"phone": "+998 90 777-00-00"}, "phone"),
        ({"phone": "00998 90 777-00-00"}, "phone"),
        ({"email": " BAKHTIYOR@Example.TEST "}, "email"),
    ],
    ids=["phone", "phone-00-prefix", "email-any-case"],
)
async def test_typed_person_who_is_a_company_contact_is_a_409_not_a_substitution(
    sessions: async_sessionmaker[AsyncSession], typed: dict[str, str], channel: str
) -> None:
    """The server's own matcher decides: it names the contact and the channel and creates nothing —
    the form shows it and the manager chooses (contact_id or new_person)."""
    client_id, (contact_id,) = await _company_with(
        sessions,
        "309999998",
        [
            {
                "full_name": "Бахтиёр",
                "phone_e164": "+998907770000",
                "email": "bakhtiyor@example.test",
                "is_primary": True,
            }
        ],
    )

    who = await _manager(sessions)
    found = await _matched(sessions, who, client_id, {"full_name": "Бахтиёр К.", **typed})

    assert found == {"id": contact_id, "name": "Бахтиёр", "channel": channel}
    async with sessions() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(ClientContact)
            .where(ClientContact.client_id == client_id)
        )
        assert count == 1


async def test_two_non_primary_contacts_with_one_office_number_match_by_id(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """Review case (b): the same office number on two non-primary contacts — the server names the
    lower id, whatever the name order is; explicit `contact_id` of the other one is respected."""
    client_id, (first, second, other) = await _company_with(
        sessions,
        "309999996",
        [
            {"full_name": "Яков", "phone_e164": "+998712000000"},
            {"full_name": "Азиз", "phone_e164": "+998712000000"},
            {"full_name": "Главный", "phone_e164": "+998901110000", "is_primary": True},
        ],
    )
    assert other  # the primary has another number and does not match

    who = await _manager(sessions)
    found = await _matched(
        sessions, who, client_id, {"full_name": "Иван Новый", "phone": "00998 71 200-00-00"}
    )
    assert found["id"] == first

    created = await _service(sessions).create_for_client(
        who,
        client_id,
        _body(client_id=client_id, company=None, contact={"contact_id": second}),
    )
    async with sessions() as session:
        deal = await session.get(Deal, created.deal_id)
        assert deal is not None
        assert deal.request_contact_id == second


async def test_new_person_creates_a_contact_even_when_a_channel_matches(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """«Another person» is an explicit choice: the contact is created, the existing one stays."""
    client_id, (aziz_id,) = await _company_with(
        sessions,
        "309999995",
        [{"full_name": "Азиз Каримов", "phone_e164": "+998712000000", "is_primary": True}],
    )
    who = await _manager(sessions)

    created = await _service(sessions).create_for_client(
        who,
        client_id,
        _body(
            client_id=client_id,
            company=None,
            contact={"full_name": "Иван Новый", "phone": "+998 71 200-00-00", "new_person": True},
        ),
    )

    async with sessions() as session:
        deal = await session.get(Deal, created.deal_id)
        assert deal is not None
        assert deal.request_contact_id != aziz_id
        names = (
            await session.scalars(
                select(ClientContact.full_name).where(ClientContact.client_id == client_id)
            )
        ).all()
        assert sorted(names) == ["Азиз Каримов", "Иван Новый"]


@pytest.mark.parametrize(
    ("lead_phone", "expected"),
    [("+998 90 123-00-99", "Малика"), ("+998909990000", None)],
    ids=["phone-of-a-non-primary-contact", "phone-of-nobody"],
)
async def test_server_names_the_contact_that_is_the_leads_person_never_the_primary(
    sessions: async_sessionmaker[AsyncSession], lead_phone: str, expected: str | None
) -> None:
    """A lead linked to a client: the server says which contact is the lead's person (the one
    matcher). The company's primary contact is never the answer by default."""
    client_id, (main, malika) = await _company_with(
        sessions,
        "309999994",
        [
            {"full_name": "Азиз Каримов", "phone_e164": "+998712000000", "is_primary": True},
            {"full_name": "Малика", "phone_e164": "+998901230099"},
        ],
    )
    assert main != malika
    async with sessions() as session, session.begin():
        lead = Lead(
            display_name="Малика Тестова",
            stage="handoff",
            owner_mode="paused",
            need_summary="x",
            product_interest=[],
            language="ru",
            source="web",
            client_id=client_id,
            phone_e164=normalize_phone_e164(lead_phone),
        )
        session.add(lead)
        await session.flush()
        client = await session.get(Client, client_id)
        assert client is not None
        found = await lead_person_contact(session, client, lead)
    assert (found.full_name if found else None) == expected


async def test_lead_person_ignores_another_clients_contact_and_a_broken_lead_email(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """A contact of ANOTHER client with the same phone is not returned; a broken lead e-mail does
    not drop the phone match."""
    mine, _ = await _company_with(
        sessions, "309999993", [{"full_name": "Главный", "phone_e164": "+998712000000"}]
    )
    other, (stranger,) = await _company_with(
        sessions, "309999992", [{"full_name": "Чужая", "phone_e164": "+998901230099"}]
    )
    async with sessions() as session, session.begin():
        lead = Lead(
            display_name="Малика",
            stage="handoff",
            owner_mode="paused",
            need_summary="x",
            product_interest=[],
            language="ru",
            source="web",
            client_id=mine,
            phone_e164="+998901230099",
            email="not an e-mail",
        )
        session.add(lead)
        await session.flush()
        client = await session.get(Client, mine)
        assert client is not None
        assert await lead_person_contact(session, client, lead) is None
        lead.phone_e164 = "+998712000000"
        found = await lead_person_contact(session, client, lead)
        assert found is not None
        assert found.full_name == "Главный"
    assert other != mine
    assert stranger


async def test_lead_person_who_is_not_a_company_contact_is_added(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)
    async with sessions() as session, session.begin():
        client = Client(name="ООО Другой", inn="309999997")
        session.add(client)
        await session.flush()
        session.add(
            ClientContact(
                client_id=client.id,
                full_name="Бахтиёр",
                phone_e164="+998907770000",
                is_primary=True,
            )
        )
        await session.flush()
        client_id = client.id
    lead_id = await _lead(sessions)

    created = await _service(sessions).create_from_lead(
        who,
        lead_id,
        _body(
            client_id=client_id,
            company=None,
            contact={"full_name": "Другой Человек", "phone": "+998901112233"},
        ),
    )

    async with sessions() as session:
        deal = await session.get(Deal, created.deal_id)
        assert deal is not None
        contacts = (
            await session.scalars(select(ClientContact).where(ClientContact.client_id == client_id))
        ).all()
        assert len(contacts) == 2
        added = next(c for c in contacts if c.id == deal.request_contact_id)
        assert added.full_name == "Другой Человек"
        assert added.is_primary is False


async def test_new_request_for_a_client_already_in_erp(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)
    async with sessions() as session, session.begin():
        client = Client(name="ООО Клиент ERP", erp_company_id=501)
        session.add(client)
        await session.flush()
        client_id = client.id
    queue = Queue()

    created = await _service(sessions, queue).create_for_client(
        who,
        client_id,
        _body(
            company=None, contact={"full_name": "Пётр", "email": "p@example.test"}, urgency="normal"
        ),
    )

    assert created.lead_id is None
    assert queue.calls == [(created.deal_id, client_id, who.user_id)]
    fake = FakeRequests()
    outcome = await ErpRequestService(
        sessions, fake, ErpHandoffService(sessions, FakeHandoff())
    ).run(created.deal_id, who.user_id)
    assert outcome == "done"
    (call,) = fake.calls
    assert (call.crm_client_id, call.crm_request_id, call.urgency, call.letter_file_id) == (
        client_id,
        created.deal_id,
        "normal",
        LETTER,
    )
    assert call.contact is not None
    assert call.contact.email == "p@example.test"


@pytest.mark.parametrize(
    ("contact", "kind"),
    [
        ({"full_name": "Пётр", "email": "p@example.test"}, "new_person"),
        ({"contact_id": "EXISTING"}, "existing"),
    ],
)
async def test_the_contact_decision_of_the_manager_reaches_erp(
    sessions: async_sessionmaker[AsyncSession], contact: dict[str, object], kind: str
) -> None:
    """Both answers of the form travel with the request: a chosen contact is `existing`, a contact
    made by the request is `new_person` (CONTACT-DECISION)."""
    who = await _manager(sessions)
    async with sessions() as session, session.begin():
        client = Client(name="ООО Клиент ERP", erp_company_id=501)
        session.add(client)
        await session.flush()
        known = ClientContact(client_id=client.id, full_name="Азиз", phone_e164="+998712000000")
        session.add(known)
        await session.flush()
        client_id, known_id = client.id, known.id
    contact = {k: (known_id if v == "EXISTING" else v) for k, v in contact.items()}

    created = await _service(sessions).create_for_client(
        who, client_id, _body(company=None, contact=contact)
    )

    fake = FakeRequests()
    await ErpRequestService(sessions, fake, ErpHandoffService(sessions, FakeHandoff())).run(
        created.deal_id, who.user_id
    )
    (call,) = fake.calls
    assert call.contact_decision == kind
    assert payload_to_dict(call)["contact_decision"] == {"kind": kind, "erp_contact_id": None}


async def test_task_hands_off_a_new_client_first_and_then_creates_the_request(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)
    lead_id = await _lead(sessions)
    created = await _service(sessions).create_from_lead(who, lead_id, _body())
    handoff, requests = FakeHandoff(), FakeRequests()

    outcome = await ErpRequestService(sessions, requests, ErpHandoffService(sessions, handoff)).run(
        created.deal_id, who.user_id
    )

    assert outcome == "done"
    (passed,) = handoff.calls
    assert passed.create_request is False, "заявку создаёт отдельная операция шва, не передача"
    (call,) = requests.calls
    assert (call.summary, call.urgency, call.letter_file_id) == (
        "Нужны 20 комплектов, срок — ноябрь",
        "urgent",
        LETTER,
    )
    assert call.owner_crm_user_id == who.user_id, "менеджер заявки — владелец сделки ERP (B-008)"
    assert call.contact is not None
    assert call.contact.telegram_user_id == 88001
    assert call.contact.email == ""
    async with sessions() as session:
        deal = await session.get(Deal, created.deal_id)
        client = await session.get(Client, created.client_id)
        lead = await session.get(Lead, lead_id)
        assert deal is not None
        assert client is not None
        assert lead is not None
        assert (deal.erp_deal_id, deal.erp_number, deal.erp_request_status) == (
            9001,
            "ЗВ-2026-104",
            "done",
        )
        assert client.erp_company_id == 501
        assert lead.erp_request_id == 9001


@pytest.mark.parametrize(("invite", "expected"), [(False, False), (True, True)])
async def test_invite_switch_of_the_form_reaches_the_handoff_to_erp(
    sessions: async_sessionmaker[AsyncSession], invite: bool, expected: bool
) -> None:
    """PARTNER-GUARD: переключатель выключен — ERP получает `invite.send=false`, иначе true."""
    who = await _manager(sessions)
    lead_id = await _lead(sessions)
    created = await _service(sessions).create_from_lead(who, lead_id, _body(invite=invite))
    async with sessions() as session:
        deal = await session.get(Deal, created.deal_id)
        assert deal is not None
        assert deal.request_invite is expected
    handoff, requests = FakeHandoff(), FakeRequests()

    await ErpRequestService(sessions, requests, ErpHandoffService(sessions, handoff)).run(
        created.deal_id, who.user_id
    )

    (passed,) = handoff.calls
    assert passed.invite.send is expected
    assert handoff_payload_to_dict(passed)["invite"]["send"] is expected


def test_form_without_the_invite_field_invites_as_before() -> None:
    assert _body().invite is True


async def test_switched_off_invitation_leaves_no_failed_notice_in_the_card(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """Выключенное приглашение — не сбой: строки «не ушло» в журнале клиента нет."""
    who = await _manager(sessions)
    lead_id = await _lead(sessions)
    created = await _service(sessions).create_from_lead(who, lead_id, _body(invite=False))

    class Silent(FakeHandoff):
        async def handoff_client(
            self, payload: HandoffPayload, *, idempotency_key: str | None = None
        ) -> HandoffResult:
            self.calls.append(payload)
            return HandoffResult(
                501, None, [], "https://cabinet.example.test", invite_error="INVITE_NOT_REQUESTED"
            )

    await ErpRequestService(sessions, FakeRequests(), ErpHandoffService(sessions, Silent())).run(
        created.deal_id, who.user_id
    )

    async with sessions() as session:
        notices = list(
            await session.scalars(
                select(ClientNotice).where(ClientNotice.client_id == created.client_id)
            )
        )
    assert [n for n in notices if n.kind == "portal_invite"] == []


async def test_permanent_erp_error_fails_the_request_without_retry(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)
    async with sessions() as session, session.begin():
        client = Client(name="ООО Клиент ERP", erp_company_id=501)
        session.add(client)
        await session.flush()
        client_id = client.id
    created = await _service(sessions).create_for_client(
        who, client_id, _body(company=None, contact={"full_name": "Пётр", "phone": "+998901234567"})
    )
    error = NotFoundError("erp: client is not handed off", reason=Reason.ERP_BAD_RESPONSE)

    outcome = await ErpRequestService(
        sessions, FakeRequests(error=error), ErpHandoffService(sessions, FakeHandoff())
    ).run(created.deal_id, who.user_id)

    assert outcome == "failed"
    async with sessions() as session:
        deal = await session.get(Deal, created.deal_id)
        assert deal is not None
        assert (deal.erp_request_status, deal.erp_request_error) == (
            "failed",
            "erp_bad_response",
        )


async def test_transient_erp_error_is_retried_and_failed_on_the_last_attempt(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)
    async with sessions() as session, session.begin():
        client = Client(name="ООО Клиент ERP", erp_company_id=501)
        session.add(client)
        await session.flush()
        client_id = client.id
    created = await _service(sessions).create_for_client(
        who, client_id, _body(company=None, contact={"full_name": "Пётр", "phone": "+998901234567"})
    )
    down = UpstreamUnavailableError("erp down", reason=Reason.ERP_UNAVAILABLE)
    service = ErpRequestService(
        sessions, FakeRequests(error=down), ErpHandoffService(sessions, FakeHandoff())
    )

    with pytest.raises(UpstreamUnavailableError):
        await service.run(created.deal_id, who.user_id)
    async with sessions() as session:
        deal = await session.get(Deal, created.deal_id)
        assert deal is not None
        assert (deal.erp_request_status, deal.erp_request_error) == (
            "pending",
            "erp_unavailable",
        )
    with pytest.raises(UpstreamUnavailableError):
        await service.run(created.deal_id, who.user_id, final_attempt=True)
    async with sessions() as session:
        deal = await session.get(Deal, created.deal_id)
        assert deal is not None
        assert deal.erp_request_status == "failed"


async def test_client_without_consenting_lead_cannot_be_handed_off(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)
    async with sessions() as session, session.begin():
        client = Client(name="ООО Без Лида")
        session.add(client)
        await session.flush()
        client_id = client.id
    with pytest.raises(ValidationFailedError) as caught:
        await _service(sessions).create_for_client(
            who,
            client_id,
            _body(company=None, contact={"full_name": "Пётр", "phone": "+998901234567"}),
        )
    assert caught.value.details["reason"] == Reason.HANDOFF_NO_CONSENT


async def test_platform_status_filter_matches_the_domain_rule(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """CRM-02: SQL-фильтр `platform_status` и поле ответа считают одинаково; «просроченные» —
    истёкший SLA."""
    asks = await _lead(sessions, stage="handoff", tg_user_id=88101)
    fresh = await _lead(sessions, stage="new", tg_user_id=88102)
    silent = await _lead(sessions, stage="unresponsive", tg_user_id=88103)
    async with sessions() as session, session.begin():
        late = Lead(
            display_name="Ждёт",
            stage="handoff",
            owner_mode="paused",
            language="ru",
            product_interest=[],
        )
        session.add(late)
        await session.flush()
        session.add(
            Escalation(
                lead_id=late.id,
                reason_codes=["callback_requested"],
                priority="warm",
                status="open",
                sla_due_at=datetime.now(UTC) - timedelta(minutes=5),
            )
        )
        late_id = late.id

    async def ids(**flt: object) -> set[int]:
        async with sessions() as session:
            rows, _ = await crm.list_leads(session, crm.LeadFilter(**flt), 0, 100, 0, "created")  # type: ignore[arg-type]
        return {r.id for r in rows}

    assert await ids(platform_status="wants_quote") == {asks}
    assert await ids(platform_status="new") == {fresh}
    assert await ids(platform_status="no_answer") == {silent, late_id}
    assert await ids(platform_status="new,wants_quote") == {asks, fresh}
    assert await ids(overdue=True) == {late_id}
    assert late_id not in await ids(overdue=False)


# ── Идемпотентность «Создать заявку» (`request_key` формы) ─────────────────────────────────────


async def _requests_of(sessions: async_sessionmaker[AsyncSession], key: uuid.UUID) -> list[Deal]:
    async with sessions() as session:
        return list((await session.scalars(select(Deal).where(Deal.request_key == key))).all())


async def test_repeat_with_the_same_request_key_returns_the_same_request(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """Двойной клик или повтор по таймауту: та же заявка (`created = False`), без второй строки и
    задачи."""
    who = await _manager(sessions)
    lead_id = await _lead(sessions)
    queue = Queue()
    body = _body()

    first = await _service(sessions, queue).create_from_lead(who, lead_id, body)
    again = await _service(sessions, queue).create_from_lead(who, lead_id, body)

    assert first.created
    assert not again.created
    assert again.deal_id == first.deal_id
    assert len(queue.calls) == 1, "вторая задача в ERP не ставится — второго письма ВХ не будет"
    assert len(await _requests_of(sessions, body.request_key)) == 1


async def test_parallel_submissions_with_one_request_key_make_one_request(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """Две одновременные отправки формы: одна заявка и одна задача. Мутационная проверка (описание
    PR): без блокировки лида и UNIQUE `deals.request_key` тест красный (две заявки), с ними —
    зелёный."""
    who = await _manager(sessions)
    lead_id = await _lead(sessions)
    queue = Queue()
    body = _body()

    results = await asyncio.gather(
        _service(sessions, queue).create_from_lead(who, lead_id, body),
        _service(sessions, queue).create_from_lead(who, lead_id, body),
    )

    assert {r.deal_id for r in results} == {results[0].deal_id}
    assert sorted(r.created for r in results) == [False, True]
    assert len(queue.calls) == 1
    assert len(await _requests_of(sessions, body.request_key)) == 1


async def test_repeat_for_a_client_with_the_same_request_key_returns_the_same_request(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)
    async with sessions() as session, session.begin():
        client = Client(name="ООО Клиент ERP", erp_company_id=501)
        session.add(client)
        await session.flush()
        client_id = client.id
    queue = Queue()
    body = _body(company=None, contact={"full_name": "Пётр", "phone": "+998901234567"})

    results = await asyncio.gather(
        _service(sessions, queue).create_for_client(who, client_id, body),
        _service(sessions, queue).create_for_client(who, client_id, body),
    )

    assert {r.deal_id for r in results} == {results[0].deal_id}
    assert len(queue.calls) == 1


async def test_letter_of_a_company_without_a_client_card_makes_the_card_and_the_request(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """ВХОД-1: компания без карточки клиента и без лида — карточка заводится, заявка уходит."""
    who = await _manager(sessions)
    queue = Queue()
    body = _body(
        consent={"method": "email"},
        contact={"full_name": "Пётр Снабженец", "email": "p@example.test"},
    )

    created = await _service(sessions, queue).create_for_company(who, body)

    assert created.created
    assert queue.calls == [(created.deal_id, created.client_id, who.user_id)]
    async with sessions() as session:
        client = await session.get(Client, created.client_id)
        deal = await session.get(Deal, created.deal_id)
        assert client is not None
        assert deal is not None
        assert (client.name, client.inn, client.owner_user_id) == (
            "ООО Пример Логистик",
            "301234567",
            who.user_id,
        )
        assert (deal.erp_request_status, deal.request_letter_file_id) == ("pending", LETTER)
        lead = await session.get(Lead, deal.lead_id)
        assert lead is not None
        assert (lead.source, lead.client_id, lead.stage) == ("email", client.id, "customer")
        assert (lead.consent_method, lead.consent_given_at is not None) == ("email", True)
        contact = await session.get(ClientContact, deal.request_contact_id)
        assert contact is not None
        assert (contact.full_name, contact.email) == ("Пётр Снабженец", "p@example.test")


async def test_letter_request_reuses_the_card_found_by_inn_and_a_consenting_lead(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """Карточка уже есть (ИНН) — вторая не заводится; лид с согласием уже есть — второго нет."""
    who = await _manager(sessions)
    lead_id = await _lead(sessions)
    first = await _service(sessions).create_from_lead(who, lead_id, _body())

    again = await _service(sessions).create_for_company(
        who, _body(company={"name": "Другое написание", "inn": "301234567"})
    )

    assert again.client_id == first.client_id
    async with sessions() as session:
        clients = (await session.scalars(select(Client).where(Client.inn == "301234567"))).all()
        leads = (await session.scalars(select(Lead).where(Lead.client_id == first.client_id))).all()
        assert len(clients) == 1
        assert [lead.id for lead in leads] == [lead_id], "второй лид по письму не заводится"


async def test_letter_request_for_a_client_already_in_erp_needs_no_lead(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)
    async with sessions() as session, session.begin():
        session.add(Client(name="ООО Клиент ERP", inn="777000111", erp_company_id=501))

    created = await _service(sessions).create_for_company(
        who,
        _body(
            company={"name": "ООО Клиент ERP", "inn": "777000111"},
            contact={"full_name": "Пётр", "phone": "+998901234567"},
        ),
    )

    async with sessions() as session:
        deal = await session.get(Deal, created.deal_id)
        assert deal is not None
        assert deal.lead_id is None
        assert (await session.scalars(select(Lead))).all() == []


async def test_letter_request_repeat_with_the_same_key_is_the_same_request(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)
    queue = Queue()
    body = _body(
        consent={"method": "email"}, contact={"full_name": "Пётр", "phone": "+998901234567"}
    )

    results = await asyncio.gather(
        _service(sessions, queue).create_for_company(who, body),
        _service(sessions, queue).create_for_company(who, body),
    )

    assert {r.deal_id for r in results} == {results[0].deal_id}
    assert len(queue.calls) == 1
    assert len(await _requests_of(sessions, body.request_key)) == 1
    async with sessions() as session:
        assert len((await session.scalars(select(Client))).all()) == 1


async def test_second_press_after_the_form_was_closed_returns_the_same_request(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """ВХОД-1: форма закрыта и открыта снова (новый `request_key`) — по тому же письму та же
    заявка, а не вторая в ERP."""
    who = await _manager(sessions)
    queue = Queue()
    contact = {"full_name": "Пётр", "phone": "+998901234567"}
    consent = {"method": "email"}

    first = await _service(sessions, queue).create_for_company(
        who, _body(contact=contact, consent=consent)
    )
    second = await _service(sessions, queue).create_for_company(
        who, _body(contact=contact, consent=consent, summary="Другой текст")
    )
    third = await _service(sessions, queue).create_for_client(
        who, first.client_id, _body(company=None, contact=contact)
    )

    assert (second.deal_id, second.created) == (first.deal_id, False)
    assert (third.deal_id, third.created) == (first.deal_id, False)
    assert len(queue.calls) == 1
    async with sessions() as session:
        assert len((await session.scalars(select(Deal))).all()) == 1
        assert len((await session.scalars(select(Lead))).all()) == 1


async def test_consent_by_letter_is_recorded_like_the_employee_mark(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """D-8: согласие «письмом» — запись в ленте лида и аудит `lead.consent_recorded` от имени
    создавшего заявку, с письмом-основанием; аудит `lead.create` называет письмо."""
    who = await _manager(sessions)

    created = await _service(sessions).create_for_company(
        who,
        _body(consent={"method": "email"}, contact={"full_name": "Пётр", "phone": "+998901234567"}),
    )

    assert created.lead_id is not None
    rows = await audit_rows(sessions, "lead.consent_recorded")
    assert len(rows) == 1
    assert rows[0].entity_id == str(created.lead_id)
    assert rows[0].actor_user_id == who.user_id
    assert rows[0].after is not None
    assert rows[0].after["consent_method"] == "email"
    assert str(LETTER) in rows[0].after["comment"]
    (created_row,) = await audit_rows(sessions, "lead.create")
    assert created_row.after is not None
    assert created_row.after["letter_file_id"] == str(LETTER)
    async with sessions() as session:
        lead = await session.get(Lead, created.lead_id)
        assert lead is not None
        assert (lead.consent_method, lead.consent_given_at is not None) == ("email", True)
        notes = await session.scalars(select(LeadNote).where(LeadNote.lead_id == lead.id))
        assert any("Основание обработки данных — письмом" in n.text for n in notes)


async def test_request_for_a_new_company_without_the_consent_mark_is_a_field_error(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """The service never invents the legal basis: no mark of the employee, nothing is created."""
    who = await _manager(sessions)

    with pytest.raises(ValidationFailedError) as caught:
        await _service(sessions).create_for_company(
            who, _body(contact={"full_name": "Пётр", "phone": "+998901234567"})
        )

    assert caught.value.details["field"] == "consent"
    async with sessions() as session:
        assert (await session.scalars(select(Client))).all() == []
        assert (await session.scalars(select(Lead))).all() == []


async def test_phone_consent_of_a_new_company_makes_a_phone_lead_without_the_word_letter(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)

    created = await _service(sessions).create_for_company(
        who,
        _body(
            consent={"method": "phone", "comment": "по звонку"},
            contact={"full_name": "Пётр", "phone": "+998901234567"},
        ),
    )

    rows = await audit_rows(sessions, "lead.consent_recorded")
    assert [r.after["consent_method"] for r in rows if r.after] == ["phone"]
    assert rows[0].after is not None
    assert "письм" not in rows[0].after["comment"]
    (created_row,) = await audit_rows(sessions, "lead.create")
    assert created_row.after is not None
    assert (created_row.after["source"], created_row.after["basis"]) == ("phone", "file")
    async with sessions() as session:
        lead = await session.get(Lead, created.lead_id)
        assert lead is not None
        assert (lead.source, lead.consent_method) == ("phone", "phone")
        notes = await session.scalars(select(LeadNote).where(LeadNote.lead_id == lead.id))
        assert not any("письм" in n.text for n in notes)


async def test_letter_request_without_a_company_is_a_field_error(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)

    with pytest.raises(ValidationFailedError) as caught:
        await _service(sessions).create_for_company(who, _body(company=None))

    assert caught.value.details["field"] == "company"


async def test_letter_request_without_erp_connector_creates_nothing(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)
    service = ClientRequestService(sessions, backoffice_mode=_local, enqueue=Queue())

    with pytest.raises(ConflictError):
        await service.create_for_company(who, _body())

    async with sessions() as session:
        assert (await session.scalars(select(Client))).all() == []


async def test_request_key_of_another_lead_is_rejected(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    who = await _manager(sessions)
    first_lead = await _lead(sessions, tg_user_id=88201)
    second_lead = await _lead(sessions, tg_user_id=88202)
    body = _body()
    await _service(sessions).create_from_lead(who, first_lead, body)

    with pytest.raises(ConflictError) as caught:
        await _service(sessions).create_from_lead(who, second_lead, body)

    assert caught.value.details["reason"] == Reason.REQUEST_KEY_REUSED


async def test_erp_idempotency_conflict_fails_the_request_without_retry(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """ERP: тот же ключ шва с другим телом (409) — заявка `failed` с причиной, без автоповтора."""
    who = await _manager(sessions)
    async with sessions() as session, session.begin():
        client = Client(name="ООО Клиент ERP", erp_company_id=501)
        session.add(client)
        await session.flush()
        client_id = client.id
    created = await _service(sessions).create_for_client(
        who, client_id, _body(company=None, contact={"full_name": "Пётр", "phone": "+998901234567"})
    )
    conflict = ConflictError("ERP: заявка уже отправлялась", reason=Reason.ERP_REQUEST_CONFLICT)

    outcome = await ErpRequestService(
        sessions, FakeRequests(error=conflict), ErpHandoffService(sessions, FakeHandoff())
    ).run(created.deal_id, who.user_id)

    assert outcome == "failed"
    async with sessions() as session:
        deal = await session.get(Deal, created.deal_id)
        assert deal is not None
        assert (deal.erp_request_status, deal.erp_request_error) == (
            "failed",
            "erp_request_conflict",
        )


async def test_request_key_is_unique_in_the_database(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """Последний рубеж идемпотентности — UNIQUE `deals.request_key`. Мутационная проверка (описание
    PR): без уникального индекса тест красный."""
    from sqlalchemy.exc import IntegrityError

    key = uuid.uuid4()
    async with sessions() as session, session.begin():
        session.add(Deal(title="Первая", stage="open", request_key=key))
    with pytest.raises(IntegrityError):
        async with sessions() as session, session.begin():
            session.add(Deal(title="Вторая", stage="open", request_key=key))


async def test_leads_are_filtered_by_channel(sessions: async_sessionmaker[AsyncSession]) -> None:
    """Фильтр «канал» экрана «Лиды» (W16-D1-2b): `source` CRM, несколько через запятую."""
    tg = await _lead(sessions, stage="new", tg_user_id=88301)
    async with sessions() as session, session.begin():
        web = Lead(
            display_name="С сайта", stage="new", owner_mode="bot", language="ru", source="web"
        )
        session.add(web)
        await session.flush()
        web_id = web.id

    async def ids(source: str) -> set[int]:
        async with sessions() as session:
            rows, _ = await crm.list_leads(
                session, crm.LeadFilter(source=source), 0, 100, 0, "created"
            )
        return {r.id for r in rows}

    assert await ids("web") == {web_id}
    assert await ids("telegram") == {tg}
    assert await ids("telegram,web") == {tg, web_id}


async def test_leads_sort_by_last_message_both_ways_with_empty_last(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """Порядок «Последнее» экрана «Лиды» (Х-15): в обе стороны, лиды без сообщений — в конце."""
    now = datetime.now(UTC)
    ids: dict[str, int] = {}
    async with sessions() as session, session.begin():
        for name, when in (
            ("старый", now - timedelta(days=3)),
            ("новый", now - timedelta(hours=1)),
            ("без сообщений", None),
        ):
            lead = Lead(
                display_name=name,
                stage="new",
                owner_mode="bot",
                language="ru",
                source="web",
                last_lead_msg_at=when,
            )
            session.add(lead)
            await session.flush()
            ids[name] = lead.id

    async def order(ascending: bool) -> list[int]:
        async with sessions() as session:
            rows, _ = await crm.list_leads(
                session,
                crm.LeadFilter(source="web"),
                0,
                100,
                0,
                "last_message",
                ascending,
            )
        return [r.id for r in rows]

    assert await order(False) == [ids["новый"], ids["старый"], ids["без сообщений"]]
    assert await order(True) == [ids["старый"], ids["новый"], ids["без сообщений"]]

"""«Импорт» у письма (ИМП-4, ADR-0034 §4 п. 5; L2) на Postgres: действие сотрудника, событие,
служебное чтение EDS.

Письма — вымышленные, IMAP — фейковый сервер, как в `test_inbound_mail_work.py`. Отдельно
проверяется, что письмо без
нажатия в импорт не уходит и что служебный путь EDS закрыт без токена и для письма, которое не
передавали.
"""

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.domain.errors import ForbiddenError
from app.main import create_app
from app.models.inbound_mail import InboundMail
from app.repositories import platform_roles as prepo
from app.security.audit import Actor
from app.security.principal import Principal
from app.services.inbound_mail import InboundMailService
from app.services.user_views import UserPatch
from app.services.users import UserService
from tests.fake_imap import FakeImapServer
from tests.integration.crm_helpers import make_user
from tests.integration.test_inbound_mail import BUCKET, SECRETS_KEY, Stand, _staff
from tests.integration.test_inbound_mail_work import IVANOV, _box, _ingest, _raw

pytestmark = pytest.mark.integration

TOKEN = "eds-to-crm-test-token-0001"
SUBMITTED = "uz.railtech.crm.import.submitted.v1"


@pytest.fixture
def server() -> Iterator[FakeImapServer]:
    with FakeImapServer() as running:
        yield running


@pytest.fixture
def client(
    sessions: async_sessionmaker[AsyncSession], live_settings: Settings, server: FakeImapServer
) -> Iterator[tuple[TestClient, Stand]]:
    settings = live_settings.model_copy(
        update={"secrets_key": SecretStr(SECRETS_KEY), "service_token_eds_to_crm": SecretStr(TOKEN)}
    )
    app = create_app(settings)
    with TestClient(app) as test_client:
        container = app.state.container
        stand = Stand(sessions, server, container.settings_service)
        container.__dict__["inbound_mail"] = InboundMailService(
            sessions,
            container.settings_service,
            container.mail_service,
            stand.storage,
            BUCKET,
            container.imap_connector.configured,
            _box,
        )
        container.__dict__["inbound_mail_import"] = type(container.inbound_mail_import)(
            sessions, stand.storage, BUCKET
        )
        yield test_client, stand


async def _submitted(sessions: async_sessionmaker[AsyncSession]) -> list[dict[str, Any]]:
    async with sessions() as session:
        rows = await session.execute(
            text("SELECT envelope->'data' FROM rt_bus_outbox WHERE type = :t ORDER BY created_at"),
            {"t": SUBMITTED},
        )
        return [row[0] for row in rows]


#: Всё, что «заводится» у клиента или уходит наружу: лиды, обращения, сообщения, тикеты, журнал
#: исходящей почты, уведомления. Импорт письма не должен менять ни одну из этих таблиц.
_UNTOUCHED = (
    "leads",
    "conversations",
    "messages",
    "service_requests",
    "partner_client_requests",
    "staff_tickets",
    "staff_ticket_messages",
    "staff_notifications",
    "email_log",
    "email_undeliverable",
)


async def _footprint(sessions: async_sessionmaker[AsyncSession]) -> dict[str, Any]:
    """Число строк в таблицах, которые импорт трогать не должен, и типы событий в outbox."""
    async with sessions() as session:
        counts: dict[str, Any] = {
            table: await session.scalar(text(f"SELECT count(*) FROM {table}"))  # noqa: S608
            for table in _UNTOUCHED
        }
        types = await session.execute(
            text("SELECT type FROM rt_bus_outbox WHERE type <> :t ORDER BY type"), {"t": SUBMITTED}
        )
        counts["other_events"] = [row[0] for row in types]
    return counts


async def _mail(sessions: async_sessionmaker[AsyncSession], mail_id: int) -> InboundMail:
    async with sessions() as session:
        row = await session.get(InboundMail, mail_id)
    assert row is not None
    return row


async def test_press_import_takes_the_mail_and_publishes_once(
    client: tuple[TestClient, Stand], sessions: async_sessionmaker[AsyncSession]
) -> None:
    http, stand = client
    clerk = await _staff(http, sessions, "clerk-i1@railtech.uz", "tpl:REGISTRAR")
    await _ingest(stand, (1, _raw(1, attach=True)))
    (mail,) = await stand.mails()
    assert await _submitted(sessions) == [], "само по приходу письмо в импорт не уходит"

    first = http.post(f"/api/v1/inbound-mail/{mail.id}/import", headers=clerk)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["created"] is True
    assert body["import_number"] is None
    again = http.post(f"/api/v1/inbound-mail/{mail.id}/import", headers=clerk)
    assert again.json() == {**body, "created": False}, "повтор — прежний import_id"

    row = await _mail(sessions, mail.id)
    assert str(row.import_id) == body["import_id"]
    assert row.status == "in_work"
    events = await _submitted(sessions)
    assert len(events) == 1, "повтор нажатия второго события не даёт"
    assert events[0]["import_id"] == body["import_id"]
    assert events[0]["mail"]["id"] == mail.id
    assert events[0]["type_hint"] == "letter_in"
    card = http.get(f"/api/v1/inbound-mail/{mail.id}", headers=clerk).json()
    assert card["import_id"] == body["import_id"]
    assert card["import_number"] is None


async def test_import_needs_the_capability_and_a_free_mail(
    client: tuple[TestClient, Stand], sessions: async_sessionmaker[AsyncSession]
) -> None:
    http, stand = client
    clerk = await _staff(http, sessions, "clerk-i2@railtech.uz", "tpl:REGISTRAR")
    other = await _staff(http, sessions, "clerk-i3@railtech.uz", "tpl:REGISTRAR")
    seller = await _staff(http, sessions, IVANOV, "tpl:MANAGER_ALL")
    await _ingest(stand, (1, _raw(1)), (2, _raw(2)))
    first, second = [m.id for m in await stand.mails()]

    denied = http.post(f"/api/v1/inbound-mail/{first}/import", headers=seller)
    assert denied.status_code == 403, "без возможности «Импорт» письмо в импорт не уходит"
    assert await _submitted(sessions) == []

    took = http.post(f"/api/v1/inbound-mail/{second}/take", json={}, headers=clerk)
    assert took.status_code == 204
    busy = http.post(f"/api/v1/inbound-mail/{second}/import", headers=other)
    assert (busy.status_code, busy.json()["details"]["reason"]) == (409, "mail_in_work_by_other")
    assert await _submitted(sessions) == [], "ведёт другой — события нет, import_id не назначен"
    assert (await _mail(sessions, second)).import_id is None


async def test_service_read_is_closed_without_token_and_for_unsubmitted_mail(
    client: tuple[TestClient, Stand], sessions: async_sessionmaker[AsyncSession]
) -> None:
    http, stand = client
    clerk = await _staff(http, sessions, "clerk-i4@railtech.uz", "tpl:REGISTRAR")
    await _ingest(stand, (1, _raw(1, attach=True)), (2, _raw(2)))
    sent, plain = [m.id for m in await stand.mails()]
    import_id = http.post(f"/api/v1/inbound-mail/{sent}/import", headers=clerk).json()["import_id"]
    url = f"/api/v1/service/mail/{import_id}"
    auth = {"Authorization": f"Bearer {TOKEN}"}

    assert http.get(url).status_code == 401
    assert http.get(url, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert http.get(url, headers=clerk).status_code == 401, "токен сотрудника путь не открывает"
    assert http.get(f"/api/v1/service/mail/{uuid.uuid4()}", headers=auth).status_code == 404
    assert (await _mail(sessions, plain)).import_id is None

    letter = http.get(url, headers=auth)
    assert letter.status_code == 200, letter.text
    data = letter.json()
    assert data["mail_id"] == sent
    assert data["subject"] == "Запрос 1"
    assert data["from_email"] == "buyer@example.test"
    assert "шпалы" in data["text"]
    assert [a["name"] for a in data["attachments"]] == ["документ-1.pdf"]
    file = http.get(f"{url}/attachments/0", headers=auth)
    assert file.status_code == 200
    assert file.content.startswith(b"%PDF-1.4")
    assert http.get(f"{url}/attachments/5", headers=auth).status_code == 404


async def test_registered_event_writes_the_number_and_never_opens_a_second_mail(
    client: tuple[TestClient, Stand], sessions: async_sessionmaker[AsyncSession]
) -> None:
    http, stand = client
    clerk = await _staff(http, sessions, "clerk-i5@railtech.uz", "tpl:REGISTRAR")
    await _ingest(stand, (1, _raw(1)))
    (mail,) = await stand.mails()
    before = await _footprint(sessions)
    import_id = http.post(f"/api/v1/inbound-mail/{mail.id}/import", headers=clerk).json()[
        "import_id"
    ]
    assert await _footprint(sessions) == before, "«Импорт» не заводит лид, обращение, сообщение"

    from rt_bus import Event

    def event(number: str, kind: str = "mail") -> Event:
        return Event.from_dict(
            {
                "specversion": "1.0",
                "id": str(uuid.uuid4()),
                "source": "rt://eds",
                "type": "uz.railtech.eds.import.registered.v1",
                "time": "2026-12-03T05:21:00Z",
                "subject": import_id,
                "datacontenttype": "application/json",
                "dataschema": "rt://contracts/events/eds/import.registered/v1",
                "tenant": "railtech",
                "correlationid": str(uuid.uuid4()),
                "data": {"import_id": import_id, "number": number, "source": {"kind": kind}},
            }
        )

    container: Any = http.app.state.container  # type: ignore[attr-defined]
    accept = container.inbound_mail_import.accept_registered

    async with sessions() as session, session.begin():
        await accept(session, event("IMP-2026-0042", "platform"))
    assert (await _mail(sessions, mail.id)).import_number is None, "чужой источник не трогает"
    for _ in range(2):  # повтор — тот же итог
        async with sessions() as session, session.begin():
            await accept(session, event("IMP-2026-0042"))
    assert (await _mail(sessions, mail.id)).import_number == "IMP-2026-0042"
    assert len(await stand.mails()) == 1, "второго обращения нет"
    assert await _footprint(sessions) == before, "номер не заводит лид, обращение, сообщение"


async def test_nothing_is_sent_to_the_sender_on_import(
    client: tuple[TestClient, Stand], sessions: async_sessionmaker[AsyncSession]
) -> None:
    """Отправителю письма ничего не уходит: ни ответа, ни приглашения, ни события отправки."""
    http, stand = client
    clerk = await _staff(http, sessions, "clerk-i6@railtech.uz", "tpl:REGISTRAR")
    await _ingest(stand, (1, _raw(1, attach=True)))
    (mail,) = await stand.mails()
    before = await _footprint(sessions)
    pressed = http.post(f"/api/v1/inbound-mail/{mail.id}/import", headers=clerk)
    import_id = pressed.json()["import_id"]
    container: Any = http.app.state.container  # type: ignore[attr-defined]
    async with sessions() as session, session.begin():
        from rt_bus import Event

        await container.inbound_mail_import.accept_registered(
            session,
            Event.from_dict(
                {
                    "specversion": "1.0",
                    "id": str(uuid.uuid4()),
                    "source": "rt://eds",
                    "type": "uz.railtech.eds.import.registered.v1",
                    "time": "2026-12-03T05:21:00Z",
                    "subject": import_id,
                    "datacontenttype": "application/json",
                    "dataschema": "rt://contracts/events/eds/import.registered/v1",
                    "tenant": "railtech",
                    "correlationid": str(uuid.uuid4()),
                    "data": {
                        "import_id": import_id,
                        "number": "IMP-2026-0043",
                        "source": {"kind": "mail"},
                    },
                }
            ),
        )
    after = await _footprint(sessions)
    assert after["email_log"] == before["email_log"] == 0, "письма отправителю не уходят"
    assert after["email_undeliverable"] == before["email_undeliverable"]
    assert after["other_events"] == before["other_events"], "импорт не добавил приглашений"
    assert len(await _submitted(sessions)) == 1


async def test_event_carries_the_attachment_inventory_with_sha256(
    client: tuple[TestClient, Stand], sessions: async_sessionmaker[AsyncSession]
) -> None:
    import hashlib

    http, stand = client
    clerk = await _staff(http, sessions, "clerk-i7@railtech.uz", "tpl:REGISTRAR")
    await _ingest(stand, (1, _raw(1, attach=True)), (2, _raw(2)))
    with_file, plain = [m.id for m in await stand.mails()]
    for mail_id in (with_file, plain):
        assert http.post(f"/api/v1/inbound-mail/{mail_id}/import", headers=clerk).status_code == 200
    first, second = await _submitted(sessions)
    auth = {"Authorization": f"Bearer {TOKEN}"}
    url = f"/api/v1/service/mail/{first['import_id']}/attachments/0"
    body = http.get(url, headers=auth).content
    (item,) = first["attachments"]
    assert item["index"] == 0
    assert item["name"] == "документ-1.pdf"
    assert item["size"] == len(body)
    assert item["sha256"] == hashlib.sha256(body).hexdigest(), "опись сверена с байтами из CRM"
    assert second["attachments"] == []


async def test_service_refuses_a_holder_of_the_work_right_without_the_import_capability(
    client: tuple[TestClient, Stand], sessions: async_sessionmaker[AsyncSession]
) -> None:
    """Право работать с письмами возможности «Импорт» не даёт: её проверяет сам сервис."""
    http, stand = client
    account, _ = await make_user(sessions, "no-import@railtech.uz", ["viewer"])
    async with sessions() as session:
        (role,) = await prepo.by_codes(session, ["tpl:MANAGER_ALL"])
    await UserService(sessions).update(
        Actor.system(), account.id, UserPatch(platform_role_ids=[role.id])
    )
    who = Principal(account.id, "Менеджер", ("viewer",))
    await _ingest(stand, (1, _raw(1)))
    (mail,) = await stand.mails()
    container: Any = http.app.state.container  # type: ignore[attr-defined]

    with pytest.raises(ForbiddenError):
        await container.inbound_mail_import.submit(who, mail.id)
    assert await _submitted(sessions) == []
    assert (await _mail(sessions, mail.id)).import_id is None


async def test_the_import_capability_follows_the_personal_row_not_the_sets(
    client: tuple[TestClient, Stand], sessions: async_sessionmaker[AsyncSession]
) -> None:
    """Ручное понижение строки снимает «Импорт», хотя набор его всё ещё даёт."""
    http, stand = client
    account, _ = await make_user(sessions, "clerk-lower@railtech.uz", ["viewer"])
    async with sessions() as session:
        (role,) = await prepo.by_codes(session, ["tpl:REGISTRAR"])
    await UserService(sessions).update(
        Actor.system(), account.id, UserPatch(platform_role_ids=[role.id])
    )
    who = Principal(account.id, "Делопроизводитель", ("viewer",))
    await _ingest(stand, (1, _raw(1)), (2, _raw(2)))
    first, second = [m.id for m in await stand.mails()]
    container: Any = http.app.state.container  # type: ignore[attr-defined]
    await container.inbound_mail_import.submit(who, first)  # набор даёт «Импорт»

    from app.services.user_access import UserAccessService

    async with sessions() as session:
        (personal,) = await prepo.roles_of_user(session, account.id)
        version = personal.version
    await UserAccessService(sessions).write(
        Actor.system(),
        account.id,
        access={"dashboard.queue": "read"},
        restricted_fields=[],
        version=version,
        step_up=_nothing,
    )
    with pytest.raises(ForbiddenError):
        await container.inbound_mail_import.submit(who, second)


async def _nothing() -> None:
    return None

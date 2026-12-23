"""Контакты клиента (Q-011): CRUD, один основной, подсказки из Telegram (Q-020), матрица ролей."""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.domain.errors import ConflictError
from app.main import create_app
from app.models.auth import AuditLog
from app.models.clients import Client, ClientContact
from app.models.leads import Lead, TelegramIdentity
from app.schemas.clients import ContactCreateIn
from app.security.principal import Principal
from app.services.client_contacts import ClientContactService
from tests.erp_contacts_fake import FakeErpContacts
from tests.integration.crm_helpers import login, make_user

pytestmark = pytest.mark.integration


@pytest.fixture
def client(live_settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(live_settings)) as test_client:
        yield test_client


async def _client_with_identity(sessions: async_sessionmaker[AsyncSession]) -> tuple[int, int]:
    async with sessions() as session, session.begin():
        row = Client(name="ООО Рельс")
        session.add(row)
        await session.flush()
        identity = TelegramIdentity(
            tg_user_id=7101,
            tg_first_name="Алишер",
            phone_e164="+998901234567",
            client_id=row.id,
            verified_at=datetime.now(UTC),
        )
        session.add(identity)
        await session.flush()
        return row.id, identity.id


async def test_contacts_crud_primary_and_telegram_suggestion(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    client_id, identity_id = await _client_with_identity(sessions)
    manager, password = await make_user(sessions, "contacts@railtech.uz", ["manager"])
    auth = login(client, manager.email, password)
    url = f"/api/v1/clients/{client_id}/contacts"

    listed = client.get(url, headers=auth).json()
    assert listed["contacts"] == []
    assert listed["suggestions"][0]["telegram_identity_id"] == identity_id
    assert listed["suggestions"][0]["full_name"] == "Алишер"

    bad = client.post(url, headers=auth, json={"full_name": "A", "phone": "abc"})
    assert bad.status_code == 422
    assert bad.json()["details"] == {"reason": "invalid_phone", "field": "phone"}

    first = client.post(
        url,
        headers=auth,
        json={
            "full_name": "Алишер",
            "phone": "+998901234567",
            "is_primary": True,
            "telegram_identity_id": identity_id,
        },
    )
    assert first.status_code == 201, first.text
    second = client.post(
        url,
        headers=auth,
        json={
            "full_name": "Бобур",
            "phone": "998 90 765 43 21",
            "email": " B@Rail.UZ ",
            "is_primary": True,
        },
    )
    assert second.status_code == 201, second.text

    listed = client.get(url, headers=auth).json()
    assert listed["suggestions"] == []
    primary = [c for c in listed["contacts"] if c["is_primary"]]
    assert [c["full_name"] for c in primary] == ["Бобур"]
    assert primary[0]["phone_e164"] == "+998907654321"
    assert primary[0]["email"] == "b@rail.uz"

    contact_id = second.json()["id"]
    updated = client.put(
        f"{url}/{contact_id}", headers=auth, json={"full_name": "Бобур Т.", "position": "CEO"}
    )
    assert updated.status_code == 200
    assert client.delete(f"{url}/{contact_id}", headers=auth).status_code == 200
    assert client.delete(f"{url}/{contact_id}", headers=auth).status_code == 404

    async with sessions() as session:
        actions = (await session.scalars(select(AuditLog.action))).all()
        left = (await session.scalars(select(ClientContact))).all()
    assert {"client.contact_create", "client.contact_update", "client.contact_delete"} <= set(
        actions
    )
    assert [c.full_name for c in left] == ["Алишер"]


async def test_viewer_reads_but_cannot_write(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    client_id, _ = await _client_with_identity(sessions)
    viewer, password = await make_user(sessions, "viewer-contacts@railtech.uz", ["viewer"])
    auth = login(client, viewer.email, password)
    url = f"/api/v1/clients/{client_id}/contacts"
    assert client.get(url, headers=auth).status_code == 200
    assert client.post(url, headers=auth, json={"full_name": "X"}).status_code == 403


async def test_foreign_telegram_identity_is_rejected(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    client_id, identity_id = await _client_with_identity(sessions)
    async with sessions() as session, session.begin():
        other = Client(name="Другой")
        session.add(other)
        await session.flush()
        other_id = other.id
    manager, password = await make_user(sessions, "contacts2@railtech.uz", ["manager"])
    auth = login(client, manager.email, password)
    response = client.post(
        f"/api/v1/clients/{other_id}/contacts",
        headers=auth,
        json={"full_name": "X", "telegram_identity_id": identity_id},
    )
    assert response.status_code == 422
    assert response.json()["details"]["field"] == "telegram_identity_id"
    assert client_id != other_id


async def test_email_of_another_contact_is_refused(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """КОНТ-1: адрес другого контакта клиента — 409 `email_taken`; свой при правке не занят."""
    client_id, _ = await _client_with_identity(sessions)
    manager, password = await make_user(sessions, "dup@railtech.uz", ["manager"])
    auth = login(client, manager.email, password)
    url = f"/api/v1/clients/{client_id}/contacts"
    first = client.post(url, headers=auth, json={"full_name": "Азиз", "email": "aziz@rail.uz"})
    second = client.post(url, headers=auth, json={"full_name": "Малика"})
    assert first.status_code == 201
    assert second.status_code == 201
    taken = client.put(
        f"{url}/{second.json()['id']}",
        headers=auth,
        json={"full_name": "Малика", "email": "AZIZ@rail.uz"},
    )
    assert taken.status_code == 409
    assert taken.json()["details"] == {"reason": "email_taken", "field": "email"}
    # Без выбора «другой человек» тот же адрес — это тот же человек (409 с совпавшим контактом);
    # с выбором — адрес всё равно один на компанию (`email_taken`).
    third = client.post(url, headers=auth, json={"full_name": "Третий", "email": "aziz@rail.uz"})
    assert third.status_code == 409
    assert third.json()["details"]["reason"] == "contact_matches_existing"
    forced = client.post(
        url,
        headers=auth,
        json={"full_name": "Третий", "email": "aziz@rail.uz", "new_person": True},
    )
    assert forced.status_code == 409
    assert forced.json()["details"]["reason"] == "email_taken"
    own = client.put(
        f"{url}/{first.json()['id']}",
        headers=auth,
        json={"full_name": "Азиз К.", "email": "aziz@rail.uz"},
    )
    assert own.status_code == 200


async def test_same_person_is_not_created_twice(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """CP-ADD-PERSON: совпадение по телефону или почте — 409 с найденным контактом, второго нет;
    «другой человек» (`new_person`) создаёт контакт с общим телефоном."""
    client_id, _ = await _client_with_identity(sessions)
    manager, password = await make_user(sessions, "same@railtech.uz", ["manager"])
    auth = login(client, manager.email, password)
    url = f"/api/v1/clients/{client_id}/contacts"
    first = client.post(
        url,
        headers=auth,
        json={"full_name": "Азиз", "phone": "+998901112233", "email": "aziz@rail.uz"},
    )
    assert first.status_code == 201
    by_phone = client.post(
        url, headers=auth, json={"full_name": "Директор", "phone": "99890 111 22 33"}
    )
    assert by_phone.status_code == 409
    details = by_phone.json()["details"]
    assert details["reason"] == "contact_matches_existing"
    assert details["contact_id"] == first.json()["id"]
    assert details["contact_name"] == "Азиз"
    assert details["contact_channel"] == "phone"
    by_email = client.post(url, headers=auth, json={"full_name": "Х", "email": "AZIZ@rail.uz"})
    assert by_email.json()["details"]["contact_channel"] == "email"
    other = client.post(
        url,
        headers=auth,
        json={"full_name": "Директор", "phone": "+998901112233", "new_person": True},
    )
    assert other.status_code == 201
    async with sessions() as session:
        names = (await session.scalars(select(ClientContact.full_name))).all()
    assert sorted(names) == ["Азиз", "Директор"]


async def _client_with_lead(
    sessions: async_sessionmaker[AsyncSession], **lead_fields: object
) -> tuple[int, int]:
    async with sessions() as session, session.begin():
        row = Client(name="ООО Рельс")
        session.add(row)
        await session.flush()
        lead = Lead(client_id=row.id, **lead_fields)
        session.add(lead)
        await session.flush()
        return row.id, lead.id


async def test_lead_person_is_added_without_typing(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """CP-ADD-PERSON: «Добавить в контакты» берёт имя и каналы из лида; после — лид помечен
    контактом, повтор не плодит двойников; в карточке «можно добавить» до и «уже контакт» после."""
    client_id, lead_id = await _client_with_lead(
        sessions, display_name="Дильшод Демо", phone_e164="+998905550000", email="dil@demo.uz"
    )
    manager, password = await make_user(sessions, "fromlead@railtech.uz", ["manager"])
    auth = login(client, manager.email, password)
    before = client.get(f"/api/v1/clients/{client_id}", headers=auth).json()["leads"][0]
    assert before["contact_id"] is None
    assert before["can_add_contact"] is True
    url = f"/api/v1/clients/{client_id}/contacts/from-lead/{lead_id}"
    added = client.post(url, headers=auth)
    assert added.status_code == 201, added.text
    again = client.post(url, headers=auth)
    assert again.json()["id"] == added.json()["id"]
    after = client.get(f"/api/v1/clients/{client_id}", headers=auth).json()["leads"][0]
    assert after["contact_id"] == added.json()["id"]
    assert after["can_add_contact"] is False
    async with sessions() as session:
        rows = (await session.scalars(select(ClientContact))).all()
    assert [(r.full_name, r.phone_e164, r.email) for r in rows] == [
        ("Дильшод Демо", "+998905550000", "dil@demo.uz")
    ]


async def test_lead_without_channel_or_of_another_client_is_refused(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    client_id, lead_id = await _client_with_lead(sessions, display_name="Без каналов")
    other_id, _ = await _client_with_lead(
        sessions, display_name="Чужой", phone_e164="+998901110000"
    )
    manager, password = await make_user(sessions, "fromlead2@railtech.uz", ["manager"])
    auth = login(client, manager.email, password)
    lead = client.get(f"/api/v1/clients/{client_id}", headers=auth).json()["leads"][0]
    assert lead["can_add_contact"] is False
    refused = client.post(f"/api/v1/clients/{client_id}/contacts/from-lead/{lead_id}", headers=auth)
    assert refused.status_code == 422
    assert refused.json()["details"]["reason"] == "contact_channel_required"
    foreign = client.post(f"/api/v1/clients/{other_id}/contacts/from-lead/{lead_id}", headers=auth)
    assert foreign.status_code == 404
    viewer, vpass = await make_user(sessions, "fromlead3@railtech.uz", ["viewer"])
    denied = client.post(
        f"/api/v1/clients/{client_id}/contacts/from-lead/{lead_id}",
        headers=login(client, viewer.email, vpass),
    )
    assert denied.status_code == 403


async def test_two_parallel_creates_of_one_phone_make_one_contact(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """CP-ADD-PERSON: два одновременных «Добавить человека» с одним телефоном в разной записи —
    один контакт и один отказ «похоже на»: клиент заблокирован на время сверки и вставки."""
    client_id, _ = await _client_with_lead(sessions, display_name="Гонка")
    account, _ = await make_user(sessions, "race@railtech.uz", ["admin"])
    who = Principal(user_id=account.id, full_name="Админ Админов", roles=("admin",))
    service = ClientContactService(sessions, FakeErpContacts())

    results = await asyncio.gather(
        service.create(who, client_id, ContactCreateIn(full_name="А", phone="+998 90 777 88 99")),
        service.create(who, client_id, ContactCreateIn(full_name="Б", phone="99890-777-88-99")),
        return_exceptions=True,
    )

    refused = [r for r in results if isinstance(r, ConflictError)]
    assert len(refused) == 1, results
    assert refused[0].details["reason"] == "contact_matches_existing"
    async with sessions() as session:
        rows = (
            await session.scalars(select(ClientContact).where(ClientContact.client_id == client_id))
        ).all()
    assert len(rows) == 1


async def test_lead_with_unverified_telegram_or_bad_email_cannot_be_added(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """CP-ADD-PERSON: флаг «можно добавить» считает та же функция, что и действие: лид, у которого
    только непривязанный Telegram или негодная почта, кнопки не получает, а запрос — честный 422."""
    tg_client, tg_lead = await _client_with_lead(sessions, display_name="Только Телеграм")
    mail_client, mail_lead = await _client_with_lead(
        sessions, display_name="Кривая почта", email="не-почта"
    )
    async with sessions() as session, session.begin():
        session.add(TelegramIdentity(tg_user_id=7777, tg_first_name="Т", lead_id=tg_lead))
    manager, password = await make_user(sessions, "fromlead4@railtech.uz", ["manager"])
    auth = login(client, manager.email, password)
    for client_id, lead_id in ((tg_client, tg_lead), (mail_client, mail_lead)):
        brief = client.get(f"/api/v1/clients/{client_id}", headers=auth).json()["leads"][0]
        assert brief["can_add_contact"] is False
        refused = client.post(
            f"/api/v1/clients/{client_id}/contacts/from-lead/{lead_id}", headers=auth
        )
        assert refused.status_code == 422
        assert refused.json()["details"]["reason"] == "contact_channel_required"


async def test_phone_and_email_match_reports_the_email(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """CP-ADD-PERSON: совпали и телефон, и почта — канал «email»: одна почта у одного контакта,
    форма предложит только «Это он», а не «Другой человек», который упёрся бы в email_taken."""
    client_id, _ = await _client_with_lead(sessions, display_name="Оба канала")
    manager, password = await make_user(sessions, "both@railtech.uz", ["manager"])
    auth = login(client, manager.email, password)
    url = f"/api/v1/clients/{client_id}/contacts"
    first = client.post(
        url,
        headers=auth,
        json={"full_name": "Азиз", "phone": "+998901112244", "email": "aziz2@rail.uz"},
    )
    assert first.status_code == 201
    both = client.post(
        url,
        headers=auth,
        json={"full_name": "Директор", "phone": "+998901112244", "email": "aziz2@rail.uz"},
    )
    assert both.status_code == 409
    assert both.json()["details"]["contact_channel"] == "email"

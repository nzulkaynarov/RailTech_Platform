"""ЛИД-ФАЙЛ-1: файл клиента при заведении лида вручную («+ → Лид»)."""

from collections.abc import Iterator
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.integrations.s3 import ObjectStorage
from app.main import create_app
from app.models.leads import Conversation, Message
from app.repositories import leads as leads_repo
from app.services.lead_files import LeadFileService
from tests.integration.crm_helpers import login, make_user

pytestmark = pytest.mark.integration

PDF = b"%PDF-1.4 request of the client"


class Storage:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    async def put(self, bucket: str, key: str, data: bytes, content_type: str) -> None:
        self.objects[(bucket, key)] = data

    async def get(self, bucket: str, key: str) -> bytes:
        return self.objects[(bucket, key)]


@pytest.fixture
def client(live_settings: Settings) -> Iterator[tuple[TestClient, Storage]]:
    storage = Storage()
    with TestClient(create_app(live_settings)) as http:
        container: Any = cast(Any, http.app).state.container
        container.__dict__["storage"] = storage
        container.__dict__["lead_files"] = LeadFileService(
            container.session_factory,
            cast(ObjectStorage, storage),
            container.settings.s3_bucket_attachments,
        )
        yield http, storage


def _upload(http: TestClient, lead_id: int, auth: dict[str, str], data: bytes = PDF):  # type: ignore[no-untyped-def]
    return http.post(
        f"/api/v1/leads/{lead_id}/files",
        files={"file": ("запрос.pdf", data, "application/pdf")},
        headers=auth,
    )


async def test_file_lands_in_the_thread_and_is_served_back(
    client: tuple[TestClient, Storage], sessions: async_sessionmaker[AsyncSession]
) -> None:
    http, storage = client
    manager, password = await make_user(sessions, "files-mgr@railtech.uz", ["manager"])
    auth = login(http, manager.email, password)
    lead_id = http.post(
        "/api/v1/leads",
        json={"source": "phone", "name": "Файл", "phone": "+998901112233"},
        headers=auth,
    ).json()["id"]

    done = _upload(http, lead_id, auth)
    assert done.status_code == 201, done.text
    message_id = done.json()["id"]

    async with sessions() as session:
        row = await session.get(Message, message_id)
        assert row is not None
        conversation = await session.get(Conversation, row.conversation_id)
        keys = await leads_repo.attachment_keys(session, lead_id)
    assert conversation is not None
    assert (conversation.channel, conversation.is_open) == ("staff", False)
    assert row.role == "lead", "«В заявку» показывается у файлов клиента"
    (item,) = row.attachments
    assert (item["name"], item["stored"]) == ("запрос.pdf", True)
    assert keys == [item["storage_key"]], "лид владеет файлом: /delete его уберёт"
    # тот же файл отдаёт маршрут вложения сообщения — по нему его берёт форма заявки
    got = http.get(f"/api/v1/leads/{lead_id}/messages/{message_id}/attachments/0", headers=auth)
    assert (got.status_code, got.content) == (200, PDF)
    assert any(data == PDF for data in storage.objects.values())


async def test_only_the_owner_of_the_lead_attaches_and_the_size_is_limited(
    client: tuple[TestClient, Storage], sessions: async_sessionmaker[AsyncSession]
) -> None:
    http, _ = client
    owner, password = await make_user(sessions, "files-owner@railtech.uz", ["manager"])
    other, other_password = await make_user(sessions, "files-other@railtech.uz", ["manager"])
    viewer, viewer_password = await make_user(sessions, "files-viewer@railtech.uz", ["viewer"])
    mine = login(http, owner.email, password)
    lead_id = http.post(
        "/api/v1/leads",
        json={"source": "phone", "name": "Чей", "phone": "+998901112244"},
        headers=mine,
    ).json()["id"]

    assert _upload(http, lead_id, {}).status_code == 401
    assert _upload(http, lead_id, login(http, viewer.email, viewer_password)).status_code == 403
    assert _upload(http, lead_id, login(http, other.email, other_password)).status_code == 403
    assert _upload(http, lead_id, mine, b"").status_code == 422, "пустой файл не принимается"
    assert _upload(http, lead_id, mine, b"x" * (20 * 1024 * 1024 + 1)).status_code == 413
    assert _upload(http, 999999, mine).status_code == 404
    async with sessions() as session:
        assert (await session.scalars(select(Message))).all() == []


async def test_hostile_file_types_are_refused_before_storage(
    client: tuple[TestClient, Storage], sessions: async_sessionmaker[AsyncSession]
) -> None:
    http, storage = client
    manager, password = await make_user(sessions, "files-types@railtech.uz", ["manager"])
    auth = login(http, manager.email, password)
    lead_id = http.post(
        "/api/v1/leads",
        json={"source": "phone", "name": "Тип", "phone": "+998901112255"},
        headers=auth,
    ).json()["id"]

    for name, mime in (
        ("архив.zip", "application/zip"),
        ("заметка.txt", "text/plain"),
        ("скрипт.html", "text/html"),
        ("голос.ogg", "audio/ogg"),
        ("без_типа.bin", "application/octet-stream"),
    ):
        refused = http.post(
            f"/api/v1/leads/{lead_id}/files", files={"file": (name, b"data", mime)}, headers=auth
        )
        assert refused.status_code == 422, (name, refused.text)
    assert storage.objects == {}, "отказанный файл в хранилище не попадает"
    async with sessions() as session:
        assert (await session.scalars(select(Message))).all() == []
    assert _upload(http, lead_id, auth).status_code == 201, "PDF по-прежнему принимается"


async def test_lead_made_by_a_service_account_takes_files_from_anyone_who_works_leads(
    client: tuple[TestClient, Storage], sessions: async_sessionmaker[AsyncSession]
) -> None:
    """RESP-1: no owner, no dead end — the same rule as every other action on the lead."""
    from sqlalchemy import update

    from app.models.auth import User
    from app.models.leads import Lead

    http, _ = client
    robot, _ = await make_user(sessions, "files-robot@railtech.uz", ["admin"])
    manager, password = await make_user(sessions, "files-free@railtech.uz", ["manager"])
    viewer, viewer_password = await make_user(sessions, "files-v2@railtech.uz", ["viewer"])
    mine = login(http, manager.email, password)
    lead_id = http.post(
        "/api/v1/leads",
        json={"source": "phone", "name": "Робот", "phone": "+998901112255"},
        headers=mine,
    ).json()["id"]
    async with sessions() as session, session.begin():
        await session.execute(update(User).where(User.id == robot.id).values(is_service=True))
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        lead.assigned_user_id = robot.id

    assert _upload(http, lead_id, mine).status_code == 201
    assert _upload(http, lead_id, login(http, viewer.email, viewer_password)).status_code == 403

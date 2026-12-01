"""Реестр импортов (ADR-0034, ИМП-1а, pg): регистрация, номер, исходный файл, событие, повтор, архив, владелец файла."""

import asyncio
import hashlib
import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock as app_clock
from app.container import Container
from app.errors import EdsError
from app.models import Employee, Import, ImportLink, StoredFile
from app.schemas.imports import ImportLinkIn
from app.services import files as files_service
from app.services import imports as service
from app.services.storage import TEST_STORAGE
from tests.domain import Person, outbox, validate
from tests.test_files import PDF, upload
from tests.test_outbox_atomicity import Abort

pytestmark = pytest.mark.pg


def register(
    client: httpx.AsyncClient, who: Person, content: bytes = PDF, *, name: str = "price.pdf", **fields: str
) -> Any:
    return client.post(
        "/api/v1/imports",
        files={"file": (name, content, "application/pdf")},
        data=fields or None,
        headers=who.headers,
    )


def _number(sequence: int = 1) -> str:
    return f"IMP-{app_clock.company_year(app_clock.now())}-{sequence:04d}"


async def test_register_gives_number_source_file_version_one_and_event(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    response = await register(client, staff["manager"], type_hint="supplier_price")
    assert response.status_code == 201, response.text
    body = response.json()
    validate("Import", body)
    assert body["number"] == _number()
    assert (body["state"], body["type_code"], body["type_confirmed"]) == ("parsing", "supplier_price", False)
    assert (body["source_kind"], body["author"]["ref"], body["parts"], body["links"]) == ("platform", 5, [], [])
    assert body["duplicate_of"] is None
    ref = body["file"]
    assert (ref["version"], ref["name"], ref["sha256"]) == (1, "price.pdf", hashlib.sha256(PDF).hexdigest())
    assert TEST_STORAGE.objects[f"files/{ref['id']}/v1"] == (PDF, "application/pdf")

    downloaded = await client.get(f"/api/v1/files/{ref['id']}", headers=staff["manager"].headers)
    assert downloaded.status_code == 200 and downloaded.content == PDF

    (event,) = await outbox(container, "import.registered")
    assert event["subject"] == body["import_id"]
    assert event["data"] == {
        "import_id": body["import_id"],
        "number": body["number"],
        "type_hint": "supplier_price",
        "file": {
            "eds_file_id": ref["id"],
            "version": 1,
            "name": "price.pdf",
            "content_type": "application/pdf",
            "size": len(PDF),
            "sha256": ref["sha256"],
        },
        "source": {"kind": "platform", "ref": None},
        "author": {"kind": "employee", "ref": 5},
    }


async def test_pasted_text_is_stored_as_the_source(client: httpx.AsyncClient, staff: dict[str, Person]) -> None:
    response = await client.post(
        "/api/v1/imports", data={"text": "Болт М8 — 100 шт."}, headers=staff["manager"].headers
    )
    assert response.status_code == 201, response.text
    ref = response.json()["file"]
    assert (ref["name"], ref["content_type"]) == ("text.txt", "text/plain")
    assert TEST_STORAGE.objects[f"files/{ref['id']}/v1"][0] == "Болт М8 — 100 шт.".encode()

    neither = await client.post("/api/v1/imports", data={"type_hint": "x"}, headers=staff["manager"].headers)
    assert neither.status_code == 422
    blank = await client.post("/api/v1/imports", data={"text": "   "}, headers=staff["manager"].headers)
    assert blank.status_code == 422


async def test_same_import_id_twice_is_one_record_one_number_one_event(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    import_id = str(uuid.uuid4())
    first = await register(client, staff["manager"], import_id=import_id)
    again = await register(client, staff["manager"], PDF + b"other", name="other.pdf", import_id=import_id)
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json()["import_id"] == first.json()["import_id"] == import_id
    assert again.json()["file"]["sha256"] == first.json()["file"]["sha256"], "повтор не заменяет источник"

    async with container.session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(Import)) == 1
        assert await session.scalar(text("SELECT last_value FROM number_counters WHERE kind = 'import'")) == 1
    assert len(await outbox(container, "import.registered")) == 1
    other = await register(client, staff["admin"], import_id=import_id)
    assert other.status_code == 404, "чужой import_id не раскрывает запись"


async def test_parallel_registration_with_one_import_id_serializes(
    container: Container, staff: dict[str, Person]
) -> None:
    """Два одновременных вызова с одним `import_id`: advisory-блокировка ставит второй в очередь — он видит запись
    первого, а не падает на ключе и не тратит номер (мутация: убрать блокировку в `services/imports.register`)."""
    import_id = uuid.uuid4()

    async def call() -> bool:
        async with container.session_factory() as session, session.begin():
            employee = await session.get(Employee, 5)
            assert employee is not None
            _, created = await service.register(
                session,
                container.bus,
                container.storage,
                employee,
                service.Source("a.pdf", "application/pdf", PDF),
                import_id=import_id,
            )
            return created

    assert sorted(await asyncio.gather(call(), call())) == [False, True]
    async with container.session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(Import)) == 1
        assert await session.scalar(text("SELECT last_value FROM number_counters WHERE kind = 'import'")) == 1
    assert len(await outbox(container, "import.registered")) == 1


async def test_rolled_back_registration_leaves_no_event_number_or_row(
    container: Container, staff: dict[str, Person]
) -> None:
    async with container.session_factory() as session:
        employee = await session.get(Employee, 5)
    assert employee is not None

    async def attempt() -> None:
        async with container.session_factory() as session, session.begin():
            await service.register(
                session, container.bus, container.storage, employee, service.Source("a.pdf", "application/pdf", PDF)
            )
            raise Abort

    with pytest.raises(Abort):
        await attempt()
    assert await outbox(container) == []
    async with container.session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(Import)) == 0
        assert await session.scalar(select(func.count()).select_from(StoredFile)) == 0
        assert await session.scalar(text("SELECT count(*) FROM number_counters WHERE kind = 'import'")) == 0


async def test_renumbering_keeps_import_id_and_links(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    created = (await register(client, staff["manager"])).json()
    link = {"domain": "erp", "record_type": "catalog_item", "record_id": "77", "count": 12}
    linked = await client.post(
        f"/api/v1/imports/{created['import_id']}/links", json=link, headers=staff["manager"].headers
    )
    assert linked.status_code == 200, linked.text

    async with container.session_factory() as session, session.begin():
        row = await service.renumber(session, uuid.UUID(created["import_id"]), "IMPORT-9")
        assert row.previous_number == created["number"]
        await service.renumber(session, row.id, "IMPORT-10")
        assert row.previous_number == created["number"], "в previous_number остаётся первый номер"

    got = (await client.get(f"/api/v1/imports/{created['import_id']}", headers=staff["manager"].headers)).json()
    validate("Import", got)
    assert (got["import_id"], got["number"], got["links"]) == (created["import_id"], "IMPORT-10", [link])
    found = await client.get("/api/v1/imports", params={"q": created["number"]}, headers=staff["manager"].headers)
    assert [i["import_id"] for i in found.json()["items"]] == [created["import_id"]], "прежний номер находится поиском"


async def test_link_repeat_updates_count_not_a_second_row(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    created = (await register(client, staff["manager"])).json()
    url = f"/api/v1/imports/{created['import_id']}/links"
    link = {"domain": "erp", "record_type": "supplier_price", "record_id": "5"}
    await client.post(url, json=link, headers=staff["manager"].headers)
    again = await client.post(url, json={**link, "count": 3}, headers=staff["manager"].headers)
    assert [(item["record_id"], item["count"]) for item in again.json()["links"]] == [("5", 3)]
    async with container.session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(ImportLink)) == 1
    assert (await client.post(url, json={**link, "domain": "x"}, headers=staff["manager"].headers)).status_code == 422


async def test_same_file_from_same_source_is_a_hint_not_a_block(
    client: httpx.AsyncClient, staff: dict[str, Person]
) -> None:
    first = (await register(client, staff["manager"], source_kind="mail", source_ref="mail-1")).json()
    second = await register(client, staff["manager"], source_kind="mail", source_ref="mail-1")
    assert second.status_code == 201
    assert second.json()["duplicate_of"] == {"import_id": first["import_id"], "number": first["number"]}
    other_source = (await register(client, staff["manager"], source_kind="mail", source_ref="mail-2")).json()
    assert other_source["duplicate_of"] is None
    platform = (await register(client, staff["manager"])).json()
    assert platform["duplicate_of"] is None


async def test_state_update_rules(client: httpx.AsyncClient, staff: dict[str, Person]) -> None:
    created = (await register(client, staff["manager"])).json()
    url = f"/api/v1/imports/{created['import_id']}"
    headers = staff["manager"].headers
    assert (await client.patch(url, json={"state": "unreadable"}, headers=headers)).status_code == 422
    bad = await client.patch(url, json={"state": "unreadable", "unread_reason": "Файл закрыт паролем"}, headers=headers)
    assert (bad.json()["state"], bad.json()["unread_reason"]) == ("unreadable", "Файл закрыт паролем")
    review = await client.patch(
        url, json={"state": "awaiting_review", "type_code": "price", "type_confirmed": True}, headers=headers
    )
    body = review.json()
    validate("Import", body)
    assert (body["state"], body["unread_reason"], body["type_code"], body["type_confirmed"]) == (
        "awaiting_review",
        None,
        "price",
        True,
    )
    assert (await client.patch(url, json={"state": "done"}, headers=headers)).json()["state"] == "done"
    closed = await client.patch(url, json={"state": "parsing"}, headers=headers)
    assert closed.status_code == 409 and closed.json()["details"]["reason"] == "invalid_state"
    assert (await client.patch(url, json={"state": "nonsense"}, headers=headers)).status_code == 422


async def test_archive_filters_search_paging_and_visibility(
    client: httpx.AsyncClient, staff: dict[str, Person]
) -> None:
    mine = (await register(client, staff["admin"], name="admin-file.pdf", type_hint="price")).json()
    a = (await register(client, staff["manager"], name="Каталог.pdf", source_kind="mail", source_ref="m")).json()
    b = (await register(client, staff["manager"], PDF + b"2", name="other.pdf")).json()
    await client.patch(
        f"/api/v1/imports/{b['import_id']}", json={"state": "awaiting_review"}, headers=staff["manager"].headers
    )

    async def ids(who: str, **params: Any) -> list[str]:
        response = await client.get("/api/v1/imports", params=params, headers=staff[who].headers)
        assert response.status_code == 200, response.text
        validate("ImportPage", response.json())
        return [i["import_id"] for i in response.json()["items"]]

    assert await ids("manager") == [b["import_id"], a["import_id"], mine["import_id"]]
    assert await ids("admin") == [mine["import_id"]], "без права читать реестр — только свои"
    assert await ids("manager", state="awaiting_review") == [b["import_id"]]
    assert await ids("manager", source="mail") == [a["import_id"]]
    assert await ids("manager", type="price") == [mine["import_id"]]
    assert await ids("manager", author=5) == [b["import_id"], a["import_id"]]
    assert await ids("manager", q="каталог") == [a["import_id"]]
    assert await ids("manager", since="2999-01-01") == []

    first = (await client.get("/api/v1/imports", params={"limit": 2}, headers=staff["manager"].headers)).json()
    assert len(first["items"]) == 2 and first["next_cursor"]
    rest = (
        await client.get(
            "/api/v1/imports", params={"limit": 2, "cursor": first["next_cursor"]}, headers=staff["manager"].headers
        )
    ).json()
    assert [i["import_id"] for i in rest["items"]] == [mine["import_id"]] and rest["next_cursor"] is None

    foreign = f"/api/v1/imports/{mine['import_id']}"
    assert (await client.get(foreign, headers=staff["manager"].headers)).status_code == 200
    own_only = f"/api/v1/imports/{a['import_id']}"
    assert (await client.get(own_only, headers=staff["admin"].headers)).status_code == 404
    assert (await client.get(own_only, headers=staff["nobody"].headers)).status_code == 403
    file_url = f"/api/v1/files/{a['file']['id']}"
    assert (await client.get(file_url, headers=staff["admin"].headers)).status_code == 404, (
        "файл импорта — по правилам импорта"
    )
    assert (await client.get(file_url, headers=staff["manager"].headers)).status_code == 200


async def test_import_owned_file_cannot_be_attached_elsewhere(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    created = (await register(client, staff["manager"])).json()
    letter_id = uuid.UUID(await _letter(client, staff))
    with pytest.raises(EdsError) as caught:
        async with container.session_factory() as session, session.begin():
            await files_service.attach(session, [uuid.UUID(created["file"]["id"])], actor_id=5, letter_id=letter_id)
    assert caught.value.body.details == {
        "fields": [{"field": "file_ids", "message": f"{created['file']['id']}: not_attachable", "type": "value_error"}]
    }


async def _letter(client: httpx.AsyncClient, staff: dict[str, Person]) -> str:
    from tests.test_letters import NEW_LETTER

    response = await client.post("/api/v1/letters", json=NEW_LETTER, headers=staff["registrar"].headers)
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def test_one_owner_accepts_import_owner_and_still_rejects_two_owners(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    created = (await register(client, staff["manager"])).json()
    letter_id = await _letter(client, staff)
    async with container.session_factory() as session:
        owner = await session.scalar(select(StoredFile.import_id).where(StoredFile.id == created["file"]["id"]))
        assert str(owner) == created["import_id"]

    async def insert(session: AsyncSession, **owners: Any) -> None:
        session.add(StoredFile(id=uuid.uuid4(), created_by=5, created_at=app_clock.now(), **owners))
        await session.flush()

    async with container.session_factory() as session, session.begin():
        await insert(session, import_id=uuid.UUID(created["import_id"]))
    with pytest.raises(IntegrityError, match="one_owner"):
        async with container.session_factory() as session, session.begin():
            await insert(session, import_id=uuid.UUID(created["import_id"]), letter_id=uuid.UUID(letter_id))


async def test_parts_get_suffix_numbers_and_follow_a_renumbering(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    created = (await register(client, staff["manager"])).json()
    attachment = (await upload(client, staff["manager"], name="attachment.pdf")).json()
    async with container.session_factory() as session, session.begin():
        first = await service.add_part(session, uuid.UUID(created["import_id"]), uuid.UUID(created["file"]["id"]), 1)
        second = await service.add_part(session, uuid.UUID(created["import_id"]), uuid.UUID(attachment["id"]), 1)
        assert (first.position, second.position) == (1, 2)
    got = (await client.get(f"/api/v1/imports/{created['import_id']}", headers=staff["manager"].headers)).json()
    validate("Import", got)
    assert [p["number"] for p in got["parts"]] == [f"{created['number']}/1", f"{created['number']}/2"]
    assert ImportLinkIn(domain="eds", record_type="letter", record_id="1").count == 1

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
from app.models import Employee, Import, ImportLink, JournalEntry, StoredFile
from app.schemas.imports import ImportLinkIn
from app.services import files as files_service
from app.services import imports as service
from app.services.storage import TEST_STORAGE
from tests.conftest import BUS_SECRET_ERP_EDS, ERP_SERVICE_TOKEN, ERP_SERVICE_TOKEN_PREVIOUS
from tests.domain import Person, outbox, validate
from tests.helpers import example, seed_employee, signed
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
    async with container.session_factory() as session, session.begin():
        await service.add_link(session, uuid.UUID(created["import_id"]), ImportLinkIn(**link))

    async with container.session_factory() as session, session.begin():
        row = await service.renumber(session, uuid.UUID(created["import_id"]), "IMPORT-9")
        assert row.previous_number == created["number"]
        await service.renumber(session, row.id, "IMPORT-10")
        assert row.previous_number == created["number"], "в previous_number остаётся первый номер"

    got = (await client.get(f"/api/v1/imports/{created['import_id']}", headers=staff["manager"].headers)).json()
    validate("Import", got)
    assert (got["import_id"], got["number"], got["links"]) == (
        created["import_id"],
        "IMPORT-10",
        [{**link, "label": None, "parent_ref": None}],
    )
    found = await client.get("/api/v1/imports", params={"q": created["number"]}, headers=staff["manager"].headers)
    assert [i["import_id"] for i in found.json()["items"]] == [created["import_id"]], "прежний номер находится поиском"


async def test_link_repeat_updates_count_not_a_second_row(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    created = (await register(client, staff["manager"])).json()
    import_id = uuid.UUID(created["import_id"])
    link = ImportLinkIn(domain="erp", record_type="supplier_price", record_id="5")
    async with container.session_factory() as session, session.begin():
        await service.add_link(session, import_id, link)
        await service.add_link(session, import_id, ImportLinkIn(**{**link.model_dump(), "count": 3}))
    got = (await client.get(f"/api/v1/imports/{created['import_id']}", headers=staff["manager"].headers)).json()
    assert [(item["record_id"], item["count"]) for item in got["links"]] == [("5", 3)]
    async with container.session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(ImportLink)) == 1


async def test_links_have_no_public_write_path(client: httpx.AsyncClient, staff: dict[str, Person]) -> None:
    """ADR-0034 §4 п. 3: ссылки на созданное пишет EDS по `erp.import.applied`, а не сотрудник через публичный API."""
    created = (await register(client, staff["manager"])).json()
    url = f"/api/v1/imports/{created['import_id']}/links"
    link = {"domain": "erp", "record_type": "catalog_item", "record_id": "1"}
    for who in ("manager", "registrar"):
        assert (await client.post(url, json=link, headers=staff[who].headers)).status_code in (404, 405)
    got = (await client.get(f"/api/v1/imports/{created['import_id']}", headers=staff["manager"].headers)).json()
    assert got["links"] == []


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


async def test_author_cancels_own_import_and_only_while_nothing_is_created(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    headers = staff["manager"].headers
    used = (await register(client, staff["manager"], name="used.pdf")).json()
    async with container.session_factory() as session, session.begin():
        await service.add_link(
            session,
            uuid.UUID(used["import_id"]),
            ImportLinkIn(domain="erp", record_type="supplier_price", record_id="1"),
        )
    blocked = await client.patch(f"/api/v1/imports/{used['import_id']}", json={"state": "cancelled"}, headers=headers)
    assert blocked.status_code == 409 and blocked.json()["details"]["reason"] == "import_in_use"

    created = (await register(client, staff["manager"], PDF + b"3")).json()
    url = f"/api/v1/imports/{created['import_id']}"
    hint = await client.patch(url, json={"type_code": "price"}, headers=headers)
    validate("Import", hint.json())
    assert (hint.json()["type_code"], hint.json()["type_confirmed"], hint.json()["state"]) == (
        "price",
        False,
        "parsing",
    )
    cancelled = await client.patch(url, json={"state": "cancelled"}, headers=headers)
    assert (cancelled.status_code, cancelled.json()["state"]) == (200, "cancelled")
    closed = await client.patch(url, json={"type_code": "catalog"}, headers=headers)
    assert closed.status_code == 409 and closed.json()["details"]["reason"] == "invalid_state"


@pytest.mark.parametrize(
    "body",
    [
        {"state": "done"},
        {"state": "awaiting_review"},
        {"state": "unreadable", "unread_reason": "x"},
        {"state": "nonsense"},
        {"type_confirmed": True},
        {"unread_reason": "x"},
        {"links": []},
    ],
)
async def test_erp_owned_fields_have_no_public_write_path(
    client: httpx.AsyncClient, staff: dict[str, Person], body: dict[str, Any]
) -> None:
    """Состояния разбора, подтверждённый тип и причина «не прочитан» — только по событиям ERP: автору 422,
    импорт цел."""
    created = (await register(client, staff["manager"])).json()
    url = f"/api/v1/imports/{created['import_id']}"
    assert (await client.patch(url, json=body, headers=staff["manager"].headers)).status_code == 422
    got = (await client.get(url, headers=staff["manager"].headers)).json()
    assert (got["state"], got["type_confirmed"], got["unread_reason"]) == ("parsing", False, None)


@pytest.mark.parametrize("body", [{"state": None}, {"type_code": None}, {"state": None, "type_code": "price"}])
async def test_explicit_null_is_422_not_a_server_error(
    client: httpx.AsyncClient, staff: dict[str, Person], body: dict[str, Any]
) -> None:
    created = (await register(client, staff["manager"])).json()
    url = f"/api/v1/imports/{created['import_id']}"
    assert (await client.patch(url, json=body, headers=staff["manager"].headers)).status_code == 422
    assert (await client.get(url, headers=staff["manager"].headers)).json()["state"] == "parsing"


async def test_reader_of_the_archive_cannot_change_someone_elses_import(
    client: httpx.AsyncClient, staff: dict[str, Person]
) -> None:
    """Право читать архив (`letters.read`, `registry.read`) не даёт менять чужое: отмена и
    подсказка типа — 403, импорт цел."""
    created = (await register(client, staff["manager"])).json()
    url = f"/api/v1/imports/{created['import_id']}"
    for who in ("registrar", "director"):
        assert (await client.get(url, headers=staff[who].headers)).status_code == 200, "читать можно"
        for body in ({"state": "cancelled"}, {"type_code": "price"}):
            denied = await client.patch(url, json=body, headers=staff[who].headers)
            assert (denied.status_code, denied.json()["details"]["reason"]) == (403, "not_author"), (who, body)
    got = (await client.get(url, headers=staff["manager"].headers)).json()
    assert (got["state"], got["type_code"]) == ("parsing", None)
    assert (await client.patch(url, json={"state": "cancelled"}, headers=staff["manager"].headers)).status_code == 200


async def test_import_needs_the_import_capability_not_a_random_code(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    """«Импорт» (ADR-0033): `memos.create` и `files.upload` есть у многих, но регистрировать и
    вести импорт они не дают."""
    only_memos = Person(31, "Только Записки", ["memos.create", "files.upload", "letters.register"])
    await seed_employee(
        container,
        only_memos.id,
        full_name=only_memos.name,
        email="u31@example.com",
        permissions={"eds": only_memos.permissions},
    )
    assert (await register(client, only_memos)).status_code == 403
    created = (await register(client, staff["manager"])).json()
    url = f"/api/v1/imports/{created['import_id']}"
    assert (await client.get(url, headers=only_memos.headers)).status_code == 404, "чужое не видно и не раскрывается"
    cancel = await client.patch(url, json={"state": "cancelled"}, headers=only_memos.headers)
    assert cancel.status_code == 404, "чужой импорт без права читать не виден и не меняется"
    listed = await client.get("/api/v1/imports", headers=only_memos.headers)
    assert (listed.status_code, listed.json()["items"]) == (200, [])
    source = await client.get(f"{url}/source", headers=only_memos.headers)
    assert source.status_code == 404, "исходный файл чужого импорта не отдаётся"


async def test_author_without_any_import_right_sees_own_import_card_list_counts_and_source(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    """IMP-OWN: импорт, записанный на сотрудника, он видит сам — список, счётчики, карточку и исходный файл — без
    `imports.manage`, `letters.read` и `registry.read`; чужие импорты по-прежнему не видны, менять и отменять нельзя
    (мутация: `visible_to` без `is_author` — тест краснеет)."""
    author = Person(32, "Снабженец", [])
    await seed_employee(
        container, author.id, full_name=author.name, email="u32@example.com", permissions={"eds": author.permissions}
    )
    async with container.session_factory() as session, session.begin():
        row = await session.get(Employee, author.id)
        assert row is not None
        own, _ = await service.register(
            session,
            container.bus,
            container.storage,
            row,
            service.Source("price.pdf", "application/pdf", PDF),
            source_ref="legacy:price",
        )
    foreign = (await register(client, staff["manager"], PDF + b"x", name="other.pdf")).json()

    url = f"/api/v1/imports/{own.import_id}"
    card = await client.get(url, headers=author.headers)
    assert (card.status_code, card.json()["number"]) == (200, own.number)
    listed = await client.get("/api/v1/imports", headers=author.headers)
    assert [i["import_id"] for i in listed.json()["items"]] == [str(own.import_id)]
    assert (await client.get("/api/v1/imports/counts", headers=author.headers)).json()["all"] == 1
    source = await client.get(f"{url}/source", headers=author.headers)
    assert (source.status_code, source.content) == (200, PDF)
    assert "price.pdf" in source.headers["content-disposition"]

    assert (await client.get(f"/api/v1/imports/{foreign['import_id']}", headers=author.headers)).status_code == 404
    other = await client.get(f"/api/v1/imports/{foreign['import_id']}/source", headers=author.headers)
    assert other.status_code == 404
    assert own.file is not None
    general = await client.get(f"/api/v1/files/{own.file.id}", headers=author.headers)
    assert general.status_code == 403, "общий путь файлов по-прежнему требует прав"
    assert (await register(client, author)).status_code == 403, "возможность «Импорт» не выдана"
    hint = await client.patch(url, json={"type_code": "supplier_price"}, headers=author.headers)
    assert hint.status_code == 403, "подсказку типа правит держатель возможности «Импорт»"


async def test_reader_of_the_document_registry_does_not_get_the_whole_import_archive(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    """Право читать реестр документов есть почти у всех, а в исходных файлах импортов лежат цены поставщиков:
    архив целиком оно не открывает — такой сотрудник видит только свои импорты, чужой отвечает 404
    (мутация: `sees_all` снова принимает `registry.read` — тест краснеет)."""
    reader = Person(34, "Менеджер проектов", ["registry.read"])
    await seed_employee(
        container, reader.id, full_name=reader.name, email="u34@example.com", permissions={"eds": reader.permissions}
    )
    foreign = (await register(client, staff["manager"], PDF + b"y", name="partner-price.pdf")).json()

    listed = await client.get("/api/v1/imports", headers=reader.headers)
    assert (listed.status_code, listed.json()["items"]) == (200, [])
    assert (await client.get("/api/v1/imports/counts", headers=reader.headers)).json()["all"] == 0
    url = f"/api/v1/imports/{foreign['import_id']}"
    assert (await client.get(url, headers=reader.headers)).status_code == 404
    assert (await client.get(f"{url}/source", headers=reader.headers)).status_code == 404


async def test_author_without_import_right_registers_and_cancels_only_own_legacy_import(
    client: httpx.AsyncClient, container: Container
) -> None:
    """IMP-OWN: снабженец без `imports.manage` получает номер своего импорта прежнего входа («Загрузить прайс»,
    «Разобрать заявку»), видит его в архиве и может отменить; другой источник, подсказка типа и отмена не-прежнего входа
    закрыты (мутация: убрать `ensure_can_register` или проверку в `update` — тест краснеет)."""
    author = Person(33, "Снабженец", [])
    await seed_employee(
        container, author.id, full_name=author.name, email="u33@example.com", permissions={"eds": author.permissions}
    )
    legacy: Any = {"source_kind": "platform", "source_ref": "legacy:price"}
    created = await register(client, author, **legacy)
    assert created.status_code == 201, created.text
    body = created.json()
    validate("Import", body)
    assert (body["number"], body["author"]["ref"], body["source_ref"]) == (_number(), 33, "legacy:price")
    listed = await client.get("/api/v1/imports", headers=author.headers)
    assert [i["import_id"] for i in listed.json()["items"]] == [body["import_id"]]

    assert (await register(client, author, b"2", source_kind="platform", source_ref="legacy:other")).status_code == 403
    assert (await register(client, author, b"3", source_kind="cabinet", source_ref="legacy:price")).status_code == 403
    named = await register(
        client, author, PDF + b"6", source_kind="platform", source_ref="legacy:request:RQ-2026/097_a.1"
    )
    assert named.status_code == 201, named.text
    assert named.json()["source_ref"] == "legacy:request:RQ-2026/097_a.1"
    for bad in (
        "legacy:request:",
        f"legacy:request:{'A' * 41}",
        "legacy:request:A B",
        "legacy:request:../x",
        "legacy:request:.x",
        "legacy:request:a/../b",
    ):
        refused = await register(client, author, b"7", source_kind="platform", source_ref=bad)
        assert refused.status_code == 403, bad
    ok_max = await register(client, author, PDF + b"8", source_kind="platform", source_ref=f"legacy:request:{'A' * 40}")
    assert ok_max.status_code == 201
    assert (await register(client, author, b"4", type_hint="supplier_price", **legacy)).status_code == 403
    assert (await register(client, author, b"5")).status_code == 403

    url = f"/api/v1/imports/{body['import_id']}"
    assert (await client.patch(url, json={"type_code": "supplier_price"}, headers=author.headers)).status_code == 403
    cancelled = await client.patch(url, json={"state": "cancelled"}, headers=author.headers)
    assert (cancelled.status_code, cancelled.json()["state"]) == (200, "cancelled")


async def test_author_without_import_right_registers_a_section_type_and_cancels_only_own(
    client: httpx.AsyncClient, container: Container
) -> None:
    """Регистрация «по разделу»: ключ `section:<тип>` с тем же типом принимается без возможности «Импорт»; другой тип,
    чужой ключ и источник не платформы закрыты; свой импорт виден в архиве и отменяется (мутация: убрать ветку
    `SECTION_TYPES` в `ensure_can_register` — тест краснеет)."""
    author = Person(34, "Закупщик", [])
    await seed_employee(
        container, author.id, full_name=author.name, email="u34@example.com", permissions={"eds": author.permissions}
    )
    ok: Any = {"source_kind": "platform", "source_ref": "section:price_list", "type_hint": "price_list"}
    created = await register(client, author, **ok)
    assert created.status_code == 201, created.text
    body = created.json()
    assert (body["author"]["ref"], body["source_ref"]) == (34, "section:price_list")
    listed = await client.get("/api/v1/imports", headers=author.headers)
    assert [i["import_id"] for i in listed.json()["items"]] == [body["import_id"]]

    wrong = [
        dict(ok, type_hint="letter_in"),
        dict(ok, source_ref="section:letter_in", type_hint="letter_in"),
        dict(ok, source_ref="section:request"),
        dict(ok, source_kind="cabinet"),
    ]
    for index, params in enumerate(wrong):
        assert (await register(client, author, bytes([50 + index]), **params)).status_code == 403
    url = f"/api/v1/imports/{body['import_id']}"
    assert (await client.patch(url, json={"type_code": "request"}, headers=author.headers)).status_code == 403
    cancelled = await client.patch(url, json={"state": "cancelled"}, headers=author.headers)
    assert (cancelled.status_code, cancelled.json()["state"]) == (200, "cancelled")


async def test_archive_filters_search_paging_and_visibility(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    mine = (await register(client, staff["admin"], name="admin-file.pdf", type_hint="price")).json()
    a = (await register(client, staff["manager"], name="Каталог.pdf", source_kind="mail", source_ref="m")).json()
    b = (await register(client, staff["manager"], PDF + b"2", name="other.pdf")).json()
    async with container.session_factory() as session, session.begin():
        (await service.load(session, uuid.UUID(b["import_id"]))).state = "awaiting_review"

    async def ids(who: str, **params: Any) -> list[str]:
        response = await client.get("/api/v1/imports", params=params, headers=staff[who].headers)
        assert response.status_code == 200, response.text
        validate("ImportPage", response.json())
        return [i["import_id"] for i in response.json()["items"]]

    async with container.session_factory() as session, session.begin():
        link = ImportLinkIn(domain="erp", record_type="request", record_id="7", count=9)
        await service.add_link(session, uuid.UUID(b["import_id"]), link)
    listed = (await client.get("/api/v1/imports", headers=staff["manager"].headers)).json()["items"]
    assert [i["links"] for i in listed] == [
        [{"domain": "erp", "record_type": "request", "record_id": "7", "count": 9, "label": None, "parent_ref": None}],
        [],
        [],
    ], "ссылки на созданное — в строках архива (колонка «Создано»)"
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
    assert (await client.get(own_only, headers=staff["nobody"].headers)).status_code == 404
    file_url = f"/api/v1/files/{a['file']['id']}"
    assert (await client.get(file_url, headers=staff["admin"].headers)).status_code == 404, (
        "файл импорта — по правилам импорта"
    )
    assert (await client.get(file_url, headers=staff["manager"].headers)).status_code == 200


async def test_counts_follow_the_archive_visibility_and_the_views(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    mine = (await register(client, staff["admin"], name="admin-file.pdf")).json()
    a = (await register(client, staff["manager"], name="a.pdf", source_kind="cabinet", source_ref="c")).json()
    b = (await register(client, staff["manager"], PDF + b"2", name="b.pdf")).json()
    c = (await register(client, staff["manager"], PDF + b"3", name="c.pdf")).json()
    states = {a["import_id"]: "awaiting_decision", b["import_id"]: "awaiting_review", c["import_id"]: "unreadable"}
    states[mine["import_id"]] = "awaiting_review"  # another author's: waiting for the manager, not «mine»
    async with container.session_factory() as session, session.begin():
        for import_id, state in states.items():
            (await service.load(session, uuid.UUID(import_id))).state = state

    async def counts(who: str) -> dict[str, int]:
        response = await client.get("/api/v1/imports/counts", headers=staff[who].headers)
        assert response.status_code == 200, response.text
        body: dict[str, int] = response.json()
        validate("ImportCounts", body)
        return body

    assert await counts("manager") == {"all": 4, "waiting": 3, "mine": 3, "mine_waiting": 2, "partners": 1, "unread": 1}
    assert await counts("admin") == {
        "all": 1,
        "waiting": 1,
        "mine": 1,
        "mine_waiting": 1,
        "partners": 0,
        "unread": 0,
    }, "без права читать реестр — только свои"
    assert mine["state"] == "parsing"
    assert await counts("nobody") == {
        "all": 0,
        "waiting": 0,
        "mine": 0,
        "mine_waiting": 0,
        "partners": 0,
        "unread": 0,
    }, "чужое не считается"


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


# ─── ИМП-1б: сервисное чтение файла и итог разбора из ERP ────────────────────────────────────────────────────────────


def _erp(token: str = ERP_SERVICE_TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_erp_reads_the_file_of_a_registered_import_only_with_its_token(
    client: httpx.AsyncClient, staff: dict[str, Person]
) -> None:
    created = (await register(client, staff["manager"])).json()
    path = f"/api/v1/service/imports/{created['import_id']}/file"
    for token in (ERP_SERVICE_TOKEN, ERP_SERVICE_TOKEN_PREVIOUS):
        got = await client.get(path, headers=_erp(token))
        assert got.status_code == 200 and got.content == PDF
        assert got.headers["etag"] == f'"{hashlib.sha256(PDF).hexdigest()}"'
        assert "price.pdf" in got.headers["content-disposition"]
    assert (await client.get(path)).status_code == 401
    assert (await client.get(path, headers=_erp("not-the-erp-token"))).status_code == 401
    # токен сотрудника — не сервисный
    assert (await client.get(path, headers=staff["manager"].headers)).status_code == 401


async def test_erp_import_path_does_not_serve_files_of_other_owners(
    client: httpx.AsyncClient, staff: dict[str, Person]
) -> None:
    """Объём токена — только файл импорта: id письма, файла письма и несуществующий импорт — 404; файл импорта
    по старому пути файлов письма по заявке по-прежнему не отдаётся."""
    created = (await register(client, staff["manager"])).json()
    letter_id = await _letter(client, staff)
    letter_file = (await upload(client, staff["registrar"], name="letter.pdf")).json()
    for foreign in (letter_id, letter_file["id"], str(uuid.uuid4())):
        got = await client.get(f"/api/v1/service/imports/{foreign}/file", headers=_erp())
        assert got.status_code == 404, foreign
    old = await client.get(f"/api/v1/service/files/{created['file']['id']}", params={"created_by": 5}, headers=_erp())
    assert old.status_code == 404


async def _deliver_parsed(
    client: httpx.AsyncClient, container: Container, import_id: str, **fields: Any
) -> dict[str, Any]:
    envelope = example("erp/import.parsed.v1")
    envelope["data"].update(import_id=import_id, **fields)
    headers, body = signed(envelope, publisher="erp", secret=BUS_SECRET_ERP_EDS)
    response = await client.post("/bus/v1/events", headers=headers, content=body)
    assert response.status_code == 200, response.text
    await container.bus.process_inbox(envelope["id"])
    return envelope


async def _read(client: httpx.AsyncClient, who: Person, import_id: str) -> dict[str, Any]:
    body: dict[str, Any] = (await client.get(f"/api/v1/imports/{import_id}", headers=who.headers)).json()
    return body


async def test_parsed_event_moves_the_import_to_review_with_a_proposed_type_and_is_replay_safe(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    created = (await register(client, staff["manager"])).json()
    import_id = created["import_id"]
    envelope = await _deliver_parsed(client, container, import_id, proposed_type_code="price_list")
    got = await _read(client, staff["manager"], import_id)
    validate("Import", got)
    assert (got["state"], got["type_code"], got["type_confirmed"], got["unread_reason"]) == (
        "awaiting_review",
        "price_list",
        False,
        None,
    )
    # повтор того же события (то же id) и повтор с новым id — то же состояние, второй записи нет
    headers, body = signed(envelope, publisher="erp", secret=BUS_SECRET_ERP_EDS)
    assert (await client.post("/bus/v1/events", headers=headers, content=body)).status_code == 200
    await _deliver_parsed(client, container, import_id, proposed_type_code="price_list")
    again = await _read(client, staff["manager"], import_id)
    assert (again["state"], again["type_code"], again["number"]) == ("awaiting_review", "price_list", created["number"])


async def test_legacy_entry_import_stays_awaiting_review_after_parse_and_can_be_cancelled(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    """ИМП-1б-2: прежний вход после разбора — «Ждёт проверки»; «Завершён» ставит только применение."""
    legacy = (await register(client, staff["manager"], name="p.pdf", source_ref="legacy:price")).json()
    await _deliver_parsed(client, container, legacy["import_id"], author_ref=staff["manager"].id)
    got = await _read(client, staff["manager"], legacy["import_id"])
    assert (got["state"], got["links"]) == ("awaiting_review", [])
    cancel = await client.patch(
        f"/api/v1/imports/{legacy['import_id']}", headers=staff["manager"].headers, json={"state": "cancelled"}
    )
    assert cancel.status_code == 200, "ничего не создано — отмена открыта"


async def test_legacy_entry_failed_parse_is_unreadable_with_the_reason(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    legacy = (await register(client, staff["manager"], name="p.pdf", source_ref="legacy:request")).json()
    await _deliver_parsed(
        client,
        container,
        legacy["import_id"],
        author_ref=staff["manager"].id,
        state="unreadable",
        reason="name_column_not_found",
    )
    got = await _read(client, staff["manager"], legacy["import_id"])
    assert (got["state"], got["unread_reason"]) == ("unreadable", "name_column_not_found")


async def test_legacy_entry_parse_result_from_another_author_or_without_one_is_ignored(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    """Итог чтения прежнего входа принимается только от автора: чужой `import_id` в запросе к ERP не страшен."""
    legacy = (await register(client, staff["manager"], name="p.pdf", source_ref="legacy:price")).json()
    for author in (staff["registrar"].id, None):
        await _deliver_parsed(
            client, container, legacy["import_id"], author_ref=author, state="unreadable", reason="read_failed"
        )
        got = await _read(client, staff["manager"], legacy["import_id"])
        assert (got["state"], got["unread_reason"]) == ("parsing", None), author


async def test_parse_result_with_an_author_is_ignored_for_a_non_legacy_import(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    """Подмена через `import_id` в запросе к ERP: итог с автором чужому импорту (не прежнего входа) не применяется;
    собственный разбор ERP (автор `null`) проходит."""
    created = (await register(client, staff["manager"], name="p.pdf", source_ref="mail-17")).json()
    import_id = created["import_id"]
    await _deliver_parsed(client, container, import_id, author_ref=None, proposed_type_code="price_list")
    assert (await _read(client, staff["manager"], import_id))["state"] == "awaiting_review"
    for author in (staff["registrar"].id, staff["manager"].id):
        await _deliver_parsed(
            client, container, import_id, author_ref=author, state="unreadable", reason="name_column_not_found"
        )
        got = await _read(client, staff["manager"], import_id)
        assert (got["state"], got["unread_reason"]) == ("awaiting_review", None), author


async def _deliver_applied(
    client: httpx.AsyncClient, container: Container, import_id: str, *, new_id: bool = True, **fields: Any
) -> dict[str, Any]:
    envelope = example("erp/import.applied.v1")
    envelope["data"].update(import_id=import_id, **fields)
    if new_id:
        envelope["id"] = str(uuid.uuid4())
    headers, body = signed(envelope, publisher="erp", secret=BUS_SECRET_ERP_EDS)
    response = await client.post("/bus/v1/events", headers=headers, content=body)
    assert response.status_code == 200, response.text
    assert await container.bus.process_inbox(envelope["id"]) == "processed", "приёмник отработал без ошибки"
    return envelope


async def _link_rows(container: Container, import_id: str) -> list[tuple[str, str, int, str | None, str | None]]:
    async with container.session_factory() as session:
        rows = await session.execute(
            select(
                ImportLink.record_type, ImportLink.record_id, ImportLink.count, ImportLink.label, ImportLink.parent_ref
            )
            .where(ImportLink.import_id == uuid.UUID(import_id))
            .order_by(ImportLink.record_type, ImportLink.record_id)
        )
        return [tuple(r) for r in rows]  # type: ignore[misc]


async def _journal_rows(container: Container) -> list[JournalEntry]:
    async with container.session_factory() as session:
        rows = await session.execute(
            select(JournalEntry).where(JournalEntry.action == "import.created_cancelled").order_by(JournalEntry.id)
        )
        return list(rows.scalars())


async def test_applied_event_stores_links_confirms_the_type_and_closes_the_import(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    created = (await register(client, staff["manager"], name="p.pdf", source_ref="legacy:price")).json()
    import_id = created["import_id"]
    await _deliver_parsed(client, container, import_id, author_ref=staff["manager"].id)
    await _deliver_applied(client, container, import_id, author_ref=staff["manager"].id)
    got = await _read(client, staff["manager"], import_id)
    validate("Import", got)
    assert (got["state"], got["type_code"], got["type_confirmed"]) == ("done", "price_list", True)
    assert [(x["record_type"], x["record_id"], x["count"], x["label"], x["parent_ref"]) for x in got["links"]] == [
        ("catalog_item", "4821", 1, "Реле промежуточное, S-9", None),
        ("supplier_price", "9054", 1, "Реле промежуточное, S-9", "4821"),
    ]
    cancel = await client.patch(
        f"/api/v1/imports/{import_id}", headers=staff["manager"].headers, json={"state": "cancelled"}
    )
    assert cancel.status_code == 409, "применённый импорт закрыт, отмены нет"
    # поздний итог чтения не возвращает «Ждёт проверки»
    await _deliver_parsed(client, container, import_id, author_ref=staff["manager"].id)
    assert (await _read(client, staff["manager"], import_id))["state"] == "done"


async def test_applied_event_closes_a_mail_import_with_links(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    created = (
        await register(client, staff["manager"], name="letter.eml", source_kind="mail", source_ref="mail-7")
    ).json()
    import_id = created["import_id"]
    await _deliver_applied(client, container, import_id, author_ref=staff["manager"].id)
    got = await _read(client, staff["manager"], import_id)
    validate("Import", got)
    assert (got["source_kind"], got["state"]) == ("mail", "done")
    assert [x["record_type"] for x in got["links"]] == ["catalog_item", "supplier_price"]


async def test_applied_event_replay_and_reapply_make_no_second_links(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    created = (await register(client, staff["manager"], name="p.pdf", source_ref="legacy:price")).json()
    import_id = created["import_id"]
    me = staff["manager"].id
    envelope = await _deliver_applied(client, container, import_id, author_ref=me)
    before = await _link_rows(container, import_id)
    assert len(before) == 2
    headers, body = signed(envelope, publisher="erp", secret=BUS_SECRET_ERP_EDS)
    assert (await client.post("/bus/v1/events", headers=headers, content=body)).status_code == 200  # то же событие
    await _deliver_applied(
        client, container, import_id, author_ref=me
    )  # новое событие (второе применение того же файла)
    assert await _link_rows(container, import_id) == before


async def test_applied_event_truncated_list_keeps_the_full_count_as_one_rest_row(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    created = (await register(client, staff["manager"], name="p.pdf", source_ref="legacy:price")).json()
    import_id = created["import_id"]
    data = example("erp/import.applied.v1")["data"]
    await _deliver_applied(
        client,
        container,
        import_id,
        author_ref=staff["manager"].id,
        totals=[
            {"kind": "catalog_item", "created": 250, "updated": 0},
            {"kind": "supplier_price", "created": 200, "updated": 51},
        ],
        records=data["records"],
    )
    rows = await _link_rows(container, import_id)
    assert ("catalog_item", "rest", 249, None, None) in rows
    assert ("supplier_price", "rest", 250, None, None) in rows
    assert len(rows) == 4


async def test_applied_event_for_an_unknown_import_is_skipped(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    unknown = str(uuid.uuid4())
    await _deliver_applied(client, container, unknown, author_ref=staff["manager"].id)
    assert await _link_rows(container, unknown) == []


async def test_applied_event_is_applied_only_to_an_open_import_of_the_same_author(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    """Защита от подмены `import_id`: сотрудник мог отправить в ERP чужой номер. Чужой, отменённый, ждущий решения
    Кабинета импорт и итог без автора ссылок и «Завершён» не получают."""
    me, other = staff["manager"], staff["registrar"]
    foreign = (await register(client, other, name="p.pdf", source_ref="legacy:price")).json()["import_id"]
    plain = (await register(client, other, name="p.pdf", source_ref="mail-17")).json()["import_id"]
    cancelled = (await register(client, me, name="p.pdf", source_ref="legacy:price")).json()["import_id"]
    assert (
        await client.patch(f"/api/v1/imports/{cancelled}", headers=me.headers, json={"state": "cancelled"})
    ).status_code == 200
    waiting = (await register(client, me, name="p.pdf", source_ref="legacy:price")).json()["import_id"]
    async with container.session_factory() as session, session.begin():
        (await service.load(session, uuid.UUID(waiting))).state = "awaiting_decision"
    mine = (await register(client, me, name="p.pdf", source_ref="legacy:price")).json()["import_id"]
    before = {i: (await _read(client, who, i))["state"] for i, who in ((foreign, other), (plain, other))}

    for import_id in (foreign, plain, cancelled, waiting):
        await _deliver_applied(client, container, import_id, author_ref=me.id)
        assert await _link_rows(container, import_id) == [], import_id
    await _deliver_applied(client, container, mine, author_ref=None)
    assert await _link_rows(container, mine) == []

    assert (await _read(client, other, foreign))["state"] == before[foreign]
    assert (await _read(client, other, plain))["state"] == before[plain]
    assert (await _read(client, me, cancelled))["state"] == "cancelled"
    assert (await _read(client, me, waiting))["state"] == "awaiting_decision"
    got = await _read(client, me, mine)
    assert (got["state"], got["type_confirmed"], got["links"]) == ("parsing", False, [])
    await _deliver_applied(client, container, mine, author_ref=me.id)
    assert (await _read(client, me, mine))["state"] == "done"


async def _deliver_cancelled(
    client: httpx.AsyncClient, container: Container, import_id: str, *, new_id: bool = True, **fields: Any
) -> dict[str, Any]:
    envelope = example("erp/import.cancelled.v1")
    envelope["data"].update(import_id=import_id, **fields)
    if new_id:
        envelope["id"] = str(uuid.uuid4())
    headers, body = signed(envelope, publisher="erp", secret=BUS_SECRET_ERP_EDS)
    response = await client.post("/bus/v1/events", headers=headers, content=body)
    assert response.status_code == 200, response.text
    assert await container.bus.process_inbox(envelope["id"]) == "processed", "приёмник отработал без ошибки"
    return envelope


async def test_cancelled_event_closes_a_done_import_and_removes_only_the_links_to_deleted_records(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    """Отмена в ERP: «Отменён», ссылки на удалённое сняты, на живую карточку остаются; в журнале — кто и когда."""
    # повтор события ничего не меняет и журнал не дополняет
    me = staff["manager"]
    import_id = (await register(client, me, name="p.pdf", source_ref="legacy:price")).json()["import_id"]
    live = {"kind": "catalog_item", "id": "777", "label": "Живая карточка", "parent_ref": None, "action": "updated"}
    records = example("erp/import.applied.v1")["data"]["records"] + [live]
    await _deliver_applied(client, container, import_id, author_ref=me.id, records=records)
    assert (await _read(client, me, import_id))["state"] == "done"

    envelope = await _deliver_cancelled(
        client, container, import_id, author_ref=me.id, cancelled_by=me.id, cancelled_at="2026-12-02T10:05:31Z"
    )

    got = await _read(client, me, import_id)
    validate("Import", got)
    assert got["state"] == "cancelled"
    assert [(r[0], r[1]) for r in await _link_rows(container, import_id)] == [("catalog_item", "777")]
    entries = await _journal_rows(container)
    assert [(e.action, e.by_crm_user_id, e.at.isoformat()) for e in entries] == [
        ("import.created_cancelled", me.id, "2026-12-02T10:05:31+00:00")
    ]
    headers, body = signed(envelope, publisher="erp", secret=BUS_SECRET_ERP_EDS)
    assert (await client.post("/bus/v1/events", headers=headers, content=body)).status_code == 200  # то же событие
    await _deliver_cancelled(client, container, import_id, author_ref=me.id, cancelled_by=me.id)  # новое событие
    assert (await _read(client, me, import_id))["state"] == "cancelled"
    assert len(await _journal_rows(container)) == 1
    assert [(r[0], r[1]) for r in await _link_rows(container, import_id)] == [("catalog_item", "777")]


async def test_cancelled_event_shrinks_the_rest_line_for_deleted_records_without_their_own_link(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    """Итог применения усечён: часть записей — строка «ещё N»; удалённые из неё уменьшают N."""
    me = staff["manager"]
    import_id = (await register(client, me, name="p.pdf", source_ref="legacy:price")).json()["import_id"]
    item = {"kind": "catalog_item", "id": "1", "label": "Карточка", "parent_ref": None, "action": "created"}
    await _deliver_applied(
        client,
        container,
        import_id,
        author_ref=me.id,
        records=[item],
        totals=[{"kind": "catalog_item", "created": 4, "updated": 1}],
    )
    assert [(r[1], r[2]) for r in await _link_rows(container, import_id)] == [("1", 1), ("rest", 4)]

    removed = [{"kind": "catalog_item", "id": str(n)} for n in (1, 2, 3, 4)]
    await _deliver_cancelled(client, container, import_id, author_ref=me.id, removed_records=removed)

    assert [(r[1], r[2]) for r in await _link_rows(container, import_id)] == [("rest", 1)]


async def test_cancelled_event_closes_an_import_waiting_for_review(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    me = staff["manager"]
    import_id = (await register(client, me, name="p.pdf", source_ref="legacy:price")).json()["import_id"]
    await _deliver_parsed(client, container, import_id, author_ref=me.id)
    assert (await _read(client, me, import_id))["state"] == "awaiting_review"
    await _deliver_cancelled(client, container, import_id, author_ref=me.id)
    assert (await _read(client, me, import_id))["state"] == "cancelled"


async def test_cancelled_event_is_applied_only_to_the_import_of_its_author(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    """Подмена `import_id` или автора: чужой импорт, итог без автора и неизвестный импорт не отменяются."""
    me, other = staff["manager"], staff["registrar"]
    mine = (await register(client, me, name="p.pdf", source_ref="legacy:price")).json()["import_id"]
    await _deliver_applied(client, container, mine, author_ref=me.id)
    links = await _link_rows(container, mine)
    assert links

    await _deliver_cancelled(client, container, mine, author_ref=other.id)
    await _deliver_cancelled(client, container, mine, author_ref=None)
    await _deliver_cancelled(client, container, str(uuid.uuid4()), author_ref=me.id)

    assert (await _read(client, me, mine))["state"] == "done"
    assert await _link_rows(container, mine) == links


async def test_parsed_event_unreadable_keeps_reason_and_never_confirms_or_overwrites_a_confirmed_type(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    created = (await register(client, staff["manager"], type_hint="supplier_price")).json()
    import_id = created["import_id"]
    await _deliver_parsed(
        client, container, import_id, state="unreadable", proposed_type_code=None, reason="file_empty"
    )
    got = await _read(client, staff["manager"], import_id)
    assert (got["state"], got["unread_reason"], got["type_code"]) == ("unreadable", "file_empty", "supplier_price")

    async with container.session_factory() as session, session.begin():
        row = await service.load(session, uuid.UUID(import_id))
        row.type_confirmed, row.type_code = True, "catalog"
    await _deliver_parsed(client, container, import_id, proposed_type_code="price_list")
    got = await _read(client, staff["manager"], import_id)
    assert (got["state"], got["type_code"], got["type_confirmed"]) == ("awaiting_review", "catalog", True)


async def test_parsed_event_unknown_type_drops_an_unconfirmed_hint(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    created = (await register(client, staff["manager"], type_hint="price_list")).json()
    import_id = created["import_id"]
    await _deliver_parsed(client, container, import_id, proposed_type_code=None, reason="type_unknown")
    got = await _read(client, staff["manager"], import_id)
    assert (got["state"], got["type_code"]) == ("awaiting_review", None)


async def test_parsed_event_does_not_reopen_a_cancelled_import_and_unknown_id_is_skipped(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    created = (await register(client, staff["manager"])).json()
    cancelled = await client.patch(
        f"/api/v1/imports/{created['import_id']}", json={"state": "cancelled"}, headers=staff["manager"].headers
    )
    assert cancelled.status_code == 200, cancelled.text
    await _deliver_parsed(client, container, created["import_id"], proposed_type_code="price_list")
    assert (await _read(client, staff["manager"], created["import_id"]))["state"] == "cancelled"
    await _deliver_parsed(client, container, str(uuid.uuid4()))  # неизвестный импорт — без ошибки и без записи


# --- Без тупика: выбрать тип одним нажатием и прочитать заново (IMP-DEADEND) ---


async def _stuck_unknown_type(client: httpx.AsyncClient, container: Container, who: Person) -> str:
    """Импорт, у которого ERP не определила тип: «Не прочитан» с причиной `type_unknown`."""
    import_id: str = (await register(client, who)).json()["import_id"]
    await _deliver_parsed(
        client, container, import_id, state="unreadable", proposed_type_code=None, reason="type_unknown"
    )
    return import_id


async def test_unknown_type_import_is_unreadable_with_the_reason_and_one_click_returns_it_to_parsing(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    who = staff["manager"]
    import_id = await _stuck_unknown_type(client, container, who)
    stuck = await _read(client, who, import_id)
    assert (stuck["state"], stuck["unread_reason"], stuck["type_code"]) == ("unreadable", "type_unknown", None)

    chosen = await client.post(
        f"/api/v1/imports/{import_id}/reread", json={"type_code": "price_list"}, headers=who.headers
    )
    assert chosen.status_code == 200, chosen.text
    validate("Import", chosen.json())
    assert (chosen.json()["state"], chosen.json()["unread_reason"], chosen.json()["type_code"]) == (
        "parsing",
        None,
        "price_list",
    )
    assert chosen.json()["type_confirmed"] is False  # подтверждает только применение
    sent = [e for e in await outbox(container, "import.reread_requested") if e["subject"] == import_id]
    assert [e["data"] for e in sent] == [{"import_id": import_id, "type_code": "price_list"}]

    # ERP прочитала заново — итог применяется как обычно
    await _deliver_parsed(
        client, container, import_id, state="awaiting_review", proposed_type_code="price_list", reason=None
    )
    assert (await _read(client, who, import_id))["state"] == "awaiting_review"


async def test_a_read_import_is_not_reread_with_the_same_type_but_can_switch_type(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    """Повтор того же чтения — второй платный вызов модели с тем же итогом. Мутация: убрать проверку `already_read` в
    `services.imports.reread` — тест краснеет (второе нажатие снова ставит чтение)."""
    who = staff["manager"]
    import_id = await _stuck_unknown_type(client, container, who)
    url = f"/api/v1/imports/{import_id}/reread"
    assert (await client.post(url, json={"type_code": "price_list"}, headers=who.headers)).status_code == 200
    await _deliver_parsed(
        client, container, import_id, state="awaiting_review", proposed_type_code="price_list", reason=None
    )

    async def count() -> int:
        return len([e for e in await outbox(container, "import.reread_requested") if e["subject"] == import_id])

    before = await count()
    for body in ({}, {"type_code": "price_list"}):
        refused = await client.post(url, json=body, headers=who.headers)
        assert refused.status_code == 409, refused.text
        assert refused.json()["details"]["reason"] == "already_read"
    assert await count() == before, "событий чтения не прибавилось"

    switched = await client.post(url, json={"type_code": "request"}, headers=who.headers)
    assert (switched.status_code, switched.json()["state"], switched.json()["type_code"]) == (200, "parsing", "request")
    assert await count() == before + 1


async def test_reread_twice_while_parsing_is_one_event_and_a_stale_parsing_can_be_restarted(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    who = staff["manager"]
    import_id = await _stuck_unknown_type(client, container, who)
    url = f"/api/v1/imports/{import_id}/reread"
    for _ in range(2):
        assert (await client.post(url, json={"type_code": "request"}, headers=who.headers)).status_code == 200
    assert len([e for e in await outbox(container, "import.reread_requested") if e["subject"] == import_id]) == 1
    # другой выбор над читающимся импортом — новое чтение
    assert (await client.post(url, json={"type_code": "price_list"}, headers=who.headers)).status_code == 200
    assert len([e for e in await outbox(container, "import.reread_requested") if e["subject"] == import_id]) == 2
    # чтение, которое ERP не завершила, можно запустить снова
    async with container.session_factory() as session, session.begin():
        await session.execute(
            text("UPDATE imports SET updated_at = updated_at - interval '1 hour' WHERE id = :id"), {"id": import_id}
        )
    assert (await client.post(url, json={}, headers=who.headers)).status_code == 200
    assert len([e for e in await outbox(container, "import.reread_requested") if e["subject"] == import_id]) == 3


async def test_reread_is_only_for_the_author_of_an_open_registry_import_without_created_records(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    who = staff["manager"]
    import_id = await _stuck_unknown_type(client, container, who)
    url = f"/api/v1/imports/{import_id}/reread"
    assert (await client.post(url, json={"type_code": None}, headers=who.headers)).status_code == 422
    assert (await client.post(url, json={"type_code": "Bad Code"}, headers=who.headers)).status_code == 422
    assert (
        await client.post(f"/api/v1/imports/{uuid.uuid4()}/reread", json={}, headers=who.headers)
    ).status_code == 404

    # чужой импорт: читающий архив видит, но заново читать не может
    denied = await client.post(url, json={}, headers=staff["registrar"].headers)
    assert (denied.status_code, denied.json()["details"]["reason"]) == (403, "not_author")

    # прежний вход, закрытый и уже давший записи импорт заново не читаются
    legacy = (await register(client, who, PDF + b"L", source_kind="platform", source_ref="legacy:price")).json()[
        "import_id"
    ]
    refused = await client.post(f"/api/v1/imports/{legacy}/reread", json={}, headers=who.headers)
    assert (refused.status_code, refused.json()["details"]["reason"]) == (409, "invalid_state")
    async with container.session_factory() as session, session.begin():
        await service.add_link(
            session, uuid.UUID(import_id), ImportLinkIn(domain="erp", record_type="supplier_price", record_id="1")
        )
    used = await client.post(url, json={}, headers=who.headers)
    assert (used.status_code, used.json()["details"]["reason"]) == (409, "import_in_use")
    cancelled = (await register(client, who, PDF + b"C")).json()["import_id"]
    await client.patch(f"/api/v1/imports/{cancelled}", json={"state": "cancelled"}, headers=who.headers)
    closed = await client.post(f"/api/v1/imports/{cancelled}/reread", json={}, headers=who.headers)
    assert (closed.status_code, closed.json()["details"]["reason"]) == (409, "invalid_state")


async def test_applied_event_closes_a_window_import_for_its_author_and_not_for_anyone_else(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    """Окно проверки (не прежний вход): итог от автора импорта даёт ссылки «Создано» и «Завершён» — так ERP называет
    автора и тогда, когда прайс применил другой сотрудник со снабжением; чужой автор в событии ничего не меняет."""
    me, other = staff["manager"], staff["registrar"]
    for source_ref in ("window", "mail-17"):
        import_id = (await register(client, me, name="p.pdf", source_ref=source_ref)).json()["import_id"]
        await _deliver_parsed(client, container, import_id, author_ref=None, proposed_type_code="price_list")
        await _deliver_applied(client, container, import_id, author_ref=other.id)
        assert await _link_rows(container, import_id) == []
        assert (await _read(client, me, import_id))["state"] == "awaiting_review"
        await _deliver_applied(client, container, import_id, author_ref=me.id)
        got = await _read(client, me, import_id)
        assert (got["state"], got["type_confirmed"], len(got["links"])) == ("done", True, 2), source_ref

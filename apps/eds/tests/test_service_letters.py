"""Сервисная выдача PDF отправленного исходящего письма для кабинета через ERP (ADR-0026, pg).

Только по сервисному токену ERP (оба токена ротации), только `letter_out` с номером ИСХ и итоговым PDF; черновик,
проект PDF, служебная записка и чужой токен — 401 или 404 без подробностей.
"""

import httpx
import pytest

from app.container import Container
from app.models import Document
from tests.conftest import ACCESS_SECRET, ERP_SERVICE_TOKEN, ERP_SERVICE_TOKEN_PREVIOUS
from tests.domain import Person
from tests.signing import sign_out
from tests.test_api_auth import assert_error
from tests.test_letterhead_letters import PDF, StubRenderer, deliver_letterhead, letter_json, run

pytestmark = pytest.mark.pg


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_erp_reads_only_the_final_pdf_of_a_sent_letter(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container, deferred: list[str]
) -> None:
    registrar = staff["registrar"]
    await deliver_letterhead(client, container)
    doc = (await client.post("/api/v1/documents", json=letter_json(), headers=registrar.headers)).json()
    path = f"/api/v1/service/letters/{doc['id']}/pdf"

    # Черновик: даже с готовым проектом PDF — не отдаётся.
    await client.post(f"/api/v1/documents/{doc['id']}/pdf", headers=registrar.headers)
    assert await run(container, StubRenderer(), deferred[-1]) == "ready"
    assert_error(await client.get(path, headers=bearer(ERP_SERVICE_TOKEN)), 404, "NOT_FOUND")

    sent = await sign_out(client, staff, doc["id"])
    assert sent.status_code == 200 and sent.json()["status"] == "sent", sent.text
    # Номер выдан, итоговый PDF ещё готовится — 409: файл будет, повторить позже.
    assert_error(await client.get(path, headers=bearer(ERP_SERVICE_TOKEN)), 409, "CONFLICT")
    assert await run(container, StubRenderer(), deferred[-1]) == "ready"

    for token in (ERP_SERVICE_TOKEN, ERP_SERVICE_TOKEN_PREVIOUS):
        pdf = await client.get(path, headers=bearer(token))
        assert pdf.status_code == 200 and pdf.content == PDF
        assert pdf.headers["content-type"] == "application/pdf"
        assert sent.json()["number"].replace("/", "-") in pdf.headers["content-disposition"]


async def test_service_path_rejects_staff_tokens_and_foreign_documents(
    client: httpx.AsyncClient, staff: dict[str, Person]
) -> None:
    registrar = staff["registrar"]
    memo = (
        await client.post(
            "/api/v1/documents", json={"kind": "memo", "subject": "СЗ", "text": "—"}, headers=registrar.headers
        )
    ).json()
    path = f"/api/v1/service/letters/{memo['id']}/pdf"
    assert_error(await client.get(path), 401, "UNAUTHORIZED", reason="missing")
    assert_error(await client.get(path, headers=bearer(ACCESS_SECRET)), 401, "UNAUTHORIZED", reason="invalid")
    # Токен сотрудника (доступ EDS) — не сервисный токен.
    assert_error(await client.get(path, headers=registrar.headers), 401, "UNAUTHORIZED", reason="invalid")
    assert_error(await client.get(path, headers=bearer(ERP_SERVICE_TOKEN)), 404, "NOT_FOUND")
    missing = "/api/v1/service/letters/00000000-0000-0000-0000-000000000000/pdf"
    assert_error(await client.get(missing, headers=bearer(ERP_SERVICE_TOKEN)), 404, "NOT_FOUND")


async def test_erp_reads_an_unattached_request_file_only_for_its_author(
    client: httpx.AsyncClient, staff: dict[str, Person]
) -> None:
    """РЕЗ-1: заявка без резолюции — ERP берёт файл письма клиента; чужой автор, привязанный файл, чужой токен — нет."""
    from tests.test_files import upload

    manager = staff["manager"]
    ref = (await upload(client, manager, name="письмо клиента.pdf")).json()
    path = f"/api/v1/service/files/{ref['id']}"
    author = {"created_by": manager.id}

    got = await client.get(path, params=author, headers=bearer(ERP_SERVICE_TOKEN))
    assert got.status_code == 200 and "%D0%BF%D0%B8%D1%81%D1%8C%D0%BC%D0%BE" in got.headers["content-disposition"]
    assert_error(await client.get(path, params=author), 401, "UNAUTHORIZED", reason="missing")
    other = {"created_by": manager.id + 1}
    assert_error(await client.get(path, params=other, headers=bearer(ERP_SERVICE_TOKEN)), 404, "NOT_FOUND")
    unknown = "/api/v1/service/files/00000000-0000-0000-0000-000000000000"
    assert_error(await client.get(unknown, params=author, headers=bearer(ERP_SERVICE_TOKEN)), 404, "NOT_FOUND")


async def test_erp_reads_a_file_of_a_registered_letter_only_for_someone_who_handles_it(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """РЕЗ-1: заявка из зарегистрированного входящего — файл письма берёт тот, кто письмо ведёт; без права на письма,
    чужой автор непривязанного файла и привязанный файл «по автору» — 404 (привязанный файл не уходит «по автору»)."""
    from tests.domain import deliver_erp
    from tests.test_erp_events import request_created
    from tests.test_files import upload

    manager, director, outsider = staff["manager"], staff["director"], staff["supplier"]
    ref = (await upload(client, manager, name="входящее.pdf")).json()
    assert await deliver_erp(client, container, request_created(letter_file_id=ref["id"])) == "processed"
    path = f"/api/v1/service/files/{ref['id']}"
    auth = bearer(ERP_SERVICE_TOKEN)

    for who in (director, manager):  # право читать письма
        got = await client.get(path, params={"created_by": who.id}, headers=auth)
        assert got.status_code == 200
    assert_error(await client.get(path, params={"created_by": outsider.id}, headers=auth), 404, "NOT_FOUND")
    assert_error(await client.get(path, params={"created_by": 9999}, headers=auth), 404, "NOT_FOUND")


async def _sent_letter(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container, deferred: list[str]
) -> str:
    await deliver_letterhead(client, container)
    doc = (await client.post("/api/v1/documents", json=letter_json(), headers=staff["registrar"].headers)).json()
    assert (await sign_out(client, staff, doc["id"])).status_code == 200
    assert await run(container, StubRenderer(), deferred[-1]) == "ready"
    return str(doc["id"])


async def _forget_final_pdf(container: Container, document_id: str, **columns: object) -> None:
    """Письмо «старое»: итоговых рендеров нет, ссылка на них пуста (+ `columns` — другие поля документа)."""
    from sqlalchemy import delete, update

    from app.models import Document, DocumentRender

    async with container.session_factory() as session, session.begin():
        await session.execute(update(Document).where(Document.id == document_id).values(pdf_hash=None, **columns))
        await session.execute(delete(DocumentRender))


async def test_old_sent_letter_without_final_pdf_is_built_from_the_stored_text(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container, deferred: list[str]
) -> None:
    document_id = await _sent_letter(client, staff, container, deferred)
    path = f"/api/v1/service/letters/{document_id}/pdf"
    await _forget_final_pdf(container, document_id, registered_at=None)  # и даты регистрации у него нет — есть подпись
    queued = len(deferred)

    # Первый запрос ставит сборку в очередь и отвечает 409 «готовится»; второй, после рендера, отдаёт PDF.
    assert_error(await client.get(path, headers=bearer(ERP_SERVICE_TOKEN)), 409, "CONFLICT")
    assert len(deferred) == queued + 1
    assert await run(container, StubRenderer(), deferred[-1]) == "ready"
    pdf = await client.get(path, headers=bearer(ERP_SERVICE_TOKEN))
    assert pdf.status_code == 200 and pdf.content == PDF

    # Повтор идемпотентен: готовый итоговый PDF отдаётся, нового рендера нет.
    again = len(deferred)
    assert (await client.get(path, headers=bearer(ERP_SERVICE_TOKEN))).status_code == 200
    assert len(deferred) == again


async def test_sweep_finds_old_sent_letters_and_skips_ones_without_text(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container, deferred: list[str]
) -> None:
    from sqlalchemy import text

    from app.services import renders

    document_id = await _sent_letter(client, staff, container, deferred)
    async with container.session_factory() as session:
        assert await renders.missing_final_ids(session) == []  # у свежего письма итоговый PDF готов

    await _forget_final_pdf(container, document_id)
    async with container.session_factory() as session:
        assert [str(i) for i in await renders.missing_final_ids(session)] == [document_id]
    async with container.session_factory() as session, session.begin():
        document = await session.get(Document, document_id)
        assert document is not None and await renders.ensure_final(session, document) is not None
        hashes = renders.take_pending(session)
    assert len(hashes) == 1 and await run(container, StubRenderer(), hashes[0]) == "ready"
    async with container.session_factory() as session:
        assert await renders.missing_final_ids(session) == []

    # Нет текста блоками — собирать нечего: письмо в выборку не попадает, файла нет (404), ничего не выдумано.
    await _forget_final_pdf(container, document_id)
    async with container.session_factory() as session, session.begin():
        await session.execute(text("UPDATE documents SET body = NULL WHERE id = :id"), {"id": document_id})
    async with container.session_factory() as session:
        assert await renders.missing_final_ids(session) == []
    queued = len(deferred)
    path = f"/api/v1/service/letters/{document_id}/pdf"
    assert_error(await client.get(path, headers=bearer(ERP_SERVICE_TOKEN)), 404, "NOT_FOUND")
    assert len(deferred) == queued


async def _sent_letter_without_text(
    client: httpx.AsyncClient, staff: dict[str, Person], *, file_ids: list[str]
) -> dict[str, str]:
    """Письмо, внесённое файлом без текста блоками (бумага, курьер, ЭДО): `letter` не передаётся."""
    body = letter_json(file_ids=file_ids)
    del body["letter"]
    created = await client.post("/api/v1/documents", json=body, headers=staff["registrar"].headers)
    assert created.status_code == 201, created.text
    signed = await sign_out(client, staff, created.json()["id"])
    assert signed.status_code == 200 and signed.json()["status"] == "sent", signed.text
    return {"id": created.json()["id"], "number": signed.json()["number"]}


async def test_letter_without_text_serves_its_attached_pdf_and_says_so_in_the_event(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container
) -> None:
    from tests.domain import outbox
    from tests.test_files import PDF as ATTACHED
    from tests.test_files import upload

    ref = (await upload(client, staff["registrar"])).json()
    letter = await _sent_letter_without_text(client, staff, file_ids=[ref["id"]])

    pdf = await client.get(f"/api/v1/service/letters/{letter['id']}/pdf", headers=bearer(ERP_SERVICE_TOKEN))
    assert pdf.status_code == 200 and pdf.content == ATTACHED
    assert letter["number"].replace("/", "-") in pdf.headers["content-disposition"]
    [event] = [
        e for e in await outbox(container, "document.registered") if e["data"]["document"]["kind"] == "letter_out"
    ]
    assert event["data"]["document"]["letter"]["has_file"] is True


async def test_letter_without_text_and_without_pdf_has_no_file_for_good(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container, deferred: list[str]
) -> None:
    from tests.domain import outbox
    from tests.test_files import PNG, upload

    # Ни файла, ни приложенной картинки вместо PDF: ждать нечего — 404 (не «готовится»), в событии has_file = false.
    scan = (await upload(client, staff["registrar"], PNG, name="скан.png", content_type="image/png")).json()
    for ids in ([], [scan["id"]]):
        queued = len(deferred)
        letter = await _sent_letter_without_text(client, staff, file_ids=ids)
        assert_error(
            await client.get(f"/api/v1/service/letters/{letter['id']}/pdf", headers=bearer(ERP_SERVICE_TOKEN)),
            404,
            "NOT_FOUND",
        )
        assert len(deferred) == queued
    events = [
        e for e in await outbox(container, "document.registered") if e["data"]["document"]["kind"] == "letter_out"
    ]
    assert [e["data"]["document"]["letter"]["has_file"] for e in events] == [False, False]

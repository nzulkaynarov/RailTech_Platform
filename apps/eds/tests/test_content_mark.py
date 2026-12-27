"""SEC-EDS-1: a signature belongs to the content the signer saw, and files are frozen together with their owner (pg)."""

import asyncio
import copy
import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text

from app import clock as clock_module
from app.container import Container
from app.models import Document, DocumentRender, JournalEntry
from app.services import documents, files
from tests.conftest import FakeClock
from tests.domain import Person, deliver_erp, outbox
from tests.helpers import example
from tests.signing import build_previews, post_sign
from tests.test_api_auth import assert_error
from tests.test_documents import create, submit
from tests.test_files import PDF, upload
from tests.test_imports import register as register_import
from tests.test_letterhead_letters import PAIR, deliver_letterhead, letter_json
from tests.test_reply_path import tasks_of
from tests.test_sc9_signing import URL_AUTHORITIES, card, grant, hand_over

pytestmark = pytest.mark.pg


@pytest.fixture(autouse=True)
async def letterhead(client: httpx.AsyncClient, container: Container, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RT_BUS_SECRET_EDS_CRM", PAIR)
    await deliver_letterhead(client, container)


async def handed_letter(client: httpx.AsyncClient, staff: dict[str, Person], **extra: Any) -> dict[str, Any]:
    """The manager writes a letter and hands it over; the director is its signer."""
    created = await client.post("/api/v1/documents", json={**letter_json(), **extra}, headers=staff["manager"].headers)
    assert created.status_code == 201, created.text
    await grant(client, staff, "director")
    doc: dict[str, Any] = created.json()
    await hand_over(client, staff["manager"], doc["id"])
    return doc


async def edit(client: httpx.AsyncClient, who: Person, document_id: str, **changes: Any) -> httpx.Response:
    return await client.patch(f"/api/v1/documents/{document_id}", json=changes, headers=who.headers)


def letter_with(**changes: Any) -> dict[str, Any]:
    letter = copy.deepcopy(letter_json()["letter"])
    letter.update(changes)
    return {"letter": letter}


async def sign_seen(client: httpx.AsyncClient, who: Person, document_id: str, mark: str) -> httpx.Response:
    return await post_sign(client, who, document_id, content_mark=mark, send=False)


def other_body() -> dict[str, Any]:
    body: dict[str, Any] = copy.deepcopy(letter_json()["letter"]["body"])
    body["doc"]["content"][0]["content"][0]["text"] = "Другой текст письма."
    return body


@pytest.mark.parametrize(
    "changes",
    [
        {"subject": "Другая тема"},
        letter_with(body=other_body()),
        letter_with(recipient_email="other@example.org"),
        {"recipient": {"name": "ООО «Другой адресат»"}},
    ],
    ids=["subject", "text", "recipient_email", "recipient"],
)
async def test_signature_belongs_to_the_content_the_signer_saw(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person], changes: dict[str, Any]
) -> None:
    doc = await handed_letter(client, staff)
    seen = (await card(client, staff["director"], doc["id"]))["content_mark"]
    changed = await edit(client, staff["manager"], doc["id"], **changes)
    assert changed.status_code == 200, changed.text

    refused = await sign_seen(client, staff["director"], doc["id"], seen)
    assert_error(refused, 409, "CONFLICT")
    assert refused.json()["details"]["reason"] == "content_changed"
    after = await card(client, staff["director"], doc["id"])
    assert (after["status"], after["number"], after["signed_at"]) == ("draft", None, None)
    assert await outbox(container, "document.signed") == []

    assert after["content_mark"] != seen
    signed = await sign_seen(client, staff["director"], doc["id"], after["content_mark"])
    assert signed.status_code == 200, signed.text
    assert signed.json()["status"] == "sent" and signed.json()["number"]


async def test_a_new_attachment_version_needs_a_new_reading(
    client: httpx.AsyncClient, staff: dict[str, Person]
) -> None:
    attached = (await upload(client, staff["manager"])).json()
    doc = await handed_letter(client, staff, file_ids=[attached["id"]])
    seen = (await card(client, staff["director"], doc["id"]))["content_mark"]

    newer = await upload(client, staff["manager"], PDF + b"v2", version_of=attached["id"])
    assert newer.status_code == 201, newer.text

    refused = await sign_seen(client, staff["director"], doc["id"], seen)
    assert refused.status_code == 409 and refused.json()["details"]["reason"] == "content_changed"
    fresh = (await card(client, staff["director"], doc["id"]))["content_mark"]
    assert (await sign_seen(client, staff["director"], doc["id"], fresh)).status_code == 200


async def test_an_unchanged_save_keeps_the_mark(client: httpx.AsyncClient, staff: dict[str, Person]) -> None:
    doc = await handed_letter(client, staff)
    seen = await card(client, staff["director"], doc["id"])
    assert (await edit(client, staff["manager"], doc["id"], subject=seen["subject"])).status_code == 200
    after = await card(client, staff["director"], doc["id"])
    assert (after["content_mark"], after["content_changed_at"]) == (seen["content_mark"], None)


async def test_sign_without_a_mark_is_refused(client: httpx.AsyncClient, staff: dict[str, Person]) -> None:
    doc = await handed_letter(client, staff)
    url = f"/api/v1/documents/{doc['id']}/sign"
    for body in (None, {"send": False}):  # an older screen: the same way out, read it again
        refused = await client.post(url, json=body, headers=staff["director"].headers)
        assert_error(refused, 409, "CONFLICT")
        assert refused.json()["details"]["reason"] == "content_changed"
    refused = await client.post(url, json={"content_mark": "", "send": False}, headers=staff["director"].headers)
    assert_error(refused, 422, "VALIDATION_FAILED")
    assert (await card(client, staff["director"], doc["id"]))["status"] == "draft"


async def test_the_signer_task_shows_the_last_edit_without_a_new_notice(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person], clock: FakeClock
) -> None:
    doc = await handed_letter(client, staff)
    [task] = (await tasks_of(client, staff["director"]))["signatures"]
    assert task["changed_at"] is None
    notices = len(await outbox(container, "document.notice_requested"))

    for minutes, subject in ((5, "Правка раз"), (10, "Правка два")):
        clock.advance(minutes=minutes)
        assert (await edit(client, staff["manager"], doc["id"], subject=subject)).status_code == 200

    [task] = (await tasks_of(client, staff["director"]))["signatures"]
    assert task["changed_at"] is not None
    assert task["changed_at"] == (await card(client, staff["director"], doc["id"]))["content_changed_at"]
    assert len(await outbox(container, "document.notice_requested")) == notices


async def test_edit_and_signature_in_parallel_never_mix(client: httpx.AsyncClient, staff: dict[str, Person]) -> None:
    for attempt in range(6):
        doc = await handed_letter(client, staff) if attempt == 0 else await handed_again(client, staff)
        seen = await card(client, staff["director"], doc["id"])
        signed, edited = await asyncio.gather(
            sign_seen(client, staff["director"], doc["id"], seen["content_mark"]),
            edit(client, staff["manager"], doc["id"], subject="Новая тема"),
        )
        after = await card(client, staff["director"], doc["id"])
        if signed.status_code == 200:
            assert edited.status_code == 409 and after["subject"] == seen["subject"]
        else:
            assert signed.json()["details"]["reason"] == "content_changed"
            assert edited.status_code == 200 and after["status"] == "draft"


async def handed_again(client: httpx.AsyncClient, staff: dict[str, Person]) -> dict[str, Any]:
    created = await client.post("/api/v1/documents", json=letter_json(), headers=staff["manager"].headers)
    doc: dict[str, Any] = created.json()
    await hand_over(client, staff["manager"], doc["id"])
    return doc


@pytest.mark.parametrize("contender", ["signature", "new_version"])
async def test_waits_for_whoever_holds_the_document(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person], contender: str
) -> None:
    """The mark is compared and attachments change under the document row lock: held by another writer, both wait."""
    attached = (await upload(client, staff["manager"])).json()
    doc = await handed_letter(client, staff, file_ids=[attached["id"]])
    seen = (await card(client, staff["director"], doc["id"]))["content_mark"]
    async with container.session_factory() as session, session.begin():
        held = await documents.get_for_update(session, uuid.UUID(doc["id"]))
        if contender == "signature":
            held.subject = "Тема меняется"
            request = sign_seen(client, staff["director"], doc["id"], seen)
        else:
            held.status = "sent"
            request = upload(client, staff["manager"], PDF + b"v2", version_of=attached["id"])
        await session.flush()
        task = asyncio.ensure_future(request)
        done, _ = await asyncio.wait({task}, timeout=1.0)
        assert not done
    answer = await task
    assert answer.status_code == 409, answer.text
    assert answer.json()["details"]["reason"] == ("content_changed" if contender == "signature" else "invalid_state")


async def render_of(container: Container, document_id: str) -> DocumentRender:
    async with container.session_factory() as session:
        row = await session.get(Document, uuid.UUID(document_id))
        assert row is not None and row.pdf_hash is not None
        render = await session.get(DocumentRender, row.pdf_hash)
        assert render is not None
        return render


def printed(payload: dict[str, Any]) -> dict[str, Any]:
    """The whole render input without what only a signature puts on the sheet: number, date, stamp and code."""
    stamps = {"number", "date", "signed_text", "verification_code", "verification_url", "basis_text", "info"}
    meta = {key: value for key, value in payload["meta"].items() if key not in stamps}
    meta["info"] = [r for r in payload["meta"]["info"] if r["role"] not in ("number", "date", "verify")]
    body = copy.deepcopy(payload["body"])
    for party in body["doc"]["content"][-1]["attrs"]["parties"]:
        party.pop("basis", None)
    return {**{k: v for k, v in payload.items() if k != "draft"}, "meta": meta, "body": body}


async def test_the_preview_and_the_signed_pdf_carry_the_same_content(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await grant(client, staff, "director")
    chosen = letter_with(signer_crm_user_id=staff["director"].id)
    created = await client.post("/api/v1/documents", json={**letter_json(), **chosen}, headers=staff["manager"].headers)
    assert created.status_code == 201, created.text
    doc = created.json()
    await hand_over(client, staff["manager"], doc["id"])
    await build_previews(client)

    preview = (await render_of(container, doc["id"])).payload
    seen = (await card(client, staff["director"], doc["id"]))["content_mark"]
    assert (await sign_seen(client, staff["director"], doc["id"], seen)).status_code == 200
    final = (await render_of(container, doc["id"])).payload
    assert printed(final) == printed(preview)


async def pdf_of(client: httpx.AsyncClient, who: Person, document_id: str) -> dict[str, Any]:
    found = await client.get(f"/api/v1/documents/{document_id}/pdf", headers=who.headers)
    assert found.status_code == 200, found.text
    body: dict[str, Any] = found.json()
    return body


async def test_a_signature_waits_for_the_preview_of_the_current_content(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    doc = await handed_letter(client, staff)
    await build_previews(client)
    read = await pdf_of(client, staff["director"], doc["id"])
    assert read["status"] == "ready"
    assert read["content_mark"] == (await card(client, staff["director"], doc["id"]))["content_mark"]

    changed = await edit(client, staff["manager"], doc["id"], **letter_with(body=other_body()))
    assert changed.status_code == 200, changed.text
    fresh = (await card(client, staff["director"], doc["id"]))["content_mark"]
    url = f"/api/v1/documents/{doc['id']}/sign"
    refused = await client.post(url, json={"content_mark": fresh, "send": False}, headers=staff["director"].headers)
    assert_error(refused, 409, "CONFLICT")
    assert refused.json()["details"]["reason"] == "preview_not_ready"
    assert (await card(client, staff["director"], doc["id"]))["number"] is None

    await build_previews(client)
    signed = await client.post(url, json={"content_mark": fresh, "send": False}, headers=staff["director"].headers)
    assert signed.status_code == 200, signed.text


async def test_a_letter_without_a_preview_gets_one_asked_by_the_refusal(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    doc = await handed_letter(client, staff)
    async with container.session_factory() as session, session.begin():
        row = await session.get(Document, uuid.UUID(doc["id"]))
        assert row is not None
        row.pdf_hash = None
    mark = (await card(client, staff["director"], doc["id"]))["content_mark"]
    url = f"/api/v1/documents/{doc['id']}/sign"
    refused = await client.post(url, json={"content_mark": mark, "send": False}, headers=staff["director"].headers)
    assert refused.json()["details"]["reason"] == "preview_not_ready"
    assert (await render_of(container, doc["id"])).status == "pending"


async def test_a_letter_never_handed_over_is_signed_after_its_preview_is_built(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await grant(client, staff, "director")
    created = await client.post("/api/v1/documents", json=letter_json(), headers=staff["director"].headers)
    assert created.status_code == 201, created.text
    doc = created.json()
    refused = await client.post(
        f"/api/v1/documents/{doc['id']}/sign",
        json={"content_mark": doc["content_mark"], "send": False},
        headers=staff["director"].headers,
    )
    assert refused.json()["details"]["reason"] == "preview_not_ready"
    assert (await render_of(container, doc["id"])).status == "pending"
    assert (await sign_seen(client, staff["director"], doc["id"], doc["content_mark"])).status_code == 200


async def test_a_new_letterhead_needs_a_new_reading(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    doc = await handed_letter(client, staff)
    await build_previews(client)
    seen = (await card(client, staff["director"], doc["id"]))["content_mark"]
    before = (await render_of(container, doc["id"])).hash

    envelope = copy.deepcopy(example("erp/letterhead.updated.v1"))
    envelope["id"], envelope["time"] = str(uuid.uuid4()), "2027-12-01T00:00:00Z"
    envelope["data"]["letterhead"]["company_name"] = "ООО «Новое название»"
    assert await deliver_erp(client, container, envelope) == "processed"

    rebuilt = await render_of(container, doc["id"])
    assert (rebuilt.hash != before, rebuilt.status) == (True, "pending")
    refused = await sign_seen(client, staff["director"], doc["id"], seen)
    assert refused.status_code == 409 and refused.json()["details"]["reason"] == "content_changed"


async def test_a_new_signer_is_shown_as_an_edit(
    client: httpx.AsyncClient, staff: dict[str, Person], clock: FakeClock
) -> None:
    doc = await handed_letter(client, staff)
    await grant(client, staff, "registrar")
    clock.advance(minutes=5)
    chosen = await client.post(
        f"/api/v1/documents/{doc['id']}/signer",
        json={"signer_crm_user_id": staff["registrar"].id},
        headers=staff["manager"].headers,
    )
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["content_changed_at"] is not None


async def test_the_start_of_an_authority_in_force_does_not_move(
    client: httpx.AsyncClient, staff: dict[str, Person]
) -> None:
    await grant(client, staff, "director")
    headers = staff["admin"].headers
    [authority] = (await client.get(URL_AUTHORITIES, headers=headers)).json()["items"]
    url = f"{URL_AUTHORITIES}/{authority['id']}"
    later = (clock_module.company_date(clock_module.now()) + timedelta(days=1)).isoformat()
    refused = await client.patch(url, json={"valid_from": later}, headers=headers)
    assert_error(refused, 409, "CONFLICT")
    assert refused.json()["details"]["reason"] == "authority_in_force"
    kept = await client.patch(url, json={"valid_from": authority["valid_from"], "note": "уточнение"}, headers=headers)
    assert kept.status_code == 200, kept.text


async def test_internal_documents_are_frozen_while_a_decision_is_awaited(
    client: httpx.AsyncClient, staff: dict[str, Person]
) -> None:
    """The approval step needs no mark: neither the memo nor its attachment can change until it is returned."""
    attached = (await upload(client, staff["manager"])).json()
    doc = await create(client, staff["manager"], file_ids=[attached["id"]])
    assert (await submit(client, staff["manager"], doc["id"])).status_code == 200
    assert (await edit(client, staff["manager"], doc["id"], subject="Другая")).status_code == 409
    refused = await upload(client, staff["manager"], PDF + b"v2", version_of=attached["id"])
    assert refused.status_code == 409 and refused.json()["details"]["reason"] == "invalid_state"


async def versions_journal(container: Container, file_id: str) -> list[int | None]:
    async with container.session_factory() as session:
        found = await session.execute(
            select(JournalEntry.version).where(
                JournalEntry.file_id == uuid.UUID(file_id), JournalEntry.action == "file.version_added"
            )
        )
        return list(found.scalars())


@pytest.mark.parametrize("attach_to_draft", [False, True])
async def test_a_version_of_an_editable_file_is_accepted_and_journalled(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person], attach_to_draft: bool
) -> None:
    attached = (await upload(client, staff["manager"])).json()
    if attach_to_draft:
        await create(client, staff["manager"], kind="letter_out", file_ids=[attached["id"]], recipient={"name": "А"})
    newer = await upload(client, staff["manager"], PDF + b"v2", version_of=attached["id"])
    assert newer.status_code == 201, newer.text
    assert await versions_journal(container, attached["id"]) == [2]


async def test_the_source_of_a_registered_import_is_frozen(client: httpx.AsyncClient, staff: dict[str, Person]) -> None:
    registered = await register_import(client, staff["director"])
    assert registered.status_code == 201, registered.text
    source = registered.json()["file"]["id"]
    refused = await upload(client, staff["director"], PDF + b"v2", version_of=source)
    assert refused.status_code == 409 and refused.json()["details"]["reason"] == "invalid_state"


@pytest.mark.parametrize("revoked", [False, True])
async def test_the_scan_behind_an_authority_does_not_change_through_files(
    client: httpx.AsyncClient, staff: dict[str, Person], revoked: bool
) -> None:
    admin = staff["admin"]
    body = {
        "crm_user_id": staff["director"].id,
        "kinds": ["letter_out"],
        "basis": "charter",
        "valid_from": "2026-01-01",
    }
    authority = (await client.post("/api/v1/signing/authorities", json=body, headers=admin.headers)).json()
    url = f"/api/v1/signing/authorities/{authority['id']}"
    first = await client.post(
        f"{url}/basis-file", files={"file": ("a.pdf", PDF, "application/pdf")}, headers=admin.headers
    )
    assert first.status_code == 200, first.text
    if revoked:
        assert (
            await client.post(f"{url}/revoke", json={"reason": "отозвано"}, headers=admin.headers)
        ).status_code == 200
    scan = first.json()["file"]["id"]
    refused = await upload(client, admin, PDF + b"v2", version_of=scan)
    assert refused.status_code == 409 and refused.json()["details"]["reason"] == "invalid_state"
    # Nor can it be moved under a draft and versioned there.
    moved = await client.post(
        "/api/v1/documents",
        json={"kind": "memo", "subject": "Т", "text": "Т", "file_ids": [scan]},
        headers=admin.headers,
    )
    assert moved.status_code in (403, 422), moved.text


async def test_an_owner_without_a_rule_keeps_its_files_frozen(
    client: httpx.AsyncClient, staff: dict[str, Person], monkeypatch: pytest.MonkeyPatch
) -> None:
    attached = (await upload(client, staff["manager"])).json()
    await create(client, staff["manager"], kind="letter_out", file_ids=[attached["id"]], recipient={"name": "А"})
    monkeypatch.delitem(files._OWNERS, "document_id")
    refused = await upload(client, staff["manager"], PDF + b"v2", version_of=attached["id"])
    assert refused.status_code == 409, refused.text


def test_every_owner_of_a_file_has_a_rule() -> None:
    assert set(files._OWNER_COLUMNS) == set(files._OWNERS)


async def test_the_signer_rebuilds_a_preview_that_failed(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    letter = await handed_letter(client, staff)
    director = staff["director"]
    async with container.session_factory() as session, session.begin():
        document = await session.get(Document, uuid.UUID(letter["id"]))
        assert document is not None and document.pdf_hash is not None
        row = await session.get(DocumentRender, document.pdf_hash)
        assert row is not None
        row.status, row.error = "failed", "Письмо слишком большое для PDF"

    asked = await client.post(f"/api/v1/documents/{letter['id']}/pdf", headers=director.headers)

    assert asked.status_code == 202 and asked.json()["status"] == "pending", asked.text


async def test_a_signer_without_the_drafting_right_builds_the_preview_of_the_letter_to_sign(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    signer = staff["accountant"]
    async with container.session_factory() as session, session.begin():
        await session.execute(
            text("update employees set permissions_eds = ARRAY['registry.read'] where crm_user_id = :id"),
            {"id": signer.id},
        )
    await grant(client, staff, "accountant")
    letter = await handed_letter(client, staff)
    async with container.session_factory() as session, session.begin():
        document = await session.get(Document, uuid.UUID(letter["id"]))
        assert document is not None
        document.pdf_hash = None

    assert (await card(client, signer, letter["id"]))["signing"]["can_sign"]
    asked = await client.post(f"/api/v1/documents/{letter['id']}/pdf", headers=signer.headers)
    assert asked.status_code == 202, asked.text
    await build_previews(client)
    assert (await pdf_of(client, signer, letter["id"]))["content_mark"]


async def test_the_right_to_build_the_preview_goes_with_the_right_to_sign_only(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    reader = staff["accountant"]
    async with container.session_factory() as session, session.begin():
        await session.execute(
            text("update employees set permissions_eds = ARRAY['registry.read'] where crm_user_id = :id"),
            {"id": reader.id},
        )
    letter = await handed_letter(client, staff)

    refused = await client.post(f"/api/v1/documents/{letter['id']}/pdf", headers=reader.headers)

    assert refused.status_code in (403, 404), refused.text


async def test_handing_over_asks_the_worker_for_the_preview_at_once(
    client: httpx.AsyncClient, staff: dict[str, Person], deferred: list[str]
) -> None:
    created = await client.post("/api/v1/documents", json=letter_json(), headers=staff["manager"].headers)
    await grant(client, staff, "director")
    deferred.clear()

    await hand_over(client, staff["manager"], created.json()["id"])

    assert deferred

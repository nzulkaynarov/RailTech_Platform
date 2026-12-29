"""A letter signed on the basis of an order (or a power of attorney) gets its PDF (LETTER-PDF-1, pg).

The system appends the signature block when the render input is built. It used to put the basis into the party, which
the body contract forbids: the preview (no basis) built, the letter was sent, the final PDF never did. The renderer
here refuses exactly what the real one refuses in its input (`check_payload`).
"""

from typing import Any

import httpx
import pytest

from app.container import Container
from app.models import Document, DocumentRender
from app.services import renders
from app.services.render_process import BODY, RenderError, check_payload
from tests.conftest import ERP_SERVICE_TOKEN
from tests.domain import Person
from tests.signing import AUTHORITIES, post_sign
from tests.test_api_auth import assert_error
from tests.test_letterhead_letters import StubRenderer, deliver_letterhead, letter_json, run

pytestmark = pytest.mark.pg

BASIS = "Действует на основании приказа № 7-к от 12.01.2026"


class StrictRenderer(StubRenderer):
    async def __call__(self, payload: dict[str, Any], logo: bytes | None, mime: str | None) -> dict[str, Any]:
        check_payload(payload)
        return await super().__call__(payload, logo, mime)


async def _draft_with_order_signer(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container, **changes: Any
) -> str:
    await deliver_letterhead(client, container)
    grant = {
        "crm_user_id": staff["registrar"].id,
        "kinds": ["letter_out"],
        "basis": "order",
        "basis_number": "7-к",
        "basis_date": "2026-01-12",
        "valid_from": "2026-01-12",
    }
    created = await client.post(AUTHORITIES, json=grant, headers=staff["admin"].headers)
    assert created.status_code == 201, created.text
    letter = await client.post("/api/v1/documents", json=letter_json(**changes), headers=staff["registrar"].headers)
    assert letter.status_code == 201, letter.text
    return str(letter.json()["id"])


async def test_letter_signed_on_an_order_gets_its_pdf_with_the_basis(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container, deferred: list[str]
) -> None:
    doc = await _draft_with_order_signer(client, staff, container)
    signed = await post_sign(client, staff["registrar"], doc, send=False)
    assert signed.status_code == 200, signed.text

    stub = StrictRenderer()
    assert await run(container, stub, deferred[-1]) == "ready"
    payload = stub.calls[0]
    assert payload["meta"]["basis_text"] == BASIS  # the renderer prints it under the signature mark
    party = payload["body"]["doc"]["content"][-1]["attrs"]["parties"][0]
    assert set(party) <= {"role", "position", "name"}


async def test_a_letter_given_up_on_is_built_again_by_the_sweep(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container, deferred: list[str]
) -> None:
    doc = await _draft_with_order_signer(client, staff, container)
    assert (await post_sign(client, staff["registrar"], doc, send=False)).status_code == 200

    # The state the old writer left: the basis inside the party, three failed attempts.
    async with container.session_factory() as session, session.begin():
        document = await session.get(Document, doc)
        assert document is not None
        payload, logo = await renders.build_payload(session, document)
        payload["body"]["doc"]["content"][-1]["attrs"]["parties"][0]["basis"] = BASIS
        with pytest.raises(RenderError) as broken:
            check_payload(payload)
        assert broken.value.code == BODY
        old_hash = renders.digest(payload)
        session.add(
            DocumentRender(
                hash=old_hash,
                status="failed",
                final=True,
                payload=payload,
                logo_sha256=logo,
                attempts=renders.GIVE_UP_AFTER,
                created_at=document.signed_at,
            )
        )
        await session.flush()
        document.pdf_hash = old_hash
        stored_body = document.body

    async with container.session_factory() as session:
        ids = await renders.missing_final_ids(session)
    assert [str(i) for i in ids] == [doc]
    async with container.session_factory() as session, session.begin():
        document = await session.get(Document, doc, with_for_update=True)
        assert document is not None and await renders.ensure_final(session, document) is not None
        hashes = renders.take_pending(session)
        assert document.body == stored_body  # the text of a sent letter is not touched
    assert len(hashes) == 1 and hashes[0] != old_hash
    assert await run(container, StrictRenderer(), hashes[0]) == "ready"
    async with container.session_factory() as session:
        assert await renders.missing_final_ids(session) == []


async def test_a_letter_that_cannot_be_built_is_not_sent(
    client: httpx.AsyncClient,
    staff: dict[str, Person],
    container: Container,
    deferred: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    doc = await _draft_with_order_signer(client, staff, container)
    original = renders._with_signature

    def only_the_final_is_broken(body: dict[str, Any], name: str, position: str) -> dict[str, Any]:
        built = original(body, name, position)
        built["doc"]["content"][-1]["attrs"]["parties"][0]["extra"] = "x"
        return built

    # the preview the signer has seen is fine; what would be sent is not
    async def shown(*_: object) -> None:
        return None

    monkeypatch.setattr(renders, "_with_signature", only_the_final_is_broken)
    monkeypatch.setattr(renders, "require_shown", shown)
    card = (await client.get(f"/api/v1/documents/{doc}", headers=staff["registrar"].headers)).json()
    refused = await client.post(
        f"/api/v1/documents/{doc}/sign",
        json={"content_mark": card["content_mark"], "send": True},
        headers=staff["registrar"].headers,
    )
    assert_error(refused, 409, "CONFLICT", reason="letter_pdf_unbuildable")
    assert "блок подписи" in refused.json()["message"]
    after = (await client.get(f"/api/v1/documents/{doc}", headers=staff["registrar"].headers)).json()
    assert (after["status"], after["number"], after["signed_at"]) == ("draft", None, None)


async def test_a_pdf_that_failed_every_attempt_is_not_promised_to_erp(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container, deferred: list[str]
) -> None:
    doc = await _draft_with_order_signer(client, staff, container)
    assert (await post_sign(client, staff["registrar"], doc, send=False)).status_code == 200
    path = f"/api/v1/service/letters/{doc}/pdf"
    token = {"Authorization": f"Bearer {ERP_SERVICE_TOKEN}"}

    for attempt in range(renders.GIVE_UP_AFTER):
        assert await run(container, StubRenderer(fail=BODY), deferred[-1]) == "failed"
        answer = await client.get(path, headers=token)
        last = attempt == renders.GIVE_UP_AFTER - 1
        assert_error(answer, 409, "CONFLICT", reason="pdf_failed" if last else "pdf_not_ready")

    # asked again all the same: once the cause is gone the next download works
    assert await run(container, StrictRenderer(), deferred[-1]) == "ready"
    assert (await client.get(path, headers=token)).status_code == 200

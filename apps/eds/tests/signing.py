"""Подпись исходящего письма в тестах: с 2026-11-21 номер выдаёт только `POST /documents/{id}/sign` (СЦ-9)."""

from typing import Any

import httpx
from sqlalchemy import select

from app.container import Container
from app.models import DocumentRender
from app.services import renders
from app.services.storage import TEST_STORAGE
from tests.domain import Person

AUTHORITIES = "/api/v1/signing/authorities"


async def ensure_signer(client: httpx.AsyncClient, staff: dict[str, Person], who: str = "registrar") -> None:
    """Подписант по реестру полномочий: `who` (делопроизводитель) вправе подписывать `letter_out` (один раз на тест)."""
    found = await client.get(AUTHORITIES, params={"crm_user_id": staff[who].id}, headers=staff["admin"].headers)
    assert found.status_code == 200, found.text
    if any("letter_out" in a["kinds"] for a in found.json()["items"]):
        return
    body = {"crm_user_id": staff[who].id, "kinds": ["letter_out"], "basis": "charter", "valid_from": "2026-01-01"}
    created = await client.post(AUTHORITIES, json=body, headers=staff["admin"].headers)
    assert created.status_code == 201, created.text


UNREAD = "0" * 64


_SHEET = b"%PDF-1.7 preview"


async def _renderer(payload: dict[str, Any], logo: bytes | None, mime: str | None) -> dict[str, Any]:
    return {"pdf": _SHEET, "pages": 1, "last_page_fill": 0.4, "warnings": []}


async def build_previews(client: httpx.AsyncClient) -> None:
    """What the render worker does with every PDF asked for."""
    container: Container = client._transport.app.state.container  # type: ignore[attr-defined]
    async with container.session_factory() as session:
        found = await session.execute(select(DocumentRender.hash).where(DocumentRender.status == "pending"))
        pending = list(found.scalars())
    for render_hash in pending:
        await renders.run(container.session_factory, TEST_STORAGE, _renderer, render_hash)


async def post_sign(client: httpx.AsyncClient, who: Person, document_id: str, **body: object) -> httpx.Response:
    """Sign the way the window does: read the card, send back the mark of what it showed; a letter whose preview is
    not built yet is opened again once it is."""
    url = f"/api/v1/documents/{document_id}"
    card = await client.get(url, headers=who.headers)
    mark = card.json()["content_mark"] if card.status_code == 200 else UNREAD
    answer = await client.post(f"{url}/sign", json={"content_mark": mark, **body}, headers=who.headers)
    if answer.status_code == 409 and answer.json()["details"]["reason"] == "preview_not_ready":
        await build_previews(client)
        answer = await client.post(f"{url}/sign", json={"content_mark": mark, **body}, headers=who.headers)
    return answer


async def sign_out(
    client: httpx.AsyncClient,
    staff: dict[str, Person],
    document_id: str,
    *,
    send: bool = False,
    who: str = "registrar",
) -> httpx.Response:
    """Подписать письмо сотрудником `who` (делопроизводитель): номер, статус `sent`; `send` — и отправка."""
    await ensure_signer(client, staff, who)
    return await post_sign(client, staff[who], document_id, send=send)

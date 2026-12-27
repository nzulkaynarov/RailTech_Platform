"""Права, случай A (pg): чужой документ не меняется чужим сотрудником ни одним маршрутом по id документа.

Сотрудник без отношения к черновику письма (в том числе с правом подписи в реестре, но не выбранный) получает отказ,
а документ после попытки остаётся прежним.
"""

from typing import Any

import httpx
import pytest

from tests.domain import Person
from tests.signing import UNREAD
from tests.test_document_notices import hand_over

pytestmark = pytest.mark.pg

# (метод, суффикс адреса, тело): все изменяющие маршруты по `{document_id}` из `api/v1/documents.py`.
ROUTES: list[tuple[str, str, dict[str, Any] | None]] = [
    ("PATCH", "", {"subject": "чужая правка"}),
    ("POST", "/submit", None),
    ("POST", "/sign", {"send": False, "content_mark": UNREAD}),
    ("POST", "/pdf", None),
    ("POST", "/registration-request", None),
    ("POST", "/remind", None),
    ("POST", "/withdraw", None),
    ("POST", "/signer", {"signer_crm_user_id": 1}),
    ("POST", "/send", None),
    ("POST", "/mail-waive", None),
    ("POST", "/payment", {"paid_on": "2026-12-01", "amount": "10.00"}),
]


@pytest.mark.parametrize(("method", "suffix", "body"), ROUTES, ids=[f"{m}{s or '/'}" for m, s, _ in ROUTES])
async def test_a_stranger_cannot_change_a_foreign_draft(
    client: httpx.AsyncClient, staff: dict[str, Person], method: str, suffix: str, body: dict[str, Any] | None
) -> None:
    doc = await hand_over(client, staff["manager"])
    before = (await client.get(f"/api/v1/documents/{doc['id']}", headers=staff["manager"].headers)).json()
    for name in ("supplier", "engineer", "nobody"):
        refused = await client.request(
            method, f"/api/v1/documents/{doc['id']}{suffix}", json=body, headers=staff[name].headers
        )
        assert refused.status_code in (403, 404), (name, refused.status_code, refused.text)
    after = (await client.get(f"/api/v1/documents/{doc['id']}", headers=staff["manager"].headers)).json()
    assert after == before

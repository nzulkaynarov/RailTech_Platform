"""The party of a letter for the Cabinet (ADR-0026): the sender of an incoming letter, the addressee of an outgoing one.

Carried by `document.registered` (`recipient.erp_company_id`) and read by ERP through the service path.
"""

import httpx
import pytest

from app.container import Container
from tests.conftest import ACCESS_SECRET, ERP_SERVICE_TOKEN
from tests.domain import Person, deliver_erp, outbox
from tests.signing import sign_out
from tests.test_api_auth import assert_error
from tests.test_erp_events import request_created
from tests.test_letterhead_letters import deliver_letterhead, letter_json

pytestmark = pytest.mark.pg

SERVICE = {"Authorization": f"Bearer {ERP_SERVICE_TOKEN}"}


def path(record_id: str) -> str:
    return f"/api/v1/service/letters/{record_id}/party"


async def test_outgoing_letter_names_its_addressee_company(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container, deferred: list[str]
) -> None:
    await deliver_letterhead(client, container)
    body = letter_json(recipient={"name": "Addressee", "inn": "200000001", "company_id": 214})
    doc = (await client.post("/api/v1/documents", json=body, headers=staff["registrar"].headers)).json()
    assert (await sign_out(client, staff, doc["id"])).status_code == 200

    (event,) = await outbox(container, "document.registered")
    recipient = event["data"]["document"]["letter"]["recipient"]
    assert (recipient["erp_company_id"], recipient["inn"]) == (214, "200000001")
    got = await client.get(path(doc["id"]), headers=SERVICE)
    assert got.json() == {"direction": "out", "erp_company_id": 214, "inn": "200000001"}


async def test_letter_of_a_request_names_the_request_company(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """A letter born from a company request (Cabinet included) carries that company, with or without an INN."""
    envelope = request_created()
    envelope["data"]["payload"].pop("company_inn", None)
    assert await deliver_erp(client, container, envelope) == "processed"
    (event,) = await outbox(container, "letter.registered")
    letter_id = event["data"]["letter"]["eds_letter_id"]
    assert event["data"]["links"]["erp_company_id"] == 118
    got = await client.get(path(letter_id), headers=SERVICE)
    assert got.json() == {"direction": "in", "erp_company_id": 118, "inn": None}


async def test_party_is_for_the_erp_service_and_for_letters_only(
    client: httpx.AsyncClient, staff: dict[str, Person]
) -> None:
    registrar = staff["registrar"]
    memo = (
        await client.post(
            "/api/v1/documents", json={"kind": "memo", "subject": "Memo", "text": "-"}, headers=registrar.headers
        )
    ).json()
    assert_error(await client.get(path(memo["id"])), 401, "UNAUTHORIZED", reason="missing")
    assert_error(await client.get(path(memo["id"]), headers=registrar.headers), 401, "UNAUTHORIZED", reason="invalid")
    wrong = {"Authorization": f"Bearer {ACCESS_SECRET}"}
    assert_error(await client.get(path(memo["id"]), headers=wrong), 401, "UNAUTHORIZED", reason="invalid")
    assert_error(await client.get(path(memo["id"]), headers=SERVICE), 404, "NOT_FOUND")
    for unknown in (memo["id"], "00000000-0000-0000-0000-000000000000"):
        # ERP tells an unknown record from an EDS without this route by the reason
        assert_error(await client.get(path(unknown), headers=SERVICE), 404, "NOT_FOUND", reason="unknown_record")

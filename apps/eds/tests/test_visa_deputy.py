"""SIGN-DEPUTY-1: a deputy puts the visa of an absent holder; a deputy never signs (owner decision 2026-12-26)."""

from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.container import Container
from tests.domain import Person, deliver_erp, outbox
from tests.test_commercial_signing import _grant_director, _open_ids, _request
from tests.test_deputy_acting import EXPIRED, cover

pytestmark = pytest.mark.pg

FINANCE = "approvals.visa_finance"


async def _open_contract(client: httpx.AsyncClient, container: Container, staff: dict[str, Person]) -> str:
    await _grant_director(client, staff)
    await deliver_erp(client, container, _request(staff))
    [approval_id] = await _open_ids(client, staff)
    return str(approval_id)


async def _decide(client: httpx.AsyncClient, who: Person, approval_id: str) -> httpx.Response:
    return await client.post(
        f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"}, headers=who.headers
    )


async def _rows(client: httpx.AsyncClient, who: Person, **params: Any) -> list[dict[str, Any]]:
    resp = await client.get("/api/v1/approvals", params={"template": ["signing"], **params}, headers=who.headers)
    assert resp.status_code == 200, resp.text
    return list(resp.json()["items"])


async def _waiting(client: httpx.AsyncClient, who: Person) -> dict[str, Any]:
    resp = await client.get(
        "/api/v1/signing/waiting", params={"kind": "contract", "object_id": 500}, headers=who.headers
    )
    assert resp.status_code == 200, resp.text
    return dict(resp.json())


async def test_the_deputy_puts_the_visa_and_it_says_for_whom(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    holder, deputy = staff["accountant"], staff["registrar"]
    await cover(container, holder.id, deputy.id)
    approval_id = await _open_contract(client, container, staff)

    [row] = await _rows(client, deputy)
    assert row["acting_for"]["crm_user_id"] == holder.id and row["handed_to_deputy"] is False
    before = await _waiting(client, deputy)
    assert [p["crm_user_id"] for p in before["people"]] == [holder.id]
    assert [p["crm_user_id"] for p in before["deputies"]] == [deputy.id]
    assert before["approval_id"] == approval_id and before["visas"] == []

    done = await _decide(client, deputy, approval_id)
    assert done.status_code == 200, done.text

    [visa] = (await _waiting(client, holder))["visas"]
    assert (visa["permission"], visa["by"]["crm_user_id"], visa["on_behalf_of"]["crm_user_id"]) == (
        FINANCE,
        deputy.id,
        holder.id,
    )
    journal = (await client.get(f"/api/v1/approvals/{approval_id}", headers=holder.headers)).json()
    assert journal["steps"][0]["decided_by"]["crm_user_id"] == deputy.id
    async with container.session_factory() as session:
        behalf = await session.scalar(
            text("SELECT on_behalf_of_crm_user_id FROM journal WHERE action = 'approval.decided'")
        )
    assert behalf == holder.id
    assert (await _rows(client, deputy)) == []
    assert [r["id"] for r in await _rows(client, deputy, mine=False, decided=True)] == [approval_id]
    assert await _rows(client, staff["lawyer"], mine=False, decided=True) == []


async def test_the_deputy_never_signs(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    deputy = staff["registrar"]
    await cover(container, staff["accountant"].id, deputy.id)
    await cover(container, staff["director"].id, deputy.id)
    approval_id = await _open_contract(client, container, staff)
    for who in (deputy, staff["lawyer"]):
        assert (await _decide(client, who, approval_id)).status_code == 200

    [row] = await _rows(client, deputy)  # SIGN-DEPUTY-2: he sees why it stands, and still cannot decide it
    assert row["block"]["signer"]["crm_user_id"] == staff["director"].id and row["acting_for"] is None
    waiting = await _waiting(client, deputy)
    assert (waiting["step"], waiting["approval_id"], waiting["deputies"]) == ("sign", None, [])
    refused = await _decide(client, deputy, approval_id)
    assert refused.status_code in (403, 404), refused.text
    assert await outbox(container, "signing.decided") == []


async def test_the_row_returns_to_the_holder_and_leaves_the_deputy(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    holder, deputy = staff["accountant"], staff["registrar"]
    await cover(container, holder.id, deputy.id)
    approval_id = await _open_contract(client, container, staff)
    [away] = await _rows(client, holder)  # the holder may still decide; the row of work is the deputy's
    assert away["handed_to_deputy"] is True and len(await _rows(client, deputy)) == 1

    await cover(container, holder.id, deputy.id, EXPIRED)

    [back] = await _rows(client, holder)
    assert back["handed_to_deputy"] is False
    assert await _rows(client, deputy) == []
    assert (await _waiting(client, holder))["deputies"] == []
    refused = await _decide(client, deputy, approval_id)
    assert refused.status_code in (403, 404), refused.text


async def test_a_replaced_deputy_keeps_the_visa_of_the_holder(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    holder, deputy, second = staff["accountant"], staff["registrar"], staff["admin"]
    await cover(container, holder.id, deputy.id)
    await cover(container, deputy.id, second.id)
    approval_id = await _open_contract(client, container, staff)

    [row] = await _rows(client, deputy)
    assert (row["acting_for"]["crm_user_id"], row["handed_to_deputy"]) == (holder.id, False)
    assert await _rows(client, second) == []
    assert (await _decide(client, deputy, approval_id)).status_code == 200


async def test_two_who_replace_each_other_keep_the_row(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    holder, deputy = staff["accountant"], staff["registrar"]
    await cover(container, holder.id, deputy.id)
    await cover(container, deputy.id, holder.id)
    await _open_contract(client, container, staff)

    [own] = await _rows(client, holder)
    [acting] = await _rows(client, deputy)
    assert own["handed_to_deputy"] is True and acting["handed_to_deputy"] is False


@pytest.mark.parametrize("who", ["registrar", "lawyer"])  # without and with a right to decide anything
async def test_a_decision_after_the_replacement_ended_names_the_holder(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person], who: str
) -> None:
    holder, deputy = staff["accountant"], staff[who]
    await cover(container, holder.id, deputy.id)
    approval_id = await _open_contract(client, container, staff)
    await cover(container, holder.id, deputy.id, EXPIRED)

    refused = await _decide(client, deputy, approval_id)

    assert refused.status_code == 403, refused.text
    assert refused.json()["details"] == {"reason": "replacement_ended", "holder": holder.name}


async def test_the_signal_goes_to_the_deputy_instead_of_the_absent_holder(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    holder, deputy = staff["accountant"], staff["registrar"]
    await cover(container, holder.id, deputy.id)
    await _open_contract(client, container, staff)
    [notice] = await outbox(container, "document.notice_requested")
    assert notice["data"]["recipients"] == [deputy.id]


async def test_a_disabled_holder_with_a_deputy_does_not_stop_the_contract(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    holder, deputy = staff["accountant"], staff["registrar"]
    await cover(container, holder.id, deputy.id)
    async with container.session_factory() as session, session.begin():
        await session.execute(text("UPDATE employees SET is_active = false WHERE crm_user_id = :a"), {"a": holder.id})
    approval_id = await _open_contract_without_listing_the_holder(client, container, staff)
    assert (await _decide(client, deputy, approval_id)).status_code == 200


async def _open_contract_without_listing_the_holder(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> str:
    await _grant_director(client, staff)
    await deliver_erp(client, container, _request(staff))
    [row] = await _rows(client, staff["registrar"])
    return str(row["id"])

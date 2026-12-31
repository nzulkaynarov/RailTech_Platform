"""SIGN-DEPUTY-3 (owner decision 2026-12-31): a replacement hands the task over and takes no right away; whoever put a
visa for an absent one does not sign that document."""

from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.container import Container
from tests.conftest import FakeClock
from tests.domain import Person, deliver_erp, outbox
from tests.test_commercial_signing import URL_AUTHORITIES, _grant_director, _open_ids, _pass_visas, _request
from tests.test_deputy_acting import EXPIRED, cover

pytestmark = pytest.mark.pg


async def _decide(client: httpx.AsyncClient, who: Person, approval_id: str, **body: str) -> httpx.Response:
    return await client.post(
        f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve", **body}, headers=who.headers
    )


async def _rows(client: httpx.AsyncClient, who: Person) -> list[dict[str, Any]]:
    resp = await client.get("/api/v1/approvals", params={"template": ["signing"]}, headers=who.headers)
    assert resp.status_code == 200, resp.text
    return list(resp.json()["items"])


async def _card(client: httpx.AsyncClient, who: Person, approval_id: str) -> dict[str, Any]:
    resp = await client.get(f"/api/v1/approvals/{approval_id}", headers=who.headers)
    assert resp.status_code == 200, resp.text
    return dict(resp.json())


async def _waiting(client: httpx.AsyncClient, who: Person) -> dict[str, Any]:
    resp = await client.get(
        "/api/v1/signing/waiting", params={"kind": "contract", "object_id": 500}, headers=who.headers
    )
    assert resp.status_code == 200, resp.text
    return dict(resp.json())


async def _grant(client: httpx.AsyncClient, staff: dict[str, Person], who: str) -> None:
    body = {"crm_user_id": staff[who].id, "kinds": ["contract"], "basis": "charter", "valid_from": "2026-01-01"}
    created = await client.post(URL_AUTHORITIES, json=body, headers=staff["admin"].headers)
    assert created.status_code == 201, created.text


async def _signed_by(container: Container) -> list[tuple[str, int | None]]:
    events = await outbox(container, "signing.decided")
    return [(e["data"]["decision"], e["data"]["signer"]["crm_user_id"]) for e in events]


# --- rule 1: the replaced signer signs -----------------------------------------------------------------------------


@pytest.mark.parametrize("deputy_has_authority", [True, False])
async def test_the_replaced_signer_signs_himself(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person], deputy_has_authority: bool
) -> None:
    director, deputy = staff["director"], staff["registrar"]
    await _grant_director(client, staff)
    if deputy_has_authority:
        await _grant(client, staff, "registrar")
    await deliver_erp(client, container, _request(staff))
    [approval_id] = await _open_ids(client, staff)
    await _pass_visas(client, staff, approval_id)
    await cover(container, director.id, deputy.id)

    [row] = await _rows(client, director)
    assert (row["block"], row["signature_bar"], row["acting_for"]) == (None, None, None)
    card = await _card(client, director, approval_id)
    assert card["can_decide"] and "approve" in card["allowed_decisions"]
    waiting = await _waiting(client, director)
    assert waiting["block"] is None and waiting["approval_id"] == approval_id
    # the deputy's view stays: he sees why the step is not his and cannot decide it
    [theirs] = await _rows(client, deputy)
    assert theirs["block"]["cause"] == ("assigned" if deputy_has_authority else "no_authority")
    assert "подписать может только сам" in theirs["block"]["message"]
    assert (await _decide(client, deputy, approval_id)).status_code in (403, 404)

    signed = await _decide(client, director, approval_id)

    assert signed.status_code == 200, signed.text
    assert await _signed_by(container) == [("signed", director.id)]
    async with container.session_factory() as session:
        behalf = await session.scalar(
            text("SELECT count(*) FROM journal WHERE action = 'approval.decided' AND on_behalf_of_crm_user_id = :i"),
            {"i": director.id},
        )
    assert behalf == 0  # recorded as his own


async def test_a_request_sent_while_the_only_signer_is_replaced_reaches_him(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    director = staff["director"]
    await _grant_director(client, staff)
    await cover(container, director.id, staff["registrar"].id)
    request = {**_request(staff), "time": "2026-10-26T08:00:00Z"}
    del request["data"]["requested_signer"]

    await deliver_erp(client, container, request)

    assert await outbox(container, "signing.decided") == []
    [approval_id] = await _open_ids(client, staff)
    await _pass_visas(client, staff, approval_id)
    assert (await _decide(client, director, approval_id)).status_code == 200


async def test_a_request_without_a_named_signer_still_goes_to_the_deputy_with_authority(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    director, deputy = staff["director"], staff["registrar"]
    await _grant_director(client, staff)
    await _grant(client, staff, "registrar")
    await cover(container, director.id, deputy.id)
    request = {**_request(staff), "time": "2026-10-26T08:00:00Z"}
    del request["data"]["requested_signer"]

    await deliver_erp(client, container, request)

    [approval_id] = await _open_ids(client, staff)
    await _pass_visas(client, staff, approval_id)
    assert (await _waiting(client, staff["manager"]))["people"][0]["crm_user_id"] == deputy.id


async def test_a_switched_off_signer_is_still_refused(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    director = staff["director"]
    await _grant_director(client, staff)
    await cover(container, director.id, staff["registrar"].id)
    async with container.session_factory() as session, session.begin():
        await session.execute(text("UPDATE employees SET is_active = false WHERE crm_user_id = :i"), {"i": director.id})

    await deliver_erp(client, container, {**_request(staff), "time": "2026-10-26T08:00:00Z"})

    [event] = await outbox(container, "signing.decided")
    assert event["data"]["decision"] == "rejected"
    assert "сотрудник отключён" in event["data"]["comment"]


async def test_after_the_replacement_nothing_is_said(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person], clock: FakeClock
) -> None:
    director, deputy = staff["director"], staff["registrar"]
    await _grant_director(client, staff)
    await deliver_erp(client, container, _request(staff))
    [approval_id] = await _open_ids(client, staff)
    await _pass_visas(client, staff, approval_id)
    await cover(container, director.id, deputy.id, EXPIRED)

    assert (await _waiting(client, staff["manager"]))["block"] is None
    assert await _rows(client, deputy) == []
    assert (await _decide(client, director, approval_id)).status_code == 200


# --- rule 2: a visa for the replaced person and the signature are different people ----------------------------------


async def _visa_then_sign(
    client: httpx.AsyncClient,
    container: Container,
    staff: dict[str, Person],
    *,
    signer: str,
    replaced: str = "accountant",
) -> str:
    """`signer` puts the visa of the absent `replaced`, the lawyer his own; the signature is then `signer`'s."""
    await cover(container, staff[replaced].id, staff[signer].id)
    await deliver_erp(client, container, _request(staff))
    [approval_id] = await _open_ids(client, staff)
    await _pass_visas(client, {**staff, replaced: staff[signer]}, approval_id)
    return str(approval_id)


async def test_the_deputy_visa_bars_the_signature_of_the_same_document(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    director, accountant, keeper = staff["director"], staff["accountant"], staff["admin"]
    await _grant_director(client, staff)
    approval_id = await _visa_then_sign(client, container, staff, signer="director")

    # before pressing: not offered, and said why
    [row] = await _rows(client, director)
    bar = row["signature_bar"]
    assert [p["crm_user_id"] for p in bar["visas_for"]] == [accountant.id]
    assert [p["crm_user_id"] for p in bar["own_visa_by"]] == [accountant.id]
    assert bar["other_signers"] == [] and [p["crm_user_id"] for p in bar["grant_by"]] == [keeper.id]
    card = await _card(client, director, approval_id)
    assert card["allowed_decisions"] == ["return", "reject"] and card["signature_bar"] == bar
    for who in (director, staff["manager"]):
        assert (await _waiting(client, who))["signature_bar"] == bar
    [notice] = [
        n["data"]
        for n in await outbox(container, "document.notice_requested")
        if n["data"]["kind"] == "sign_commercial"
    ]
    assert notice["title"].startswith("Откройте:") and accountant.name in notice["subtitle"]

    refused = await _decide(client, director, approval_id)

    assert refused.status_code == 409, refused.text
    assert refused.json()["details"]["reason"] == "own_deputy_visa"
    words = refused.json()["message"]
    assert f"Вы поставили визу за {accountant.name}" in words
    assert f"визу поставит сам {accountant.name}" in words and keeper.name in words
    assert await outbox(container, "signing.decided") == []
    assert (await _decide(client, director, approval_id, decision="reject", comment="заново")).status_code == 200


async def test_the_bar_names_who_else_may_be_chosen(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _grant_director(client, staff)
    await _grant(client, staff, "manager")
    await _visa_then_sign(client, container, staff, signer="director")

    bar = (await _waiting(client, staff["director"]))["signature_bar"]

    assert [p["crm_user_id"] for p in bar["other_signers"]] == [staff["manager"].id]
    assert bar["grant_by"] == [] and staff["manager"].name in bar["message"]


async def test_a_deputy_who_got_the_signature_is_told_whose_replacement_to_end(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    director, deputy = staff["director"], staff["registrar"]
    await _grant_director(client, staff)
    await _grant(client, staff, "registrar")
    await cover(container, director.id, deputy.id)
    await cover(container, staff["accountant"].id, deputy.id)
    request = {**_request(staff), "time": "2026-10-26T08:00:00Z"}
    del request["data"]["requested_signer"]
    await deliver_erp(client, container, request)
    [approval_id] = await _open_ids(client, staff)
    await _pass_visas(client, {**staff, "accountant": deputy}, approval_id)

    bar = (await _waiting(client, deputy))["signature_bar"]

    assert [p["crm_user_id"] for p in bar["end_replacement_by"]] == [director.id]
    assert (await _decide(client, deputy, approval_id)).json()["details"]["reason"] == "own_deputy_visa"


async def test_ones_own_visa_does_not_bar_the_signature(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    director = staff["director"]
    await _grant_director(client, staff)
    async with container.session_factory() as session, session.begin():
        await session.execute(
            text(
                "UPDATE employees SET permissions_eds = array_append(permissions_eds, 'approvals.visa_finance') "
                "WHERE crm_user_id = :i"
            ),
            {"i": director.id},
        )
    await cover(container, staff["accountant"].id, director.id)
    await deliver_erp(client, container, _request(staff))
    [approval_id] = await _open_ids(client, staff)
    await _pass_visas(client, {**staff, "accountant": director}, approval_id)

    assert (await _waiting(client, director))["signature_bar"] is None
    assert (await _decide(client, director, approval_id)).status_code == 200


async def test_a_new_round_starts_clean(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    director = staff["director"]
    await _grant_director(client, staff)
    old = await _visa_then_sign(client, container, staff, signer="director")
    assert (await _decide(client, director, old, decision="reject", comment="заново")).status_code == 200

    again = {**_request(staff), "id": "0c6f1f4e-3a51-4f57-9d0c-9f4d6b9d9a11", "time": "2026-11-08T09:00:00Z"}
    await deliver_erp(client, container, again)
    [approval_id] = await _open_ids(client, staff)
    await _pass_visas(client, staff, approval_id)  # this time the accountant puts the visa himself

    assert (await _waiting(client, director))["signature_bar"] is None
    assert (await _decide(client, director, approval_id)).status_code == 200

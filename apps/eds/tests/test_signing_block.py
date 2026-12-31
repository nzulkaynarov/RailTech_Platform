"""SIGN-DEPUTY-2: a replaced signer whose deputy has no authority stops the signature (the rule is unchanged).

Every place where a person meets that state says why it stands, who can fix it and what to do.
"""

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.container import Container
from tests.conftest import FakeClock
from tests.domain import Person, deliver_erp, outbox
from tests.test_commercial_signing import URL_AUTHORITIES, _grant_director, _open_ids, _pass_visas, _request
from tests.test_deputy_acting import EXPIRED, cover
from tests.test_obl1_off_system_signer import _options
from tests.test_sc9_signing import card, draft_of, grant, hand_over

pytestmark = pytest.mark.pg


def assert_words(message: str, signer: Person, deputy: Person, keeper: Person) -> None:
    assert f"{signer.name} замещён по 26.10.2026: подписать может только сам {signer.name}" in message
    assert f"У заместителя {deputy.name} нет права подписи" in message
    assert keeper.name in message and "Права подписи" in message  # who can give the deputy an authority


async def _decide(client: httpx.AsyncClient, who: Person, approval_id: str) -> httpx.Response:
    return await client.post(
        f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"}, headers=who.headers
    )


async def _rows(client: httpx.AsyncClient, who: Person) -> list[dict[str, Any]]:
    resp = await client.get("/api/v1/approvals", params={"template": ["signing"]}, headers=who.headers)
    assert resp.status_code == 200, resp.text
    return list(resp.json()["items"])


async def _waiting(client: httpx.AsyncClient, who: Person) -> dict[str, Any]:
    resp = await client.get(
        "/api/v1/signing/waiting", params={"kind": "contract", "object_id": 500}, headers=who.headers
    )
    assert resp.status_code == 200, resp.text
    return dict(resp.json())


async def _open_then_replace(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person], deputy: str
) -> str:
    await _grant_director(client, staff)
    await deliver_erp(client, container, _request(staff))
    [approval_id] = await _open_ids(client, staff)
    await _pass_visas(client, staff, approval_id)
    await cover(container, staff["director"].id, staff[deputy].id)
    return str(approval_id)


async def test_the_open_step_says_to_the_sender_and_the_deputy_why_it_is_not_the_deputys(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    director, deputy, keeper = staff["director"], staff["registrar"], staff["admin"]
    approval_id = await _open_then_replace(client, container, staff, "registrar")

    block = (await _waiting(client, staff["manager"]))["block"]
    assert (block["signer"]["crm_user_id"], block["deputy"]["crm_user_id"]) == (director.id, deputy.id)
    assert block["until"] == "2026-10-26" and block["cause"] == "no_authority"
    assert [p["crm_user_id"] for p in block["grant_by"]] == [keeper.id]
    [row] = await _rows(client, deputy)
    assert row["id"] == approval_id
    assert_words(row["block"]["message"], director, deputy, keeper)
    assert (await _waiting(client, director))["block"] is None
    assert (await _decide(client, deputy, approval_id)).status_code in (403, 404)


async def test_a_deputy_with_authority_is_told_the_step_stays_with_the_absent_holder(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    body = {
        "crm_user_id": staff["registrar"].id,
        "kinds": ["contract"],
        "basis": "charter",
        "valid_from": "2026-01-01",
    }
    created = await client.post(URL_AUTHORITIES, json=body, headers=staff["admin"].headers)
    assert created.status_code == 201, created.text
    await _open_then_replace(client, container, staff, "registrar")

    block = (await _waiting(client, staff["manager"]))["block"]

    assert block["cause"] == "assigned"
    assert "назначен лично" in block["message"] and "отправят снова" in block["message"]


async def test_the_deputys_limit_never_leaves_the_registry(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    deputy = staff["registrar"]
    body = {
        "crm_user_id": deputy.id,
        "kinds": ["quote", "contract", "invoice", "act"],
        "basis": "charter",
        "valid_from": "2026-01-01",
        "limit_amount": "1234567.00",
        "limit_currency": "UZS",
    }
    created = await client.post(URL_AUTHORITIES, json=body, headers=staff["admin"].headers)
    assert created.status_code == 201, created.text
    await _open_then_replace(client, container, staff, "registrar")

    waiting = await _waiting(client, staff["manager"])
    gap = await client.get(
        "/api/v1/signing/replacement-gap",
        params={"crm_user_id": staff["director"].id, "deputy_crm_user_id": deputy.id},
        headers=staff["manager"].headers,
    )
    await deliver_erp(client, container, {**_request(staff), "time": "2026-10-26T08:00:00Z"})
    events = await outbox(container, "signing.decided")

    assert waiting["block"]["cause"] == "limit" and gap.json()["cause"] == "limit"
    assert "Лимит права подписи заместителя" in waiting["block"]["message"]
    for told in (str(waiting), gap.text, str(await _rows(client, deputy)), str(events)):
        assert "1234567" not in told and "1 234 567" not in told and "1\xa0234\xa0567" not in told


async def test_the_block_ends_with_the_replacement(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    director, deputy = staff["director"], staff["registrar"]
    await _open_then_replace(client, container, staff, "registrar")

    await cover(container, director.id, deputy.id, EXPIRED)

    assert (await _waiting(client, staff["manager"]))["block"] is None
    assert await _rows(client, deputy) == []


@pytest.mark.parametrize(
    ("moment", "away"),
    [
        (datetime(2026, 10, 25, 20, 0, tzinfo=UTC), True),  # 01:00 of 26.10 in Tashkent: the replacement has begun
        (datetime(2026, 10, 26, 20, 0, tzinfo=UTC), False),  # 01:00 of 27.10: it is over
    ],
)
async def test_at_night_the_day_is_the_company_day_and_not_the_utc_one(
    client: httpx.AsyncClient,
    container: Container,
    staff: dict[str, Person],
    clock: FakeClock,
    moment: datetime,
    away: bool,
) -> None:
    director = staff["director"]
    approval_id = await _open_then_replace(client, container, staff, "registrar")
    await cover(container, director.id, staff["registrar"].id, ("2026-10-26", "2026-10-26"))
    clock.set(moment)

    assert ((await _waiting(client, staff["manager"]))["block"] is not None) is away
    assert (await _decide(client, director, approval_id)).status_code == 200


async def test_the_replaced_holder_stays_in_the_paper_signer_list(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    director, deputy = staff["director"], staff["registrar"]
    await _grant_director(client, staff)
    await cover(container, director.id, deputy.id)

    found = await _options(client)

    assert [p["crm_user_id"] for p in found["signers"]] == [director.id]
    assert found.get("blocked", []) == []


async def test_the_replaced_holder_signs_the_letter_handed_to_him(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    director, deputy, author = staff["director"], staff["registrar"], staff["manager"]
    await grant(client, staff, "director")
    doc = await draft_of(client, author)
    await hand_over(client, author, doc["id"])
    await cover(container, director.id, deputy.id)

    signing = (await card(client, director, doc["id"]))["signing"]
    assert signing["can_sign"] is True and signing["block"] is None
    assert signing["signer"]["crm_user_id"] == director.id


@pytest.mark.parametrize(("deputy_kinds", "gap"), [([], True), (["contract"], True), (["letter_out"], False)])
async def test_saving_a_replacement_can_warn_that_the_deputy_cannot_sign(
    client: httpx.AsyncClient,
    container: Container,
    staff: dict[str, Person],
    deputy_kinds: list[str],
    gap: bool,
) -> None:
    director, deputy = staff["director"], staff["registrar"]
    await grant(client, staff, "director")
    if deputy_kinds:
        await grant(client, staff, "registrar", kinds=deputy_kinds)

    found = await client.get(
        "/api/v1/signing/replacement-gap",
        params={"crm_user_id": director.id, "deputy_crm_user_id": deputy.id},
        headers=staff["manager"].headers,
    )

    assert found.status_code == 200, found.text
    assert found.json()["gap"] is gap
    assert [p["crm_user_id"] for p in found.json()["grant_by"]] == ([staff["admin"].id] if gap else [])


async def test_an_ended_replacement_never_sends_the_deputy_to_a_disabled_holder(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    holder, deputy = staff["accountant"], staff["registrar"]
    await cover(container, holder.id, deputy.id)
    await _grant_director(client, staff)
    await deliver_erp(client, container, _request(staff))
    [approval_id] = await _open_ids(client, staff)
    await cover(container, holder.id, deputy.id, EXPIRED)
    async with container.session_factory() as session, session.begin():
        await session.execute(text("UPDATE employees SET is_active = false WHERE crm_user_id = :a"), {"a": holder.id})

    refused = await _decide(client, deputy, approval_id)

    assert refused.status_code == 403, refused.text
    assert refused.json()["details"].get("holder") is None


async def test_a_letter_somebody_else_can_sign_has_no_block(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    director, deputy, author, other = staff["director"], staff["registrar"], staff["manager"], staff["accountant"]
    await grant(client, staff, "director")
    await grant(client, staff, "accountant")
    doc = await draft_of(client, author)
    await hand_over(client, author, doc["id"])
    await cover(container, director.id, deputy.id)

    for who in (author, director):
        signing = (await card(client, who, doc["id"]))["signing"]
        assert signing["block"] is None
        assert signing["signer"]["crm_user_id"] == other.id
    own = (await card(client, director, doc["id"]))["signing"]
    assert own["can_sign"] is True  # SIGN-DEPUTY-3: the replacement takes no right away

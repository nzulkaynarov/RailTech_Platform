"""SIGN-DEPUTY-3 (owner decision 2026-12-31): a replacement hands the task over and takes no right away; whoever put a
visa for an absent one does not sign that document."""

from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.container import Container
from tests.conftest import FakeClock
from tests.domain import Person, deliver_erp, outbox, validate
from tests.test_commercial_signing import URL_AUTHORITIES, _grant_director, _open_ids, _pass_visas, _request
from tests.test_deputy_acting import EXPIRED, cover
from tests.test_letterhead_letters import deliver_letterhead
from tests.test_obl1_off_system_signer import PERSON_ID, SERVICE, _options, charter, seed_person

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
    version: int = 4,
) -> str:
    """`signer` puts the visa of the absent `replaced`, the lawyer his own; the signature is then `signer`'s."""
    await cover(container, staff[replaced].id, staff[signer].id)
    request = _request(staff)
    request["data"]["object"]["version"] = version
    await deliver_erp(client, container, request)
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


async def test_without_a_window_to_choose_nobody_else_is_named(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    director, manager, accountant = staff["director"], staff["manager"], staff["accountant"]
    await _grant_director(client, staff)
    await _grant(client, staff, "manager")
    await cover(container, manager.id, staff["registrar"].id)  # replaced: nameable, never taken without asking
    await _visa_then_sign(client, container, staff, signer="director")

    bar = (await _waiting(client, director))["signature_bar"]

    assert (bar["choosable"], bar["other_signers"], bar["grant_by"]) == (False, [], [])
    assert "выбрать" not in bar["message"] and f"визу поставит сам {accountant.name}" in bar["message"]


@pytest.mark.parametrize("kind", ["contract", "invoice"])
async def test_a_person_without_an_account_is_no_way_out_for_an_invoice(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person], kind: str
) -> None:
    director, keeper = staff["director"], staff["admin"]
    await deliver_letterhead(client, container)  # a person holds a right only when linked to our company
    await seed_person(client, container)
    for body in (charter(PERSON_ID, kind), {**charter(PERSON_ID, kind), "crm_user_id": director.id}):
        if "crm_user_id" in body:
            del body["erp_person_id"]
        created = await client.post(URL_AUTHORITIES, json=body, headers=keeper.headers)
        assert created.status_code == 201, created.text
    await cover(container, staff["accountant"].id, director.id)
    request = _request(staff)
    request["data"]["object"]["kind"] = kind
    await deliver_erp(client, container, request)
    [approval_id] = await _open_ids(client, staff)
    for who in ("accountant", "lawyer") if kind == "contract" else ("accountant",):
        visa = staff["director"] if who == "accountant" else staff[who]
        assert (await _decide(client, visa, approval_id)).status_code == 200

    [row] = await _rows(client, director)
    bar = row["signature_bar"]

    named = ["Анна Пример"] if kind == "contract" else []
    assert bar["off_system_signers"] == named and ("Анна Пример" in bar["message"]) is bool(named)
    assert [p["crm_user_id"] for p in bar["grant_by"]] == ([] if named else [keeper.id])


# --- rule 2 the other way round: recorded as the signer first ------------------------------------------------------


@pytest.mark.parametrize("named", [True, False])
async def test_the_recorded_signer_puts_no_visa_for_another(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person], named: bool
) -> None:
    director, accountant = staff["director"], staff["accountant"]
    await _grant_director(client, staff)
    await cover(container, accountant.id, director.id)
    request = _request(staff)
    request["data"]["recorded_signer"] = {"crm_user_id": director.id}  # the schema asks for the account only
    if named:
        request["data"]["recorded_signer"]["name"] = director.name
    await deliver_erp(client, container, request)
    [approval_id] = await _open_ids(client, staff)

    [row] = await _rows(client, director)
    assert row["visa_bars_signature"] is False
    assert (await _card(client, director, approval_id))["visa_bars_signature"] is False
    refused = await _decide(client, director, approval_id)

    assert refused.status_code == 409, refused.text
    assert refused.json()["details"]["reason"] == "recorded_signer_visa"
    words = refused.json()["message"]
    assert f"визу за {accountant.name} поставить не можете" in words and "другой заместитель" in words
    # the holder puts the visa himself, and the refusal of the other kind of decision stays open
    assert (await _decide(client, accountant, approval_id)).status_code == 200


async def test_the_recorded_signer_may_put_his_own_visa(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    accountant = staff["accountant"]
    await _grant_director(client, staff)
    request = _request(staff)
    request["data"]["recorded_signer"] = {"crm_user_id": accountant.id, "name": accountant.name}
    await deliver_erp(client, container, request)
    [approval_id] = await _open_ids(client, staff)

    assert (await _decide(client, accountant, approval_id)).status_code == 200


@pytest.mark.parametrize("kind", ["contract", "invoice"])
async def test_a_barred_deputy_is_told_who_else_can_sign_this_step(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person], kind: str
) -> None:
    director, deputy = staff["director"], staff["registrar"]
    for who in (director, deputy):
        body = {"crm_user_id": who.id, "kinds": [kind], "basis": "charter", "valid_from": "2026-01-01"}
        assert (await client.post(URL_AUTHORITIES, json=body, headers=staff["admin"].headers)).status_code == 201
    await cover(container, director.id, deputy.id)
    await cover(container, staff["accountant"].id, deputy.id)
    request = {**_request(staff), "time": "2026-10-26T08:00:00Z"}
    request["data"]["object"]["kind"] = kind
    del request["data"]["requested_signer"]
    await deliver_erp(client, container, request)
    [approval_id] = await _open_ids(client, staff)
    for role in ("accountant", "lawyer") if kind == "contract" else ("accountant",):
        visa_by = deputy if role == "accountant" else staff[role]
        assert (await _decide(client, visa_by, approval_id)).status_code == 200

    [row] = await _rows(client, deputy)
    bar = row["signature_bar"]
    refused = await _decide(client, deputy, approval_id)
    assert refused.json()["details"]["reason"] == "own_deputy_visa"
    words = refused.json()["message"]

    if kind == "invoice":  # no button takes the step back there: refusing and sending again stays the exit
        assert bar["holder_signs"] is None and "Откажите в подписи" in words
        assert [p["crm_user_id"] for p in bar["end_replacement_by"]] == [director.id]
        return
    assert bar["holder_signs"]["crm_user_id"] == director.id and bar["deputy_signs"] is None
    assert (bar["own_visa_by"], bar["other_signers"], bar["grant_by"], bar["end_replacement_by"]) == ([], [], [], [])
    assert f"Подписать может {director.name}." in words and "ткаж" not in words
    assert (await _waiting(client, staff["manager"]))["signature_bar"]["holder_signs"] == bar["holder_signs"]
    assert (await _decide(client, director, approval_id)).status_code == 200


@pytest.mark.parametrize("deputy_barred", [False, True])
async def test_a_barred_holder_whose_deputy_holds_the_step_is_told_who_signs(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person], deputy_barred: bool
) -> None:
    director, deputy = staff["director"], staff["registrar"]
    await _grant_director(client, staff)
    await _grant(client, staff, "registrar")
    await cover(container, director.id, deputy.id)
    await cover(container, staff["accountant"].id, director.id)
    visas_by = {**staff, "accountant": director}
    if deputy_barred:
        await cover(container, staff["lawyer"].id, deputy.id)
        visas_by["lawyer"] = deputy
    request = {**_request(staff), "time": "2026-10-26T08:00:00Z"}
    del request["data"]["requested_signer"]
    await deliver_erp(client, container, request)
    [approval_id] = await _open_ids(client, staff)
    await _pass_visas(client, visas_by, approval_id)

    [row] = await _rows(client, director)
    bar = row["signature_bar"]
    assert row["held_by"]["crm_user_id"] == deputy.id
    refused = await _decide(client, director, approval_id)
    assert refused.json()["details"]["reason"] == "own_deputy_visa"
    words = refused.json()["message"]

    if deputy_barred:  # nobody to wait for: the refusal and the new round stay the way out
        assert bar["deputy_signs"] is None and "Откажите в подписи" in words
        return
    assert bar["deputy_signs"]["crm_user_id"] == deputy.id
    assert (bar["own_visa_by"], bar["other_signers"], bar["grant_by"], bar["end_replacement_by"]) == ([], [], [], [])
    assert f"Подписывает заместитель: {deputy.name}." in words and "ткаж" not in words
    assert (await _card(client, director, approval_id))["signature_bar"] == bar
    assert (await _decide(client, deputy, approval_id)).status_code == 200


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


# --- sent while the signer is already replaced -----------------------------------------------------------------------


async def _sent_during_replacement(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person], *, signer: str | None = None
) -> str:
    request = {**_request(staff), "time": "2026-10-26T08:00:00Z"}
    if signer is None:
        del request["data"]["requested_signer"]
    else:
        who = staff[signer]
        request["data"]["requested_signer"] = {"crm_user_id": who.id, "name": who.name, "position": "Директор"}
    await deliver_erp(client, container, request)
    [approval_id] = await _open_ids(client, staff)
    await _pass_visas(client, staff, approval_id)
    return str(approval_id)


async def _check(client: httpx.AsyncClient, crm_user_id: int, **extra: Any) -> dict[str, Any]:
    body = {"kind": "contract", "signer": {"crm_user_id": crm_user_id}, **extra}
    response = await client.post("/api/v1/service/signing/paper-signers/check", json=body, headers=SERVICE)
    assert response.status_code == 200, response.text
    validate("SigningPaperSignerCheck", response.json())
    return dict(response.json())


async def _paper(client: httpx.AsyncClient, **params: Any) -> list[dict[str, Any]]:
    return list((await _options(client, **params))["signers"])


@pytest.mark.parametrize("others", ["deputy_with_authority", "third_holder", "nobody"])
async def test_the_replaced_signer_is_offered_and_can_be_named(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person], others: str
) -> None:
    director, deputy, third = staff["director"], staff["registrar"], staff["manager"]
    await _grant_director(client, staff)
    if others != "nobody":
        await _grant(client, staff, "registrar" if others == "deputy_with_authority" else "manager")
    await cover(container, director.id, deputy.id)

    listed = {s["crm_user_id"]: s for s in await _paper(client, on_date="2026-10-26")}

    mine = listed[director.id]
    assert mine["by_default"] is (others == "nobody")
    assert (mine["replaced"]["by"]["crm_user_id"], mine["replaced"]["until"]) == (deputy.id, "2026-10-26")
    assert [i for i, s in listed.items() if s["by_default"]] == [
        {"deputy_with_authority": deputy.id, "third_holder": third.id, "nobody": director.id}[others]
    ]
    checked = await _check(client, director.id, on_date="2026-10-26")
    assert checked["allowed"] is True

    approval_id = await _sent_during_replacement(client, container, staff, signer="director")

    [row] = await _rows(client, director)
    assert row["id"] == approval_id and row["held_by"] is None
    assert (await _decide(client, director, approval_id)).status_code == 200
    assert await _signed_by(container) == [("signed", director.id)]


@pytest.mark.parametrize("first", ["director", "registrar"])
async def test_the_replaced_signer_takes_the_signature_that_sits_with_the_deputy(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person], first: str
) -> None:
    director, deputy = staff["director"], staff["registrar"]
    second = "registrar" if first == "director" else "director"
    await _grant_director(client, staff)
    await _grant(client, staff, "registrar")
    await cover(container, director.id, deputy.id)
    approval_id = await _sent_during_replacement(client, container, staff)

    [theirs] = await _rows(client, deputy)
    assert theirs["current_step"]["assignee"]["crm_user_id"] == deputy.id  # the default is unchanged
    [row] = await _rows(client, director)
    assert row["held_by"]["crm_user_id"] == deputy.id and row["block"] is None
    card = await _card(client, director, approval_id)
    assert card["can_decide"] and "approve" in card["allowed_decisions"]
    assert (await _waiting(client, director))["approval_id"] == approval_id

    assert (await _decide(client, staff[first], approval_id)).status_code == 200
    late = await _decide(client, staff[second], approval_id)

    assert late.status_code == 409, late.text
    assert late.json()["message"] == f"Документ уже подписал {staff[first].name}."
    assert await _signed_by(container) == [("signed", staff[first].id)]


async def test_nobody_else_takes_a_signature_over(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    director, deputy, other = staff["director"], staff["registrar"], staff["manager"]
    await _grant_director(client, staff)
    await _grant(client, staff, "registrar")
    await _grant(client, staff, "manager")
    await cover(container, director.id, deputy.id)
    approval_id = await _sent_during_replacement(client, container, staff, signer="manager")

    assert await _rows(client, director) == []  # named `other`: the step is not the deputy's
    assert (await _waiting(client, director))["approval_id"] is None
    assert (await _decide(client, director, approval_id)).status_code in (403, 404)
    assert (await _decide(client, other, approval_id)).status_code == 200


# --- a signature recorded outside the route --------------------------------------------------------------------------


async def test_a_deputy_visa_bars_a_signature_recorded_on_paper(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    director, manager, accountant = staff["director"], staff["manager"], staff["accountant"]
    await _grant_director(client, staff)
    await _grant(client, staff, "manager")
    await _visa_then_sign(client, container, staff, signer="director")
    same = {"object_id": 500, "version": 4}

    refused = await _check(client, director.id, document=same)

    assert refused["allowed"] is False and refused["reason"] == "own_deputy_visa"
    bar = refused["signature_bar"]
    assert bar["refusable"] is False and [p["crm_user_id"] for p in bar["visas_for"]] == [accountant.id]
    assert [p["crm_user_id"] for p in bar["other_signers"]] == [manager.id]
    assert f"Подписантом можно выбрать: {manager.name}." in refused["message"]
    assert "Откажите" not in refused["message"] and "откажет" not in refused["message"]
    listed = {s["crm_user_id"]: s for s in await _paper(client, **same)}
    assert listed[director.id]["signature_bar"] == bar and listed[manager.id]["signature_bar"] is None

    # another holder, another edition, no document named
    assert (await _check(client, manager.id, document=same))["allowed"] is True
    newer = {"object_id": 500, "version": 5}
    assert (await _check(client, director.id, document=newer))["allowed"] is True
    assert (await _check(client, director.id))["allowed"] is True


async def test_a_replaced_holder_is_named_among_those_who_can_sign_instead(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    director, manager, registrar = staff["director"], staff["manager"], staff["registrar"]
    await _grant_director(client, staff)
    await _grant(client, staff, "manager")
    await _grant(client, staff, "registrar")
    await cover(container, director.id, registrar.id)
    await _visa_then_sign(client, container, staff, signer="manager")

    refused = await _check(client, manager.id, document={"object_id": 500, "version": 4})

    others = {p["crm_user_id"] for p in refused["signature_bar"]["other_signers"]}
    assert others == {director.id, registrar.id}
    assert director.name in refused["message"]


async def test_two_visas_for_others_are_worded_in_the_plural(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    director = staff["director"]
    await _grant_director(client, staff)
    await cover(container, staff["accountant"].id, director.id)
    await cover(container, staff["lawyer"].id, director.id)
    await deliver_erp(client, container, _request(staff))
    [approval_id] = await _open_ids(client, staff)
    await _pass_visas(client, {**staff, "accountant": director, "lawyer": director}, approval_id)

    message = (await _waiting(client, staff["manager"]))["signature_bar"]["message"]

    assert f"визы поставят сами {staff['accountant'].name}, {staff['lawyer'].name}" in message


async def test_the_deputy_who_may_sign_is_warned_before_the_visa(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    director = staff["director"]
    await _grant_director(client, staff)
    await cover(container, staff["accountant"].id, director.id)
    await deliver_erp(client, container, _request(staff))
    [approval_id] = await _open_ids(client, staff)

    [row] = await _rows(client, director)
    assert row["visa_bars_signature"] is True
    assert (await _card(client, director, approval_id))["visa_bars_signature"] is True
    [own] = await _rows(client, staff["accountant"])
    assert own["visa_bars_signature"] is False

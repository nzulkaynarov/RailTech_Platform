"""OBL-1a: полномочие подписи у человека без учётной записи (PTY-16) — проекция людей, реестр, подбор, проверка
подписанта бумажного оригинала для ERP, связь с организацией бланка, отказ «вне системы» (pg, API)."""

import copy
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.container import Container
from tests.conftest import ERP_SERVICE_TOKEN
from tests.domain import Person, deliver_erp, outbox, validate
from tests.helpers import example
from tests.test_commercial_signing import signing_requested
from tests.test_letterhead_letters import deliver_letterhead

pytestmark = pytest.mark.pg

URL = "/api/v1/signing/authorities"
SERVICE = {"Authorization": f"Bearer {ERP_SERVICE_TOKEN}"}
PERSON_ID = 17


@pytest.fixture(autouse=True)
async def _own_letterhead(client: httpx.AsyncClient, container: Container) -> None:
    """Бланк своей организации — по нему EDS знает, с какой организацией человек должен быть связан."""
    await deliver_letterhead(client, container)


OWN_COMPANY = 1  # бланк из примера события `letterhead.updated`


def person_event(
    person_id: int = PERSON_ID,
    *,
    name: str = "Анна Пример",
    updated: str = "2026-12-13T10:00:00Z",
    company: int = OWN_COMPANY,
    position: str | None = "Директор",
) -> dict[str, Any]:
    envelope = copy.deepcopy(example("erp/person.upserted.v1"))
    data = envelope["data"]
    data["erp_person_id"] = person_id
    data["person"].update(name=name, updated_at=updated)
    data["links"] = [
        {
            "erp_contact_id": 1,
            "erp_company_id": company,
            "crm_contact_id": None,
            "position": position,
            "archived": False,
        }
    ]
    envelope["time"] = updated
    return envelope


async def seed_person(client: httpx.AsyncClient, container: Container, **kw: Any) -> int:
    envelope = person_event(**kw)
    assert await deliver_erp(client, container, envelope) == "processed"
    return int(envelope["data"]["erp_person_id"])


def charter(person: int = PERSON_ID, *kinds: str, **extra: Any) -> dict[str, Any]:
    return {
        "erp_person_id": person,
        "kinds": list(kinds) or ["contract"],
        "basis": "charter",
        "valid_from": "2026-01-01",
        **extra,
    }


async def issue(client: httpx.AsyncClient, admin: Person, **body: Any) -> dict[str, Any]:
    response = await client.post(URL, json=body, headers=admin.headers)
    assert response.status_code == 201, response.text
    validate("SigningAuthorityDetail", response.json())
    return dict(response.json())


# --- проекция людей ---------------------------------------------------------------------------------------------


async def test_person_projection_keeps_only_key_name_and_links(client: httpx.AsyncClient, container: Container) -> None:
    await seed_person(client, container)
    async with container.session_factory() as session:
        row = (await session.execute(text("SELECT * FROM people"))).mappings().one()
    assert set(row) == {"erp_person_id", "name", "links", "updated_at", "synced_at"}  # ни e-mail, ни телефона
    assert (row["erp_person_id"], row["name"]) == (PERSON_ID, "Анна Пример")


async def test_older_snapshot_is_not_applied_and_replay_is_idempotent(
    client: httpx.AsyncClient, container: Container
) -> None:
    await seed_person(client, container, name="Анна Новая", updated="2026-12-13T12:00:00Z")
    await seed_person(client, container, name="Анна Старая", updated="2026-12-13T09:00:00Z")  # более старый
    envelope = person_event(name="Анна Новая", updated="2026-12-13T12:00:00Z")  # повтор выдачи команды ERP
    assert await deliver_erp(client, container, envelope) == "processed"
    async with container.session_factory() as session:
        names = (await session.execute(text("SELECT name FROM people"))).scalars().all()
    assert names == ["Анна Новая"]


# --- реестр: выдача, ровно один держатель, отзыв, срок ------------------------------------------------------------


async def test_authority_of_a_person_without_account_is_issued_and_journal_names_the_person(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await seed_person(client, container)
    created = await issue(client, staff["admin"], **charter())
    assert created["holder"] is None
    assert created["off_system_holder"] == {
        "erp_person_id": PERSON_ID,
        "full_name": "Анна Пример",
        "position": "Директор",
    }
    details = created["journal"][0]["details"]
    assert (details["holder_name"], details["holder_position"], details["erp_person_id"]) == (
        "Анна Пример",
        "Директор",
        PERSON_ID,
    )  # имя и должность на момент выдачи
    listed = (await client.get(URL, headers=staff["admin"].headers)).json()
    validate("SigningAuthorityList", listed)
    assert [i["off_system_holder"]["full_name"] for i in listed["items"]] == ["Анна Пример"]


@pytest.mark.parametrize("holder", [{}, {"crm_user_id": 3, "erp_person_id": PERSON_ID}])
async def test_exactly_one_holder_is_required(
    client: httpx.AsyncClient, staff: dict[str, Person], holder: dict[str, Any]
) -> None:
    body = {"kinds": ["contract"], "basis": "charter", "valid_from": "2026-01-01", **holder}
    assert (await client.post(URL, json=body, headers=staff["admin"].headers)).status_code == 422


async def test_person_must_be_in_the_people_directory(client: httpx.AsyncClient, staff: dict[str, Person]) -> None:
    response = await client.post(URL, json=charter(999), headers=staff["admin"].headers)
    assert response.status_code == 422
    assert {f["field"] for f in response.json()["details"]["fields"]} == {"erp_person_id"}


async def test_database_refuses_zero_or_two_holders(client: httpx.AsyncClient, container: Container) -> None:
    for crm, person in ((None, None), (3, 17)):
        async with container.session_factory() as session:
            with pytest.raises(IntegrityError):
                await session.execute(
                    text(
                        "INSERT INTO signing_authorities (id, crm_user_id, erp_person_id, kinds, basis, valid_from, "
                        "created_by, created_at, updated_at) VALUES (gen_random_uuid(), :crm, :person, "
                        "'{contract}', 'charter', '2026-01-01', 1, now(), now())"
                    ),
                    {"crm": crm, "person": person},
                )


async def test_registry_of_people_is_only_for_the_register_keeper(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await seed_person(client, container)
    assert (await client.post(URL, json=charter(), headers=staff["director"].headers)).status_code == 403
    assert (await client.post(URL, json=charter(), headers=staff["nobody"].headers)).status_code == 403
    assert (await client.get("/api/v1/signing/people", headers=staff["director"].headers)).status_code == 403


async def test_people_picker_lists_people_of_the_own_company_only(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await seed_person(client, container, person_id=17, name="Анна Пример")
    await seed_person(client, container, person_id=18, name="Чужой Человек", company=77)
    found = await client.get("/api/v1/signing/people", headers=staff["admin"].headers)
    assert found.status_code == 200, found.text
    validate("SigningPeople", found.json())
    assert [p["full_name"] for p in found.json()["items"]] == ["Анна Пример"]


async def test_revoked_authority_stays_in_history_and_no_longer_counts(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await seed_person(client, container)
    created = await issue(client, staff["admin"], **charter())
    revoked = await client.post(
        f"{URL}/{created['id']}/revoke", json={"reason": "Доверенность отозвана"}, headers=staff["admin"].headers
    )
    assert revoked.status_code == 200 and revoked.json()["status"] == "revoked"
    options = await _options(client)
    assert options["signers"] == []
    check = await _check(client, erp_person_id=PERSON_ID)
    assert (check["allowed"], check["reason"]) == (False, "revoked")


# --- подбор и проверка подписанта ---------------------------------------------------------------------------------


async def _options(client: httpx.AsyncClient, **params: Any) -> dict[str, Any]:
    response = await client.get(
        "/api/v1/service/signing/paper-signers", params={"kind": "contract", **params}, headers=SERVICE
    )
    assert response.status_code == 200, response.text
    validate("SigningPaperSignerOptions", response.json())
    return dict(response.json())


async def _check(client: httpx.AsyncClient, *, kind: str = "contract", **signer: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"kind": kind, "signer": signer}
    if "amount" in signer:
        body["amount"], body["currency"] = signer.pop("amount"), signer.pop("currency")
    response = await client.post("/api/v1/service/signing/paper-signers/check", json=body, headers=SERVICE)
    assert response.status_code == 200, response.text
    validate("SigningPaperSignerCheck", response.json())
    return dict(response.json())


async def test_resolution_lists_the_person_marked_as_signing_off_system_but_not_as_a_candidate(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await seed_person(client, container)
    await issue(client, staff["admin"], **charter())
    response = await client.get("/api/v1/signing/resolve", params={"kind": "contract"}, headers=staff["admin"].headers)
    assert response.status_code == 200, response.text
    body = response.json()
    validate("SigningResolution", body)
    assert body["candidates"] == [] and body["resolved"] is False  # кликом подписать некому
    (found,) = body["off_system"]
    assert (found["erp_person_id"], found["signs_off_system"], found["full_name"]) == (PERSON_ID, True, "Анна Пример")
    assert any(step["code"] == "candidate_off_system" and "вне системы" in step["text"] for step in body["explanation"])


async def test_signing_request_never_goes_to_a_person_without_account(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """Человек без учётной записи — с самым сильным полномочием (без лимита): подписантом клика не бывает. Отправитель
    назвал держателя с учётной записью — маршрут открывается ему и только ему; не названного нет (это выбор, см.
    `test_an_account_holder_next_to_an_off_system_one_is_a_choice_not_a_default`)."""
    await seed_person(client, container)
    await issue(client, staff["admin"], **charter(PERSON_ID, "quote"))
    await issue(
        client,
        staff["admin"],
        crm_user_id=staff["director"].id,
        kinds=["quote"],
        basis="charter",
        valid_from="2026-01-01",
        limit_amount="900000000.00",
        limit_currency="UZS",
    )
    envelope = signing_requested(
        kind="quote",
        object_id=7,
        number="КП-7",
        signer_crm_user_id=staff["director"].id,
        signer_name=staff["director"].name,
    )
    assert await deliver_erp(client, container, envelope) == "processed"
    mine = await client.get(
        "/api/v1/approvals", params={"template": ["signing"], "status": ["open"]}, headers=staff["director"].headers
    )
    assert len(mine.json()["items"]) == 1
    assert not [d for d in await outbox(container, "signing.decided") if d["data"]["decision"] == "rejected"]


async def test_paper_signers_include_people_with_and_without_account_and_the_check_follows_the_registry(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await seed_person(client, container)
    await issue(client, staff["admin"], **charter())
    await issue(
        client,
        staff["admin"],
        crm_user_id=staff["director"].id,
        kinds=["contract"],
        basis="charter",
        valid_from="2026-01-01",
    )
    signers = (await _options(client))["signers"]
    assert {(s["crm_user_id"], s["erp_person_id"], s["signs_off_system"]) for s in signers} == {
        (None, PERSON_ID, True),
        (staff["director"].id, None, False),
    }
    assert (await _check(client, erp_person_id=PERSON_ID))["allowed"] is True
    assert (await _check(client, crm_user_id=staff["director"].id))["allowed"] is True
    outsider = await _check(client, erp_person_id=555)
    assert (outsider["allowed"], outsider["reason"]) == (False, "no_authority")
    wrong_kind = await _check(client, kind="act", erp_person_id=PERSON_ID)
    assert wrong_kind["allowed"] is False


async def test_expired_authority_and_amount_over_the_limit_are_refused_in_words(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await seed_person(client, container, person_id=17)
    await seed_person(client, container, person_id=19, name="Борис Образцов")
    await issue(client, staff["admin"], **charter(17, "contract", valid_to="2026-02-01"))  # срок вышел
    await issue(client, staff["admin"], **charter(19, "contract", limit_amount="1000.00", limit_currency="UZS"))
    expired = await _check(client, erp_person_id=17)
    assert (expired["allowed"], expired["reason"]) == (False, "expired")
    assert "закончилось" in expired["message"]
    over = await _check(client, erp_person_id=19, amount="5000.00", currency="UZS")
    assert (over["allowed"], over["reason"]) == (False, "limit_exceeded")
    assert (await _check(client, erp_person_id=19, amount="900.00", currency="UZS"))["allowed"] is True


async def test_service_paths_need_the_erp_token(client: httpx.AsyncClient, staff: dict[str, Person]) -> None:
    assert (await client.get("/api/v1/service/signing/paper-signers", params={"kind": "contract"})).status_code == 401
    assert (
        await client.post(
            "/api/v1/service/signing/paper-signers/check",
            json={"kind": "contract", "signer": {"erp_person_id": 1}},
            headers=staff["admin"].headers,
        )
    ).status_code == 401
    assert (
        await client.post(
            "/api/v1/service/signing/paper-signers/check", json={"kind": "contract", "signer": {}}, headers=SERVICE
        )
    ).status_code == 422


# --- подпись кликом: человек без учётной записи не получает запрос, порядок кандидатов прежний ----------------------


async def test_a_sole_off_system_holder_gets_no_request_and_the_document_says_so(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """`requested_signer=None`, единственный держатель — человек без учётной записи: запрос никому не уходит."""
    await seed_person(client, container)
    await issue(client, staff["admin"], **charter(PERSON_ID, "quote"))
    envelope = signing_requested(kind="quote", object_id=31, number="КП-31")
    envelope["data"]["requested_signer"] = None
    assert await deliver_erp(client, container, envelope) == "processed"
    decided = (await outbox(container, "signing.decided"))[-1]["data"]
    assert decided["decision"] == "rejected"
    assert "вне системы" in decided["comment"] and "Анна Пример" in decided["comment"]
    open_routes = await client.get(
        "/api/v1/approvals", params={"template": ["signing"], "status": ["open"]}, headers=staff["director"].headers
    )
    assert open_routes.json()["items"] == []


async def test_an_account_holder_next_to_an_off_system_one_is_a_choice_not_a_default(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """Держателей двое (один вне системы): подписанта не выбирает ни порядок, ни «у кого есть учётная запись»."""
    await seed_person(client, container)
    await issue(client, staff["admin"], **charter(PERSON_ID, "quote"))
    await issue(
        client,
        staff["admin"],
        crm_user_id=staff["director"].id,
        kinds=["quote"],
        basis="charter",
        valid_from="2026-01-01",
    )
    envelope = signing_requested(kind="quote", object_id=32, number="КП-32")
    envelope["data"]["requested_signer"] = None
    assert await deliver_erp(client, container, envelope) == "processed"
    decided = (await outbox(container, "signing.decided"))[-1]["data"]
    assert decided["decision"] == "rejected" and "Выберите подписанта" in decided["comment"]
    assert "Анна Пример" in decided["comment"] and staff["director"].name in decided["comment"]
    open_routes = await client.get(
        "/api/v1/approvals", params={"template": ["signing"], "status": ["open"]}, headers=staff["director"].headers
    )
    assert open_routes.json()["items"] == []
    named = signing_requested(
        kind="quote",
        object_id=33,
        number="КП-33",
        signer_crm_user_id=staff["director"].id,
        signer_name=staff["director"].name,
    )
    assert await deliver_erp(client, container, named) == "processed"
    opened = await client.get(
        "/api/v1/approvals", params={"template": ["signing"], "status": ["open"]}, headers=staff["director"].headers
    )
    assert len(opened.json()["items"]) == 1


# --- организация и архив -----------------------------------------------------------------------------------------


async def _archive(client: httpx.AsyncClient, container: Container, **kw: Any) -> None:
    envelope = person_event(updated="2026-12-14T10:00:00Z", **kw)
    envelope["data"]["links"][0]["archived"] = True
    assert await deliver_erp(client, container, envelope) == "processed"


async def test_a_person_of_another_organization_cannot_be_given_authority(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await seed_person(client, container, company=OWN_COMPANY + 1)
    response = await client.post(URL, json=charter(), headers=staff["admin"].headers)
    assert response.status_code == 422, response.text
    assert "not_linked" in response.text


async def test_an_archived_person_cannot_be_given_authority(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await seed_person(client, container)
    await _archive(client, container)
    response = await client.post(URL, json=charter(), headers=staff["admin"].headers)
    assert response.status_code == 422, response.text
    assert "not_linked" in response.text


async def test_archived_after_grant_the_check_refuses_and_the_person_is_not_offered(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await seed_person(client, container)
    await issue(client, staff["admin"], **charter())
    assert (await _check(client, erp_person_id=PERSON_ID))["allowed"] is True
    await _archive(client, container)
    refused = await _check(client, erp_person_id=PERSON_ID)
    assert refused["allowed"] is False and refused["reason"] == "holder_unlinked"
    assert "связи" in refused["message"]
    assert (await _options(client))["signers"] == []
    listed = await client.get(URL, headers=staff["admin"].headers)
    assert [item["holder_active"] for item in listed.json()["items"]] == [False]


async def test_position_is_taken_only_from_the_own_organization_link(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    from app.models import Person as PersonRow
    from app.services import persons

    await seed_person(client, container, position="Директор")
    async with container.session_factory() as session:
        row = await session.get(PersonRow, PERSON_ID)
        assert row is not None
        row.links = [
            {"erp_company_id": OWN_COMPANY, "position": "Директор", "archived": True},
            {"erp_company_id": OWN_COMPANY + 1, "position": "Чужая должность", "archived": False},
        ]
        info = persons.info_of(row, OWN_COMPANY)
    assert info.position is None and info.linked is False


# --- остальные читатели реестра: строка без учётной записи письма и список не ломает --------------------


async def test_an_off_system_letter_authority_neither_signs_letters_nor_opens_drafts(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    from app import clock
    from app.services import signing_resolve

    await seed_person(client, container)
    await issue(client, staff["admin"], **charter(PERSON_ID, "letter_out"))
    async with container.session_factory() as session:
        result = await signing_resolve.resolve(
            session, kind="letter_out", amount=None, currency=None, on_date=clock.company_date(clock.now())
        )
        options = await signing_resolve.letter_signer_options(session, clock.company_date(clock.now()))
    assert result.candidates == [] and len(result.off_system) == 1
    assert options == []  # подписанта письма выбирают среди тех, кто может подписать в системе
    listed = await client.get(URL, headers=staff["admin"].headers)
    assert listed.status_code == 200
    validate("SigningAuthorityList", listed.json())
    mine = await client.get("/api/v1/signing/mine", headers=staff["director"].headers)
    assert mine.status_code == 200 and mine.json()["items"] == []

"""RESP-2: служебная учётная запись (`identity.user.is_service`) в EDS — не человек в списках выбора и «кто может».

Признак приходит снимком CRM и хранится в проекции `employees`; снимка без поля (до RESP-2) значит «не служебная».
Служебная запись с правом не в списке сотрудников, не среди держателей права, не назначается исполнителем.
"""

import httpx
import pytest

from app.container import Container
from app.services import people, reply, signing_reminders
from tests.domain import Person
from tests.helpers import seed_employee
from tests.test_bus_projection import employee

pytestmark = pytest.mark.pg

SERVICE, PERSON = 901, 902


async def seed_pair(container: Container, *eds: str) -> None:
    perms = {"eds": list(eds)}
    await seed_employee(container, SERVICE, full_name="Служебная Запись", permissions=perms, is_service=True)
    await seed_employee(container, PERSON, full_name="Живой Человек", permissions=perms)


async def test_projection_keeps_the_flag_and_a_snapshot_without_it_means_not_service(container: Container) -> None:
    await seed_employee(container, SERVICE, is_service=True)
    assert (await employee(container, SERVICE))["is_service"] is True
    await seed_employee(container, SERVICE)  # снимок до RESP-2: поля нет
    assert (await employee(container, SERVICE))["is_service"] is False


async def test_employee_list_does_not_offer_the_service_account(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await seed_pair(container, "letters.register")
    response = await client.get("/api/v1/employees", headers=staff["registrar"].headers)
    assert response.status_code == 200, response.text
    ids = {row["crm_user_id"] for row in response.json()["items"]}
    assert PERSON in ids and SERVICE not in ids


async def test_service_account_with_the_right_is_not_a_holder_recipient_or_assignee(container: Container) -> None:
    await seed_pair(container, "letters.register", "signing.manage", "letters.resolve")
    async with container.session_factory() as session:
        assert await reply.registrar_ids(session) == [PERSON]
        assert await signing_reminders.manage_holder_ids(session) == [PERSON]
        assert await people.default_director(session) == PERSON
        assert await people.active_ids(session, [SERVICE, PERSON]) == {PERSON}


def _grant(crm_user_id: int) -> dict[str, object]:
    return {"crm_user_id": crm_user_id, "kinds": ["letter_out"], "basis": "charter", "valid_from": "2026-01-01"}


async def test_signing_authority_is_not_issued_to_a_service_account(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await seed_pair(container, "letters.register")
    refused = await client.post("/api/v1/signing/authorities", json=_grant(SERVICE), headers=staff["admin"].headers)
    assert refused.status_code == 422, refused.text
    allowed = await client.post("/api/v1/signing/authorities", json=_grant(PERSON), headers=staff["admin"].headers)
    assert allowed.status_code == 201, allowed.text


async def test_an_authority_of_a_later_service_account_neither_signs_nor_is_offered(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    from app import clock
    from app.services import signing_resolve

    await seed_employee(container, SERVICE, full_name="Служебная Запись", permissions={"eds": ["letters.register"]})
    issued = await client.post("/api/v1/signing/authorities", json=_grant(SERVICE), headers=staff["admin"].headers)
    assert issued.status_code == 201, issued.text
    today = clock.company_date(clock.now())
    async with container.session_factory() as session:
        before = await signing_resolve.letter_signer_options(session, today)
    assert SERVICE in {o.crm_user_id for o in before}
    await seed_employee(
        container, SERVICE, full_name="Служебная Запись", permissions={"eds": ["letters.register"]}, is_service=True
    )
    async with container.session_factory() as session:
        result = await signing_resolve.resolve(session, kind="letter_out", amount=None, currency=None, on_date=today)
        options = await signing_resolve.letter_signer_options(session, today)
    assert SERVICE not in {c.signer.crm_user_id for c in result.candidates}
    assert SERVICE not in {o.crm_user_id for o in options}

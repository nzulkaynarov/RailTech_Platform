"""One value per person field: CRM shows ERP's values, and a save never overwrites newer writes."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.errors import Reason, UpstreamUnavailableError
from app.integrations.erp_contacts import ErpContactLink
from app.models.clients import ClientContact
from app.schemas.clients import ContactOut
from app.services.client_contacts import ClientContactService
from tests.erp_contacts_fake import FakeErpContacts
from tests.integration.bus_harness import Harness
from tests.integration.test_contact_single_path import WHO, body, client_of, seed, valued
from tests.integration.test_person_projection import apply, contact_of, snapshot

pytestmark = pytest.mark.integration


@pytest.fixture
async def harness(sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[Harness]:
    h = Harness(sessions)
    yield h
    h.close()


def erp_link(contact_id: int, **values: Any) -> ErpContactLink:
    row: dict[str, Any] = {"erp_contact_id": 7, "crm_contact_id": contact_id, "name": "Анна"}
    return ErpContactLink(**{**row, "updated_at": datetime.now(UTC), **values})


async def shown(service: ClientContactService, client_id: int) -> ContactOut:
    return (await service.overview(client_id)).contacts[0]


async def test_a_handed_over_client_shows_the_values_of_erp(harness: Harness) -> None:
    contact_id = await seed(
        harness, position="Закупки", email="crm@example.test", phone_e164="+998901112233"
    )
    erp = FakeErpContacts()
    erp.links = [
        erp_link(contact_id, name="Анна Из ERP", position="Директор", phone="+998 93 444-55-66")
    ]

    out = await shown(
        ClientContactService(harness.sessions, erp), await client_of(harness, contact_id)
    )

    # empty in ERP is empty on the screen too: the counterparty card says «no e-mail»
    assert (out.full_name, out.position, out.phone_e164, out.email) == (
        "Анна Из ERP",
        "Директор",
        "+998934445566",
        None,
    )
    # reading changes nothing in the CRM copy
    assert (await contact_of(harness, contact_id)).position == "Закупки"


@pytest.mark.parametrize("case", ["erp_down", "not_handed_over", "no_link"])
async def test_without_a_link_in_erp_the_crm_copy_is_shown(harness: Harness, case: str) -> None:
    contact_id = await seed(
        harness, erp_company_id=None if case == "not_handed_over" else 42, position="Закупки"
    )
    erp = FakeErpContacts()
    erp.links = [erp_link(contact_id + (1 if case == "no_link" else 0), position="Директор")]
    if case == "erp_down":
        erp.error = UpstreamUnavailableError("down", reason=Reason.ERP_UNAVAILABLE)

    out = await shown(
        ClientContactService(harness.sessions, erp), await client_of(harness, contact_id)
    )

    assert out.position == "Закупки"


async def test_two_saves_at_once_leave_crm_and_erp_equal(harness: Harness) -> None:
    contact_id = await seed(harness, position="Закупки")
    client_id = await client_of(harness, contact_id)
    erp = FakeErpContacts()
    service = ClientContactService(harness.sessions, erp)
    second: list[asyncio.Task[None]] = []

    async def another_employee_saves() -> None:
        second.append(
            asyncio.create_task(service.update(WHO, client_id, contact_id, body(position="Второй")))
        )
        # enough for the second save to finish if nothing makes it wait for the first, and less
        # than it is ready to wait (`EDIT_WAIT_S`)
        await asyncio.wait(second, timeout=0.3)

    erp.during_first_edit = another_employee_saves
    await service.update(WHO, client_id, contact_id, body(position="Первый"))
    await second[0]

    accepted_last = erp.edits[-1]["changes"]["position"]
    assert (await contact_of(harness, contact_id)).position == accepted_last == "Второй"


async def test_a_later_edit_made_in_erp_survives_the_save(harness: Harness) -> None:
    contact_id = await seed(harness, position="Закупки")
    erp = FakeErpContacts()

    async def edited_in_erp_meanwhile() -> None:
        await apply(
            harness, snapshot(links=[valued(contact_id, ["position"], position="Из учёта")])
        )

    erp.during_first_edit = edited_in_erp_meanwhile
    await ClientContactService(harness.sessions, erp).update(
        WHO, await client_of(harness, contact_id), contact_id, body(position="Директор")
    )

    assert (await contact_of(harness, contact_id)).position == "Из учёта"


async def test_what_the_employee_did_not_change_is_not_overwritten(harness: Harness) -> None:
    contact_id = await seed(harness, position="Закупки")
    erp = FakeErpContacts()

    async def written_meanwhile() -> None:
        async with harness.sessions() as session, session.begin():
            await session.execute(
                update(ClientContact)
                .where(ClientContact.id == contact_id)
                .values(note="Звонить утром", preferred_channel="telegram", is_primary=True)
            )

    erp.during_first_edit = written_meanwhile
    await ClientContactService(harness.sessions, erp).update(
        WHO, await client_of(harness, contact_id), contact_id, body(position="Директор")
    )

    row = await contact_of(harness, contact_id)
    assert (row.position, row.note, row.preferred_channel, row.is_primary) == (
        "Директор",
        "Звонить утром",
        "telegram",
        True,
    )


async def test_a_long_phone_of_erp_does_not_stop_an_edit_of_the_position(harness: Harness) -> None:
    """What the BFF sends then: no phone, `edited_fields` without it (`_phone_for_crm`)."""
    contact_id = await seed(harness, position="Закупки", phone_e164="+998901112233")
    erp = FakeErpContacts()
    erp.links = [erp_link(contact_id, phone="+998 71 200-00-00, +998 90 000-00-00 (12)")]
    service = ClientContactService(harness.sessions, erp)
    client_id = await client_of(harness, contact_id)
    assert len((await shown(service, client_id)).phone_e164 or "") > 32

    await service.update(
        WHO, client_id, contact_id, body(position="Директор", edited_fields=["position"])
    )

    assert [e["changes"] for e in erp.edits] == [{"position": "Директор"}]
    row = await contact_of(harness, contact_id)
    assert (row.position, row.phone_e164) == ("Директор", "+998901112233")

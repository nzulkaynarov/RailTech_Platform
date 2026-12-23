"""Один путь записи данных человека (PTY-16, срез 3): правка через ERP и значения снимка."""

from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.errors import ConflictError, Reason, UpstreamUnavailableError
from app.models.clients import ClientContact
from app.schemas.clients import ContactIn
from app.security.audit import Actor
from app.services.client_contacts import ClientContactService
from tests.erp_contacts_fake import FakeErpContacts
from tests.integration.bus_harness import Harness
from tests.integration.test_person_projection import apply, contact_of, link, snapshot

pytestmark = pytest.mark.integration

WHO = type("Who", (), {"actor": Actor.system()})()


@pytest.fixture
async def harness(sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[Harness]:
    h = Harness(sessions)
    yield h
    h.close()


async def seed(harness: Harness, *, erp_company_id: int | None = 42, **values: Any) -> int:
    client_id, _ = await harness.seed_client(erp_company_id=erp_company_id, tg_user_id=None)
    values.setdefault("full_name", "Анна")
    async with harness.sessions() as session, session.begin():
        contact = ClientContact(client_id=client_id, **values)
        session.add(contact)
        await session.flush()
        return contact.id


async def client_of(harness: Harness, contact_id: int) -> int:
    return (await contact_of(harness, contact_id)).client_id


async def outbox_size(harness: Harness) -> int:
    async with harness.sessions() as session:
        return await session.scalar(text("SELECT count(*) FROM rt_bus_outbox")) or 0


def body(**values: Any) -> ContactIn:
    values.setdefault("full_name", "Анна")
    return ContactIn(**values)


async def test_staff_edit_of_a_handed_over_client_sends_only_the_changed_fields(
    harness: Harness,
) -> None:
    contact_id = await seed(harness, position="Закупки", email="anna@example.test")
    erp = FakeErpContacts()
    service = ClientContactService(harness.sessions, erp)

    await service.update(
        WHO,
        await client_of(harness, contact_id),
        contact_id,
        body(position="Директор", email="anna@example.test"),
    )

    assert [(e["company"], e["contact"], e["changes"]) for e in erp.edits] == [
        (42, contact_id, {"position": "Директор"})
    ]
    assert (await contact_of(harness, contact_id)).position == "Директор"


async def test_named_fields_win_over_a_stale_form(harness: Harness) -> None:
    """Форма несёт прежнюю должность, а в копии уже новая из ERP: не названное не трогается."""
    contact_id = await seed(harness, position="Директор", email="anna@example.test")
    erp = FakeErpContacts()

    await ClientContactService(harness.sessions, erp).update(
        WHO,
        await client_of(harness, contact_id),
        contact_id,
        body(position="Закупки", email="new@example.test", edited_fields=["email"]),
    )

    row = await contact_of(harness, contact_id)
    assert [e["changes"] for e in erp.edits] == [{"email": "new@example.test"}]
    assert (row.position, row.email) == ("Директор", "new@example.test")


async def test_erp_unavailable_refuses_and_changes_nothing(harness: Harness) -> None:
    contact_id = await seed(harness, position="Закупки")
    erp = FakeErpContacts(UpstreamUnavailableError("down", reason=Reason.ERP_UNAVAILABLE))
    before = await outbox_size(harness)

    with pytest.raises(ConflictError) as refused:
        await ClientContactService(harness.sessions, erp).update(
            WHO, await client_of(harness, contact_id), contact_id, body(position="Директор")
        )

    assert refused.value.details["reason"] == Reason.ERP_UNAVAILABLE
    assert (await contact_of(harness, contact_id)).position == "Закупки"
    assert await outbox_size(harness) == before


async def test_a_client_that_is_not_handed_over_is_written_by_crm(harness: Harness) -> None:
    contact_id = await seed(harness, erp_company_id=None)
    erp = FakeErpContacts()

    await ClientContactService(harness.sessions, erp).update(
        WHO, await client_of(harness, contact_id), contact_id, body(position="Директор")
    )

    assert erp.edits == []
    assert (await contact_of(harness, contact_id)).position == "Директор"


def valued(contact_id: int, edited: list[str] | None = None, **values: Any) -> dict[str, Any]:
    row = link(contact_id)
    row.update({"name": "Анна", "email": None, "phone": None, **values})
    if edited:
        row["edited"] = edited
    return row


async def test_a_snapshot_fills_the_empty_keeps_the_different_and_publishes_nothing(
    harness: Harness,
) -> None:
    contact_id = await seed(harness, position="Закупки", email="crm@example.test")
    before = await outbox_size(harness)

    await apply(
        harness,
        snapshot(
            links=[
                valued(
                    contact_id,
                    name="Анна Из ERP",
                    email="erp@example.test",
                    position=None,
                    phone="+998 90 123-45-67",
                )
            ]
        ),
    )

    row = await contact_of(harness, contact_id)
    assert (row.full_name, row.email, row.position, row.phone_e164) == (
        "Анна",
        "crm@example.test",
        "Закупки",
        "+998901234567",
    )
    assert await outbox_size(harness) == before


async def test_edits_of_a_person_move_and_late_or_repeated_snapshots_do_not(
    harness: Harness,
) -> None:
    contact_id = await seed(harness, position="Закупки", email="crm@example.test")
    newer = snapshot(
        at="2026-12-13T12:00:00Z",
        links=[valued(contact_id, ["email", "position"], email="new@example.test", position=None)],
    )
    older = snapshot(
        at="2026-12-13T11:00:00Z",
        links=[valued(contact_id, ["email"], email="old@example.test", position="Снабжение")],
    )

    await apply(harness, newer)
    await apply(harness, older)
    row = await contact_of(harness, contact_id)
    assert (row.email, row.position) == ("new@example.test", None)

    # правка сотрудника после снимка; повтор того же снимка с новым id её не откатывает
    async with harness.sessions() as session, session.begin():
        (await session.get(ClientContact, contact_id)).email = "mine@example.test"  # type: ignore[union-attr]
    await apply(harness, newer)
    assert (await contact_of(harness, contact_id)).email == "mine@example.test"


async def test_a_field_the_caller_did_not_send_is_not_an_erasure(harness: Harness) -> None:
    contact_id = await seed(harness, position="Закупки", phone_e164="+998901112233")
    erp = FakeErpContacts()

    await ClientContactService(harness.sessions, erp).update(
        WHO, await client_of(harness, contact_id), contact_id, body(position="Директор")
    )

    assert [e["changes"] for e in erp.edits] == [{"position": "Директор"}]
    assert (await contact_of(harness, contact_id)).phone_e164 == "+998901112233"


async def test_an_erased_field_stays_erased_and_the_edit_event_comes_after_erp(
    harness: Harness,
) -> None:
    """Вторая половина «стёр → поздний снимок → событие правки» (первая — в тестах ERP)."""
    contact_id = await seed(harness, email="old@example.test", phone_e164="+998901112233")
    erp = FakeErpContacts()

    await ClientContactService(harness.sessions, erp).update(
        WHO,
        await client_of(harness, contact_id),
        contact_id,
        body(phone="+998901112233", email=None, edited_fields=["email"]),
    )
    await apply(harness, snapshot(links=[valued(contact_id, ["email"], phone="+998901112233")]))

    assert erp.edits[0]["changes"] == {"email": ""}
    assert erp.edits[0]["previous_email"] == "old@example.test"
    row = await contact_of(harness, contact_id)
    assert row.email is None
    async with harness.sessions() as session:
        sent = await session.scalar(
            text("SELECT envelope FROM rt_bus_outbox ORDER BY created_at DESC, id DESC LIMIT 1")
        )
    assert not sent["data"]["contact"].get("email")

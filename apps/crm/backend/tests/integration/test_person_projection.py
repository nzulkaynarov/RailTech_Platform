"""Ссылка на человека ERP у контакта CRM (PTY-16, срез 2) на реальном Postgres.

ERP публикует `uz.railtech.erp.person.upserted.v1`; CRM принимает его приёмником с подписью пары
`erp → crm`, обработка — `process_inbox`. Проверяется: новый человек получает контакт по
`crm_contact_id` связи, иначе по ключу (e-mail в нижнем регистре, затем телефон E.164); повтор
того же события и той же правды с новым id ничего не меняет; более старый снимок новый не
откатывает; контакт без человека живёт, как жил; копия имени и телефона контакта не трогается.
"""

import copy
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.clients import ClientContact
from app.services import person_projection
from app.services.person_projection import PERSON_UPSERTED
from tests.bus_events import envelope_for, example_data
from tests.integration.bus_harness import Harness

pytestmark = pytest.mark.integration


@pytest.fixture
async def harness(sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[Harness]:
    h = Harness(sessions)
    yield h
    h.close()


def snapshot(
    at: str = "2026-12-13T10:00:00Z",
    person_id: int = 17,
    email: str | None = "anna@example.test",
    phone_e164: str | None = "+998901234567",
    links: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    data = copy.deepcopy(example_data(PERSON_UPSERTED))
    data["erp_person_id"] = person_id
    data["person"].update(
        {"updated_at": at, "email": email, "phone": phone_e164, "phone_e164": phone_e164}
    )
    data["links"] = links if links is not None else []
    return data


def link(crm_contact_id: int | None, contact: int = 41, company: int = 42) -> dict[str, Any]:
    return {
        "erp_contact_id": contact,
        "erp_company_id": company,
        "crm_contact_id": crm_contact_id,
        "position": None,
        "archived": False,
    }


async def make_contact(
    harness: Harness, *, email: str | None = None, phone: str | None = None, name: str = "Анна"
) -> int:
    client_id, _ = await harness.seed_client(erp_company_id=None, tg_user_id=None)
    async with harness.sessions() as session, session.begin():
        contact = ClientContact(client_id=client_id, full_name=name, email=email, phone_e164=phone)
        session.add(contact)
        await session.flush()
        return contact.id


async def contact_of(harness: Harness, contact_id: int) -> ClientContact:
    async with harness.sessions() as session:
        contact = await session.get(ClientContact, contact_id)
        assert contact is not None
        return contact


async def apply(harness: Harness, data: dict[str, Any], **kwargs: Any) -> str:
    event_id = await harness.receive(PERSON_UPSERTED, data, **kwargs)
    assert await harness.process(event_id) == "processed"
    return event_id


async def test_a_new_person_is_linked_by_the_mapped_contact_first(harness: Harness) -> None:
    mapped = await make_contact(harness, email="other@example.test")
    by_key = await make_contact(
        harness, email="ANNA@Example.test "
    )  # тот же ключ, но связь указывает на mapped
    await apply(harness, snapshot(links=[link(mapped)]))

    first = await contact_of(harness, mapped)
    assert (first.erp_person_id, first.erp_person_at) == (
        17,
        datetime(2026, 12, 13, 10, 0, tzinfo=UTC),
    )
    # ключ тоже совпал — по ключу ссылку получает и второй контакт: один человек в нескольких
    # организациях
    assert (await contact_of(harness, by_key)).erp_person_id == 17
    # копия человека у контакта не менялась
    assert first.email == "other@example.test"
    assert first.full_name == "Анна"


async def test_without_a_mapping_the_contact_is_found_by_email_in_any_case_then_by_phone(
    harness: Harness,
) -> None:
    by_mail = await make_contact(harness, email="Anna@Example.TEST")
    by_phone = await make_contact(harness, phone="+998901234567")
    with_other_mail = await make_contact(harness, email="boss@example.test", phone="+998901234567")
    stranger = await make_contact(harness, email="nobody@example.test")

    await apply(harness, snapshot())  # ключ человека — e-mail
    assert (await contact_of(harness, by_mail)).erp_person_id == 17
    # телефон — ключ только у того, у кого нет e-mail; при ключе-e-mail по одному телефону не
    # связываем
    assert (await contact_of(harness, by_phone)).erp_person_id is None
    assert (await contact_of(harness, with_other_mail)).erp_person_id is None
    assert (await contact_of(harness, stranger)).erp_person_id is None

    await apply(
        harness, snapshot(person_id=18, email=None, at="2026-12-13T11:00:00Z")
    )  # ключ — телефон
    assert (await contact_of(harness, by_phone)).erp_person_id == 18
    assert (
        await contact_of(harness, with_other_mail)
    ).erp_person_id is None  # у него ключ — e-mail
    assert (
        await contact_of(harness, by_mail)
    ).erp_person_id == 17  # уже у другого человека — не отнимаем


async def test_a_person_without_a_contact_is_not_an_error_and_a_contact_without_a_person_lives(
    harness: Harness,
) -> None:
    lonely = await make_contact(harness, email="lonely@example.test")
    await apply(harness, snapshot(email="nobody@example.test", phone_e164=None))
    contact = await contact_of(harness, lonely)
    assert (contact.erp_person_id, contact.erp_person_at) == (None, None)
    async with harness.sessions() as session:
        assert (
            len((await session.scalars(select(ClientContact))).all()) == 1
        )  # CRM никого не завела


async def test_the_same_event_delivered_twice_is_applied_once(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    contact_id = await make_contact(harness, email="anna@example.test")
    calls: list[str] = []
    real = person_projection.apply

    async def counting(session: AsyncSession, event: Any) -> int:
        calls.append(event.id)
        return await real(session, event)

    monkeypatch.setattr(person_projection, "apply", counting)
    envelope = envelope_for(PERSON_UPSERTED, snapshot())
    assert (await harness.post(envelope)).body["status"] == "received"
    assert (await harness.post(envelope)).body["status"] == "duplicate"
    await harness.process(envelope["id"])
    await harness.process(envelope["id"])

    assert calls == [envelope["id"]]
    assert (await contact_of(harness, contact_id)).erp_person_id == 17


async def test_a_repeat_with_a_new_id_changes_nothing_and_an_older_snapshot_is_not_applied(
    harness: Harness,
) -> None:
    contact_id = await make_contact(harness, email="anna@example.test")
    await apply(harness, snapshot(at="2026-12-13T10:00:00Z", person_id=17))
    applied = await contact_of(harness, contact_id)

    await apply(
        harness, snapshot(at="2026-12-13T10:00:00Z", person_id=17)
    )  # та же правда, другой id события
    assert (await contact_of(harness, contact_id)).updated_at == applied.updated_at

    await apply(harness, snapshot(at="2026-12-13T09:00:00Z", person_id=17))  # запоздавший снимок
    after_old = await contact_of(harness, contact_id)
    assert (after_old.erp_person_id, after_old.erp_person_at) == (17, applied.erp_person_at)

    await apply(harness, snapshot(at="2026-12-13T12:00:00Z", person_id=17))
    assert (await contact_of(harness, contact_id)).erp_person_at == datetime(
        2026, 12, 13, 12, 0, tzinfo=UTC
    )


async def test_a_snapshot_that_does_not_fit_the_contract_is_refused_and_changes_nothing(
    harness: Harness,
) -> None:
    contact_id = await make_contact(harness, email="anna@example.test")
    bad = snapshot()
    del bad["person"]
    result = await harness.post(envelope_for(PERSON_UPSERTED, bad))
    assert result.status_code == 422
    assert (await contact_of(harness, contact_id)).erp_person_id is None

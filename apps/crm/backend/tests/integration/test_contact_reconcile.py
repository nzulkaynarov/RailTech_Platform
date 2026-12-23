"""Сверка контактов CRM со связями ERP (PTY-16, срез 3) на реальном Postgres.

Намеренно разошедшиеся записи: разные непустые значения, пусто в ERP, пусто в CRM, разное только
написание, нет связи, архив, компании нет в ERP. Проверяется: числа по полям, пары id без самих
значений и то, что ни одна сторона не изменилась.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from structlog.testing import capture_logs

from app.cli.contacts_reconcile import render
from app.domain.errors import ErpRateLimitedError
from app.integrations.erp_contacts import ErpContactLink, HttpxErpContactsClient
from app.models.clients import ClientContact
from app.services.contact_reconcile import count_without_person, reconcile
from tests.integration.bus_harness import Harness

pytestmark = pytest.mark.integration

NOW = datetime.now(UTC)
SECRETS = ("Анна", "Борис", "example.test", "+99890", "99890", "Закуп", "Снабж")


@pytest.fixture
async def harness(sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[Harness]:
    h = Harness(sessions)
    yield h
    h.close()


async def make_contact(harness: Harness, client_id: int, **values: Any) -> int:
    async with harness.sessions() as session, session.begin():
        contact = ClientContact(client_id=client_id, **values)
        session.add(contact)
        await session.flush()
        return contact.id


def link(crm_contact_id: int | None, erp_contact_id: int, **values: Any) -> ErpContactLink:
    values.setdefault("name", "Анна")
    values.setdefault("updated_at", NOW + timedelta(hours=1))
    return ErpContactLink(crm_contact_id=crm_contact_id, erp_contact_id=erp_contact_id, **values)


class FakeErp:
    def __init__(self, companies: dict[int, list[ErpContactLink]], limited: int = 0) -> None:
        self.companies, self.limited = companies, limited
        self.asked: list[int] = []

    async def company_contacts(self, erp_company_id: int) -> list[ErpContactLink] | None:
        if self.limited:
            self.limited -= 1
            raise ErpRateLimitedError(7)
        self.asked.append(erp_company_id)
        return self.companies.get(erp_company_id)


async def rows(harness: Harness) -> list[tuple[Any, ...]]:
    async with harness.sessions() as session:
        return [
            (c.id, c.full_name, c.position, c.email, c.phone_e164, c.erp_person_id, c.updated_at)
            for c in await session.scalars(select(ClientContact).order_by(ClientContact.id))
        ]


async def test_counts_by_field_and_pairs_without_values_and_nothing_is_written(
    harness: Harness,
) -> None:
    client_id, _ = await harness.seed_client(erp_company_id=42, tg_user_id=None)
    gone_id, _ = await harness.seed_client(erp_company_id=43, tg_user_id=None)
    outside_id, _ = await harness.seed_client(erp_company_id=None, tg_user_id=None)
    same = await make_contact(
        harness,
        client_id,
        full_name="Анна  Каримова",
        position="Закупки",
        email="Anna@Example.test ",
        phone_e164="+998901234567",
        erp_person_id=17,
    )
    diverged = await make_contact(
        harness,
        client_id,
        full_name="Борис",
        position="Снабжение",
        email="boris@example.test",
        phone_e164="+998901111111",
    )
    holes = await make_contact(
        harness, client_id, full_name="Анна", position="Закупки", email=None, phone_e164=None
    )
    unmapped = await make_contact(harness, client_id, full_name="Анна")
    archived = await make_contact(harness, client_id, full_name="Анна")
    lost = await make_contact(harness, gone_id, full_name="Анна")
    await make_contact(harness, outside_id, full_name="Анна")
    erp = FakeErp(
        {
            42: [
                link(
                    same,
                    1,
                    name="анна каримова",
                    position="закупки",
                    email="anna@example.test",
                    phone="+998 90 123-45-67",
                ),
                link(
                    diverged,
                    2,
                    name="Борис Б.",
                    position=None,
                    email="new@example.test",
                    phone="+998901111111",
                    updated_at=NOW - timedelta(days=30),
                ),
                link(holes, 3, position="Закупки", email="h@example.test", phone="+998902222222"),
                link(archived, 4, archived=True),
                link(None, 5),
            ]
        }
    )
    before = await rows(harness)

    with capture_logs() as logs:
        report = await reconcile(harness.sessions, erp)

    assert await rows(harness) == before
    assert (report.clients, report.contacts, report.matched, report.equal) == (2, 6, 3, 1)
    assert dict(report.differ) == {"name": 1, "email": 1}
    assert dict(report.erp_empty) == {"position": 1}
    assert dict(report.crm_empty) == {"email": 1, "phone": 1}
    assert [(m.crm_contact_id, m.erp_contact_id, m.fields, m.newer) for m in report.mismatches] == [
        (diverged, 2, ("name", "email"), "crm")
    ]
    assert report.missing_in_erp == [unmapped]
    assert report.archived_in_erp == [archived]
    assert report.missing_companies == [43]
    assert lost not in report.missing_in_erp
    assert report.erp_links_without_crm == 1
    assert (report.without_person_handed_over, report.without_person_not_handed_over) == (5, 1)

    text = render(report) + repr([e for e in logs if e["event"] == "contacts_reconcile"])
    assert f"crm={diverged} erp=2: name, email" in text
    assert not [value for value in SECRETS if value in text]


async def test_rate_limit_is_waited_out(harness: Harness) -> None:
    client_id, _ = await harness.seed_client(erp_company_id=42, tg_user_id=None)
    await make_contact(harness, client_id, full_name="Анна")
    pauses: list[float] = []

    async def sleep(seconds: float) -> None:
        pauses.append(seconds)

    report = await reconcile(harness.sessions, FakeErp({42: []}, limited=2), sleep=sleep)

    assert pauses == [7, 7]
    assert len(report.missing_in_erp) == 1


async def test_count_without_person(harness: Harness) -> None:
    handed, _ = await harness.seed_client(erp_company_id=42, tg_user_id=None)
    outside, _ = await harness.seed_client(erp_company_id=None, tg_user_id=None)
    await make_contact(harness, handed, full_name="Анна")
    await make_contact(harness, handed, full_name="Борис", erp_person_id=1)
    await make_contact(harness, outside, full_name="Анна")
    await make_contact(harness, outside, full_name="Борис")

    async with harness.sessions() as session:
        assert await count_without_person(session) == (1, 2)


@pytest.mark.parametrize(("status", "expected"), [(404, None), (200, 1)])
async def test_client_reads_the_links(
    monkeypatch: pytest.MonkeyPatch, status: int, expected: int | None
) -> None:
    client = HttpxErpContactsClient.__new__(HttpxErpContactsClient)
    body = [{"erp_contact_id": 1, "name": "Анна", "updated_at": NOW.isoformat(), "new_field": 1}]

    async def send(method: str, path: str) -> httpx.Response:
        assert (method, path) == ("GET", "/companies/42/contacts")
        return httpx.Response(status, json=body)

    monkeypatch.setattr(client, "_send", send, raising=False)

    links = await client.company_contacts(42)

    assert (None if links is None else len(links)) == expected

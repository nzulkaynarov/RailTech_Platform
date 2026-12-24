"""Calls to ERP with the real HTTP client: they never starve the database pool (5 + 10).

The client reads its address and token from the database, so a session held across the call would
need a second connection of the same pool.
"""

import asyncio
import json
import time
from collections.abc import AsyncIterator

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import Settings
from app.domain.errors import ConflictError, Reason
from app.integrations.erp_contacts import HttpxErpContactsClient
from app.integrations.erp_transport import SharedAsyncClient
from app.models.clients import Client, ClientContact
from app.security.secrets_store import SecretCipher, SecretsStore
from app.services import client_contacts
from app.services.client_contacts import ClientContactService
from app.services.settings import SettingsService
from tests.integration.bus_harness import Harness
from tests.integration.test_contact_single_path import WHO, body
from tests.integration.test_person_projection import contact_of

pytestmark = pytest.mark.integration

PARALLEL = 20


class FakeErpHttp(SharedAsyncClient):
    """ERP replaced at the HTTP level: the client above it is the production one."""

    def __init__(self, delay_s: float) -> None:
        super().__init__()
        self.delay_s = delay_s
        self.edits: list[dict[str, str]] = []
        self.links: list[dict[str, object]] = []
        self._client = httpx.AsyncClient(transport=httpx.MockTransport(self._answer))

    async def _answer(self, request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(self.delay_s)
        if request.method == "GET":
            return httpx.Response(200, json=self.links)
        self.edits.append(json.loads(request.content)["changes"])
        return httpx.Response(200, json={"erp_contact_id": 1})

    def get(self) -> httpx.AsyncClient:
        assert self._client is not None
        return self._client


@pytest.fixture
async def harness(sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[Harness]:
    h = Harness(sessions)
    yield h
    h.close()


def service(harness: Harness, settings: Settings, erp: FakeErpHttp) -> ClientContactService:
    config = settings.model_copy(
        update={
            "erp_base_url": "http://erp.example.test",
            "erp_service_token": SecretStr("t" * 40),
        }
    )
    client = HttpxErpContactsClient(
        SecretsStore(harness.sessions, SecretCipher("k" * 40)),
        config,
        SettingsService(harness.sessions),
        http=erp,
    )
    return ClientContactService(harness.sessions, client)


async def contacts(harness: Harness, count: int, erp: FakeErpHttp) -> list[tuple[int, int]]:
    """`count` handed-over clients with one contact each, known to ERP under the name «ERP»."""
    out: list[tuple[int, int]] = []
    async with harness.sessions() as session, session.begin():
        for i in range(count):
            client = Client(name=f"c{i}", erp_company_id=1000 + i)
            session.add(client)
            await session.flush()
            contact = ClientContact(client_id=client.id, full_name="CRM")
            session.add(contact)
            await session.flush()
            out.append((client.id, contact.id))
    erp.links = [
        {
            "erp_contact_id": contact_id,
            "crm_contact_id": contact_id,
            "name": "ERP",
            "updated_at": "2026-12-24T00:00:00Z",
        }
        for _, contact_id in out
    ]
    return out


async def unrelated_query(harness: Harness) -> float:
    started = time.monotonic()
    async with harness.sessions() as session:
        await session.execute(text("SELECT 1"))
    return time.monotonic() - started


async def test_many_cards_at_once_all_show_erp_values(
    harness: Harness, live_settings: Settings
) -> None:
    erp = FakeErpHttp(delay_s=0.5)
    ids = await contacts(harness, PARALLEL, erp)
    svc = service(harness, live_settings, erp)

    reads = [asyncio.create_task(svc.overview(client_id)) for client_id, _ in ids]
    await asyncio.sleep(0.2)
    waited = await unrelated_query(harness)
    shown = [card.contacts[0].full_name for card in await asyncio.gather(*reads)]

    assert shown == ["ERP"] * PARALLEL
    assert waited < 1


async def test_many_saves_at_once_leave_the_database_to_others(
    harness: Harness, live_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the queue for ERP is measured here, not how long a save is ready to stand in it
    monkeypatch.setattr(client_contacts, "EDIT_WAIT_S", 30.0, raising=False)
    erp = FakeErpHttp(delay_s=0.5)
    ids = await contacts(harness, PARALLEL, erp)
    svc = service(harness, live_settings, erp)

    saves = [
        asyncio.create_task(
            svc.update(WHO, client_id, contact_id, body(full_name="CRM", position="P"))
        )
        for client_id, contact_id in ids
    ]
    await asyncio.sleep(0.3)
    waited = await unrelated_query(harness)
    await asyncio.wait_for(asyncio.gather(*saves), timeout=60)

    assert waited < 1
    assert erp.edits == [{"position": "P"}] * PARALLEL


async def test_a_save_that_cannot_start_in_time_says_busy(
    harness: Harness, live_settings: Settings
) -> None:
    erp = FakeErpHttp(delay_s=2.0)
    [(client_id, contact_id)] = await contacts(harness, 1, erp)
    svc = service(harness, live_settings, erp)

    async def save(position: str) -> tuple[str, float]:
        started = time.monotonic()
        try:
            await svc.update(WHO, client_id, contact_id, body(position=position))
        except ConflictError as exc:
            return str(exc.details["failure_code"]), time.monotonic() - started
        return "saved", time.monotonic() - started

    results = await asyncio.gather(*(save(f"P{i}") for i in range(6)))

    assert sorted(outcome for outcome, _ in results) == ["contact_busy"] * 5 + ["saved"]
    # the BFF waits for CRM 5 s: a save never hangs longer than that without an answer
    assert max(seconds for _, seconds in results) < 4.5


async def test_a_silent_erp_is_named_before_the_bff_gives_up(
    harness: Harness, live_settings: Settings
) -> None:
    erp = FakeErpHttp(delay_s=30)
    [(client_id, contact_id)] = await contacts(harness, 1, erp)
    svc = service(harness, live_settings, erp)
    started = time.monotonic()

    with pytest.raises(ConflictError) as refused:
        await svc.update(WHO, client_id, contact_id, body(position="P"))

    assert refused.value.details["reason"] == Reason.ERP_UNAVAILABLE
    assert time.monotonic() - started < 4.5
    assert (await contact_of(harness, contact_id)).position is None


async def test_a_save_needs_one_connection_only(harness: Harness, live_settings: Settings) -> None:
    """With one connection in the pool, a second one taken while the transaction is open would
    wait for itself until the pool times out."""
    erp = FakeErpHttp(delay_s=0.01)
    [(client_id, contact_id)] = await contacts(harness, 1, erp)
    engine = create_async_engine(
        live_settings.sqlalchemy_url, pool_size=1, max_overflow=0, pool_timeout=2
    )
    try:
        narrow = Harness(async_sessionmaker(engine, expire_on_commit=False))
        svc = service(narrow, live_settings, erp)

        await svc.update(WHO, client_id, contact_id, body(full_name="CRM", position="P"))
        card = await svc.overview(client_id)
        narrow.close()
    finally:
        await engine.dispose()

    assert erp.edits == [{"position": "P"}]
    assert card.contacts[0].full_name == "ERP"


@pytest.mark.parametrize("edited_fields", [None, []], ids=["compared", "named"])
async def test_an_edit_of_crm_fields_only_needs_neither_the_connector_nor_a_slot(
    harness: Harness,
    live_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    edited_fields: list[str] | None,
) -> None:
    erp = FakeErpHttp(delay_s=0.01)
    [(client_id, contact_id)] = await contacts(harness, 1, erp)
    # no slot is free and the connector has no address: the edit must not ask for either
    monkeypatch.setattr(client_contacts, "EDITS_IN_ERP", 0)
    unconfigured = HttpxErpContactsClient(
        SecretsStore(harness.sessions, SecretCipher("k" * 40)),
        live_settings,
        SettingsService(harness.sessions),
        http=erp,
    )
    svc = ClientContactService(harness.sessions, unconfigured)

    await svc.update(
        WHO,
        client_id,
        contact_id,
        body(full_name="CRM", preferred_channel="telegram", edited_fields=edited_fields),
    )

    assert (await contact_of(harness, contact_id)).preferred_channel == "telegram"
    assert erp.edits == []

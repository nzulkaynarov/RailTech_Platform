"""SIGN-ORDER-3: a signing request and its withdrawal processed at the same time, and a withdrawal of a signed route."""

import asyncio
import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.container import Container
from tests.conftest import BUS_SECRET_ERP_EDS
from tests.domain import Person, deliver_erp, outbox
from tests.helpers import signed
from tests.test_commercial_signing import (
    _edition,
    _grant_director,
    _open_ids,
    _open_versions,
    _pass_visas,
    _withdrawal,
)

pytestmark = pytest.mark.pg

ATTEMPTS = 16


async def _accept(client: httpx.AsyncClient, envelope: dict[str, Any]) -> str:
    """Put a fresh copy of the ERP event into the inbox without processing it."""
    envelope["id"] = str(uuid.uuid4())
    headers, body = signed(envelope, publisher="erp", secret=BUS_SECRET_ERP_EDS)
    response = await client.post("/bus/v1/events", headers=headers, content=body)
    assert response.status_code == 200, response.text
    return str(envelope["id"])


async def _traces(container: Container, version: int) -> int:
    """How the withdrawal of this edition is remembered: a closed route or a note that it came first."""
    async with container.session_factory() as session:
        found = await session.scalar(
            text("SELECT count(*) FROM journal WHERE version = :version AND action = 'signing.withdrawn_early'"),
            {"version": version},
        )
        closed = await session.scalar(
            text(
                "SELECT count(*) FROM journal j JOIN approval_routes r ON r.id = j.approval_id"
                " WHERE j.action = 'approval.withdrawn' AND r.signing_snapshot->>'version' = :version"
            ),
            {"version": str(version)},
        )
    return int(found or 0) + int(closed or 0)


async def test_a_request_and_its_withdrawal_at_the_same_time_leave_no_open_route(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _grant_director(client, staff)
    left_open: list[int] = []
    for version in range(1, ATTEMPTS + 1):
        request = await _accept(client, _edition(staff, version, f"2026-11-{version:02d}T10:00:00Z"))
        withdrawal = await _accept(client, _withdrawal(version))

        statuses = await asyncio.gather(container.bus.process_inbox(request), container.bus.process_inbox(withdrawal))

        assert list(statuses) == ["processed", "processed"]
        if str(version) in await _open_versions(container):
            left_open.append(version)
        else:
            assert await _traces(container, version) == 1

    assert left_open == []


async def _signed_state(container: Container) -> list[tuple[Any, ...]]:
    async with container.session_factory() as session:
        rows = await session.execute(
            text(
                "SELECT r.status, r.closed_at, s.index, s.status FROM approval_routes r"
                " JOIN approval_steps s ON s.approval_id = r.id ORDER BY s.index"
            )
        )
        return [tuple(row) for row in rows]


async def test_a_withdrawal_does_not_touch_a_signed_route(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _grant_director(client, staff)
    await deliver_erp(client, container, _edition(staff, 2, "2026-11-07T10:00:00Z"))
    [route] = await _open_ids(client, staff)
    await _pass_visas(client, staff, route)
    resp = await client.post(
        f"/api/v1/approvals/{route}/decision", json={"decision": "approve"}, headers=staff["director"].headers
    )
    assert resp.status_code == 200, resp.text
    before = await _signed_state(container)

    assert await deliver_erp(client, container, _withdrawal(2)) == "processed"

    assert before[0][0] == "approved"
    assert await _signed_state(container) == before
    [decided] = await outbox(container, "signing.decided")
    assert decided["data"]["decision"] == "signed"
    async with container.session_factory() as session:
        withdrawn = await session.scalar(text("SELECT count(*) FROM journal WHERE action = 'approval.withdrawn'"))
    assert withdrawn == 0

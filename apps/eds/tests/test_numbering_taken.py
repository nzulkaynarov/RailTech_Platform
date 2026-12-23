"""Номер, уже записанный в реестр, второй раз не выдаётся (DM-NUMBERING-3): после смены обозначений вида шаблоны
разных видов дают одну и ту же строку, а счётчики у видов свои."""

import asyncio
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from app.container import Container
from app.models import Document
from app.services.numbering import NumberKind, allocate, apply_erp_registry
from tests.domain import Person
from tests.test_documents import create
from tests.test_letters import register

pytestmark = pytest.mark.pg
T0 = datetime(2026, 10, 26, 8, 0, tzinfo=UTC)


async def relabel(container: Container, **labels: str) -> None:
    async with container.session_factory() as session, session.begin():
        await apply_erp_registry(session, {kind: {"label": v} for kind, v in labels.items()}, datetime.now(UTC))


async def next_number(container: Container, kind: NumberKind, moment: datetime = T0) -> str:
    async with container.session_factory() as session, session.begin():
        return await allocate(session, kind, moment)


def filed(number: str) -> Document:
    return Document(
        kind="memo",
        number=number,
        status="approved",
        subject="s",
        text="t",
        author_crm_user_id=1,
        created_at=T0,
        updated_at=T0,
    )


async def test_after_swapping_in_and_out_issued_numbers_are_skipped(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    first = await register(client, staff["registrar"])
    second = await register(client, staff["registrar"], links={})
    assert [first["number"][:6], second["number"][:6]] == ["IN-001", "IN-002"]

    await relabel(container, letter_in="OUT", outgoing="IN")

    assert await next_number(container, NumberKind.OUTGOING, datetime.now(UTC)) == f"IN-003{first['number'][6:]}"


@pytest.mark.parametrize(("issued", "created"), [("memo", "application"), ("application", "memo")])
async def test_creation_does_not_fail_when_the_label_brings_back_an_issued_number(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person], issued: str, created: str
) -> None:
    taken = (await create(client, staff["manager"], kind=issued))["number"]

    await relabel(container, memo="APP", application="MEMO")
    fresh = (await create(client, staff["manager"], kind=created))["number"]

    assert fresh != taken
    assert fresh == taken.replace("/001", "/002")


async def test_parallel_issue_under_a_label_that_just_moved_cannot_repeat_a_number(container: Container) -> None:
    """Первый вид выдал номер и ещё не зафиксировал его, второй уже получил то же обозначение."""
    issued, release = asyncio.Event(), asyncio.Event()

    async def slow() -> str:
        async with container.session_factory() as session, session.begin():
            number = await allocate(session, NumberKind.LETTER_IN, T0)
            session.add(filed(number))
            await session.flush()
            issued.set()
            await release.wait()
            return number

    async def quick() -> str:
        async with container.session_factory() as session, session.begin():
            number = await allocate(session, NumberKind.OUTGOING, T0)
            session.add(filed(number))
            return number

    first = asyncio.create_task(slow())
    await issued.wait()
    await relabel(container, letter_in="OUT", outgoing="IN")
    second = asyncio.create_task(quick())
    await asyncio.wait({second}, timeout=1.0)
    release.set()
    got: list[Any] = await asyncio.gather(first, second)

    assert got == ["IN-001/26", "IN-002/26"]

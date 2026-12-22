"""RESP-3b (pg): отключение сотрудника передаёт его работу в EDS принявшему; без принявшего поручение отключённого
перепоручает и закрывает автор резолюции или держатель `letters.resolve`; заместитель действует и за отключённого."""

from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.container import Container
from tests.domain import Person
from tests.helpers import deactivated_event
from tests.test_api_auth import assert_error
from tests.test_bus_projection import receive_and_process
from tests.test_deputy_acting import ACTIVE, cover, memo_route, personalize
from tests.test_letter_instructions import BANK, DUE, act, get, register, resolve

pytestmark = pytest.mark.pg


async def deactivate(client: httpx.AsyncClient, container: Container, who: int, to: int | None = None) -> None:
    event = deactivated_event(who)
    if to is not None:
        event["data"]["transfer_to_crm_user_id"] = to
    await receive_and_process(client, container, event)


async def in_execution(client: httpx.AsyncClient, staff: dict[str, Person], **changes: Any) -> dict[str, Any]:
    registrar, director = staff["registrar"], staff["director"]
    letter = await register(client, registrar, BANK, addressee_crm_user_id=3)
    body = {"kind": "execute", "responsible_crm_user_id": 11, "due": DUE, "text": "Подготовить ответ."} | changes
    done = await resolve(client, director, letter["id"], **body)
    assert done.status_code == 200, done.text
    letter_card: dict[str, Any] = done.json()
    return letter_card


async def test_instructions_of_the_deactivated_go_to_the_receiver_and_a_twin_is_merged(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    letter = await in_execution(client, staff, co_executor_ids=[12])
    await deactivate(client, container, 11, to=12)  # у принявшего поручение по этому письму уже есть
    after = (await get(client, staff["director"], letter["id"])).json()
    rows = {(i["person"]["crm_user_id"], i["status"], i["role"]) for i in after["instructions"]}
    assert (12, "in_work", "responsible") in rows  # ответственным стал принявший
    assert not any(status == "in_work" and uid == 11 for uid, status, _ in rows)
    assert "instruction.handed_over" in [e["action"] for e in after["journal"]]


async def test_letter_awaiting_resolution_and_memo_step_go_to_the_receiver(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    letter = await register(client, staff["registrar"], BANK, addressee_crm_user_id=11)
    _, approval_id = await memo_route(client, staff)
    await personalize(container, approval_id, 3)
    async with container.session_factory() as session:
        before = (await session.execute(text("SELECT assignee_crm_user_id FROM approval_steps"))).scalars().all()
    assert 3 in before
    await deactivate(client, container, 3, to=12)
    await deactivate(client, container, 11, to=12)
    async with container.session_factory() as session:
        steps = (
            (
                await session.execute(
                    text("SELECT assignee_crm_user_id FROM approval_steps WHERE approval_id = :a"), {"a": approval_id}
                )
            )
            .scalars()
            .all()
        )
        addressee = (
            await session.execute(text("SELECT addressee_crm_user_id FROM letters WHERE id = :i"), {"i": letter["id"]})
        ).scalar_one()
    assert 12 in steps and 3 not in steps
    assert addressee == 12


async def test_without_a_receiver_nothing_moves_and_the_author_reassigns_then_closes(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    letter = await in_execution(client, staff, co_executor_ids=[12])
    director, registrar = staff["director"], staff["registrar"]
    first, second = (await get(client, director, letter["id"])).json()["instructions"]
    by_role = {i["role"]: i for i in (first, second)}
    # исполнитель действует — перепоручить нельзя
    assert_error(
        await act(client, director, by_role["responsible"]["id"], "reassign", {"crm_user_id": 5}),
        409,
        "CONFLICT",
        reason="executor_active",
    )
    await deactivate(client, container, 11)
    still = (await get(client, director, letter["id"])).json()["instructions"]
    assert {i["id"] for i in still} == {first["id"], second["id"]}
    # чужой без права — отказ; автор — может
    assert_error(
        await act(client, registrar, by_role["responsible"]["id"], "reassign", {"crm_user_id": 5}),
        403,
        "FORBIDDEN",
        reason="not_orphan_manager",
    )
    moved = await act(client, director, by_role["responsible"]["id"], "reassign", {"crm_user_id": 5})
    assert moved.status_code == 200, moved.text
    assert 5 in {i["person"]["crm_user_id"] for i in moved.json()["instructions"]}
    # второе поручение закрывает автор: письмо исполнено только когда не осталось «в работе»
    await deactivate(client, container, 5)
    closed = await act(client, director, by_role["responsible"]["id"], "close", {"reason": "Исполнитель ушёл"})
    assert closed.status_code == 200, closed.text
    assert_error(
        await act(client, director, by_role["responsible"]["id"], "close", {"reason": "Ещё"}),
        409,
        "CONFLICT",
        reason="invalid_state",
    )


async def test_the_deputy_keeps_deciding_for_a_deactivated_person(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    deputy = staff["registrar"]
    await cover(container, 3, deputy.id, ACTIVE)
    _, approval_id = await memo_route(client, staff)
    await personalize(container, approval_id, 3)
    await deactivate(client, container, 3)  # без принявшего: замещение остаётся
    items = (await client.get("/api/v1/approvals", headers=deputy.headers)).json()["items"]
    assert [i["id"] for i in items] == [approval_id]
    assert items[0]["acting_for"]["crm_user_id"] == 3

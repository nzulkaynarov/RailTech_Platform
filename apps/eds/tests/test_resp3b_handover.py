"""RESP-3b (pg): отключение сотрудника передаёт его работу в EDS принявшему; без принявшего поручение отключённого
перепоручает и закрывает автор резолюции или держатель `letters.resolve`; заместитель действует и за отключённого."""

import uuid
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
    await _approver(container, 24, "memos.approve")
    async with container.session_factory() as session:
        before = (await session.execute(text("SELECT assignee_crm_user_id FROM approval_steps"))).scalars().all()
    assert 3 in before
    await deactivate(client, container, 3, to=24)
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
    assert 24 in steps and 3 not in steps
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
    # список «без ответственного» отвечает по настоящему адресу и видит поручение отключённого (автор резолюции)
    listed = await client.get("/api/v1/orphans", headers=director.headers)
    assert listed.status_code == 200, listed.text
    assert {i["id"] for i in listed.json()["items"]} == {
        i["id"] for i in still if i["status"] == "in_work" and i["person"]["crm_user_id"] == 11
    }
    assert (await client.get("/api/v1/orphans", headers=registrar.headers)).json()["items"] == []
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


# --- визы: правило принявшего, список, подпись не двигается --------------------------------------------------------


async def _step_owner(container: Container, approval_id: str) -> int | None:
    async with container.session_factory() as session:
        owner: int | None = (
            await session.execute(
                text("SELECT assignee_crm_user_id FROM approval_steps WHERE approval_id = :a ORDER BY index LIMIT 1"),
                {"a": uuid.UUID(approval_id)},
            )
        ).scalar_one()
        return owner


async def _approver(container: Container, crm_user_id: int, *permissions: str) -> Person:
    from tests.helpers import seed_employee

    person = Person(crm_user_id, f"Согласующий {crm_user_id}", ["letters.read", "memos.create", *permissions])
    await seed_employee(
        container,
        crm_user_id,
        full_name=person.name,
        email=f"user{crm_user_id}@example.com",
        permissions={"eds": person.permissions, "sections": {}},
    )
    return person


async def test_a_personal_visa_goes_only_to_someone_who_may_approve_and_is_not_the_author(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    from tests.test_documents import create, submit

    manager = staff["manager"]
    # шаг адресован директору (3) лично: настоящий путь — документ с адресатом, затем отправка
    doc = await create(client, manager, addressee_crm_user_id=3)
    approval_id = str((await submit(client, manager, doc["id"])).json()["approval_id"])
    assert await _step_owner(container, approval_id) == 3

    # принявший без права согласовывать: шаг остаётся на отключённом и виден автору в списке
    await deactivate(client, container, 3, to=4)  # регистратор: нет `memos.approve`
    assert await _step_owner(container, approval_id) == 3
    listed = (await client.get("/api/v1/orphans", headers=manager.headers)).json()
    assert [s["id"] for s in listed["steps"]] == [approval_id]
    assert listed["steps"][0]["person"]["crm_user_id"] == 3
    # LINKS-1: the row opens the document, not the route id
    assert listed["steps"][0]["document_id"] == doc["id"]
    # чужой без права списка не видит
    assert (await client.get("/api/v1/orphans", headers=staff["registrar"].headers)).json()["steps"] == []

    # из списка: тому, кто не вправе, — отказ; тому, кто вправе, — передано, в журнале «кто → кому»
    refused = await client.post(
        f"/api/v1/approvals/{approval_id}/reassign-step", json={"crm_user_id": 4}, headers=manager.headers
    )
    assert refused.status_code == 422, refused.text
    approver = await _approver(container, 20, "memos.approve")
    ok = await client.post(
        f"/api/v1/approvals/{approval_id}/reassign-step", json={"crm_user_id": 20}, headers=manager.headers
    )
    assert ok.status_code == 204, ok.text
    assert await _step_owner(container, approval_id) == 20
    from tests.domain import outbox

    sent = [e["data"] for e in await outbox(container, "document.notice_requested")]
    assert [n for n in sent if n["recipients"] == [20] and n["notice_key"].startswith("handover-step:")]
    assert (await client.get("/api/v1/orphans", headers=manager.headers)).json()["steps"] == []
    assert approver.id == 20


async def test_a_holder_outside_the_route_cannot_open_it_but_passes_the_step_from_the_row(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """LINKS-1: `can_open` is the route's own visibility rule, so a row never links to «not found»."""
    from tests.test_documents import create, submit

    manager = staff["manager"]
    doc = await create(client, manager, addressee_crm_user_id=3)
    approval_id = str((await submit(client, manager, doc["id"])).json()["approval_id"])
    await deactivate(client, container, 3)
    successor = await _approver(container, 25, "approvals.decide")  # decides, but is neither author nor participant

    [row] = (await client.get("/api/v1/orphans", headers=successor.headers)).json()["steps"]
    assert (row["can_open"], row["document_visible"]) == (False, False)
    assert row["title"] == doc["number"]  # the subject is not shown to someone the document is closed to
    assert (await client.get(f"/api/v1/documents/{doc['id']}", headers=successor.headers)).status_code == 404
    reader = await _approver(container, 27, "approvals.decide", "registry.read")  # reads the register, not the route
    [seen] = (await client.get("/api/v1/orphans", headers=reader.headers)).json()["steps"]
    assert (seen["can_open"], seen["document_visible"]) == (False, True)
    assert doc["subject"] in seen["title"]
    assert (await client.get(f"/api/v1/documents/{doc['id']}", headers=reader.headers)).status_code == 200
    assert (await client.get(f"/api/v1/approvals/{approval_id}", headers=reader.headers)).status_code == 404
    assert (await client.get(f"/api/v1/approvals/{approval_id}", headers=successor.headers)).status_code == 404
    admin = await _approver(container, 28, "approvals.decide", "bus.manage")  # sees every route, not the register
    [shut] = (await client.get("/api/v1/orphans", headers=admin.headers)).json()["steps"]
    assert (shut["can_open"], shut["document_visible"]) == (True, False)
    assert shut["title"] == doc["number"]
    assert (await client.get(f"/api/v1/documents/{doc['id']}", headers=admin.headers)).status_code == 404
    [own] = (await client.get("/api/v1/orphans", headers=manager.headers)).json()["steps"]
    assert (own["can_open"], own["document_visible"]) == (True, True)  # the author opens it
    assert doc["subject"] in own["title"]
    assert (await client.get(f"/api/v1/approvals/{approval_id}", headers=manager.headers)).status_code == 200

    await _approver(container, 26, "memos.approve")
    passed = await client.post(
        f"/api/v1/approvals/{approval_id}/reassign-step", json={"crm_user_id": 26}, headers=successor.headers
    )
    assert passed.status_code == 204, passed.text
    assert await _step_owner(container, approval_id) == 26


async def test_a_visa_is_handed_to_a_receiver_with_the_right_and_the_journal_names_both(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    from tests.test_documents import create, submit

    manager = staff["manager"]
    await _approver(container, 21, "memos.approve")
    doc = await create(client, manager, addressee_crm_user_id=3)
    approval_id = str((await submit(client, manager, doc["id"])).json()["approval_id"])
    await deactivate(client, container, 3, to=21)
    assert await _step_owner(container, approval_id) == 21
    # получил только визу — всё равно получает уведомление (одно на передачу)
    from tests.domain import outbox

    notices = [e["data"] for e in await outbox(container, "document.notice_requested")]
    mine = [n for n in notices if n["recipients"] == [21] and n["notice_key"].startswith("handover:3:21:")]
    assert len(mine) == 1
    async with container.session_factory() as session:
        comment = (
            await session.execute(
                text("SELECT comment FROM journal WHERE action = 'approval.handed_over' ORDER BY at DESC LIMIT 1")
            )
        ).scalar_one()
    assert "Рустам Директоров" in comment
    assert "Согласующий 21" in comment


async def test_the_author_never_receives_the_visa_of_his_own_document(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    from tests.test_documents import create, submit

    author = await _approver(container, 22, "memos.approve", "memos.create")
    doc = await create(client, author, addressee_crm_user_id=3)
    approval_id = str((await submit(client, author, doc["id"])).json()["approval_id"])
    await deactivate(client, container, 3, to=22)  # у автора есть право, но шаг его же документа
    assert await _step_owner(container, approval_id) == 3


async def test_a_signing_step_never_moves_by_handover(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    from app.schemas.approvals import ApprovalTemplate
    from app.services import approvals

    await _approver(container, 23, "memos.approve")
    async with container.session_factory() as session, session.begin():
        route = await approvals.open_route(
            session,
            container.bus,
            template=ApprovalTemplate.SIGNING,
            title="Договор на подпись",
            steps=[approvals.StepSpec("Подписать", crm_user_id=3)],
            actor_id=5,
        )
        approval_id = str(route.id)
    await deactivate(client, container, 3, to=23)
    assert await _step_owner(container, approval_id) == 3  # подпись идёт по полномочиям: не передаётся


async def test_a_late_deactivated_event_after_reactivation_hands_nothing_over(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    from datetime import UTC, datetime

    from tests.helpers import seed_employee

    letter = await in_execution(client, staff, co_executor_ids=[12])
    # человека включили заново позже, чем «отключили»: запоздавшее событие ничего не передаёт
    await seed_employee(container, 11, full_name="Исполнитель 11", email="u11@example.com")
    async with container.session_factory() as session, session.begin():
        await session.execute(
            text("UPDATE employees SET updated_at = :t WHERE crm_user_id = 11"), {"t": datetime(2099, 1, 1, tzinfo=UTC)}
        )
    await deactivate(client, container, 11, to=12)
    after = (await get(client, staff["director"], letter["id"])).json()["instructions"]
    assert 11 in {i["person"]["crm_user_id"] for i in after if i["status"] == "in_work"}


async def test_a_twin_that_already_executed_does_not_leave_the_letter_open(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    letter = await in_execution(client, staff, co_executor_ids=[12])
    first, second = (await get(client, staff["director"], letter["id"])).json()["instructions"]
    twin = next(i for i in (first, second) if i["person"]["crm_user_id"] == 12)
    done = await act(
        client, Person(12, "Исполнитель 12", ["letters.read"]), twin["id"], "complete", {"report": "Готово"}
    )
    assert done.status_code == 200, done.text
    await deactivate(client, container, 11, to=12)
    card = (await get(client, staff["director"], letter["id"])).json()
    assert card["status"] == "executed"  # открытых поручений не осталось — письмо исполнено, а не висит в работе


async def test_the_receiver_gets_one_summary_notice_for_a_whole_handover(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    from tests.domain import outbox

    await in_execution(client, staff, co_executor_ids=[12])
    await deactivate(client, container, 11, to=12)
    notices = [e["data"] for e in await outbox(container, "notice.requested")]
    summary = [n for n in notices if n["notice_key"].startswith("handover:11:12:")]
    assert len(summary) == 1
    assert summary[0]["recipients"] == [12]


async def test_reassign_step_takes_only_the_step_of_the_gone_person_not_the_first_one(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    from tests.test_documents import create, submit

    manager = staff["manager"]
    await _approver(container, 30, "memos.approve")
    await _approver(container, 31, "memos.approve")
    doc = await create(client, manager, addressee_crm_user_id=3)
    approval_id = str((await submit(client, manager, doc["id"])).json()["approval_id"])
    async with container.session_factory() as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO approval_steps (approval_id, index, label, assignee_crm_user_id, status)"
                " VALUES (:a, 2, 'Согласовать', 30, 'pending')"
            ),
            {"a": uuid.UUID(approval_id)},
        )
        steps = (
            await session.execute(
                text("SELECT index, assignee_crm_user_id FROM approval_steps WHERE approval_id = :a ORDER BY index"),
                {"a": uuid.UUID(approval_id)},
            )
        ).all()
    assert [s[1] for s in steps][:2] == [3, 30]
    await deactivate(client, container, 30)  # вторая виза у отключённого, первая у действующего директора
    ok = await client.post(
        f"/api/v1/approvals/{approval_id}/reassign-step", json={"crm_user_id": 31}, headers=manager.headers
    )
    assert ok.status_code == 204, ok.text
    async with container.session_factory() as session:
        owners = (
            (
                await session.execute(
                    text("SELECT assignee_crm_user_id FROM approval_steps WHERE approval_id = :a ORDER BY index"),
                    {"a": uuid.UUID(approval_id)},
                )
            )
            .scalars()
            .all()
        )
    assert list(owners)[:2] == [3, 31]  # у работающего директора шаг на месте


async def test_the_author_cannot_pick_his_own_approver_when_nobody_is_deactivated(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    from tests.test_documents import create, submit

    manager = staff["manager"]
    await _approver(container, 32, "memos.approve")
    doc = await create(client, manager, addressee_crm_user_id=3)
    approval_id = str((await submit(client, manager, doc["id"])).json()["approval_id"])
    refused = await client.post(
        f"/api/v1/approvals/{approval_id}/reassign-step", json={"crm_user_id": 32}, headers=manager.headers
    )
    assert refused.status_code == 422, refused.text
    assert "executor_active" in refused.text
    assert await _step_owner(container, approval_id) == 3

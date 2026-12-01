"""NOT-CLIENT-TAIL (pg): заявка по письму закрыта в ERP (`erp.deal.lost`) — задача «Наложить резолюцию» снимается."""

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from app.container import Container
from tests.domain import Person, deliver_erp, erp_event
from tests.test_letters import act, register
from tests.test_notice_resolved import requested, resolved

pytestmark = pytest.mark.pg


async def awaiting(client: httpx.AsyncClient, who: Person) -> list[str]:
    body = (await client.get("/api/v1/letters", params={"status": "awaiting_resolution"}, headers=who.headers)).json()
    return [row["number"] for row in body["items"]]


def lost(erp_deal_id: int, time: str | None = None) -> dict[str, Any]:
    event = erp_event("erp/deal.lost.v1")
    event["data"]["deal"]["erp_deal_id"] = erp_deal_id
    if time:
        event["time"] = time
    return event


async def test_deal_lost_takes_the_letter_out_of_the_resolution_queue_and_keeps_it(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    letter = await register(client, staff["registrar"])  # заявка 905
    assert await awaiting(client, staff["director"]) == [letter["number"]]

    assert await deliver_erp(client, container, lost(905)) == "processed"

    assert await awaiting(client, staff["director"]) == []  # из очереди «Главной → Задачи» ушло
    card = (await client.get(f"/api/v1/letters/{letter['id']}", headers=staff["director"].headers)).json()
    assert card["status"] == "rejected" and card["number"] == letter["number"]  # зарегистрировано, номер прежний
    assert [e["action"] for e in card["journal"]] == ["letter.registered", "letter.rejected"]
    [event] = await resolved(container)
    assert f"letter:{letter['id']}:resolve_letter" in event["notice_keys"]  # и строка колокольчика снята


async def test_deal_lost_of_another_deal_leaves_the_letter_waiting(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    letter = await register(client, staff["registrar"])
    assert await deliver_erp(client, container, lost(424242)) == "processed"
    assert await awaiting(client, staff["director"]) == [letter["number"]]


async def test_a_letter_for_an_already_closed_request_never_waits_for_a_resolution(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """Состояние, а не момент события: письмо ПОСЛЕ закрытия заявки сразу `rejected`, без строки."""
    assert await deliver_erp(client, container, lost(905, "2026-10-20T05:00:00Z")) == "processed"
    letter = await register(client, staff["registrar"])
    assert letter["status"] == "rejected" and letter["number"] == "IN-001/26"
    assert await awaiting(client, staff["director"]) == []
    assert await requested(container, "resolve_letter") == []  # колокольчик не звонил вовсе


async def test_returned_then_closed_then_resubmitted_does_not_come_back_to_the_director(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """Директор вернул, заявку закрыли, регистратор «Подал снова»: письма в очереди и строки в колокольчике нет."""
    letter = await register(client, staff["registrar"])
    assert (await act(client, staff["director"], letter["id"], "return", {"comment": "Уточните"})).status_code == 200
    assert await deliver_erp(client, container, lost(905)) == "processed"  # письмо `returned` — событие его не трогает
    before = len(await requested(container, "resolve_letter"))

    again = await act(client, staff["registrar"], letter["id"], "submit", {"comment": "Уточнил"})
    assert again.status_code == 200, again.text
    body = again.json()
    assert body["status"] == "rejected" and body["number"] == letter["number"]
    assert [e["action"] for e in body["journal"]][-2:] == ["letter.resubmitted", "letter.rejected"]
    assert await awaiting(client, staff["director"]) == []
    assert len(await requested(container, "resolve_letter")) == before  # нового «Наложите резолюцию» нет


async def test_resubmit_with_a_link_to_a_closed_request_is_settled_by_the_new_link(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    letter = await register(
        client, staff["registrar"], links={"erp_request_id": 78, "erp_deal_id": 906, "deal_number": "Д-906"}
    )
    assert (
        await act(client, staff["director"], letter["id"], "return", {"comment": "Не та заявка"})
    ).status_code == 200
    assert await deliver_erp(client, container, lost(905)) == "processed"
    ok = await act(client, staff["registrar"], letter["id"], "submit", {"links": {"erp_deal_id": 905}})
    assert ok.json()["status"] == "rejected"  # поправил ссылку на закрытую заявку


async def test_letters_hanging_before_the_rule_are_settled_by_the_sweep(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """Письмо ждёт резолюции, заявка закрыта до выкатки: сверка снимает письмо и строку колокольчика."""
    from app.models import ClosedDeal
    from app.services import letters, notice_reconcile

    letter = await register(client, staff["registrar"])
    other = await register(
        client, staff["registrar"], links={"erp_request_id": 78, "erp_deal_id": 906, "deal_number": "Д-906"}
    )
    async with container.session_factory() as session:
        session.add(ClosedDeal(erp_deal_id=905, lost_at=datetime(2026, 9, 1, tzinfo=UTC)))
        await session.commit()
    assert sorted(await awaiting(client, staff["director"])) == [letter["number"], other["number"]]

    async with container.session_factory() as session:
        assert await letters.settle_closed_requests(session, container.bus) == [letter["number"]]
        assert await notice_reconcile.run(session, container.bus, apply=True) >= 1
        await session.commit()
        assert await letters.settle_closed_requests(session, container.bus) == []  # повтор ничего не меняет
    assert await awaiting(client, staff["director"]) == [other["number"]]  # чужая заявка не тронута
    objects = [e["object"] for e in await resolved(container) if "object" in e]
    assert {"kind": "letter", "id": letter["id"]} in objects


async def test_repeated_deal_lost_changes_nothing(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    letter = await register(client, staff["registrar"])
    assert await deliver_erp(client, container, lost(905)) == "processed"
    assert await deliver_erp(client, container, lost(905)) == "processed"
    card = (await client.get(f"/api/v1/letters/{letter['id']}", headers=staff["director"].headers)).json()
    assert [e["action"] for e in card["journal"]].count("letter.rejected") == 1

"""NOT-CLIENT-TAIL (pg): заявка по письму закрыта в ERP (`erp.deal.lost`) — задача «Наложить резолюцию» снимается."""

from typing import Any

import httpx
import pytest

from app.container import Container
from tests.domain import Person, deliver_erp, erp_event
from tests.test_letters import register
from tests.test_notice_resolved import resolved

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


async def test_a_late_deal_lost_does_not_touch_a_letter_registered_after_it(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    letter = await register(client, staff["registrar"])
    assert await deliver_erp(client, container, lost(905, "2026-10-20T05:00:00Z")) == "processed"
    assert await awaiting(client, staff["director"]) == [letter["number"]]


async def test_repeated_deal_lost_changes_nothing(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    letter = await register(client, staff["registrar"])
    assert await deliver_erp(client, container, lost(905)) == "processed"
    assert await deliver_erp(client, container, lost(905)) == "processed"
    card = (await client.get(f"/api/v1/letters/{letter['id']}", headers=staff["director"].headers)).json()
    assert [e["action"] for e in card["journal"]].count("letter.rejected") == 1

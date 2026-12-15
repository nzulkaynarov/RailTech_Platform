"""OBL-1b: подписанта «На подпись» называет отправитель; порядок в списке его не выбирает.

Покрыто: несколько держателей без названного подписанта — отказ со списком имён, маршрут не открывается; единственный
держатель берётся сам; названный среди нескольких получает маршрут; названный вне держателей — отказ; единственный
держатель вне системы — отказ с путём «подписано вне системы + скан»; напоминание о держателе без учётной записи уходит
держателям `signing.manage`, а не самому человеку и не первому директору; `candidates[0]` нигде не вернулся.
"""

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.container import Container
from app.services import signing_reminders
from tests.domain import Person, deliver_erp, outbox
from tests.helpers import seed_employee
from tests.test_commercial_signing import signing_requested
from tests.test_obl1_off_system_signer import (  # noqa: F401
    OWN_COMPANY,
    PERSON_ID,
    URL,
    _check,
    _own_letterhead,
    charter,
    issue,
    person_event,
    seed_person,
)

pytestmark = pytest.mark.pg

ROUTES = {"template": ["signing"], "status": ["open"]}


async def _hold(client: httpx.AsyncClient, staff: dict[str, Person], *who: str, kind: str = "quote") -> None:
    for name in who:
        await issue(
            client, staff["admin"], crm_user_id=staff[name].id, kinds=[kind], basis="charter", valid_from="2026-01-01"
        )


async def _open_for(client: httpx.AsyncClient, staff: dict[str, Person], name: str) -> int:
    found = await client.get("/api/v1/approvals", params=ROUTES, headers=staff[name].headers)
    return len(found.json()["items"])


async def _decided(container: Container) -> dict[str, Any]:
    return dict((await outbox(container, "signing.decided"))[-1]["data"])


async def test_several_holders_without_a_named_signer_are_not_resolved_by_order(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _hold(client, staff, "director", "accountant")
    envelope = signing_requested(kind="quote", object_id=31, number="КП-31")
    envelope["data"]["requested_signer"] = None
    assert await deliver_erp(client, container, envelope) == "processed"
    decided = await _decided(container)
    assert decided["decision"] == "rejected" and "Выберите подписанта" in decided["comment"]
    assert staff["director"].name in decided["comment"] and staff["accountant"].name in decided["comment"]
    assert await _open_for(client, staff, "director") == 0 and await _open_for(client, staff, "accountant") == 0


async def test_a_sole_holder_is_the_signer_and_a_named_one_among_several_gets_the_route(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _hold(client, staff, "director")
    solo = signing_requested(kind="quote", object_id=32, number="КП-32")
    solo["data"]["requested_signer"] = None
    assert await deliver_erp(client, container, solo) == "processed"
    assert await _open_for(client, staff, "director") == 1
    await _hold(client, staff, "accountant")
    named = signing_requested(
        kind="quote",
        object_id=33,
        number="КП-33",
        signer_crm_user_id=staff["accountant"].id,
        signer_name=staff["accountant"].name,
    )
    assert await deliver_erp(client, container, named) == "processed"
    assert await _open_for(client, staff, "accountant") == 1
    assert await _open_for(client, staff, "director") == 1  # маршрут КП-32; по КП-33 директору ничего не пришло


async def test_a_signer_outside_the_holders_is_refused(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _hold(client, staff, "director", "accountant")
    outsider = signing_requested(
        kind="quote", object_id=34, number="КП-34", signer_crm_user_id=staff["manager"].id, signer_name="Менеджер"
    )
    assert await deliver_erp(client, container, outsider) == "processed"
    assert (await _decided(container))["decision"] == "rejected"
    for name in ("director", "accountant", "manager"):
        assert await _open_for(client, staff, name) == 0


async def test_a_sole_off_system_holder_gets_the_way_out_in_the_refusal(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await seed_person(client, container)
    await issue(client, staff["admin"], **charter(PERSON_ID, "quote"))
    envelope = signing_requested(kind="quote", object_id=35, number="КП-35")
    envelope["data"]["requested_signer"] = None
    assert await deliver_erp(client, container, envelope) == "processed"
    decided = await _decided(container)
    assert decided["decision"] == "rejected"
    assert "вне системы" in decided["comment"] and "оригинал" in decided["comment"]


def test_the_first_of_the_list_is_picked_nowhere() -> None:
    """Храповик: выбор «первого по порядку» не возвращается ни в EDS, ни в ERP (весь backend), ни в BFF."""
    root = Path(__file__).resolve().parents[2]
    pattern = re.compile(r"candidates\[0\]")
    skipped = {"tests", ".venv", ".venv-tools", "node_modules", "migrations"}
    hits = []
    scanned = 0
    for base in (root / "eds" / "app", root / "erp" / "backend", root / "platform" / "bff" / "app"):
        for path in base.rglob("*.py"):
            if skipped & set(path.relative_to(root).parts) or path.name.startswith("test_"):
                continue
            scanned += 1
            text = path.read_text(encoding="utf-8")
            if (
                pattern.search(text) and "signer" in text
            ):  # `candidates[0]` в коде подписи; прочие «кандидаты» — не о нём
                hits.append(str(path.relative_to(root)))
    assert scanned > 500  # обход действительно прошёл по коду, а не по пустому месту
    assert hits == []


# --- напоминание о держателе без учётной записи ----------------------------------------------------------------------

NOW = datetime(2026, 11, 5, 4, 30, tzinfo=UTC)  # 09:30 в Ташкенте


async def _remind(container: Container) -> int:
    async with container.session_factory() as session, session.begin():
        return await signing_reminders.send_expiry_reminders(session, container.bus, now=NOW)


async def test_reminder_goes_to_every_holder_of_signing_manage_not_to_the_first_director(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await seed_employee(
        container, 2, full_name="Второй Управляющий", email="user2@example.com", permissions={"eds": ["signing.manage"]}
    )
    await issue(
        client,
        staff["admin"],
        crm_user_id=staff["manager"].id,
        kinds=["contract"],
        basis="charter",
        valid_from="2026-01-01",
        valid_to="2026-11-19",
    )
    assert await _remind(container) == 1
    (event,) = await outbox(container, "signing_authority.expiring")
    data = event["data"]
    assert sorted(data["recipients"]) == sorted([2, staff["admin"].id])  # все держатели `signing.manage`
    assert staff["director"].id not in data["recipients"]  # не «первый директор» и не сам держатель
    assert staff["manager"].id not in data["recipients"]


async def test_no_reminder_goes_for_a_person_without_account_until_the_event_can_name_them(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """Событие `signing_authority.expiring.v1` требует у держателя `crm_user_id` (L8): человек без учётной записи
    ждёт v2 события. До него напоминания о нём нет, а адресат — не «первый директор» и не сам человек."""
    await seed_person(client, container)
    await issue(client, staff["admin"], **charter(PERSON_ID, "contract", valid_to="2026-11-19"))
    assert await _remind(container) == 0
    assert await outbox(container, "signing_authority.expiring") == []


# --- связь с организацией бланка — по ключу человека, а не по имени -----------------------------------------------


async def test_two_people_with_the_same_name_are_told_apart_by_the_key_not_the_name(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """Тёзка из другой организации не получает полномочие и не проходит проверку подписанта: ключ решает, имя — нет."""
    ours, namesake = PERSON_ID, PERSON_ID + 1
    await seed_person(client, container, person_id=ours, name="Анна Пример")
    await seed_person(client, container, person_id=namesake, name="Анна Пример", company=OWN_COMPANY + 1)
    refused = await client.post(URL, json=charter(namesake), headers=staff["admin"].headers)
    assert refused.status_code == 422, refused.text
    assert "not_linked" in refused.text
    await issue(client, staff["admin"], **charter(ours))
    assert (await _check(client, erp_person_id=ours))["allowed"] is True
    other = await _check(client, erp_person_id=namesake)
    assert (other["allowed"], other["reason"]) == (False, "no_authority")
    picked = (await client.get("/api/v1/signing/people", headers=staff["admin"].headers)).json()["items"]
    assert [p["erp_person_id"] for p in picked] == [ours]

"""КОЛОКОЛ-1 (pg): выполненное, отменённое и переданное задание снимает строку «Требуют действия» — событием
`document.notice_resolved`, по ключам исходных уведомлений. Каждый источник: КП, виза, подпись, резолюция, подпись
письма (передача, отзыв), снятие круга, сверка прежних строк."""

import json
from typing import Any

import httpx
import jsonschema
import pytest
from referencing import Registry, Resource

from app.container import Container
from app.services import notice_reconcile
from tests.domain import Person, deliver_erp, outbox
from tests.helpers import EVENTS
from tests.test_commercial_signing import _grant_director, _open_ids, _request
from tests.test_documents import create, decide, submit
from tests.test_ed6_signer import DIRECTOR, REGISTRAR
from tests.test_gl0_signing import handed_by_manager
from tests.test_letter_instructions import BANK, DUE
from tests.test_letter_instructions import act as instruction_act
from tests.test_letter_instructions import register as register_office
from tests.test_letter_instructions import resolve as office_resolve
from tests.test_letterhead_letters import PAIR, deliver_letterhead
from tests.test_letters import RESOLUTION, act, register
from tests.test_quotes import ready

pytestmark = pytest.mark.pg


def _registry() -> Any:
    registry = Registry()
    for name in ("_defs.v1.json", "_defs.v2.json"):
        defs = json.loads((EVENTS / "eds" / name).read_text(encoding="utf-8"))
        registry = registry.with_resource(defs["$id"], Resource.from_contents(defs))
    return registry


async def resolved(container: Container) -> list[dict[str, Any]]:
    schema = json.loads((EVENTS / "eds" / "document.notice_resolved.v1.json").read_text(encoding="utf-8"))
    found = [e["data"] for e in await outbox(container, "document.notice_resolved")]
    for data in found:
        jsonschema.Draft202012Validator(schema, registry=_registry()).validate(data)
    return found


async def requested(container: Container, kind: str) -> list[dict[str, Any]]:
    return [e["data"] for e in await outbox(container, "document.notice_requested") if e["data"]["kind"] == kind]


def keys_of(events: list[dict[str, Any]]) -> list[str]:
    return [k for e in events for k in e.get("notice_keys", [])]


async def test_quote_decision_resolves_the_approve_quote_notice(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await ready(client, container)
    [notice] = await requested(container, "approve_quote")
    assert await resolved(container) == []  # пока никто не решил — строка остаётся
    route = notice["approval"]["eds_approval_id"]

    assert (await decide(client, staff["director"], route, "approve")).status_code == 200
    [event] = await resolved(container)
    assert event["reason"] == "done" and event["actor"]["crm_user_id"] == staff["director"].id
    assert f"approval:{route}:s1" in event["notice_keys"]
    assert notice["notice_key"].startswith(f"approval:{route}:s1")  # снимаемый ключ — начало ключа уведомления


async def test_contract_visa_resolves_its_own_step_and_signature_resolves_the_last(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _grant_director(client, staff)
    await deliver_erp(client, container, _request(staff))
    [route] = await _open_ids(client, staff)

    for who in ("accountant", "lawyer"):
        resp = await decide(client, staff[who], route, "approve")
        assert resp.status_code == 200, resp.text
    # снят только шаг, который решили: следующая виза и подпись остаются
    assert keys_of(await resolved(container)) == [f"approval:{route}:s1", f"approval:{route}:s2"]

    assert (await decide(client, staff["director"], route, "approve")).status_code == 200
    assert keys_of(await resolved(container))[-1] == f"approval:{route}:s3"


async def test_rejected_contract_resolves_every_step_of_the_route(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _grant_director(client, staff)
    await deliver_erp(client, container, _request(staff))
    [route] = await _open_ids(client, staff)

    resp = await decide(client, staff["accountant"], route, "reject", comment="Неверная сумма")
    assert resp.status_code == 200, resp.text
    [event] = await resolved(container)
    assert event["notice_keys"] == [f"approval:{route}:s1", f"approval:{route}:s2", f"approval:{route}:s3"]


async def test_accountant_who_sent_the_contract_for_signing_still_gets_his_visa_notice(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """Walk 2026-11-29: the visa task was in «Задачи» but not in the bell — the sender was skipped as «own action»."""
    await _grant_director(client, staff)
    envelope = _request(staff)
    envelope["data"]["requested_by"] = {
        "crm_user_id": staff["accountant"].id,
        "name": staff["accountant"].name,
        "position": "",
    }
    await deliver_erp(client, container, envelope)
    [visa] = await requested(container, "visa_commercial")
    assert visa["recipients"] == [staff["accountant"].id]


async def test_resolution_resolves_the_resolve_letter_notice(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    letter = await register(client, staff["registrar"])
    assert await resolved(container) == []
    assert (await act(client, staff["director"], letter["id"], "resolution", RESOLUTION)).status_code == 200
    assert keys_of(await resolved(container)) == [
        f"letter:{letter['id']}:resolve_letter",
        f"letter:{letter['id']}:returned",
    ]


async def test_withdrawing_a_letter_from_signing_resolves_only_the_former_signers_task(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    doc = await handed_by_manager(client, staff)
    done = await client.post(f"/api/v1/documents/{doc['id']}/withdraw", headers=staff["manager"].headers)
    assert done.status_code == 200, done.text
    [event] = await resolved(container)
    assert event["reason"] == "cancelled"
    assert event["notice_keys"] == [f"document:{doc['id']}:letter_sign_requested:{REGISTRAR}"]


async def test_reassigned_signer_loses_the_task_the_new_one_keeps_it(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    doc = await handed_by_manager(client, staff)
    changed = await client.post(
        f"/api/v1/documents/{doc['id']}/signer", json={"signer_crm_user_id": DIRECTOR}, headers=staff["manager"].headers
    )
    assert changed.status_code == 200, changed.text
    [event] = await resolved(container)
    assert event["reason"] == "reassigned"
    assert event["notice_keys"] == [f"document:{doc['id']}:letter_sign_requested:{REGISTRAR}"]
    # новый подписант: его ключ начинается с `…:{DIRECTOR}` и снятым ключом старого не задет
    keys = [n["notice_key"] for n in await requested(container, "letter_sign_requested")]
    assert not keys[-1].startswith(f"{event['notice_keys'][0]}:") and keys[-1] != event["notice_keys"][0]


async def test_signing_the_letter_resolves_every_sign_request(
    client: httpx.AsyncClient,
    container: Container,
    staff: dict[str, Person],
    deferred: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RT_BUS_SECRET_EDS_CRM", PAIR)
    await deliver_letterhead(client, container)
    doc = await handed_by_manager(client, staff)
    signed = await client.post(
        f"/api/v1/documents/{doc['id']}/sign", json={"send": False}, headers=staff["registrar"].headers
    )
    assert signed.status_code == 200, signed.text
    [event] = await resolved(container)
    assert event["reason"] == "done"
    assert f"document:{doc['id']}:letter_sign_requested" in event["notice_keys"]


async def test_new_quote_version_cancels_the_old_route_tasks(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await ready(client, container, version=1)
    [first] = await requested(container, "approve_quote")
    await ready(client, container, version=2)
    events = await resolved(container)
    assert events and events[0]["reason"] == "cancelled"
    assert f"approval:{first['approval']['eds_approval_id']}:s1" in events[0]["notice_keys"]


async def test_reconcile_closes_old_rows_by_object_and_leaves_the_waiting_step(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _grant_director(client, staff)
    await deliver_erp(client, container, _request(staff))
    [route] = await _open_ids(client, staff)
    assert (await decide(client, staff["accountant"], route, "approve")).status_code == 200  # виза юриста — текущий шаг
    letter = await register(client, staff["registrar"])
    open_letter = await register(
        client, staff["registrar"], links={"erp_request_id": 78, "erp_deal_id": 906, "deal_number": "ЗВ-2026-105"}
    )
    assert (await act(client, staff["director"], letter["id"], "resolution", RESOLUTION)).status_code == 200

    async with container.session_factory() as session:
        closed = {(c.object_kind, str(c.object_id)): c.kinds for c in await notice_reconcile.collect(session)}
    # две визы подряд одного вида: пока юрист не завизировал, строки вида «виза» не трогаются — иначе пропала бы его
    assert ("approval", route) not in closed
    assert ("letter", letter["id"]) in closed
    assert ("letter", open_letter["id"]) not in closed  # письмо ещё ждёт резолюции


async def test_reconcile_publishes_only_on_apply(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    letter = await register(client, staff["registrar"])
    assert (await act(client, staff["director"], letter["id"], "resolution", RESOLUTION)).status_code == 200
    before = len(await resolved(container))
    async with container.session_factory() as session:
        assert await notice_reconcile.run(session, container.bus, apply=False) >= 1
        await session.commit()
    assert len(await resolved(container)) == before
    async with container.session_factory() as session:
        await notice_reconcile.run(session, container.bus, apply=True)
        await session.commit()
    objects = [e["object"] for e in (await resolved(container))[before:] if "object" in e]
    assert {"kind": "letter", "id": letter["id"]} in objects


async def test_office_resolution_resolves_the_resolve_letter_notice(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """Основная масса входящих идёт путём делопроизводства: резолюция снимает «Наложите резолюцию» и там."""
    letter = await register_office(client, staff["registrar"], BANK, addressee_crm_user_id=3)
    assert await resolved(container) == []
    done = await office_resolve(
        client, staff["director"], letter["id"], kind="execute", text="Разобраться", responsible_crm_user_id=11, due=DUE
    )
    assert done.status_code == 200, done.text
    assert f"letter:{letter['id']}:resolve_letter" in keys_of(await resolved(container))


async def test_re_resolution_after_return_to_author_resolves_the_returned_row(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    letter = await register_office(client, staff["registrar"], BANK, addressee_crm_user_id=3)
    first = await office_resolve(
        client, staff["director"], letter["id"], kind="execute", text="Разобраться", responsible_crm_user_id=11, due=DUE
    )
    [instruction] = first.json()["instructions"]
    returned = await instruction_act(client, staff["supplier"], instruction["id"], "return", {"reason": "Не моё"})
    assert returned.status_code == 200, returned.text
    # поручение, которого больше нет, у исполнителя не висит
    assert f"instruction:{instruction['id']}:assigned" in keys_of(await resolved(container))
    before = len(await resolved(container))

    again = await office_resolve(
        client, staff["director"], letter["id"], kind="execute", text="Бухгалтерии", responsible_crm_user_id=11, due=DUE
    )
    assert again.status_code == 200, again.text
    assert f"letter:{letter['id']}:returned" in keys_of((await resolved(container))[before:])


async def test_reconcile_keeps_the_memo_task_of_the_current_round_after_return_and_resubmit(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    doc = await create(client, staff["manager"])
    first = (await submit(client, staff["manager"], doc["id"])).json()["approval_id"]
    assert (await decide(client, staff["director"], first, "return", comment="Добавьте смету")).status_code == 200
    assert (await submit(client, staff["manager"], doc["id"], {"text": "Смета приложена"})).status_code == 200

    async with container.session_factory() as session:
        closed = await notice_reconcile.collect(session)
    # круг 1 закрыт возвратом, но approve_memo круга 2 ждёт директора: строку «Согласуйте» по объекту не снимаем
    assert not any(c.object_id.hex == doc["id"].replace("-", "") and "approve_memo" in c.kinds for c in closed)

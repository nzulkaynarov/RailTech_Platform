"""Сигналы о задачах «Главной» (ГЛ-2, pg): задача пришла к сотруднику — одно уведомление; ничего лишнего автору и
тому, кто запустил шаг. Тексты и получатели выводятся из шага маршрута и письма — тех же фактов, что строка очереди."""

import json
from typing import Any

import httpx
import jsonschema
import pytest
from referencing import Registry, Resource

from app.container import Container
from tests.domain import Person, deliver_erp, outbox
from tests.helpers import EVENTS, seed_employee
from tests.test_commercial_signing import _grant_director, _open_ids, _pass_visas, _request
from tests.test_documents import WITH_AMOUNT, create, decide, submit
from tests.test_letters import act, register
from tests.test_payments import to_accountant
from tests.test_quotes import ready

pytestmark = pytest.mark.pg

TASK_KINDS = {
    "approve_quote",
    "resolve_letter",
    "approve_memo",
    "pay_memo",
    "sign_commercial",
    "visa_commercial",
    "rework_document",
}


def _registry() -> Any:
    registry = Registry()
    for name in ("_defs.v1.json", "_defs.v2.json"):
        defs = json.loads((EVENTS / "eds" / name).read_text(encoding="utf-8"))
        registry = registry.with_resource(defs["$id"], Resource.from_contents(defs))
    return registry


async def tasks(container: Container, kind: str | None = None) -> list[dict[str, Any]]:
    schema = json.loads((EVENTS / "eds" / "document.notice_requested.v2.json").read_text(encoding="utf-8"))
    found = [e["data"] for e in await outbox(container, "document.notice_requested")]
    for data in found:
        jsonschema.Draft202012Validator(
            schema, registry=_registry(), format_checker=jsonschema.FormatChecker()
        ).validate(data)
    return [d for d in found if d["kind"] in TASK_KINDS and (kind is None or d["kind"] == kind)]


async def test_memo_sent_for_approval_signals_the_director_and_not_the_author(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    doc = await create(client, staff["manager"])
    assert await tasks(container) == []  # черновик — никому
    await submit(client, staff["manager"], doc["id"])

    [notice] = await tasks(container)
    assert notice["kind"] == "approve_memo" and notice["recipients"] == [3]  # директор, не автор (5)
    assert notice["title"] == f"Согласуйте: Служебка {doc['number']}"
    assert notice["document"]["eds_document_id"] == doc["id"]
    assert notice["notice_key"].endswith(":s1:approve_memo")


async def test_memo_with_amount_reaches_the_accountant_when_the_director_approves(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await to_accountant(client, staff, **WITH_AMOUNT)

    kinds = [(n["kind"], n["recipients"]) for n in await tasks(container)]
    assert kinds == [("approve_memo", [3]), ("pay_memo", [3, 6])]  # шаг оплаты — и бухгалтера, и директора
    keys = [n["notice_key"] for n in await tasks(container)]
    assert len(set(keys)) == 2  # шаг — один ключ: повтор доставки не размножит строку


async def test_returned_document_signals_only_the_author(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    doc = await create(client, staff["manager"])
    approval_id = (await submit(client, staff["manager"], doc["id"])).json()["approval_id"]
    assert (await decide(client, staff["director"], approval_id, "return", comment="Уточните сумму")).status_code == 200

    [notice] = await tasks(container, "rework_document")
    assert notice["recipients"] == [5]
    assert notice["subtitle"] == "Вернул Рустам Директоров: Уточните сумму"
    assert notice["document"]["eds_document_id"] == doc["id"]


async def test_quote_for_approval_signals_the_holders_of_the_decision_right_once(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await ready(client, container)
    [notice] = await tasks(container, "approve_quote")
    assert 3 in notice["recipients"]
    assert notice["approval"]["template"] == "quote" and notice["title"].startswith("КП на одобрение: ")
    await ready(client, container)  # повтор события ERP: круг прежний, уведомления второго нет
    assert len(await tasks(container, "approve_quote")) == 1


async def test_contract_visas_then_signature_each_signal_their_own_holder(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _grant_director(client, staff)
    await deliver_erp(client, container, _request(staff))
    [approval_id] = await _open_ids(client, staff)

    [visa] = await tasks(container)
    assert visa["kind"] == "visa_commercial" and visa["recipients"] == [6]  # бухгалтер; юрист — когда придёт его шаг
    await _pass_visas(client, staff, approval_id)

    assert [(n["kind"], n["recipients"]) for n in await tasks(container)] == [
        ("visa_commercial", [6]),
        ("visa_commercial", [staff["lawyer"].id]),
        ("sign_commercial", [3]),
    ]
    assert all(n["approval"]["eds_approval_id"] == approval_id for n in await tasks(container))


async def test_inbound_letter_awaiting_resolution_signals_the_addressee(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    letter = await register(client, staff["registrar"])
    [notice] = await tasks(container, "resolve_letter")
    assert notice["recipients"] == [3]  # адресат по умолчанию — директор; делопроизводитель, регистрировавший, — нет
    assert notice["letter"]["eds_letter_id"] == letter["id"]
    assert notice["notice_key"] == f"letter:{letter['id']}:resolve_letter"


async def _accountants_memo_at_payment_step(client: httpx.AsyncClient, staff: dict[str, Person]) -> None:
    """Служебка с суммой от бухгалтера: директор согласовал, шаг оплаты (`payments.confirm`) стал текущим."""
    doc = await create(client, staff["accountant"], **WITH_AMOUNT)
    approval_id = (await submit(client, staff["accountant"], doc["id"])).json()["approval_id"]
    assert (await decide(client, staff["director"], approval_id, "approve")).status_code == 200


async def test_author_is_skipped_on_his_own_step_when_another_holder_exists(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await seed_employee(container, 21, email="pay2@example.com", permissions={"eds": ["payments.confirm"]})
    await _accountants_memo_at_payment_step(client, staff)

    [notice] = await tasks(container, "pay_memo")
    assert 6 not in notice["recipients"]  # автор (6) держит право, но шаг не его: как access.step_open_to
    assert 21 in notice["recipients"]


async def test_author_gets_his_own_step_when_he_is_the_only_holder(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    director = staff["director"]  # право оплаты есть у директора из ростера — убираем, чтобы держатель был один
    rights = [p for p in director.permissions if p != "payments.confirm"]
    await seed_employee(
        container, director.id, email="user3@example.com", permissions={"eds": rights, "sections": director.sections}
    )
    await _accountants_memo_at_payment_step(client, staff)

    [notice] = await tasks(container, "pay_memo")
    assert notice["recipients"] == [6]  # другого держателя нет — шаг не повисает без сигнала


async def test_resubmitted_returned_letter_signals_the_addressee_again(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    letter = await register(client, staff["registrar"])
    for comment in ("Уточните количество", "Ещё раз уточните"):
        assert (await act(client, staff["director"], letter["id"], "return", {"comment": comment})).status_code == 200
        assert (await act(client, staff["registrar"], letter["id"], "submit", {"comment": "ok"})).status_code == 200

    notices = await tasks(container, "resolve_letter")  # регистрация + две подачи: у директора три прихода строки
    assert [n["recipients"] for n in notices] == [[3], [3], [3]]
    assert len({n["notice_key"] for n in notices}) == 3  # ключ меняется с подачей, иначе CRM отбросит повтор


async def test_lawyer_gets_the_visa_task_when_the_accountant_who_sent_it_visas_first(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """Walk 2026-11-28: the accountant sent the contract for signing and visaed first; the lawyer gets the next step."""
    await _grant_director(client, staff)
    envelope = _request(staff)
    envelope["data"]["requested_by"] = {
        "crm_user_id": staff["accountant"].id,
        "name": staff["accountant"].name,
        "position": "",
    }
    await deliver_erp(client, container, envelope)
    [approval_id] = await _open_ids(client, staff)
    resp = await client.post(
        f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"}, headers=staff["accountant"].headers
    )
    assert resp.status_code == 200, resp.text

    visas = await tasks(container, "visa_commercial")
    assert [n["recipients"] for n in visas][-1] == [staff["lawyer"].id]
    mine = await client.get(
        "/api/v1/approvals",
        params={"mine": "true", "template": ["signing"], "status": ["open"]},
        headers=staff["lawyer"].headers,
    )
    assert [item["id"] for item in mine.json()["items"]] == [approval_id]


async def test_lawyer_waits_for_the_accountant_and_the_test_company_gate_does_not_hide_the_route(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """Walk 2026-11-28, "no visa task for the lawyer": the route is sequential (accountant, then lawyer). Before the
    accountant's visa the lawyer's queue and bell are empty by design, but the route is listed for him. The ТЕСТ-2 gate
    is not the cause: the signing route carries no company (ERP sends `erp_company_id: null`), so a test company mark
    neither removes it from the default queue nor flags the notice `is_test`."""
    from tests.test_test_companies import COMPANY, company_event

    assert await deliver_erp(client, container, company_event("2026-11-28T09:00:00Z", is_test=True)) == "processed"
    await _grant_director(client, staff)
    envelope = _request(staff)
    envelope["data"]["object"]["erp_company_id"] = COMPANY  # the deal's company is a test one
    await deliver_erp(client, container, envelope)
    [approval_id] = await _open_ids(client, staff)

    async def queue(who: str, **params: Any) -> list[str]:
        resp = await client.get(
            "/api/v1/approvals",
            params={"template": ["signing"], "status": ["open"], **params},
            headers=staff[who].headers,
        )
        assert resp.status_code == 200, resp.text
        return [item["id"] for item in resp.json()["items"]]

    # the first step is the accountant's: the lawyer has nothing "mine" yet, but sees the route among all
    assert await queue("accountant", mine="true") == [approval_id]
    assert await queue("lawyer", mine="true") == []
    assert await queue("lawyer", mine="false") == [approval_id]
    assert [n["recipients"] for n in await tasks(container, "visa_commercial")] == [[staff["accountant"].id]]

    resp = await client.post(
        f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"}, headers=staff["accountant"].headers
    )
    assert resp.status_code == 200, resp.text

    # the gate does not touch the route: no `test` parameter needed, the notice is not flagged
    assert await queue("lawyer", mine="true") == [approval_id]
    assert await queue("lawyer", mine="false") == [approval_id]
    visas = await tasks(container, "visa_commercial")
    assert visas[-1]["recipients"] == [staff["lawyer"].id]
    assert not visas[-1].get("is_test")


async def test_next_step_reaches_the_holder_who_decided_the_previous_step(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """Директор держит и право оплаты: после его «согласовано» шаг оплаты его — в «Задачах» и в колокольчике."""
    doc = await create(client, staff["accountant"], **WITH_AMOUNT)
    approval_id = (await submit(client, staff["accountant"], doc["id"])).json()["approval_id"]
    assert (await decide(client, staff["director"], approval_id, "approve")).status_code == 200

    [notice] = await tasks(container, "pay_memo")
    assert staff["director"].id in notice["recipients"]  # решивший предыдущий шаг не отсечён


async def test_first_step_of_the_authors_own_memo_reaches_the_sole_director(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """Служебка единственного директора: шаг его, `step_open_to` его показывает — значит, и колокольчик."""
    doc = await create(client, staff["director"])
    assert (await submit(client, staff["director"], doc["id"])).status_code == 200

    [notice] = await tasks(container, "approve_memo")
    assert notice["recipients"] == [staff["director"].id]

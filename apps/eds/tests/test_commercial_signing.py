"""Тесты сервиса и обработчика коммерческой подписи (SIGN-4, ADR-0024):
`uz.railtech.erp.signing.requested.v1` -> `uz.railtech.eds.signing.decided.v1`.
"""

import copy
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.container import Container
from app.models import ApprovalStep
from app.services.visa_names import step_name
from tests.domain import Person, deliver_erp, erp_event, outbox
from tests.helpers import example

pytestmark = pytest.mark.pg

URL_AUTHORITIES = "/api/v1/signing/authorities"


def signing_requested(
    *,
    kind: str = "quote",
    object_id: int = 101,
    number: str = "КП-2026/042",
    amount_tiyins: int = 50_000_000_00,  # 50,000,000 UZS
    currency: str = "UZS",
    title: str = "Поставка вагонов",
    signer_crm_user_id: int = 3,
    signer_name: str = "Рустам Директоров",
) -> dict[str, Any]:
    envelope = example("erp/signing.requested.v1")
    envelope["data"]["object"].update(
        kind=kind,
        object_id=object_id,
        number=number,
        amount_tiyins=amount_tiyins,
        currency=currency,
        title=title,
    )
    envelope["data"]["requested_signer"] = {
        "crm_user_id": signer_crm_user_id,
        "name": signer_name,
        "position": "Руководитель",
    }
    return envelope


async def _open_ids(client: httpx.AsyncClient, staff: dict[str, Person]) -> list[str]:
    """Открытые маршруты подписи у тех, чей шаг сейчас (ADR-0025: виза бухгалтера, юриста или подпись директора)."""
    found: list[str] = []
    for who in ("director", "accountant", "lawyer"):
        resp = await client.get(
            "/api/v1/approvals", params={"template": ["signing"], "status": ["open"]}, headers=staff[who].headers
        )
        assert resp.status_code == 200, resp.text
        found += [item["id"] for item in resp.json()["items"] if item["id"] not in found]
    return found


async def test_commercial_signing_approved_for_director(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    # 1. Выдаем директору полномочие по уставу на все коммерческие документы
    auth_resp = await client.post(
        URL_AUTHORITIES,
        json={
            "crm_user_id": staff["director"].id,
            "kinds": ["quote", "contract", "invoice", "act"],
            "basis": "charter",
            "valid_from": "2026-01-01",
        },
        headers=staff["admin"].headers,
    )
    assert auth_resp.status_code == 201, auth_resp.text

    # 2. Доставляем событие от ERP
    envelope = signing_requested(
        kind="quote",
        object_id=42,
        number="КП-2026/042",
        amount_tiyins=150_000_000_00,  # 150M UZS
        signer_crm_user_id=staff["director"].id,
        signer_name=staff["director"].name,
    )
    status = await deliver_erp(client, container, envelope)
    assert status == "processed"

    # 3. Сам запрос ничего не подписывает: шаг «Подписать» ждёт живого уполномоченного
    assert await outbox(container, "signing.decided") == []
    approval_id = (await _open_ids(client, staff))[0]

    decided = await client.post(
        f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"}, headers=staff["director"].headers
    )
    assert decided.status_code == 200, decided.text

    events = await outbox(container, "signing.decided")
    assert len(events) == 1
    event = events[-1]
    data = event["data"]

    assert data["decision"] == "signed"
    assert data["object"]["kind"] == "quote"
    assert data["object"]["object_id"] == 42
    assert data["object"]["number"] == "КП-2026/042"
    assert data["signer"]["crm_user_id"] == staff["director"].id
    assert data["signer"]["full_name"] == staff["director"].name
    assert data["basis"] == "charter"
    assert len(data["verification_code"]) == 10
    assert "/v/" in data["verification_url"]
    assert data["signed_at"] is not None
    assert data["comment"] is None


async def test_commercial_signing_rejected_when_amount_exceeds_poa_limit(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    # 1. Выдаем бухгалтеру полномочие по доверенности с лимитом 10,000,000 UZS
    auth_resp = await client.post(
        URL_AUTHORITIES,
        json={
            "crm_user_id": staff["accountant"].id,
            "kinds": ["invoice", "act"],
            "limit_amount": "10000000.00",
            "limit_currency": "UZS",
            "basis": "power_of_attorney",
            "basis_number": "ДОВ-2026/01",
            "basis_date": "2026-01-01",
            "valid_from": "2026-01-01",
            "valid_to": "2027-01-01",
        },
        headers=staff["admin"].headers,
    )
    assert auth_resp.status_code == 201, auth_resp.text

    # 2. Доставляем запрос на подписание счета на 15,000,000 UZS (превышение лимита)
    envelope = signing_requested(
        kind="invoice",
        object_id=77,
        number="СЧ-2026/077",
        amount_tiyins=15_000_000_00,  # 15M UZS > 10M limit
        signer_crm_user_id=staff["accountant"].id,
        signer_name=staff["accountant"].name,
    )
    status = await deliver_erp(client, container, envelope)
    assert status == "processed"

    # 3. Проверяем outbox: событие signing.decided со статусом rejected
    events = await outbox(container, "signing.decided")
    event = events[-1]
    data = event["data"]

    assert data["decision"] == "rejected"
    assert data["object"]["kind"] == "invoice"
    assert data["object"]["object_id"] == 77
    assert data["verification_code"] is None
    assert data["comment"] is not None
    assert "превышает" in data["comment"]


async def test_commercial_signing_rejected_when_no_authority_for_kind(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    # Менеджер без полномочий пытается подписать договор
    envelope = signing_requested(
        kind="contract",
        object_id=99,
        number="ДОГ-2026/099",
        amount_tiyins=1_000_000_00,
        signer_crm_user_id=staff["manager"].id,
        signer_name=staff["manager"].name,
    )
    status = await deliver_erp(client, container, envelope)
    assert status == "processed"

    events = await outbox(container, "signing.decided")
    event = events[-1]
    data = event["data"]

    assert data["decision"] == "rejected"
    assert data["object"]["kind"] == "contract"
    assert data["verification_code"] is None
    assert data["comment"] is not None


async def _grant_director(client: httpx.AsyncClient, staff: dict[str, Person]) -> None:
    resp = await client.post(
        URL_AUTHORITIES,
        json={
            "crm_user_id": staff["director"].id,
            "kinds": ["quote", "contract", "invoice", "act"],
            "basis": "charter",
            "valid_from": "2026-01-01",
        },
        headers=staff["admin"].headers,
    )
    assert resp.status_code == 201, resp.text


def _request(staff: dict[str, Person], **extra: Any) -> dict[str, Any]:
    return signing_requested(
        kind="contract",
        object_id=500,
        number="Д-500",
        signer_crm_user_id=staff["director"].id,
        signer_name=staff["director"].name,
        **extra,
    )


async def _pass_visas(client: httpx.AsyncClient, staff: dict[str, Person], approval_id: str) -> None:
    """ADR-0025: договор идёт к подписи после виз бухгалтера и юриста."""
    for who in ("accountant", "lawyer"):
        resp = await client.post(
            f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"}, headers=staff[who].headers
        )
        assert resp.status_code == 200, resp.text


async def test_repeat_of_an_open_request_opens_nothing_new(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _grant_director(client, staff)
    await deliver_erp(client, container, _request(staff))
    await deliver_erp(client, container, _request(staff))
    assert len(await _open_ids(client, staff)) == 1
    assert await outbox(container, "signing.decided") == []


async def test_signed_version_cannot_be_signed_again(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _grant_director(client, staff)
    await deliver_erp(client, container, _request(staff))
    [approval_id] = await _open_ids(client, staff)
    await _pass_visas(client, staff, approval_id)
    await client.post(
        f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"}, headers=staff["director"].headers
    )

    await deliver_erp(client, container, _request(staff))

    decided = await outbox(container, "signing.decided")
    assert [e["data"]["decision"] for e in decided] == ["signed", "rejected"]
    assert "уже подписана" in decided[-1]["data"]["comment"]


async def test_only_the_assigned_signer_can_sign(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _grant_director(client, staff)
    await deliver_erp(client, container, _request(staff))
    [approval_id] = await _open_ids(client, staff)
    await _pass_visas(client, staff, approval_id)
    resp = await client.post(
        f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"}, headers=staff["accountant"].headers
    )
    assert resp.status_code in (403, 404), resp.text
    assert await outbox(container, "signing.decided") == []


async def test_refusal_reaches_the_author_with_the_reason(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _grant_director(client, staff)
    await deliver_erp(client, container, _request(staff))
    [approval_id] = await _open_ids(client, staff)
    await _pass_visas(client, staff, approval_id)
    resp = await client.post(
        f"/api/v1/approvals/{approval_id}/decision",
        json={"decision": "reject", "comment": "Неверные реквизиты"},
        headers=staff["director"].headers,
    )
    assert resp.status_code == 200, resp.text
    [event] = await outbox(container, "signing.decided")
    assert event["data"]["decision"] == "rejected"
    assert event["data"]["comment"] == "Неверные реквизиты"


async def test_authority_revoked_before_signing_blocks_the_signature(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _grant_director(client, staff)
    await deliver_erp(client, container, _request(staff))
    [approval_id] = await _open_ids(client, staff)
    await _pass_visas(client, staff, approval_id)
    listed = await client.get(URL_AUTHORITIES, headers=staff["admin"].headers)
    authority = listed.json()["items"][0]["id"]
    revoked = await client.post(
        f"{URL_AUTHORITIES}/{authority}/revoke", json={"reason": "Уволен"}, headers=staff["admin"].headers
    )
    assert revoked.status_code == 200, revoked.text

    resp = await client.post(
        f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"}, headers=staff["director"].headers
    )

    assert resp.status_code == 409, resp.text
    assert await outbox(container, "signing.decided") == []


# ── ADR-0025: визы бухгалтера и юриста до подписи ───────────────────────────────────────────────


async def _route(client: httpx.AsyncClient, staff: dict[str, Person], approval_id: str) -> dict[str, Any]:
    resp = await client.get(f"/api/v1/approvals/{approval_id}", headers=staff["director"].headers)
    assert resp.status_code == 200, resp.text
    return dict(resp.json())


async def test_contract_goes_to_the_signer_only_after_both_visas(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _grant_director(client, staff)
    await deliver_erp(client, container, _request(staff))
    [approval_id] = await _open_ids(client, staff)
    route = await _route(client, staff, approval_id)
    assert [step["label"] for step in route["steps"]] == ["Виза: финансы", "Виза: право", "Подписать"]
    assert route["steps"][0]["status"] == "current"

    early = await client.post(
        f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"}, headers=staff["director"].headers
    )
    assert early.status_code in (403, 404, 409), "директор не подписывает до виз"
    wrong = await client.post(
        f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"}, headers=staff["lawyer"].headers
    )
    assert wrong.status_code in (403, 404, 409), "юрист не визирует за бухгалтера"

    await _pass_visas(client, staff, approval_id)
    assert (await _route(client, staff, approval_id))["steps"][2]["status"] == "current"
    signed = await client.post(
        f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"}, headers=staff["director"].headers
    )
    assert signed.status_code == 200, signed.text
    assert [e["data"]["decision"] for e in await outbox(container, "signing.decided")] == ["signed"]


async def test_visa_returned_with_a_remark_stops_the_round(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _grant_director(client, staff)
    await deliver_erp(client, container, _request(staff))
    [approval_id] = await _open_ids(client, staff)
    resp = await client.post(
        f"/api/v1/approvals/{approval_id}/decision",
        json={"decision": "return", "comment": "Нет графика платежей"},
        headers=staff["accountant"].headers,
    )
    assert resp.status_code == 200, resp.text
    [event] = await outbox(container, "signing.decided")
    assert event["data"]["decision"] == "rejected"
    assert event["data"]["comment"] == "Виза: финансы — Нет графика платежей"
    assert await _open_ids(client, staff) == []


async def test_invoice_needs_only_the_accountant_visa(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _grant_director(client, staff)
    await deliver_erp(
        client,
        container,
        signing_requested(
            kind="invoice",
            object_id=610,
            number="СЧ-2026/610",
            signer_crm_user_id=staff["director"].id,
            signer_name=staff["director"].name,
        ),
    )
    [approval_id] = await _open_ids(client, staff)
    route = await _route(client, staff, approval_id)
    assert [step["label"] for step in route["steps"]] == ["Виза: финансы", "Подписать"]


async def test_without_a_lawyer_the_contract_route_does_not_start(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """Правило владельца 13: без держателя обязательной визы маршрут не стартует, ERP получает причину словами."""
    from sqlalchemy import text

    await _grant_director(client, staff)
    async with container.session_factory() as session:
        await session.execute(
            text("UPDATE employees SET permissions_eds = array_remove(permissions_eds, 'approvals.visa_legal')")
        )
        await session.commit()

    await deliver_erp(client, container, _request(staff))

    assert await _open_ids(client, staff) == []
    [event] = await outbox(container, "signing.decided")
    assert event["data"]["decision"] == "rejected"
    assert "«Юрист»" in event["data"]["comment"]


# ── Х-1: ERP не отправляет договор клиенту, пока визы не собраны — EDS сообщает их состояние ─────


def _statuses(event: dict[str, Any]) -> dict[str, str]:
    return {visa["role"]: visa["status"] for visa in event["data"]["visas"]}


async def test_visas_state_follows_the_route(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _grant_director(client, staff)
    await deliver_erp(client, container, _request(staff))
    [opened] = await outbox(container, "signing.visas_changed")
    assert _statuses(opened) == {"Бухгалтер": "pending", "Юрист": "pending"}
    assert opened["data"]["all_approved"] is False
    assert opened["data"]["object"]["kind"] == "contract" and opened["data"]["object"]["object_id"] == 500

    [approval_id] = await _open_ids(client, staff)
    resp = await client.post(
        f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"}, headers=staff["accountant"].headers
    )
    assert resp.status_code == 200, resp.text
    events = await outbox(container, "signing.visas_changed")
    assert _statuses(events[-1]) == {"Бухгалтер": "approved", "Юрист": "pending"}
    assert events[-1]["data"]["all_approved"] is False

    resp = await client.post(
        f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"}, headers=staff["lawyer"].headers
    )
    assert resp.status_code == 200, resp.text
    events = await outbox(container, "signing.visas_changed")
    assert _statuses(events[-1]) == {"Бухгалтер": "approved", "Юрист": "approved"}
    assert events[-1]["data"]["all_approved"] is True


async def test_returned_visa_is_reported_as_returned(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _grant_director(client, staff)
    await deliver_erp(client, container, _request(staff))
    [approval_id] = await _open_ids(client, staff)
    resp = await client.post(
        f"/api/v1/approvals/{approval_id}/decision",
        json={"decision": "return", "comment": "Нет графика платежей"},
        headers=staff["accountant"].headers,
    )
    assert resp.status_code == 200, resp.text
    last = (await outbox(container, "signing.visas_changed"))[-1]
    assert _statuses(last)["Бухгалтер"] == "returned"
    assert last["data"]["all_approved"] is False


async def test_visa_without_a_holder_is_reported_with_its_role(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    from sqlalchemy import text

    await _grant_director(client, staff)
    async with container.session_factory() as session:
        await session.execute(
            text("UPDATE employees SET permissions_eds = array_remove(permissions_eds, 'approvals.visa_legal')")
        )
        await session.commit()
    await deliver_erp(client, container, _request(staff))
    [event] = await outbox(container, "signing.visas_changed")
    assert _statuses(event) == {"Бухгалтер": "pending", "Юрист": "no_holder"}
    assert event["data"]["all_approved"] is False


# ── План 0.7 (FR-30): подписанный или принятый документ уходит из «Ждут вашей подписи» ─────────


async def test_accepted_act_closes_its_open_signing_route(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _grant_director(client, staff)
    await deliver_erp(
        client,
        container,
        signing_requested(
            kind="act",
            object_id=520,
            number="АКТ-2026/001",
            signer_crm_user_id=staff["director"].id,
            signer_name=staff["director"].name,
        ),
    )
    await deliver_erp(client, container, _request(staff))  # договор 500 — другой документ
    assert len(await _open_ids(client, staff)) == 2

    accepted = _after_request(erp_event("erp/act.accepted.v1", erp_act_id=520, number="АКТ-2026/001"))
    await deliver_erp(client, container, accepted)
    await deliver_erp(client, container, accepted)  # повтор доставки — без второго эффекта

    open_titles = await _open_titles(client, staff)
    assert len(open_titles) == 1 and all("АКТ-2026/001" not in t for t in open_titles)
    assert await outbox(container, "signing.decided") == [], "закрытие — не решение подписанта"


@pytest.mark.parametrize(("kind", "number"), [("invoice", "СЧ-2026/001"), ("act", "АКТ-2026/001")])
async def test_a_cancelled_invoice_or_act_closes_its_open_signing_route(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person], kind: str, number: str
) -> None:
    """A cancelled document stayed in «Ждут вашей подписи»: the signer was asked to sign what no longer exists."""
    await _grant_director(client, staff)
    await deliver_erp(
        client,
        container,
        signing_requested(
            kind=kind,
            object_id=530,
            number=number,
            signer_crm_user_id=staff["director"].id,
            signer_name=staff["director"].name,
        ),
    )
    assert len(await _open_ids(client, staff)) == 1

    cancelled = _after_request(erp_event(f"erp/{kind}.cancelled.v1", **{f"erp_{kind}_id": 530, "number": number}))
    await deliver_erp(client, container, cancelled)
    await deliver_erp(client, container, cancelled)  # a redelivery has no second effect

    assert await _open_ids(client, staff) == []
    assert await outbox(container, "signing.decided") == [], "closing is not the signer's decision"
    async with container.session_factory() as session:
        withdrawn = await session.scalar(text("SELECT count(*) FROM journal WHERE action = 'approval.withdrawn'"))
    assert withdrawn == 1


@pytest.mark.parametrize(("status", "closes"), [("signed", True), ("cancelled", True), ("project", False)])
async def test_contract_status_closes_signing_only_when_final(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person], status: str, closes: bool
) -> None:
    await _grant_director(client, staff)
    await deliver_erp(client, container, _request(staff))
    changed = _after_request(erp_event("erp/contract.status_changed.v1", erp_contract_id=500, status=status))
    await deliver_erp(client, container, changed)
    assert (await _open_ids(client, staff) == []) is closes


def _after_request(envelope: dict[str, Any], at: str = "2026-12-01T00:00:00Z") -> dict[str, Any]:
    """The status happened after the signing request of the example (the examples carry unrelated dates)."""
    envelope["time"] = at
    return envelope


def _edition(staff: dict[str, Person], version: int, asked_at: str) -> dict[str, Any]:
    envelope = _request(staff)
    envelope["data"]["object"]["version"] = version
    envelope["time"] = asked_at
    return envelope


async def _open_versions(container: Container) -> list[str]:
    async with container.session_factory() as session:
        rows = await session.execute(
            text("SELECT signing_snapshot->>'version' FROM approval_routes WHERE status = 'open'")
        )
        return [row[0] for row in rows]


@pytest.mark.parametrize("status", ["rejected", "cancelled"])
async def test_a_late_status_leaves_the_route_of_a_newer_edition_open(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person], status: str
) -> None:
    """SIGN-ORDER-1: a status speaks about the edition that existed when it happened."""
    await _grant_director(client, staff)
    await deliver_erp(client, container, _edition(staff, 1, "2026-11-07T10:00:00Z"))
    await deliver_erp(client, container, _edition(staff, 2, "2026-11-09T10:00:00Z"))

    def changed(at: str) -> dict[str, Any]:
        event = erp_event("erp/contract.status_changed.v1", erp_contract_id=500, status=status)
        return _after_request(event, at)

    late = changed("2026-11-08T10:00:00Z")  # about edition 1, delivered after the request for edition 2
    await deliver_erp(client, container, late)
    await deliver_erp(client, container, late)
    assert await _open_versions(container) == ["2"]

    await deliver_erp(client, container, changed("2026-11-10T10:00:00Z"))
    assert await _open_versions(container) == []


async def test_an_older_request_delivered_after_a_newer_one_changes_nothing(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """SIGN-ORDER-1: delivery order is not guaranteed, the newer edition keeps its route and gets its answer."""
    await _grant_director(client, staff)
    await deliver_erp(client, container, _edition(staff, 2, "2026-11-09T10:00:00.000Z"))
    await deliver_erp(client, container, _edition(staff, 1, "2026-11-07T10:00:00.000Z"))
    assert await _open_versions(container) == ["2"]

    [route] = await _open_ids(client, staff)
    await _pass_visas(client, staff, route)
    resp = await client.post(
        f"/api/v1/approvals/{route}/decision", json={"decision": "approve"}, headers=staff["director"].headers
    )
    assert resp.status_code == 200, resp.text
    [decided] = await outbox(container, "signing.decided")
    assert (decided["data"]["decision"], decided["data"]["object"]["version"]) == ("signed", 2)


async def _open_titles(client: httpx.AsyncClient, staff: dict[str, Person]) -> list[str]:
    """Открытые маршруты подписи у всех, чей шаг сейчас (ADR-0025: визы, затем подпись)."""
    titles: dict[str, str] = {}
    for who in ("director", "accountant", "lawyer"):
        resp = await client.get(
            "/api/v1/approvals", params={"template": ["signing"], "status": ["open"]}, headers=staff[who].headers
        )
        for item in resp.json()["items"]:
            titles[item["id"]] = f"{item.get('title')} {item.get('object')}"
    return list(titles.values())


async def test_waiting_names_the_visa_holders_then_the_signer(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """CONTRACT-SIGN-1: the project card names who is expected, and the signing route names its ERP object."""
    auth = await client.post(
        URL_AUTHORITIES,
        json={
            "crm_user_id": staff["director"].id,
            "kinds": ["contract"],
            "basis": "charter",
            "valid_from": "2026-01-01",
        },
        headers=staff["admin"].headers,
    )
    assert auth.status_code == 201, auth.text
    envelope = signing_requested(kind="contract", object_id=77, number="CT-77", signer_crm_user_id=staff["director"].id)
    assert await deliver_erp(client, container, envelope) == "processed"

    async def waiting(who: str = "director") -> dict[str, Any]:
        resp = await client.get(
            "/api/v1/signing/waiting",
            params={"kind": "contract", "object_id": 77},
            headers=staff[who].headers,
        )
        assert resp.status_code == 200, resp.text
        body: dict[str, Any] = resp.json()
        return body

    first = await waiting()
    assert first["step"] == "visa"
    assert staff["accountant"].id in {p["crm_user_id"] for p in first["people"]}
    assert staff["director"].id not in {p["crm_user_id"] for p in first["people"]}

    approval_id = (await _open_ids(client, staff))[0]
    # SIGN-NEXT-1: the viewer is told whether the step is theirs, by the rule the decision endpoint uses.
    assert first["approval_id"] is None
    assert (await waiting("accountant"))["approval_id"] == approval_id
    listed = await client.get(f"/api/v1/approvals/{approval_id}", headers=staff["accountant"].headers)
    assert listed.json()["object"]["signing_object_id"] == 77
    for who in ("accountant", "lawyer"):
        decided = await client.post(
            f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"}, headers=staff[who].headers
        )
        assert decided.status_code == 200, decided.text

    assert await waiting() == {
        "step": "sign",
        "people": [{"crm_user_id": staff["director"].id, "full_name": staff["director"].name}],
        "approval_id": approval_id,
        "deputies": [],
        "visas": [],
        "block": None,
        "signature_bar": None,
    }
    assert (await waiting("accountant"))["approval_id"] is None
    nothing = await client.get(
        "/api/v1/signing/waiting",
        params={"kind": "contract", "object_id": 999},
        headers=staff["director"].headers,
    )
    assert nothing.json() == {
        "step": None,
        "people": [],
        "approval_id": None,
        "deputies": [],
        "visas": [],
        "block": None,
        "signature_bar": None,
    }


async def test_signing_route_is_closed_to_a_registry_reader_outside_it(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """CONTRACT-SIGN-1: the card leads to the client and the document, so `registry.read` alone is not enough.
    Participants and the one who sent the document for signature see it."""
    auth = await client.post(
        "/api/v1/signing/authorities",
        json={
            "crm_user_id": staff["director"].id,
            "kinds": ["contract"],
            "basis": "charter",
            "valid_from": "2026-01-01",
        },
        headers=staff["admin"].headers,
    )
    assert auth.status_code == 201, auth.text
    envelope = signing_requested(kind="contract", object_id=78, number="CT-78", signer_crm_user_id=staff["director"].id)
    envelope["data"]["requested_by"]["crm_user_id"] = staff["supplier"].id
    assert await deliver_erp(client, container, envelope) == "processed"
    approval_id = (await _open_ids(client, staff))[0]

    async def seen_by(who: str) -> int:
        resp = await client.get(f"/api/v1/approvals/{approval_id}", headers=staff[who].headers)
        return resp.status_code

    me = await client.get("/api/v1/me", headers=staff["manager"].headers)
    assert "registry.read" in me.text  # the holder the old rule let in
    assert await seen_by("manager") == 404
    for who in ("director", "accountant", "lawyer", "supplier"):
        assert await seen_by(who) == 200, who


@pytest.mark.parametrize(
    ("permission", "stored", "shown"),
    [
        ("approvals.visa_finance", "Виза бухгалтера", "Виза: финансы"),
        ("approvals.visa_legal", "Виза юриста", "Виза: право"),
        (None, "Подписать", "Подписать"),
    ],
)
def test_a_route_opened_before_the_rename_is_still_named_the_new_way(
    permission: str | None, stored: str, shown: str
) -> None:
    assert step_name(ApprovalStep(label=stored, assignee_permission=permission)) == shown


def _withdrawal(version: int) -> dict[str, Any]:
    """The contract's example of `signing.withdrawn`, about the edition of `_edition(staff, version, ...)`."""
    envelope = copy.deepcopy(example("erp/signing.withdrawn.v1"))
    envelope["data"]["object"].update(object_id=500, version=version)
    return envelope


async def test_a_withdrawn_request_closes_only_its_own_route(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _grant_director(client, staff)
    await deliver_erp(client, container, _edition(staff, 2, "2026-11-07T10:00:00Z"))

    await deliver_erp(client, container, _withdrawal(1))  # an earlier edition: not this route
    assert await _open_versions(container) == ["2"]

    withdrawal = _withdrawal(2)
    await deliver_erp(client, container, withdrawal)
    await deliver_erp(client, container, withdrawal)
    assert await _open_ids(client, staff) == []
    assert await outbox(container, "signing.decided") == []
    async with container.session_factory() as session:
        withdrawn = await session.scalar(text("SELECT count(*) FROM journal WHERE action = 'approval.withdrawn'"))
    assert withdrawn == 1

    await deliver_erp(client, container, _edition(staff, 3, "2026-11-09T10:00:00Z"))
    await deliver_erp(client, container, withdrawal)
    assert await _open_versions(container) == ["3"]


async def test_a_withdrawal_delivered_before_its_request_opens_nothing(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await _grant_director(client, staff)
    await deliver_erp(client, container, _withdrawal(2))

    await deliver_erp(client, container, _edition(staff, 2, "2026-11-07T10:00:00Z"))

    assert await _open_ids(client, staff) == []


async def test_the_draft_sent_to_the_client_stays_on_signature(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """ERP publishes `project` with `sent_to_client` when the draft goes out: the signature is still wanted."""
    await _grant_director(client, staff)
    await deliver_erp(client, container, _request(staff))
    sent = _after_request(erp_event("erp/contract.status_changed.v1", erp_contract_id=500, status="project"))
    sent["data"]["payload"]["sent_to_client"] = True
    await deliver_erp(client, container, sent)

    [route] = await _open_ids(client, staff)
    await _pass_visas(client, staff, route)
    resp = await client.post(
        f"/api/v1/approvals/{route}/decision", json={"decision": "approve"}, headers=staff["director"].headers
    )
    assert resp.status_code == 200, resp.text

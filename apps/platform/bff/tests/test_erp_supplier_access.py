"""Доступ поставщика в кабинет — блок карточки поставщика (контракт BFF, тег `erp-catalog`; PART-1,
ADR-0022).

ERP — на respx; ответы BFF проверяются по схемам platform-bff.yaml. Права на операции решает ERP
(`supply.manage`); здесь — раздел `erp.stock` (изменения только при `full`, ERP до этого не
вызывается), перевод идентификаторов и отказов ERP, и то, что ссылки входа и кода в ответах нет.
"""

import json
from typing import Any

import httpx
import pytest
import respx

from tests.conftest import ContractChecker, Web
from tests.consts import CRM_URL, ERP_URL

API = f"{ERP_URL}/api/v1"
BASE = "/erp/catalog/suppliers/9/cabinet-access"

RELATIONSHIP = {
    "role": "partner",
    "kind": "supplier",
    "modules": ["my_products", "catalog_requests"],
    "status": "invited",
    "invited_at": "2026-11-04T10:00:00+05:00",
    "activated_at": None,
    "suspended_at": None,
    "responsible": {"id": 3, "name": "Менеджер Снабжения"},
    "invited_by": {"id": 3, "name": "Менеджер Снабжения"},
}
CONTACT = {
    "id": 21,
    "name": "Dilshod Supplier",
    "email": "dilshod@supplier-north.example.uz",
    "phone": "+998901112233",
    "language": "uz",
    "can_act": True,
    "invited_at": None,
    "last_login_at": None,
    "invite_mail": None,
}
STATE = {
    "company_id": 9,
    "company_name": "ООО Поставщик Север",
    "relationship": RELATIONSHIP,
    "contacts": [CONTACT],
    "partner_modules": {
        "allowed": ["my_products", "catalog_requests"],
        "default": ["my_products", "catalog_requests"],
    },
    "cabinet_roles": ["partner"],
    "cabinet_modules": ["my_products", "catalog_requests"],
    "crm_client": {"status": "requested", "crm_client_id": None},
    "can_manage": True,
    "can_invite": True,
}
EMPTY = {**STATE, "relationship": None, "contacts": [], "cabinet_roles": [], "cabinet_modules": []}


def mock(be: Any) -> respx.MockRouter:
    router: respx.MockRouter = be.router
    return router


def body_of(route: respx.Route) -> Any:
    return json.loads(route.calls.last.request.content)


async def call(web: Web, method: str, path: str, body: Any = None) -> httpx.Response:
    return await web.client.request(
        method,
        f"/api/v1{path}",
        json=body if body is not None else ({} if method not in ("GET", "DELETE") else None),
        headers={"X-CSRF-Token": web.csrf},
    )


def erp_data_calls(router: respx.MockRouter) -> list[Any]:
    return [
        c
        for c in router.calls
        if c.request.url.host == "erp.test" and "/auth/" not in c.request.url.path
    ]


WRITES = (
    ("POST", f"{BASE}/contacts"),
    ("PATCH", f"{BASE}/contacts/21"),
    ("PATCH", f"{BASE}/relationship"),
    ("POST", f"{BASE}/invite"),
    ("POST", f"{BASE}/suspend"),
    ("POST", f"{BASE}/crm-client/confirm"),
    ("POST", f"{BASE}/crm-client/reject"),
)


async def test_administrator_has_no_erp_stock_and_never_reaches_erp(web: Web, be: Any) -> None:
    await web.login(["ADMIN"])
    for method, path in (("GET", BASE), *WRITES):
        response = await call(web, method, path)
        assert response.status_code == 403, (method, path)
        assert response.json()["details"]["resource"] == "erp.stock", (method, path)
    assert erp_data_calls(be.router) == []


@pytest.mark.parametrize("role", ["MANAGER", "ACCOUNTANT"])
async def test_read_level_reads_but_cannot_change(web: Web, be: Any, role: str) -> None:
    await web.login([role])
    mock(be).get(f"{API}/catalog/supplier-access/9/").mock(
        return_value=httpx.Response(200, json={**STATE, "can_manage": False, "can_invite": False})
    )
    assert (await call(web, "GET", BASE)).status_code == 200
    calls_before = len(erp_data_calls(be.router))
    for method, path in WRITES:
        if role == "MANAGER" and path.endswith("/invite"):
            continue  # менеджер приглашает по `crm.clients` — отдельный тест
        response = await call(web, method, path)
        assert response.status_code == 403, (method, path)
        assert response.json()["details"] == {"resource": "erp.stock", "need": "full"}
    assert len(erp_data_calls(be.router)) == calls_before


async def test_clients_writer_invites_partner_contact_but_changes_nothing_else(
    web: Web, be: Any
) -> None:
    """INVITE-PATH: «Менеджер» (`crm.clients` полный) приглашает контакт, остальное — 403."""
    await web.login(["MANAGER"])
    route = (
        mock(be)
        .post(f"{API}/catalog/supplier-access/9/invite/")
        .mock(
            return_value=httpx.Response(
                200, json={**STATE, "can_manage": False, "can_invite": True}
            )
        )
    )
    response = await call(web, "POST", f"{BASE}/invite", {"contact_id": "21"})
    assert response.status_code == 200, response.text
    assert route.called
    assert response.json()["can_invite"] is True
    assert response.json()["can_manage"] is False
    calls_before = len(erp_data_calls(be.router))
    for method, path in WRITES:
        if path.endswith("/invite"):
            continue
        assert (await call(web, method, path)).status_code == 403, (method, path)
    assert len(erp_data_calls(be.router)) == calls_before


async def test_clients_writer_hostile_invite_body_is_refused_by_erp_and_relayed(
    web: Web, be: Any
) -> None:
    """INVITE-PATH: поля прав от `crm.clients` ERP отклоняет, BFF ответ не подменяет."""
    await web.login(["MANAGER"])
    route = mock(be).post(f"{API}/catalog/supplier-access/9/invite/")
    for hostile, status, code in (
        ({"modules": ["my_products"]}, 403, "FORBIDDEN"),
        ({"can_act": True}, 403, "FORBIDDEN"),
        ({}, 403, "FORBIDDEN"),
    ):
        route.mock(return_value=httpx.Response(status, json={"detail": code}))
        response = await call(web, "POST", f"{BASE}/invite", {"contact_id": "21", **hostile})
        assert response.status_code == status, (hostile, response.text)
        assert code in response.text
        assert body_of(route) == {"contact_id": 21, **hostile}


async def test_read_only_clients_role_cannot_invite_partner_contact(web: Web, be: Any) -> None:
    """ACCOUNTANT: `crm.clients` только чтение — приглашение 403 до ERP."""
    await web.login(["ACCOUNTANT"])
    response = await call(web, "POST", f"{BASE}/invite", {"contact_id": "21"})
    assert response.status_code == 403
    assert erp_data_calls(be.router) == []


async def test_write_without_csrf_is_rejected(web: Web, be: Any) -> None:
    await web.login(["SUPPLY"])
    response = await web.client.post(f"/api/v1{BASE}/suspend")
    assert response.status_code == 403
    assert response.json()["code"] == "CSRF_FAILED"
    assert erp_data_calls(be.router) == []


async def test_invite_mail_outcome_reaches_the_screen_as_a_fact(
    web: Web, be: Any, check: ContractChecker
) -> None:
    """ФРОНТ-1.6: итог письма-приглашения из журнала ERP доходит до экрана."""
    await web.login(["SUPPLY"])
    failed = {
        **CONTACT,
        "invited_at": "2026-11-04T10:00:00Z",
        "invite_mail": {"state": "failed", "reason": "smtp_not_configured"},
    }
    odd = {**CONTACT, "id": 22, "invite_mail": {"state": "delivered", "reason": None}}
    mock(be).get(f"{API}/catalog/supplier-access/9/").mock(
        return_value=httpx.Response(200, json={**STATE, "contacts": [failed, odd]})
    )
    response = await call(web, "GET", BASE)
    assert response.status_code == 200
    contacts = response.json()["contacts"]
    assert contacts[0]["invite_mail"] == {"state": "failed", "reason": "smtp_not_configured"}
    assert contacts[1]["invite_mail"] is None
    check(response, "/erp/catalog/suppliers/{id}/cabinet-access", "get")


async def test_state_translates_ids_and_matches_the_contract(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    mock(be).get(f"{API}/catalog/supplier-access/9/").mock(
        return_value=httpx.Response(200, json=STATE)
    )

    response = await call(web, "GET", BASE)

    assert response.status_code == 200
    check(response, "/erp/catalog/suppliers/{id}/cabinet-access", "get")
    body = response.json()
    assert body["company_id"] == "9"
    assert body["contacts"][0]["id"] == "21"
    assert body["relationship"]["responsible"] == {"id": "3", "name": "Менеджер Снабжения"}
    assert body["relationship"]["modules"] == ["my_products", "catalog_requests"]
    assert body["cabinet_roles"] == ["partner"]


async def test_state_without_relationship(web: Web, be: Any, check: ContractChecker) -> None:
    await web.login(["SUPPLY"])
    mock(be).get(f"{API}/catalog/supplier-access/9/").mock(
        return_value=httpx.Response(200, json=EMPTY)
    )
    response = await call(web, "GET", BASE)
    check(response, "/erp/catalog/suppliers/{id}/cabinet-access", "get")
    assert response.json()["relationship"] is None
    assert response.json()["cabinet_roles"] == []


@pytest.mark.parametrize(
    ("erp", "expected"),
    [
        ({"status": "linked", "crm_client_id": 58}, {"status": "linked", "crm_client_id": "58"}),
        (
            {"status": "conflict", "crm_client_id": 88},
            {"status": "conflict", "crm_client_id": "88"},
        ),
        (
            {"status": "requested", "crm_client_id": None},
            {"status": "requested", "crm_client_id": None},
        ),
        (
            {"status": "pending_confirmation", "crm_client_id": 90},
            {"status": "pending_confirmation", "crm_client_id": "90"},
        ),
        (
            {"status": "held", "crm_client_id": 4001},
            {"status": "held", "crm_client_id": "4001"},
        ),
        (
            None,
            {"status": "none", "crm_client_id": None},
        ),  # ERP без поля (старая версия): «не просили»
        ({"status": "weird", "crm_client_id": 1}, {"status": "none", "crm_client_id": None}),
    ],
)
async def test_crm_client_of_the_partner_is_shown_with_a_string_id(
    web: Web, be: Any, check: ContractChecker, erp: Any, expected: Any
) -> None:
    """PART-CRM: «клиент в CRM» — заведён, ожидает, конфликт; id клиента CRM — строкой."""
    await web.login(["SUPPLY"])
    state = {k: v for k, v in STATE.items() if k != "crm_client"}
    if erp is not None:
        state["crm_client"] = erp
    mock(be).get(f"{API}/catalog/supplier-access/9/").mock(
        return_value=httpx.Response(200, json=state)
    )

    response = await call(web, "GET", BASE)

    check(response, "/erp/catalog/suppliers/{id}/cabinet-access", "get")
    assert response.json()["crm_client"] == {"crm_client_name": None, "inn": None, **expected}


async def test_contact_create_and_update_forward_only_sent_fields(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    router = mock(be)
    create = router.post(f"{API}/catalog/supplier-access/9/contacts/").mock(
        return_value=httpx.Response(201, json=CONTACT)
    )
    update = router.patch(f"{API}/catalog/supplier-access/9/contacts/21/").mock(
        return_value=httpx.Response(200, json={**CONTACT, "name": "Dilshod K."})
    )

    created = await call(
        web,
        "POST",
        f"{BASE}/contacts",
        {"name": "Dilshod Supplier", "email": CONTACT["email"], "language": "uz"},
    )
    updated = await call(web, "PATCH", f"{BASE}/contacts/21", {"name": "Dilshod K."})

    assert created.status_code == 201
    assert created.json()["id"] == "21"
    check(created, "/erp/catalog/suppliers/{id}/cabinet-access/contacts", "post")
    assert body_of(create) == {
        "name": "Dilshod Supplier",
        "email": CONTACT["email"],
        "language": "uz",
    }
    assert updated.status_code == 200
    assert body_of(update) == {"name": "Dilshod K."}
    check(updated, "/erp/catalog/suppliers/{id}/cabinet-access/contacts/{contact_id}", "patch")


async def test_contact_input_is_validated_before_erp(web: Web, be: Any) -> None:
    await web.login(["SUPPLY"])
    for body in (
        {"name": "X"},
        {"name": "X", "email": "a@b.uz", "language": "de"},
        {"name": "", "email": "a@b.uz"},
    ):
        assert (await call(web, "POST", f"{BASE}/contacts", body)).status_code == 422
    assert (await call(web, "PATCH", f"{BASE}/contacts/21", {})).status_code == 422
    assert erp_data_calls(be.router) == []


async def test_invite_sends_contact_id_as_number_and_returns_state_without_secrets(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    route = (
        mock(be)
        .post(f"{API}/catalog/supplier-access/9/invite/")
        .mock(return_value=httpx.Response(200, json=STATE))
    )

    response = await call(
        web,
        "POST",
        f"{BASE}/invite",
        {"contact_id": "21", "modules": ["my_products"], "kind": "principal"},
    )

    assert response.status_code == 200
    check(response, "/erp/catalog/suppliers/{id}/cabinet-access/invite", "post")
    assert body_of(route) == {"contact_id": 21, "modules": ["my_products"], "kind": "principal"}
    assert "auth/magic" not in response.text
    assert "token" not in response.text.lower()


async def test_invite_passes_the_right_to_confirm_orders(web: Web, be: Any) -> None:
    """ДК-5: право подтверждать доходит до ERP как есть, включая «нет»."""
    await web.login(["SUPPLY"])
    url = f"{API}/catalog/supplier-access/9/invite/"
    route = mock(be).post(url).mock(return_value=httpx.Response(200, json=STATE))
    for value in (True, False):
        response = await call(web, "POST", f"{BASE}/invite", {"contact_id": "21", "can_act": value})
        assert response.status_code == 200
        assert body_of(route) == {"contact_id": 21, "can_act": value}


async def test_rights_update_and_suspend(web: Web, be: Any, check: ContractChecker) -> None:
    await web.login(["DIRECTOR"])
    router = mock(be)
    rights = router.patch(f"{API}/catalog/supplier-access/9/relationship/").mock(
        return_value=httpx.Response(200, json=STATE)
    )
    suspend = router.post(f"{API}/catalog/supplier-access/9/suspend/").mock(
        return_value=httpx.Response(
            200, json={**STATE, "relationship": {**RELATIONSHIP, "status": "suspended"}}
        )
    )

    one = await call(web, "PATCH", f"{BASE}/relationship", {"modules": ["my_products"]})
    two = await call(web, "POST", f"{BASE}/suspend")

    assert one.status_code == 200
    assert body_of(rights) == {"modules": ["my_products"]}
    check(one, "/erp/catalog/suppliers/{id}/cabinet-access/relationship", "patch")
    assert two.json()["relationship"]["status"] == "suspended"
    assert suspend.called
    check(two, "/erp/catalog/suppliers/{id}/cabinet-access/suspend", "post")


async def test_the_responsible_is_set_cleared_and_chosen_from_the_erp_list(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["DIRECTOR"])
    router = mock(be)
    rights = router.patch(f"{API}/catalog/supplier-access/9/relationship/").mock(
        return_value=httpx.Response(200, json=STATE)
    )
    options = router.get(f"{API}/catalog/supplier-access/9/responsible-options/").mock(
        return_value=httpx.Response(
            200, json={"results": [{"id": 7, "name": "Снабженец Демо", "crm_user_id": 70}]}
        )
    )
    router.get(f"{CRM_URL}/api/v1/team/service-ids").mock(return_value=httpx.Response(200, json=[]))

    listed = await call(web, "GET", f"{BASE}/responsible-options")
    assert listed.status_code == 200
    assert options.called
    assert listed.json() == {"items": [{"id": "7", "name": "Снабженец Демо"}]}
    check(listed, "/erp/catalog/suppliers/{id}/cabinet-access/responsible-options", "get")

    one = await call(web, "PATCH", f"{BASE}/relationship", {"responsible_id": "7"})
    assert one.status_code == 200
    assert body_of(rights) == {"responsible_id": 7}  # ERP ждёт число
    check(one, "/erp/catalog/suppliers/{id}/cabinet-access/relationship", "patch")
    two = await call(web, "PATCH", f"{BASE}/relationship", {"responsible_id": None})
    assert two.status_code == 200
    assert body_of(rights) == {"responsible_id": None}
    bad = await call(web, "PATCH", f"{BASE}/relationship", {"responsible_id": "abc"})
    assert bad.status_code == 422


OPTIONS = {
    "results": [
        {"id": 7, "name": "Снабженец Демо", "crm_user_id": 70},
        {"id": 8, "name": "Служебный Проходной", "crm_user_id": 80},
        {"id": 9, "name": "Без сопоставления", "crm_user_id": None},
    ]
}


def _service_world(be: Any, crm: httpx.Response | None = None) -> respx.Route:
    router = mock(be)
    router.get(f"{API}/catalog/supplier-access/9/responsible-options/").mock(
        return_value=httpx.Response(200, json=OPTIONS)
    )
    router.get(f"{CRM_URL}/api/v1/team/service-ids").mock(
        return_value=crm or httpx.Response(200, json=[80])
    )
    return router.patch(f"{API}/catalog/supplier-access/9/relationship/").mock(
        return_value=httpx.Response(200, json=STATE)
    )


async def test_a_service_account_is_not_offered_as_responsible(web: Web, be: Any) -> None:
    await web.login(["DIRECTOR"])
    _service_world(be)
    listed = await call(web, "GET", f"{BASE}/responsible-options")
    assert [row["id"] for row in listed.json()["items"]] == ["7", "9"]


async def test_a_service_account_cannot_be_made_responsible(web: Web, be: Any) -> None:
    await web.login(["DIRECTOR"])
    patch = _service_world(be)
    refused = await call(web, "PATCH", f"{BASE}/relationship", {"responsible_id": "8"})
    assert refused.status_code == 422
    assert refused.json()["details"]["fields"] == ["responsible_id"]
    assert not patch.called
    allowed = await call(web, "PATCH", f"{BASE}/relationship", {"responsible_id": "7"})
    assert allowed.status_code == 200
    assert patch.called


async def test_a_supply_manager_without_the_users_section_can_still_assign(
    web: Web, be: Any
) -> None:
    """Регрессия: список людей CRM ему закрыт (403), служебные id идут узким маршрутом."""
    await web.login(["SUPPLY"])
    patch = _service_world(be)
    users = (
        mock(be)
        .get(f"{CRM_URL}/api/v1/users")
        .mock(return_value=httpx.Response(403, json={"detail": "forbidden"}))
    )
    listed = await call(web, "GET", f"{BASE}/responsible-options")
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()["items"]] == ["7", "9"]
    assert (
        await call(web, "PATCH", f"{BASE}/relationship", {"responsible_id": "7"})
    ).status_code == 200
    assert patch.called
    refused = await call(web, "PATCH", f"{BASE}/relationship", {"responsible_id": "8"})
    assert refused.status_code == 422
    assert refused.json()["details"]["fields"] == ["responsible_id"]
    assert not users.called  # общий список людей не запрашивается


async def test_when_crm_is_down_the_responsible_is_not_changed(web: Web, be: Any) -> None:
    await web.login(["DIRECTOR"])
    patch = _service_world(be, httpx.Response(503, json={"detail": "down"}))
    refused = await call(web, "PATCH", f"{BASE}/relationship", {"responsible_id": "7"})
    assert refused.status_code >= 500
    assert not patch.called
    cleared = await call(web, "PATCH", f"{BASE}/relationship", {"responsible_id": None})
    assert cleared.status_code == 200  # снять назначение можно всегда


async def test_the_erp_refusal_of_a_responsible_is_passed_through(web: Web, be: Any) -> None:
    await web.login(["DIRECTOR"])
    router = mock(be)
    router.get(f"{API}/catalog/supplier-access/9/responsible-options/").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    router.get(f"{CRM_URL}/api/v1/team/service-ids").mock(return_value=httpx.Response(200, json=[]))
    mock(be).patch(f"{API}/catalog/supplier-access/9/relationship/").mock(
        return_value=httpx.Response(400, json={"detail": "RESPONSIBLE_NOT_ELIGIBLE"})
    )
    response = await call(web, "PATCH", f"{BASE}/relationship", {"responsible_id": "5"})
    assert response.status_code == 422
    assert response.json()["details"]["fields"] == ["responsible_id"]


UNVERIFIED = {
    "status": "unverified",
    "crm_client_id": 4001,
    "crm_client_name": "ООО Чужой Клиент",
    "inn": "300000555",
}


async def test_unverified_crm_client_is_shown_and_decided_through_erp(
    web: Web, be: Any, check: ContractChecker
) -> None:
    """PART-CRM: «Найден клиент CRM по ИНН. Это та же компания?» — «Да» и «Нет» уходят в ERP."""
    await web.login(["SUPPLY"])
    router = mock(be)
    router.get(f"{API}/catalog/supplier-access/9/").mock(
        return_value=httpx.Response(200, json={**STATE, "crm_client": UNVERIFIED})
    )
    yes = router.post(f"{API}/catalog/supplier-access/9/crm-client/confirm/").mock(
        return_value=httpx.Response(
            200, json={**STATE, "crm_client": {"status": "linked", "crm_client_id": 4001}}
        )
    )
    no = router.post(f"{API}/catalog/supplier-access/9/crm-client/reject/").mock(
        return_value=httpx.Response(
            200, json={**STATE, "crm_client": {"status": "requested", "crm_client_id": None}}
        )
    )

    state = await call(web, "GET", BASE)
    one = await call(web, "POST", f"{BASE}/crm-client/confirm")
    two = await call(web, "POST", f"{BASE}/crm-client/reject")

    check(state, "/erp/catalog/suppliers/{id}/cabinet-access", "get")
    assert state.json()["crm_client"] == {**UNVERIFIED, "crm_client_id": "4001"}
    check(one, "/erp/catalog/suppliers/{id}/cabinet-access/crm-client/confirm", "post")
    assert one.json()["crm_client"] == {
        "status": "linked",
        "crm_client_id": "4001",
        "crm_client_name": None,
        "inn": None,
    }
    check(two, "/erp/catalog/suppliers/{id}/cabinet-access/crm-client/reject", "post")
    assert two.json()["crm_client"]["status"] == "requested"
    assert yes.called
    assert no.called


async def test_nothing_to_verify_keeps_the_erp_reason(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    mock(be).post(f"{API}/catalog/supplier-access/9/crm-client/confirm/").mock(
        return_value=httpx.Response(409, json={"detail": "NOTHING_TO_VERIFY"})
    )
    response = await call(web, "POST", f"{BASE}/crm-client/confirm")
    check(response, "/erp/catalog/suppliers/{id}/cabinet-access/crm-client/confirm", "post")
    assert response.status_code == 409


async def test_module_outside_the_template_is_refused_before_erp(web: Web, be: Any) -> None:
    await web.login(["SUPPLY"])
    response = await call(web, "PATCH", f"{BASE}/relationship", {"modules": ["quotes"]})
    assert response.status_code == 422
    assert erp_data_calls(be.router) == []


@pytest.mark.parametrize(
    ("erp_status", "erp_body", "status", "reason"),
    [
        (409, {"detail": "CONTACT_EXISTS"}, 409, "contact_exists"),
        (409, {"detail": "CONTACT_EMAIL_AMBIGUOUS"}, 409, "contact_email_ambiguous"),
        (400, {"detail": "EMAIL_DELIVERY_FAILED"}, 422, "email_delivery_failed"),
        (400, {"detail": "MODULE_NOT_ALLOWED"}, 422, "module_not_allowed"),
        (404, {"detail": "NOT_FOUND"}, 404, None),
        (403, {"detail": "ROLE_NOT_PERMITTED"}, 403, None),
    ],
)
async def test_erp_refusals_are_translated(
    web: Web, be: Any, erp_status: int, erp_body: dict[str, str], status: int, reason: str | None
) -> None:
    await web.login(["SUPPLY"])
    mock(be).post(f"{API}/catalog/supplier-access/9/invite/").mock(
        return_value=httpx.Response(erp_status, json=erp_body)
    )

    response = await call(web, "POST", f"{BASE}/invite", {"contact_id": "21"})

    assert response.status_code == status
    if reason:
        assert response.json()["details"]["reason"] == reason

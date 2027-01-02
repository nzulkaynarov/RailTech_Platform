"""«Документы · Шаблоны · Договоры» (ДОК-10): BFF переводит ответ ERP; решает ERP."""

from typing import Any, Literal

import httpx
import pytest

from tests.backends import Backends
from tests.conftest import ContractChecker, Web
from tests.consts import ERP_URL

ERP = f"{ERP_URL}/api/v1/crm/document-templates"


def erp_row(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": 12,
        "name": "Договор с клиентом · поставка",
        "kind_code": "CONTRACT",
        "approval_status": "approved",
        "edition": 3,
        "approved_by_name": "А. Юсупов",
        "approved_at": "2026-11-20T10:00:00+05:00",
        "submitted_at": "2026-11-19T10:00:00+05:00",
        "counterparty_kind": "client",
        "subject": "supply",
        "is_active": True,
        "is_locked": True,
        "languages": ["ru"],
        "unknown_placeholders": [],
        "updated_at": "2026-11-20T10:00:00+05:00",
    }
    return {**base, **over}


async def test_list_shows_status_edition_and_who_approved(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    be.router.get(f"{ERP}/contracts/").mock(
        return_value=httpx.Response(
            200, json=[erp_row(), erp_row(id=13, approval_status="on_approval", is_active=False)]
        )
    )
    assert (await web.login(["DIRECTOR", "ADMIN"])).status_code == 200
    response = await web.client.get("/api/v1/document-templates/contracts")
    check(response, "/document-templates/contracts", "get")
    first, second = response.json()["items"]
    assert (first["status"], first["edition"], first["approved_by"], first["locked"]) == (
        "approved",
        3,
        "А. Юсупов",
        True,
    )
    assert second["status"] == "on_approval"


async def test_offered_templates_come_from_the_erp_for_the_deal(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    route = be.router.get(f"{ERP}/offered/").mock(
        return_value=httpx.Response(
            200, json={"counterparty_kind": "client", "default_id": 12, "items": [erp_row()]}
        )
    )
    assert (await web.login(["DIRECTOR", "ADMIN"])).status_code == 200
    response = await web.client.get("/api/v1/document-templates/contracts/offered?deal_id=104")
    check(response, "/document-templates/contracts/offered", "get")
    assert route.calls.last.request.url.params["deal_id"] == "104"
    assert response.json()["default_id"] == "12"
    assert len(response.json()["items"]) == 1


@pytest.mark.parametrize(
    ("path", "erp_path"),
    [
        ("12/new-edition", "12/new-edition/"),
        ("12/submit", "12/submit/"),
        ("12/approve", "12/approve/"),
        ("12/return-to-draft", "12/return-to-draft/"),
        ("12/recall", "12/recall/"),
    ],
)
async def test_actions_call_the_erp_operation(
    web: Web, be: Backends, check: ContractChecker, path: str, erp_path: str
) -> None:
    route = be.router.post(f"{ERP}/{erp_path}").mock(
        return_value=httpx.Response(200, json=erp_row())
    )
    assert (await web.login(["DIRECTOR", "ADMIN", "LAWYER"])).status_code == 200
    response = await web.send("POST", f"/api/v1/document-templates/contracts/{path}")
    assert response.status_code in (200, 201), response.text
    check(response, f"/document-templates/contracts/{{id}}/{path.split('/')[1]}", "post")
    assert route.called


async def test_create_sends_kind_and_subject(web: Web, be: Backends) -> None:
    route = be.router.post(f"{ERP}/create-contract/").mock(
        return_value=httpx.Response(201, json=erp_row(approval_status="draft", edition=1))
    )
    assert (await web.login(["DIRECTOR", "ADMIN"])).status_code == 200
    response = await web.send(
        "POST",
        "/api/v1/document-templates/contracts",
        json={
            "name": "Договор с партнёром · услуги",
            "counterparty": "partner",
            "subject": "services",
        },
    )
    assert response.status_code == 201
    import json

    assert json.loads(route.calls.last.request.content) == {
        "name": "Договор с партнёром · услуги",
        "counterparty_kind": "partner",
        "subject": "services",
    }


async def test_locked_text_conflict_is_explained(web: Web, be: Backends) -> None:
    be.router.post(f"{ERP}/12/new-edition/").mock(
        return_value=httpx.Response(400, json={"detail": "TEMPLATE_EDITION_NEEDS_APPROVED"})
    )
    assert (await web.login(["DIRECTOR", "ADMIN"])).status_code == 200
    response = await web.send("POST", "/api/v1/document-templates/contracts/12/new-edition")
    assert response.status_code in (409, 422)
    assert "template_edition_needs_approved" in response.text


@pytest.mark.parametrize("role", ["MANAGER", "SUPPLY"])
async def test_approve_is_not_for_roles_without_the_zone(web: Web, be: Backends, role: str) -> None:
    be.router.post(f"{ERP}/12/approve/").mock(return_value=httpx.Response(200, json=erp_row()))
    assert (await web.login([role])).status_code == 200
    response = await web.send("POST", "/api/v1/document-templates/contracts/12/approve")
    assert response.status_code == 403


@pytest.mark.parametrize("path", ["12/approve", "12/return-to-draft"])
async def test_the_owner_without_the_decision_is_refused_and_is_offered_no_button(
    web: Web, be: Backends, check: ContractChecker, path: str
) -> None:
    be.router.get(f"{ERP}/contracts/").mock(return_value=httpx.Response(200, json=[erp_row()]))
    route = be.router.post(f"{ERP}/{path}/").mock(return_value=httpx.Response(200, json=erp_row()))
    assert (await web.login(["ADMIN"])).status_code == 200
    listed = await web.client.get("/api/v1/document-templates/contracts")
    check(listed, "/document-templates/contracts", "get")
    assert listed.json()["can_approve"] is False
    response = await web.send("POST", f"/api/v1/document-templates/contracts/{path}")
    assert response.status_code == 403
    assert not route.called


async def test_the_holder_of_the_decision_is_offered_the_buttons(web: Web, be: Backends) -> None:
    be.router.get(f"{ERP}/contracts/").mock(return_value=httpx.Response(200, json=[erp_row()]))
    assert (await web.login(["ADMIN", "LAWYER"])).status_code == 200
    listed = await web.client.get("/api/v1/document-templates/contracts")
    assert listed.json()["can_approve"] is True


async def test_submit_with_unknown_placeholders_is_not_refused(web: Web, be: Backends) -> None:
    """ПК-1: неизвестные подстановки — предупреждение редактора, на утверждение шаблон уходит."""
    be.router.post(f"{ERP}/12/submit/").mock(
        return_value=httpx.Response(
            200, json=erp_row(approval_status="on_approval", unknown_placeholders=["foo.bar"])
        )
    )
    assert (await web.login(["DIRECTOR", "ADMIN"])).status_code == 200
    response = await web.send("POST", "/api/v1/document-templates/contracts/12/submit")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "on_approval"


async def test_base_role_is_listed_and_set_through_the_erp(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    be.router.get(f"{ERP}/contracts/").mock(
        return_value=httpx.Response(
            200, json=[erp_row(base_role="nda"), erp_row(id=13, base_role="")]
        )
    )
    patch = be.router.patch(f"{ERP}/13/").mock(
        return_value=httpx.Response(200, json=erp_row(id=13, base_role="offer"))
    )
    assert (await web.login(["DIRECTOR", "ADMIN"])).status_code == 200
    listed = await web.client.get("/api/v1/document-templates/contracts")
    check(listed, "/document-templates/contracts", "get")
    assert [row["base_role"] for row in listed.json()["items"]] == ["nda", None]

    response = await web.send(
        "PATCH", "/api/v1/document-templates/contracts/13/base-role", json={"base_role": "offer"}
    )
    assert response.status_code == 200, response.text
    check(response, "/document-templates/contracts/{id}/base-role", "patch")
    import json

    assert json.loads(patch.calls.last.request.content) == {"base_role": "offer"}
    assert response.json()["base_role"] == "offer"

    cleared = await web.send(
        "PATCH", "/api/v1/document-templates/contracts/13/base-role", json={"base_role": None}
    )
    assert cleared.status_code == 200
    assert json.loads(patch.calls.last.request.content) == {"base_role": ""}
    bad = await web.send(
        "PATCH", "/api/v1/document-templates/contracts/13/base-role", json={"base_role": "zzz"}
    )
    assert bad.status_code == 422


async def test_create_with_a_base_role_sends_it(web: Web, be: Backends) -> None:
    route = be.router.post(f"{ERP}/create-contract/").mock(
        return_value=httpx.Response(201, json=erp_row(approval_status="draft", base_role="nda"))
    )
    assert (await web.login(["DIRECTOR", "ADMIN"])).status_code == 200
    response = await web.send(
        "POST",
        "/api/v1/document-templates/contracts",
        json={"name": "NDA", "counterparty": "partner", "subject": "supply", "base_role": "nda"},
    )
    assert response.status_code == 201
    import json

    assert json.loads(route.calls.last.request.content)["base_role"] == "nda"


# --- TEMPLATE-DOOR-1 --------------------------------------------------------------------------


async def test_the_standard_lawyer_reads_and_approves(web: Web, be: Backends) -> None:
    be.router.get(f"{ERP}/contracts/").mock(
        return_value=httpx.Response(200, json=[erp_row(approval_status="on_approval")])
    )
    route = be.router.post(f"{ERP}/12/approve/").mock(
        return_value=httpx.Response(200, json=erp_row())
    )
    assert (await web.login(["LAWYER"])).status_code == 200
    listed = await web.client.get("/api/v1/document-templates/contracts")
    assert listed.status_code == 200
    assert listed.json()["can_approve"] is True
    response = await web.send("POST", "/api/v1/document-templates/contracts/12/approve")
    assert response.status_code == 200
    assert route.called


@pytest.mark.parametrize("role", ["SUPPLY", "ENGINEER"])
async def test_recall_is_for_those_who_prepare(web: Web, be: Backends, role: str) -> None:
    route = be.router.post(f"{ERP}/12/recall/").mock(
        return_value=httpx.Response(200, json=erp_row(approval_status="draft"))
    )
    assert (await web.login([role])).status_code == 200
    response = await web.send("POST", "/api/v1/document-templates/contracts/12/recall")
    assert response.status_code == 403
    assert not route.called


async def test_the_sender_takes_the_template_back(web: Web, be: Backends) -> None:
    be.router.post(f"{ERP}/12/recall/").mock(
        return_value=httpx.Response(200, json=erp_row(approval_status="draft"))
    )
    assert (await web.login(["MANAGER"])).status_code == 200
    response = await web.send("POST", "/api/v1/document-templates/contracts/12/recall")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "draft"


async def test_recall_after_the_decision_is_a_conflict(web: Web, be: Backends) -> None:
    be.router.post(f"{ERP}/12/recall/").mock(
        return_value=httpx.Response(400, json={"detail": "TEMPLATE_TRANSITION_NOT_ALLOWED"})
    )
    assert (await web.login(["MANAGER"])).status_code == 200
    response = await web.send("POST", "/api/v1/document-templates/contracts/12/recall")
    assert response.status_code == 409
    assert "template_transition_not_allowed" in response.text


async def test_without_either_right_the_refusal_says_who_can(web: Web, be: Backends) -> None:
    be.crm_holders.mock(
        return_value=httpx.Response(200, json=[{"id": 5, "full_name": "Вера Правова"}])
    )
    be.profile["personal_access"] = {
        "access": {"dashboard.queue": "full"},
        "restricted_fields": [],
        "version": 1,
    }
    assert (await web.login(["SUPPLY"])).status_code == 200
    response = await web.client.get("/api/v1/document-templates/contracts")
    assert response.status_code == 403
    assert response.json()["who_can"] == [{"name": "Вера Правова"}]


ONLY_APPROVES = {"access": {"eds.visa.legal": "full"}, "restricted_fields": [], "version": 1}


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "contracts", {"name": "Новый", "counterparty": "client", "subject": "supply"}),
        ("PATCH", "contracts/12/base-role", {"base_role": None}),
        ("POST", "contracts/12/new-edition", None),
        ("POST", "contracts/12/submit", None),
        ("POST", "contracts/12/recall", None),
        ("DELETE", "document-templates/12", None),
    ],
)
async def test_the_right_to_approve_alone_does_not_prepare(
    web: Web,
    be: Backends,
    method: Literal["POST", "PATCH", "DELETE"],
    path: str,
    body: dict[str, Any] | None,
) -> None:
    be.profile["personal_access"] = ONLY_APPROVES
    erp = be.router.route(url__startswith=f"{ERP}/").mock(return_value=httpx.Response(200))
    assert (await web.login(["SUPPLY"])).status_code == 200
    url = (
        f"/api/v1/admin/company/{path}"
        if method == "DELETE"
        else f"/api/v1/document-templates/{path}"
    )
    response = await web.send(method, url, json=body)
    assert response.status_code == 403, response.text
    assert erp.call_count == 0


async def test_the_right_to_approve_alone_reads_and_decides(web: Web, be: Backends) -> None:
    be.profile["personal_access"] = ONLY_APPROVES
    be.router.get(f"{ERP}/contracts/").mock(return_value=httpx.Response(200, json=[erp_row()]))
    for decision in ("approve", "return-to-draft"):
        be.router.post(f"{ERP}/12/{decision}/").mock(
            return_value=httpx.Response(200, json=erp_row())
        )
    assert (await web.login(["SUPPLY"])).status_code == 200
    listed = await web.client.get("/api/v1/document-templates/contracts")
    assert listed.status_code == 200
    assert listed.json()["can_approve"] is True
    for decision in ("approve", "return-to-draft"):
        url = f"/api/v1/document-templates/contracts/12/{decision}"
        assert (await web.send("POST", url)).status_code == 200


# --- TEMPLATE-SAMPLE-1 ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("roles", "access", "expected"),
    [
        (["LAWYER"], None, True),
        (["DIRECTOR"], None, True),
        (["SUPPLY"], {"company.settings": "read"}, False),
        (["SUPPLY"], {"eds.projects": "full"}, False),
    ],
)
async def test_the_list_says_who_may_open_the_sample(
    web: Web,
    be: Backends,
    check: ContractChecker,
    roles: list[str | dict[str, Any]],
    access: dict[str, str] | None,
    expected: bool,
) -> None:
    if access is not None:
        be.profile["personal_access"] = {"access": access, "restricted_fields": [], "version": 1}
    be.router.get(f"{ERP}/contracts/").mock(return_value=httpx.Response(200, json=[erp_row()]))
    assert (await web.login(roles)).status_code == 200
    listed = await web.client.get("/api/v1/document-templates/contracts")
    check(listed, "/document-templates/contracts", "get")
    assert listed.json()["can_sample"] is expected

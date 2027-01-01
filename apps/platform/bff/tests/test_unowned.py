"""RESP-3b: «Без ответственного» — склейка CRM, ERP, EDS и передача одним шагом."""

import json
from typing import Any, cast

import httpx
import pytest

from tests.backends import Backends
from tests.conftest import ContractChecker, Web
from tests.consts import CRM_URL, EDS_URL, ERP_URL


@pytest.fixture(autouse=True)
def eds_login(be: Backends) -> None:
    be.router.post(f"{EDS_URL}/api/v1/auth/sso/exchange").mock(
        return_value=httpx.Response(
            200, json={"access_token": "eds-1", "token_type": "bearer", "expires_in": 900}
        )
    )


CRM = {
    "items": [{"kind": "lead", "id": 7, "title": "Лид", "former": {"id": 4, "name": "Ушедший"}}],
    "total": 1,
    "proposed": {"4": {"id": 9, "name": "Заместитель"}},
}
ERP = {"results": [{"id": 31, "number": "ZV-2026-31", "title": "Шпалы", "former": "Ушедший"}]}
EDS = {
    "items": [
        {
            "kind": "instruction",
            "id": "7f6b2c1e-0000-4000-8000-000000000001",
            "letter_id": "7f6b2c1e-0000-4000-8000-000000000002",
            "letter_number": "VH-1/26",
            "subject": "Запрос",
            "due": "2026-12-30",
            "text": "Ответить",
            "role": "responsible",
            "person": {"crm_user_id": 4, "full_name": "Ушедший"},
        }
    ],
    "steps": [
        {
            "kind": "approval",
            "id": "7f6b2c1e-0000-4000-8000-000000000003",
            "title": "Служебка СЗ-1",
            "label": "Директор",
            "can_open": True,
            "document_visible": True,
            "person": {"crm_user_id": 4, "full_name": "Ушедший"},
        }
    ],
}


async def test_the_list_glues_three_systems_and_a_refusal_means_empty_not_failure(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    be.router.get(f"{CRM_URL}/api/v1/unowned").mock(return_value=httpx.Response(200, json=CRM))
    be.router.get(f"{ERP_URL}/api/v1/calc/orphans/").mock(
        return_value=httpx.Response(200, json=ERP)
    )
    be.router.get(f"{EDS_URL}/api/v1/orphans").mock(return_value=httpx.Response(403, json={}))
    await web.login(["DIRECTOR"])

    response = await web.client.get("/api/v1/unowned")

    assert response.status_code == 200
    check(response, "/unowned", "get")
    body = response.json()
    assert body["partial"] is False
    assert body["total"] == 2
    keys = {i["key"]: i for i in body["items"]}
    assert keys["crm:lead:7"]["proposed"] == {"id": "9", "name": "Заместитель"}
    assert keys["erp:request:31"]["former"] == "Ушедший"


async def test_a_system_that_fails_marks_the_list_partial(web: Web, be: Backends) -> None:
    be.router.get(f"{CRM_URL}/api/v1/unowned").mock(return_value=httpx.Response(200, json=CRM))
    be.router.get(f"{ERP_URL}/api/v1/calc/orphans/").mock(return_value=httpx.Response(502))
    be.router.get(f"{EDS_URL}/api/v1/orphans").mock(return_value=httpx.Response(200, json=EDS))
    await web.login(["DIRECTOR"])

    body = (await web.client.get("/api/v1/unowned")).json()

    assert body["partial"] is True
    assert body["total"] == 3


async def test_hand_over_goes_to_the_action_of_the_owning_system(web: Web, be: Backends) -> None:
    crm = be.router.post(f"{CRM_URL}/api/v1/unowned/hand-over").mock(
        return_value=httpx.Response(204)
    )
    eds = be.router.post(
        f"{EDS_URL}/api/v1/instructions/7f6b2c1e-0000-4000-8000-000000000001/reassign"
    ).mock(return_value=httpx.Response(200, json={}))
    be.router.get(f"{ERP_URL}/api/v1/calc/31/executors/").mock(
        return_value=httpx.Response(
            200, json={"results": [{"id": 88, "name": "Коллега", "crm_user_id": 9}]}
        )
    )
    erp = be.router.post(f"{ERP_URL}/api/v1/calc/31/executor/").mock(
        return_value=httpx.Response(200, json={})
    )
    await web.login(["DIRECTOR"])

    for key in (
        "crm:lead:7",
        "eds:instruction:7f6b2c1e-0000-4000-8000-000000000001",
        "erp:request:31",
    ):
        response = await web.send(
            "POST", "/api/v1/unowned/hand-over", json={"keys": [key], "to_user_id": "9"}
        )
        assert response.status_code == 200, response.text
        assert response.json() == {"handed": 1, "refused": []}

    assert json.loads(crm.calls.last.request.content) == {"kind": "lead", "id": 7, "to_user_id": 9}
    assert json.loads(eds.calls.last.request.content) == {"crm_user_id": 9}
    assert json.loads(erp.calls.last.request.content) == {"executor": 88}


async def test_a_colleague_who_does_not_lead_requests_is_refused_by_the_bff_without_a_write(
    web: Web, be: Backends
) -> None:
    be.router.get(f"{ERP_URL}/api/v1/calc/31/executors/").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    erp = be.router.post(f"{ERP_URL}/api/v1/calc/31/executor/").mock(
        return_value=httpx.Response(200, json={})
    )
    await web.login(["DIRECTOR"])

    response = await web.send(
        "POST", "/api/v1/unowned/hand-over", json={"keys": ["erp:request:31"], "to_user_id": "5"}
    )

    assert response.status_code == 422
    assert not erp.called


async def test_the_home_tile_shows_the_count_and_the_breakdown_by_kind_in_words(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    from tests.feeds_support import FeedBackends, Moments

    FeedBackends(be.router, Moments(web.clock))
    be.router.get(f"{CRM_URL}/api/v1/unowned").mock(return_value=httpx.Response(200, json=CRM))
    be.router.get(f"{ERP_URL}/api/v1/calc/orphans/").mock(
        return_value=httpx.Response(200, json=ERP)
    )
    be.router.get(f"{EDS_URL}/api/v1/orphans").mock(return_value=httpx.Response(200, json=EDS))
    await web.login(["DIRECTOR"])

    response = await web.client.get("/api/v1/queue/cards")

    check(response, "/queue/cards", "get")
    card = next(c for c in response.json()["cards"] if c["key"] == "unowned_objects")
    assert card == {
        "key": "unowned_objects",
        "label": "Без ответственного",
        "count": 4,
        "hint": "1 лид · 1 заявка · 1 поручение · 1 шаг визы",
        "path": "/dashboard/unowned",
    }


async def test_a_domain_that_answers_404_is_a_failure_not_an_empty_list(
    web: Web, be: Backends
) -> None:
    be.router.get(f"{CRM_URL}/api/v1/unowned").mock(return_value=httpx.Response(200, json=CRM))
    be.router.get(f"{ERP_URL}/api/v1/calc/orphans/").mock(
        return_value=httpx.Response(200, json=ERP)
    )
    be.router.get(f"{EDS_URL}/api/v1/orphans").mock(return_value=httpx.Response(404, json={}))
    await web.login(["DIRECTOR"])

    body = (await web.client.get("/api/v1/unowned")).json()

    assert body["partial"] is True


async def test_one_call_hands_a_whole_group_and_a_refused_row_does_not_stop_the_others(
    web: Web, be: Backends
) -> None:
    be.router.post(f"{CRM_URL}/api/v1/unowned/hand-over").mock(
        side_effect=[
            httpx.Response(204),
            httpx.Response(409, json={"code": "CONFLICT", "message": "x"}),
        ]
    )
    step = "7f6b2c1e-0000-4000-8000-000000000003"
    steps = be.router.post(f"{EDS_URL}/api/v1/approvals/{step}/reassign-step").mock(
        return_value=httpx.Response(204)
    )
    await web.login(["DIRECTOR"])

    response = await web.send(
        "POST",
        "/api/v1/unowned/hand-over",
        json={"keys": ["crm:lead:7", "crm:lead:8", f"eds:approval:{step}"], "to_user_id": "9"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["handed"] == 2
    assert [r["key"] for r in body["refused"]] == ["crm:lead:8"]
    assert json.loads(steps.calls.last.request.content) == {"crm_user_id": 9}


async def test_the_list_carries_approval_steps_and_the_person_id_to_group_by(
    web: Web, be: Backends
) -> None:
    be.router.get(f"{CRM_URL}/api/v1/unowned").mock(return_value=httpx.Response(200, json=CRM))
    be.router.get(f"{ERP_URL}/api/v1/calc/orphans/").mock(
        return_value=httpx.Response(200, json=ERP)
    )
    be.router.get(f"{EDS_URL}/api/v1/orphans").mock(return_value=httpx.Response(200, json=EDS))
    await web.login(["DIRECTOR"])

    items = {i["key"]: i for i in (await web.client.get("/api/v1/unowned")).json()["items"]}

    approval = items["eds:approval:7f6b2c1e-0000-4000-8000-000000000003"]
    assert approval["kind"] == "approval"
    assert approval["former_id"] == "4"
    assert items["crm:lead:7"]["former_id"] == "4"


async def test_closing_an_assignment_of_a_deactivated_person_goes_to_eds(
    web: Web, be: Backends
) -> None:
    ins = "7f6b2c1e-0000-4000-8000-000000000001"
    close = be.router.post(f"{EDS_URL}/api/v1/instructions/{ins}/close").mock(
        return_value=httpx.Response(200, json={})
    )
    await web.login(["DIRECTOR"])

    response = await web.send(
        "POST", "/api/v1/unowned/close", json={"key": f"eds:instruction:{ins}"}
    )

    assert response.status_code == 204, response.text
    assert json.loads(close.calls.last.request.content) == {"reason": "Исполнитель отключён"}


async def test_a_malformed_key_is_refused_for_that_key_not_a_server_error(
    web: Web, be: Backends
) -> None:
    be.router.post(f"{CRM_URL}/api/v1/unowned/hand-over").mock(return_value=httpx.Response(204))
    await web.login(["DIRECTOR"])

    response = await web.send(
        "POST",
        "/api/v1/unowned/hand-over",
        json={"keys": ["crm:lead:7", "crm:lead:abc"], "to_user_id": "9"},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"handed": 1, "refused": [{"key": "crm:lead:abc", "code": "bad_key"}]}


async def test_every_row_opens_the_screen_where_it_can_be_handled(web: Web, be: Backends) -> None:
    """LINKS-1: each kind of row leads to a real screen of the Platform."""
    crm = {
        "items": [
            {"kind": "lead", "id": 7, "title": "Лид", "former": {"id": 4, "name": "Ушедший"}},
            {"kind": "client", "id": 8, "title": "Клиент", "former": {"id": 4, "name": "Ушедший"}},
            {"kind": "mail", "id": 9, "title": "Письмо", "former": {"id": 4, "name": "Ушедший"}},
            {"kind": "deal", "id": 10, "title": "Сделка", "former": {"id": 4, "name": "Ушедший"}},
        ],
        "total": 4,
        "proposed": {},
    }
    step = cast(list[dict[str, Any]], EDS["steps"])[0]
    eds = {
        "items": EDS["items"],
        "steps": [
            {**step, "document_id": "7f6b2c1e-0000-4000-8000-000000000004"},
            {**step, "id": "7f6b2c1e-0000-4000-8000-000000000005", "document_id": None},
            # the viewer is not on this route: EDS would answer «not found», so no link
            {
                **step,
                "id": "7f6b2c1e-0000-4000-8000-000000000006",
                "can_open": False,
                "document_visible": False,
                "document_id": "7f6b2c1e-0000-4000-8000-000000000008",
            },
            # route closed, document open in the register: the link goes to the document
            {
                **step,
                "id": "7f6b2c1e-0000-4000-8000-000000000007",
                "can_open": False,
                "document_id": "7f6b2c1e-0000-4000-8000-000000000009",
            },
            # route open, document closed: the approval card reads the document first, so no link
            {
                **step,
                "id": "7f6b2c1e-0000-4000-8000-000000000010",
                "document_visible": False,
                "document_id": "7f6b2c1e-0000-4000-8000-000000000011",
            },
        ],
    }
    be.router.get(f"{CRM_URL}/api/v1/unowned").mock(return_value=httpx.Response(200, json=crm))
    be.router.get(f"{ERP_URL}/api/v1/calc/orphans/").mock(
        return_value=httpx.Response(200, json=ERP)
    )
    be.router.get(f"{EDS_URL}/api/v1/orphans").mock(return_value=httpx.Response(200, json=eds))
    await web.login(["DIRECTOR"])

    items = (await web.client.get("/api/v1/unowned")).json()["items"]

    assert {row["key"]: row.get("path") for row in items} == {
        "crm:lead:7": "/crm/leads?lead=L-0007&panel=open&tab=lead",
        "crm:client:8": "/crm/clients/8?panel=open&tab=card",
        "crm:mail:9": "/eds/mail/9",
        # CRM deals have no screen of their own: the row is handed over, not opened
        "crm:deal:10": None,
        "erp:request:31": "/erp/requests?request=ZV-2026-31&panel=open&tab=task",
        "eds:instruction:7f6b2c1e-0000-4000-8000-000000000001": (
            "/eds/tasks/7f6b2c1e-0000-4000-8000-000000000002"
        ),
        # the document of the route, not the route: the screen reads a document id
        "eds:approval:7f6b2c1e-0000-4000-8000-000000000003": (
            "/eds/approvals/7f6b2c1e-0000-4000-8000-000000000004"
        ),
        # a quote route has no document: its own screen takes the route id
        "eds:approval:7f6b2c1e-0000-4000-8000-000000000005": (
            "/eds/drafts/7f6b2c1e-0000-4000-8000-000000000005?panel=open&tab=approve"
        ),
        "eds:approval:7f6b2c1e-0000-4000-8000-000000000006": None,
        "eds:approval:7f6b2c1e-0000-4000-8000-000000000007": (
            "/eds/documents?scope=all&doc=7f6b2c1e-0000-4000-8000-000000000009&panel=open"
        ),
        "eds:approval:7f6b2c1e-0000-4000-8000-000000000010": None,
    }

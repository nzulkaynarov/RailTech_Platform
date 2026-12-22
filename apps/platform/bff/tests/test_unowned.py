"""RESP-3b: «Без ответственного» — склейка CRM, ERP, EDS и передача одним шагом."""

import json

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
    ]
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
    assert body["total"] == 2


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
            "POST", "/api/v1/unowned/hand-over", json={"key": key, "to_user_id": "9"}
        )
        assert response.status_code == 204, response.text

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
        "POST", "/api/v1/unowned/hand-over", json={"key": "erp:request:31", "to_user_id": "5"}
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
        "count": 3,
        "hint": "1 лид · 1 заявка · 1 поручение",
        "path": "/dashboard/unowned",
    }

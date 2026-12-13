"""Admin · Должности: очередь «не из справочника» и привязка (DM-POSITIONS-1).

CRM и ERP — на respx; BFF не решает: сводку и привязку делает CRM, создание должности — ERP.
"""

import json
from typing import Any

import httpx
import pytest

from app.schemas_positions import suggest_code
from tests.backends import Backends
from tests.conftest import ContractChecker, Web
from tests.consts import CRM_URL, ERP_URL

UNLISTED = f"{CRM_URL}/api/v1/users/positions/unlisted"
LINK = f"{CRM_URL}/api/v1/users/positions/link"
ERP_LIST = f"{ERP_URL}/api/v1/dictionaries/staff-positions"
BASE = "/api/v1/admin/staff-positions/unlisted"


def _erp_item(code: str) -> dict[str, Any]:
    return {
        "code": code,
        "name": {"ru": code, "uz": "", "en": ""},
        "attrs": {},
        "active": True,
        "position": 10,
        "used": None,
        "source": None,
    }


@pytest.fixture
def erp_codes(be: Backends) -> list[str]:
    codes: list[str] = ["engineer"]
    be.router.get(ERP_LIST).mock(
        side_effect=lambda request: httpx.Response(
            200, json={"items": [_erp_item(c) for c in codes]}
        )
    )
    return codes


async def test_queue_comes_from_crm_with_codes_suggested_from_the_text(
    web: Web, be: Backends, erp_codes: list[str], check: ContractChecker
) -> None:
    be.router.get(UNLISTED).mock(
        return_value=httpx.Response(
            200,
            json=[
                {"text": "Инженер", "count": 3},
                {"text": "Главный бухгалтер", "count": 1},
            ],
        )
    )
    await web.login(["ADMIN"])

    response = await web.client.get(BASE)

    assert response.status_code == 200
    check(response, "/admin/staff-positions/unlisted", "get")
    assert response.json()["items"] == [
        {"text": "Инженер", "count": 3, "suggested_code": "inzhener"},
        {"text": "Главный бухгалтер", "count": 1, "suggested_code": "glavnyy_bukhgalter"},
    ]


async def test_suggested_code_skips_taken_ones(
    web: Web, be: Backends, erp_codes: list[str]
) -> None:
    erp_codes.append("inzhener")
    be.router.get(UNLISTED).mock(
        return_value=httpx.Response(
            200, json=[{"text": "Инженер", "count": 2}, {"text": "инженер.", "count": 1}]
        )
    )
    await web.login(["ADMIN"])

    items = (await web.client.get(BASE)).json()["items"]

    assert [i["suggested_code"] for i in items] == ["inzhener_2", "inzhener_3"]


async def test_queue_still_works_when_erp_is_down(web: Web, be: Backends) -> None:
    be.router.get(UNLISTED).mock(
        return_value=httpx.Response(200, json=[{"text": "Инженер", "count": 1}])
    )
    be.router.get(ERP_LIST).mock(side_effect=httpx.ConnectError("erp down"))
    await web.login(["ADMIN"])

    response = await web.client.get(BASE)

    assert response.status_code == 200
    assert response.json()["items"][0]["suggested_code"] == "inzhener"


def test_code_suggestion_is_latin_and_valid() -> None:
    assert suggest_code("Директор по продажам") == "direktor_po_prodazham"
    assert suggest_code("Bosh muhandis") == "bosh_muhandis"
    assert suggest_code("Ïşçi Öğretmen") == "isci_ogretmen"
    assert suggest_code("1С-программист") == "position_1s_programmist"
    assert suggest_code("???") == "position"
    assert len(suggest_code("а" * 200)) <= 50


async def test_add_creates_the_position_in_erp_then_links_in_crm(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    created = be.router.post(ERP_LIST).mock(
        return_value=httpx.Response(201, json=_erp_item("inzhener"))
    )
    link = be.router.post(LINK).mock(
        return_value=httpx.Response(200, json={"bound": 3, "skipped": 1})
    )
    await web.login(["ADMIN"])

    response = await web.send(
        "POST", f"{BASE}/add", json={"text": "  Инженер ", "code": "inzhener"}
    )

    assert response.status_code == 200
    check(response, "/admin/staff-positions/unlisted/add", "post")
    assert response.json() == {"bound": 3, "skipped": 1}
    assert json.loads(created.calls.last.request.content) == {
        "code": "inzhener",
        "name": {"ru": "Инженер"},
    }
    assert json.loads(link.calls.last.request.content) == {"text": "  Инженер ", "code": "inzhener"}


async def test_add_with_a_taken_code_is_a_clear_conflict_and_links_nobody(
    web: Web, be: Backends
) -> None:
    be.router.post(ERP_LIST).mock(
        return_value=httpx.Response(
            409,
            json={"code": "CONFLICT", "message": "taken", "details": {"reason": "code_taken"}},
        )
    )
    link = be.router.post(LINK).mock(
        return_value=httpx.Response(200, json={"bound": 1, "skipped": 0})
    )
    await web.login(["ADMIN"])

    response = await web.send("POST", f"{BASE}/add", json={"text": "Инженер", "code": "engineer"})

    assert response.status_code == 409
    assert response.json()["details"]["reason"] == "code_taken"
    assert not link.called


async def test_add_with_a_taken_name_is_a_clear_conflict_and_links_nobody(
    web: Web, be: Backends
) -> None:
    be.router.post(ERP_LIST).mock(
        return_value=httpx.Response(
            409,
            json={
                "code": "CONFLICT",
                "message": "taken",
                "details": {"reason": "name_taken", "code": "engineer"},
            },
        )
    )
    link = be.router.post(LINK).mock(
        return_value=httpx.Response(200, json={"bound": 1, "skipped": 0})
    )
    await web.login(["ADMIN"])

    response = await web.send("POST", f"{BASE}/add", json={"text": "инженер", "code": "inzhener"})

    assert response.status_code == 409
    assert response.json()["details"]["reason"] == "name_taken"
    assert not link.called


async def test_link_binds_to_an_existing_position_without_creating(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    created = be.router.post(ERP_LIST).mock(return_value=httpx.Response(201, json={}))
    be.router.post(LINK).mock(return_value=httpx.Response(200, json={"bound": 2, "skipped": 0}))
    await web.login(["ADMIN"])

    response = await web.send("POST", f"{BASE}/link", json={"text": "Инженер", "code": "engineer"})

    assert response.status_code == 200
    check(response, "/admin/staff-positions/unlisted/link", "post")
    assert response.json() == {"bound": 2, "skipped": 0}
    assert not created.called


async def test_link_to_an_unknown_code_passes_the_reason_on(web: Web, be: Backends) -> None:
    be.router.post(LINK).mock(
        return_value=httpx.Response(
            422,
            json={
                "code": "validation_failed",
                "message": "x",
                "details": {"reason": "position_unknown", "field": "code"},
            },
        )
    )
    await web.login(["ADMIN"])

    response = await web.send("POST", f"{BASE}/link", json={"text": "Инженер", "code": "ghost"})

    assert response.status_code == 422
    assert response.json()["details"]["reason"] == "position_unknown"


async def test_a_reader_may_see_the_queue_but_not_change_it(web: Web, be: Backends) -> None:
    be.router.get(UNLISTED).mock(return_value=httpx.Response(200, json=[]))
    await web.login(["MANAGER"])

    assert (await web.client.get(BASE)).status_code == 403
    assert (
        await web.send("POST", f"{BASE}/link", json={"text": "Инженер", "code": "engineer"})
    ).status_code == 403
    assert (
        await web.send("POST", f"{BASE}/add", json={"text": "Инженер", "code": "engineer"})
    ).status_code == 403


async def test_bad_code_shape_is_rejected_before_any_call(web: Web, be: Backends) -> None:
    created = be.router.post(ERP_LIST).mock(return_value=httpx.Response(201, json={}))
    await web.login(["ADMIN"])

    response = await web.send("POST", f"{BASE}/add", json={"text": "Инженер", "code": "Инженер"})

    assert response.status_code == 422
    assert not created.called

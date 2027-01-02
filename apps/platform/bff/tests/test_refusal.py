"""WAY-OUT: отказ по разделу несёт `who_can` (имя и должность); контактов и ид нет."""

import httpx
import pytest

from tests.backends import Backends
from tests.conftest import ContractChecker, Web
from tests.consts import CRM_URL

ROUTE = "/api/v1/admin/capabilities"  # раздел «Администрирование»: менеджеру не положен


async def test_a_refusal_names_who_can_by_name_and_position_only(web: Web, be: Backends) -> None:
    be.router.get(f"{CRM_URL}/api/v1/team/holders").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "id": 5,
                    "full_name": "Вера Бухгалтерова",
                    "initials": "ВБ",
                    "position": "Бухгалтер",
                    "email": "secret@example.test",
                    "phone": "+10000000",
                },
                {"id": 6, "full_name": "Олег Счётов", "initials": "ОС", "position": None},
            ],
        )
    )
    await web.login(["MANAGER"])

    response = await web.client.get(ROUTE)

    assert response.status_code == 403, response.text
    body = response.json()
    assert body["code"] == "FORBIDDEN"
    assert body["details"]["resource"]
    assert body["who_can"] == [
        {"name": "Вера Бухгалтерова", "position": "Бухгалтер"},
        {"name": "Олег Счётов"},
    ]
    assert "secret@example.test" not in response.text
    assert "+10000000" not in response.text


async def test_a_refusal_has_no_who_can_when_the_list_is_unknown(web: Web, be: Backends) -> None:
    be.router.get(f"{CRM_URL}/api/v1/team/holders").mock(return_value=httpx.Response(500))
    await web.login(["MANAGER"])

    response = await web.client.get(ROUTE)

    assert response.status_code == 403, response.text
    assert "who_can" not in response.json()


async def test_grant_holders_come_from_the_crm_grant_rule_not_from_admin(
    web: Web, be: Backends
) -> None:
    """WAY-1a: «Выдать право может» — правило выдачи CRM по разделу, а не держатели `admin`."""
    seen: list[dict[str, str]] = []

    def granters(request: httpx.Request) -> httpx.Response:
        seen.append(dict(request.url.params))
        return httpx.Response(
            200, json=[{"id": 9, "full_name": "Дарья Директорова", "position": "Директор"}]
        )

    route = be.router.get(f"{CRM_URL}/api/v1/team/granters").mock(side_effect=granters)
    await web.login(["MANAGER"])

    response = await web.client.get(
        "/api/v1/me/capability-holders",
        params={"resource": "erp.calc.goods", "need": "full", "grant": "true"},
    )

    assert response.status_code == 200, response.text
    assert route.called
    assert seen == [{"section": "erp.calc.goods", "level": "full"}]
    assert [p["name"] for p in response.json()["items"]] == ["Дарья Директорова"]


async def test_a_nameless_person_is_not_named_in_who_can(web: Web, be: Backends) -> None:
    """Запись без имени (почта или «Сотрудник #N») людьми не называем."""
    be.router.get(f"{CRM_URL}/api/v1/team/holders").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"id": 1, "full_name": "ivan@example.test"},
                {"id": 2, "full_name": "Сотрудник #2"},
                {"id": 3, "full_name": "Олег Счётов", "position": "Бухгалтер"},
            ],
        )
    )
    await web.login(["MANAGER"])

    response = await web.client.get(ROUTE)

    assert response.json()["who_can"] == [{"name": "Олег Счётов", "position": "Бухгалтер"}]


async def test_grant_holders_follow_the_access_hint_rule_for_a_holder(
    web: Web, be: Backends
) -> None:
    """WAY-1a: держателю раздела список «кто выдаёт» не отдаётся (403 CRM даёт 403, не пустой)."""
    be.router.get(f"{CRM_URL}/api/v1/team/granters").mock(return_value=httpx.Response(403))
    await web.login(["MANAGER"])

    response = await web.client.get(
        "/api/v1/me/capability-holders",
        params={"resource": "crm.leads", "need": "full", "grant": "true"},
    )

    assert response.status_code == 403


# --- WHO-CAN-TRUE-1: an empty list is not «nobody» ----------------------------------------------

HOLDERS = f"{CRM_URL}/api/v1/team/holders"


def hidden(rows: list[dict[str, object]], flag: str | None) -> httpx.Response:
    return httpx.Response(200, json=rows, headers={"X-Unnamed-Holders": flag} if flag else {})


@pytest.mark.parametrize(
    ("rows", "flag", "unnamed"),
    [
        ([], "true", True),  # only the platform administrator can
        ([], "false", False),  # really nobody
        ([{"id": 1, "full_name": "ivan@example.test"}], "false", False),  # shown by a label
        ([{"id": 3, "full_name": "Олег Счётов"}], "true", False),  # named: the names are enough
    ],
)
async def test_a_refusal_says_when_someone_unnamed_can_do_it(
    web: Web,
    be: Backends,
    check: ContractChecker,
    rows: list[dict[str, object]],
    flag: str,
    unnamed: bool,
) -> None:
    be.router.get(HOLDERS).mock(return_value=hidden(rows, flag))
    await web.login(["MANAGER"])

    refused = await web.client.get(ROUTE)
    asked = await web.client.get(
        "/api/v1/me/capability-holders", params={"resource": "eds.payments", "need": "full"}
    )

    assert refused.status_code == 403, refused.text
    assert refused.json().get("unnamed_holders", False) is unnamed
    assert "who_can" in refused.json()
    assert "ivan@example.test" not in refused.text + asked.text
    check(asked, "/me/capability-holders", "get")
    assert asked.json().get("unnamed_holders", False) is unnamed


async def test_a_holder_without_a_name_is_flagged_not_called_the_settings_keeper(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    be.router.get(HOLDERS).mock(
        return_value=hidden([{"id": 7, "full_name": "ivan@example.test"}], "true")
    )
    await web.login(["MANAGER"])

    refused = await web.client.get(ROUTE)
    asked = await web.client.get(
        "/api/v1/me/capability-holders", params={"resource": "eds.payments", "need": "full"}
    )

    assert [(p["name"], p.get("nameless")) for p in refused.json()["who_can"]] == [("", True)]
    assert "ivan@example.test" not in refused.text
    check(asked, "/me/capability-holders", "get")
    # слова — на экране, на языке читающего (WHO-CAN-TRUE-2): сервер шлёт признак
    assert [(p["name"], p.get("nameless")) for p in asked.json()["items"]] == [("", True)]
    assert asked.json().get("unnamed_holders", False) is False
    assert "ivan@example.test" not in asked.text

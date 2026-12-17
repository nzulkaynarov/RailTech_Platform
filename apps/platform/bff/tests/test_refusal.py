"""WAY-OUT: отказ по разделу несёт `who_can` (имя и должность); контактов и ид нет."""

import httpx

from tests.backends import Backends
from tests.conftest import Web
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

"""WAY-1b: отказ ERP по сделке доходит до экрана с «кто может» (имя и должность, без контактов).

ERP называет людей по правилу ACCESS-HINT и выдачи CRM (`who_can` в теле отказа); BFF переносит их
в общий вид отказа и отбрасывает записи без имени. Хозяин списка один — ERP.
"""

import httpx
import pytest

from tests.backends import Backends
from tests.conftest import ContractChecker, Web
from tests.eds_projects_support import DEAL, ProjectsFake, card, contract_card
from tests.roles import Role

BASE = "/api/v1/eds/projects"
NUMBER = "ПР-2026-104"
PEOPLE = [
    {"name": "Дарья Директорова", "position": "Директор", "email": "d@x.test"},
    {"name": "boss@x.test"},
    {"name": "Сотрудник #7"},
]


@pytest.fixture
def erp(be: Backends) -> ProjectsFake:
    return ProjectsFake(be)


async def _as(web: Web, role: Role) -> None:
    assert (await web.login([role])).status_code == 200


async def test_erp_role_refusal_names_who_can_without_contacts(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ACCOUNTANT")
    actions = ["send_to_client"]
    erp.cards[DEAL] = card(contract=contract_card(sent_to_client=False, actions=actions))
    erp.answer(
        "POST",
        r"contracts/\d+/send-to-client/",
        httpx.Response(403, json={"detail": "ROLE_NOT_PERMITTED", "who_can": PEOPLE}),
    )
    refused = await web.send("POST", f"{BASE}/{NUMBER}/contract", json={"action": "send_to_client"})
    assert refused.status_code == 403
    assert refused.json()["who_can"] == [{"name": "Дарья Директорова", "position": "Директор"}]
    assert "d@x.test" not in refused.text
    assert "boss@x.test" not in refused.text


async def test_refusal_made_from_the_card_names_who_can(web: Web, erp: ProjectsFake) -> None:
    """Счёт вручную и акт: отказ строится по флагам карточки, «кто может» берётся оттуда же."""
    await _as(web, "MANAGER")
    erp.cards[DEAL] = card(
        can_create_invoice=False,
        who_can={
            "request_signing": [],
            "mark_signed": [],
            "issue_act": [],
            "create_invoice": [{"id": 4, "name": "Вера Бухгалтерова", "position": "Бухгалтер"}],
        },
    )
    refused = await web.send(
        "POST", f"{BASE}/{NUMBER}/invoices", json={"amount": "100.00", "purpose": "Предоплата"}
    )
    assert refused.status_code == 403
    assert refused.json()["details"]["reason"] == "invoice_create_not_allowed"
    assert refused.json()["who_can"] == [{"name": "Вера Бухгалтерова", "position": "Бухгалтер"}]


async def test_erp_refusal_without_a_list_says_nothing_about_who(
    web: Web, erp: ProjectsFake
) -> None:
    await _as(web, "ACCOUNTANT")
    actions = ["send_to_client"]
    erp.cards[DEAL] = card(contract=contract_card(sent_to_client=False, actions=actions))
    erp.answer(
        "POST",
        r"contracts/\d+/send-to-client/",
        httpx.Response(403, json={"detail": "ROLE_NOT_PERMITTED"}),
    )
    refused = await web.send("POST", f"{BASE}/{NUMBER}/contract", json={"action": "send_to_client"})
    assert refused.status_code == 403
    assert "who_can" not in refused.json()


async def test_nobody_can_gives_an_empty_list_not_a_missing_one(
    web: Web, erp: ProjectsFake
) -> None:
    await _as(web, "ACCOUNTANT")
    actions = ["send_to_client"]
    erp.cards[DEAL] = card(contract=contract_card(sent_to_client=False, actions=actions))
    erp.answer(
        "POST",
        r"contracts/\d+/send-to-client/",
        httpx.Response(403, json={"detail": "ROLE_NOT_PERMITTED", "who_can": []}),
    )
    refused = await web.send("POST", f"{BASE}/{NUMBER}/contract", json={"action": "send_to_client"})
    assert refused.json()["who_can"] == []


async def test_no_holder_blocker_carries_who_can_grant(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    """Визировать некому: карточка называет, кто может назначить роль (правило выдачи)."""
    await _as(web, "MANAGER")
    blocker = {
        "code": "no_visa_holder",
        "message": "Нет сотрудника для визы: юрист.",
        "missing": ["юрист"],
        "missing_permissions": ["approvals.visa_legal"],
        "remark": "",
        "settings_link": True,
        "who_can": PEOPLE,
    }
    erp.cards[DEAL] = card(
        contract=contract_card(sent_to_client=False, actions=[], send_blocker=blocker)
    )
    response = await web.client.get(f"{BASE}/{NUMBER}")
    check(response, "/eds/projects/{ref}", "get")
    assert response.json()["contract"]["send_blocker"]["who_can"] == [
        {"name": "Дарья Директорова", "position": "Директор", "assign": None, "nameless": None}
    ]


async def test_contract_refusal_from_the_card_names_who_can(web: Web, erp: ProjectsFake) -> None:
    """Договор по принятому КП: отказ по флагам карточки: `who_can.request_signing`."""
    await _as(web, "MANAGER")
    erp.cards[DEAL] = card(
        contract=None,
        can_create_contract=False,
        who_can={
            "request_signing": [{"id": 4, "name": "Дарья Директорова", "position": "Директор"}],
            "mark_signed": [],
            "issue_act": [],
            "create_invoice": [],
        },
    )
    refused = await web.send("POST", f"{BASE}/{NUMBER}/contract/draft", json={})
    assert refused.status_code == 403
    assert refused.json()["details"]["reason"] == "contract_create_not_allowed"
    assert refused.json()["who_can"] == [{"name": "Дарья Директорова", "position": "Директор"}]


async def test_act_refusal_from_the_card_names_who_can(web: Web, erp: ProjectsFake) -> None:
    """Акт: отказ строится по `act_blocker=forbidden`, «кто может» — `who_can.issue_act`."""
    await _as(web, "MANAGER")
    erp.cards[DEAL] = card(
        act_blocker="forbidden",
        who_can={
            "request_signing": [],
            "mark_signed": [],
            "issue_act": [{"id": 5, "name": "Вера Бухгалтерова", "position": "Бухгалтер"}],
            "create_invoice": [],
        },
    )
    refused = await web.send("POST", f"{BASE}/{NUMBER}/act", json={"action": "issue"})
    assert refused.status_code == 403
    assert refused.json()["details"]["reason"] == "act_issue_not_allowed"
    assert refused.json()["who_can"] == [{"name": "Вера Бухгалтерова", "position": "Бухгалтер"}]


async def test_nobody_holds_the_right_names_who_can_assign_it(web: Web, erp: ProjectsFake) -> None:
    """Права не держит никто: ERP называет тех, кто может его назначить; `assign` доходит."""
    await _as(web, "ACCOUNTANT")
    erp.cards[DEAL] = card(contract=contract_card(sent_to_client=False, actions=["send_to_client"]))
    erp.answer(
        "POST",
        r"contracts/\d+/send-to-client/",
        httpx.Response(
            403,
            json={
                "detail": "ROLE_NOT_PERMITTED",
                "who_can": [
                    {
                        "name": "Олег Снабженцев",
                        "position": "Директор",
                        "assign": True,
                        "email": "o@x.test",
                    }
                ],
            },
        ),
    )
    refused = await web.send("POST", f"{BASE}/{NUMBER}/contract", json={"action": "send_to_client"})
    assert refused.json()["who_can"] == [
        {"name": "Олег Снабженцев", "position": "Директор", "assign": True}
    ]
    assert "o@x.test" not in refused.text


async def test_rights_refusal_wins_over_a_missing_window_token(web: Web, erp: ProjectsFake) -> None:
    """OUTBOX: без права и без токена окна человек получает «кто может», а не ошибку окна."""
    await _as(web, "ACCOUNTANT")
    erp.cards[DEAL] = card(contract=contract_card(sent_to_client=False, actions=["send_to_client"]))
    erp.answer(
        "POST",
        r"contracts/\d+/send-to-client/",
        httpx.Response(403, json={"detail": "MEMBER_REQUIRED_FOR_ACTION", "who_can": PEOPLE}),
    )
    refused = await web.send("POST", f"{BASE}/{NUMBER}/contract", json={"action": "send_to_client"})
    assert refused.status_code == 403
    assert refused.json()["who_can"] == [{"name": "Дарья Директорова", "position": "Директор"}]

"""TEMPLATE-DOOR-1: шаблон договора на утверждении — дело того, кто может его утвердить."""

from typing import Any

import httpx
import pytest

from tests.conftest import ContractChecker, Web
from tests.consts import ERP_URL
from tests.feeds_support import FeedBackends, Moments


@pytest.fixture
def fb(web: Web) -> FeedBackends:
    return FeedBackends(web.be.router, Moments(web.clock))


def template(template_id: int, status: str, name: str = "Поставка") -> dict[str, Any]:
    return {
        "id": template_id,
        "name": name,
        "approval_status": status,
        "edition": 2,
        "submitted_at": "2027-01-14T09:00:00+05:00",
    }


async def queue(web: Web) -> list[dict[str, Any]]:
    response = await web.client.get("/api/v1/queue")
    assert response.status_code == 200, response.text
    return [i for i in response.json()["items"] if i["kind"] == "approve_contract_template"]


async def test_the_approver_gets_one_row_per_waiting_template(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    fb.state["contract_templates"] = [
        template(12, "on_approval"),
        template(13, "draft"),
        template(14, "approved"),
    ]
    assert (await web.login(["LAWYER"])).status_code == 200
    response = await web.client.get("/api/v1/queue")
    check(response, "/queue", "get")
    (row,) = await queue(web)
    assert row["title"] == "Шаблон договора ждёт утверждения · Поставка"
    assert (row["action_label"], row["action_key"], row["category"]) == (
        "Утвердить",
        "approve_template",
        "approve",
    )
    assert row["object"]["path"] == "/admin/templates?tab=contracts&template=12"
    assert row["subtitle"] == "ред. 2 · отправлен 14.01"


async def test_a_decided_template_leaves_the_queue(web: Web, fb: FeedBackends) -> None:
    fb.state["contract_templates"] = [template(12, "draft")]
    assert (await web.login(["LAWYER"])).status_code == 200
    assert await queue(web) == []


@pytest.mark.parametrize("roles", [["MANAGER"], ["DIRECTOR", "ADMIN"]])
async def test_nobody_else_is_notified(web: Web, fb: FeedBackends, roles: list[str]) -> None:
    fb.state["contract_templates"] = [template(12, "on_approval")]
    assert (await web.login(roles)).status_code == 200  # type: ignore[arg-type]
    assert await queue(web) == []
    assert fb.calls(fb.erp["contract_templates"]) == 0


@pytest.mark.parametrize("decision", ["approve", "return-to-draft"])
async def test_the_row_leaves_at_once_after_the_decision(
    web: Web, fb: FeedBackends, decision: str
) -> None:
    web.be.router.post(f"{ERP_URL}/api/v1/crm/document-templates/12/{decision}/").mock(
        return_value=httpx.Response(200, json=template(12, "draft"))
    )
    fb.state["contract_templates"] = [template(12, "on_approval")]
    assert (await web.login(["LAWYER"])).status_code == 200
    assert len(await queue(web)) == 1
    fb.state["contract_templates"] = [template(12, "draft")]
    response = await web.send("POST", f"/api/v1/document-templates/contracts/12/{decision}")
    assert response.status_code == 200, response.text
    assert await queue(web) == []

"""Actions that hand out another person's sign-in relay the administrator's fresh code to CRM and
turn its refusal into `STEP_UP_REQUIRED` (SEC-CRM-5)."""

from typing import Any

import httpx
import pytest

from tests.conftest import Web
from tests.consts import CRM_URL
from tests.test_admin_users import CrmUsers, crm  # noqa: F401

REFUSAL = httpx.Response(403, json={"code": "step_up_required", "message": "x", "details": {}})

ACTIONS: list[tuple[str, str, dict[str, str] | None]] = [
    ("temporary-password", "reset-password", None),
    ("invite", "invite", None),
    ("reset-password/email", "reset-password/email", None),
    ("second-factor/reset", "second-factor/reset", {"reason": "lost phone"}),
]


@pytest.mark.parametrize(("path", "crm_path", "body"), ACTIONS)
async def test_the_fresh_code_is_relayed_and_the_refusal_translated(
    web: Web,
    crm: CrmUsers,  # noqa: F811
    path: str,
    crm_path: str,
    body: dict[str, Any] | None,
) -> None:
    await web.login(["ADMIN"])
    if crm_path == "invite":  # the CRM double already answers invites
        route = crm.invite_route.mock(return_value=REFUSAL)
    else:
        route = web.be.router.post(f"{CRM_URL}/api/v1/users/11/{crm_path}")
        route.mock(return_value=REFUSAL)

    response = await web.client.post(
        f"/api/v1/admin/users/11/{path}",
        json=body,
        headers={"X-CSRF-Token": web.csrf, "X-Step-Up-Token": "fresh"},
    )

    assert response.status_code == 403, response.text
    assert response.json()["code"] == "STEP_UP_REQUIRED"
    assert route.calls.last.request.headers["X-Step-Up-Token"] == "fresh"

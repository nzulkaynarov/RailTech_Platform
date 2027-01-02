"""SRV-LIMITS-2: a backend's «too many requests» reaches the person as the reason and the wait, and
the reads a screen sends together are shared."""

from typing import Any

import httpx
import pytest

from tests.conftest import Web
from tests.eds_projects_support import (
    DEAL,
    ProjectsFake,
    card,
    contract_card,
    invoice_card,
)
from tests.feeds_support import FeedBackends, Moments
from tests.test_admin_users import CrmUsers
from tests.test_client_ip import _journal
from tests.test_queue_erp_work import receivable
from tests.test_setup import SetupCrm

PUT_OFF = httpx.Response(429, json={"detail": "throttled"}, headers={"Retry-After": "20"})
BASE = "/api/v1/eds/projects"


def _assert_put_off(response: httpx.Response, source: str) -> None:
    assert response.status_code == 429, response.text
    body = response.json()
    assert (body["code"], body["source"]) == ("TOO_MANY_REQUESTS", source)
    assert body["details"]["reason"] == "user_throttled"


async def test_the_card_of_a_page_says_the_wait_instead_of_unavailable(
    web: Web, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = ProjectsFake(web.be)
    fake.answer("GET", rf"projects/{DEAL}/", PUT_OFF)
    await web.login(["DIRECTOR"])

    response = await web.client.get(f"{BASE}/{fake.cards[DEAL]['number']}")

    _assert_put_off(response, "erp")
    assert response.headers["retry-after"] == "20"
    assert "20 с" in response.json()["message"]
    [record] = _journal(capsys, "backend_throttled")
    # the route template: neither the project nor the person
    assert record["endpoint"] == "/eds/projects/{ref}"
    assert (record["reason"], record["backend"]) == ("user_throttled", "erp")


async def test_a_session_refresh_put_off_says_the_wait(web: Web) -> None:
    ProjectsFake(web.be)
    await web.login(["DIRECTOR"])
    web.clock.advance(301)  # the ERP access is due for renewal
    web.be.erp_refresh_status = 429

    response = await web.client.get(f"{BASE}?limit=25&offset=0")

    _assert_put_off(response, "erp")
    assert int(response.headers["retry-after"]) > 0
    # the session stays: the person waits, they do not sign in again
    web.be.erp_refresh_status = 200
    assert (await web.client.get(f"{BASE}?limit=25&offset=0")).status_code == 200


async def test_a_queue_is_not_shortened_by_a_source_that_was_put_off(web: Web) -> None:
    fb = FeedBackends(web.be.router, Moments(web.clock))
    fb.erp["projects"].mock(return_value=PUT_OFF)
    await web.login(["MANAGER"])

    for path in ("queue", "menu-counters"):
        _assert_put_off(await web.client.get(f"/api/v1/{path}"), "erp")


async def test_the_second_receivables_tab_comes_with_the_first(web: Web) -> None:
    fb = FeedBackends(web.be.router, Moments(web.clock))
    tab = {"tab": "to_issue", "count": 1, "results": [receivable(150, "draft")]}
    fb.erp["receivables"].mock(
        return_value=httpx.Response(
            200,
            json={"tab": "proofs", "count": 0, "results": [], "counts": {}, "also": tab},
        )
    )
    await web.login(["ACCOUNTANT"])

    items = (await web.client.get("/api/v1/queue")).json()["items"]

    assert [i for i in items if "150" in i["title"]]
    assert fb.calls(fb.erp["receivables"]) == 1


async def test_links_come_with_the_card_and_a_write_reads_them_again(web: Web) -> None:
    fake = ProjectsFake(web.be)
    link = {
        "recipient_hint": "a***@client.example",
        "sent_at": "2026-11-24T09:00:00+05:00",
        "first_opened_at": None,
        "last_opened_at": None,
        "expires_at": "2026-12-30T23:59:59+05:00",
        "state": "active",
    }
    contract = {
        **contract_card(),
        "client_links": {"links": [link], "can_revoke": True, "new_link_possible": True},
    }
    invoice = {**invoice_card(), "client_links": None}  # no right to send
    fake.cards[DEAL] = card(contract=contract, invoices=[invoice])
    await web.login(["DIRECTOR"])
    page = f"{BASE}/{fake.cards[DEAL]['number']}"
    await web.client.get(page)
    read = len(fake.calls)

    found = await web.client.get(f"{page}/documents/contract/{contract['id']}/client-links")
    hidden = await web.client.get(f"{page}/documents/invoice/{invoice['id']}/client-links")

    assert found.status_code == 200, found.text
    assert found.json()["links"][0]["recipient_hint"] == "a***@client.example"
    assert hidden.json() == {"links": [], "can_revoke": False, "new_link_possible": False}
    assert len(fake.calls) == read

    fake.answer(
        "POST",
        rf"contracts/{contract['id']}/revoke-client-links/",
        httpx.Response(200, json={"links": [], "can_revoke": False, "new_link_possible": True}),
    )
    revoked = await web.send("POST", f"{page}/documents/contract/{contract['id']}/revoke-links")
    assert revoked.status_code == 200, revoked.text
    fake.cards[DEAL] = card(
        contract={**contract, "client_links": {"links": [], "can_revoke": False}}
    )

    after = await web.client.get(f"{page}/documents/contract/{contract['id']}/client-links")
    assert after.json()["links"] == []
    # a document that is not of this project is still not found
    other = await web.client.get(f"{page}/documents/invoice/999/client-links")
    assert other.status_code == 404


@pytest.fixture
def setup_crm(web: Web) -> SetupCrm:
    return SetupCrm(web.be, CrmUsers(web.be))


async def test_setup_status_is_shared_until_a_setup_action(web: Web, setup_crm: SetupCrm) -> None:
    done: dict[str, Any] = {"setup_required": False, "can_setup": False}
    setup_crm.erp_status = httpx.Response(200, json=done)
    await web.login(["ADMIN"])

    for _ in range(3):
        assert (await web.client.get("/api/v1/setup/checklist")).status_code == 200
    assert setup_crm.erp_setup_status.call_count == 1

    await web.send("POST", "/api/v1/setup/company", json={})
    await web.client.get("/api/v1/setup/checklist")
    assert setup_crm.erp_setup_status.call_count == 2


async def test_a_failed_or_unfinished_setup_status_is_asked_again(
    web: Web, setup_crm: SetupCrm
) -> None:
    setup_crm.erp_status = httpx.Response(503, json={})
    await web.login(["ADMIN"])

    first = await web.client.get("/api/v1/setup/checklist")
    assert first.json()["company_blocker"] == "erp_unavailable"
    setup_crm.erp_status = httpx.Response(200, json={"setup_required": True, "can_setup": True})
    for _ in range(2):
        body = (await web.client.get("/api/v1/setup/checklist")).json()
        assert body["company"]["required"] is True

    assert setup_crm.erp_setup_status.call_count == 3


async def test_a_company_without_requisites_is_asked_again(web: Web, setup_crm: SetupCrm) -> None:
    """The drop after a setup action reaches one worker only: «not yet» must not be kept at all."""
    setup_crm.erp_status = httpx.Response(
        200, json={"setup_required": False, "can_setup": False, "bank_details_ready": False}
    )
    await web.login(["ADMIN"])

    for _ in range(2):
        assert (await web.client.get("/api/v1/setup/checklist")).status_code == 200

    assert setup_crm.erp_setup_status.call_count == 2

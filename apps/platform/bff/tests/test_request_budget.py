"""SRV-LIMITS-2: how many ERP requests one opening of a main screen costs.

Every ERP request counts against the person's own limit, so a screen that asks the same list six
times is six requests closer to a refusal. The numbers only go down: a screen that needs one more
read takes it out of another or changes the ERP answer.
"""

from urllib.parse import urlsplit

import httpx
import pytest

from tests.conftest import Web
from tests.consts import ERP_URL
from tests.eds_projects_support import (
    DEAL,
    ProjectsFake,
    act_card,
    card,
    contract_card,
    invoice_card,
)
from tests.feeds_support import FeedBackends, Moments
from tests.roles import Role
from tests.test_erp_calc import CALC, deal, refs, sheet

#: The shell every screen opens with
SHELL = [
    "me",
    "menu-counters",
    "notifications?limit=50",
    "setup/checklist",
    "setup/state",
    "help/company-articles",
    "eds/imports/counts",
]
TASKS = [*SHELL, "queue", "queue/cards", "queue/waiting", "admin/company/fx-rate/notice"]
NUMBER = "ЗВ-2026-101"

#: Reads whose answer is the screen itself
MUST_ANSWER = {"menu-counters", "queue", "queue/cards", "queue/waiting", "notifications?limit=50"}

#: «Задачи»: ERP requests of one opening, by the role of the person
TASKS_BUDGET: dict[str, int] = {
    "ACCOUNTANT": 4,
    "ADMIN": 3,
    "DIRECTOR": 6,
    "ENGINEER": 5,
    "LAWYER": 4,
    "MANAGER": 4,
    "MANAGER_ALL": 6,
    "REGISTRAR": 3,
    "SUPPLY": 5,
}


def _asked(web: Web) -> list[str]:
    host = urlsplit(ERP_URL).hostname
    return [
        call.request.url.path
        for call in web.be.router.calls
        if call.request.url.host == host and "/auth/" not in call.request.url.path
    ]


def _answer_the_rest(web: Web) -> None:
    """Every ERP read a test did not set up: an empty list, with what ERP adds on request."""
    empty = {
        "count": 0,
        "results": [],
        "orphans": [],
        "overdue": [],
        "also": {"tab": "to_issue", "count": 0, "results": []},
        "contract": [],
        "payment": [],
        "claim": [],
        "mine_total": 0,
    }
    web.be.router.route(host=urlsplit(ERP_URL).hostname).mock(
        return_value=httpx.Response(200, json=empty)
    )


async def _open(web: Web, paths: list[str]) -> list[str]:
    web.be.router.calls.reset()
    for path in paths:
        response = await web.client.get(f"/api/v1/{path}")
        # the screen's own reads answer: a count of requests of a broken screen proves nothing
        if path in MUST_ANSWER:
            assert response.status_code == 200, (path, response.text)
    return _asked(web)


@pytest.mark.parametrize("role", sorted(TASKS_BUDGET))
async def test_tasks_screen(web: Web, role: Role) -> None:
    _answer_the_rest(web)  # ERP: registered first, so it answers every ERP read
    FeedBackends(web.be.router, Moments(web.clock))  # CRM and EDS of the same screen
    await web.login([role])
    web.clock.advance(100)

    asked = await _open(web, TASKS)

    assert len(asked) <= TASKS_BUDGET[role], sorted(asked)


async def test_project_card(web: Web) -> None:
    fake = ProjectsFake(web.be)
    links = {"links": [], "can_revoke": False, "new_link_possible": True}
    contract = {**contract_card(), "client_links": links}
    invoice = {**invoice_card(), "client_links": links}
    act = {**act_card(), "client_links": None}
    fake.cards[DEAL] = card(contract=contract, invoices=[invoice], act=act)
    _answer_the_rest(web)
    await web.login(["DIRECTOR"])
    ref = fake.cards[DEAL]["number"]
    documents = [("contract", contract["id"]), ("invoice", invoice["id"]), ("act", act["id"])]

    asked = await _open(
        web,
        [f"eds/projects/{ref}"]
        + [f"eds/projects/{ref}/documents/{k}/{i}/client-links" for k, i in documents],
    )

    # the number's lookup, the card and the client's logo; the links of the three documents come
    # with the card
    assert len(asked) <= 3, asked


@pytest.mark.parametrize("screen", ["calc", "request card"])
async def test_calc_screens(web: Web, screen: str) -> None:
    web.be.router.get(f"{CALC}/deals/").mock(return_value=httpx.Response(200, json=refs(deal())))
    web.be.router.get(url__regex=rf"^{CALC}/\d+/$").mock(
        return_value=httpx.Response(200, json=sheet())
    )
    _answer_the_rest(web)
    await web.login(["DIRECTOR"])

    asked = await _open(web, [f"erp/calc/{NUMBER}", f"erp/calc-request/{NUMBER}"])

    # one lookup of the number for both, the sheet and the request
    assert len(asked) <= 3, asked


async def test_projects_list(web: Web) -> None:
    ProjectsFake(web.be)
    _answer_the_rest(web)
    await web.login(["DIRECTOR"])

    asked = await _open(web, ["eds/projects?limit=25&offset=0"])

    assert len(asked) <= 2, asked


async def test_counterparty_card(web: Web) -> None:
    _answer_the_rest(web)
    await web.login(["ADMIN", "DIRECTOR", "SUPPLY"])
    supplier = "erp/catalog/suppliers/2"

    asked = await _open(
        web,
        [
            supplier,
            f"{supplier}/cabinet-access",
            f"{supplier}/cabinet-access/responsible-options",
            "people/counterparties/2",
            "people/counterparties/2/not-client",
        ],
    )

    assert 0 < len(asked) <= 5, sorted(asked)

"""OWN-COUNTERS-1: a number at a menu item is the number of rows of the view the item opens.

The walk takes every counter the menu can show, reads the view it names the way the screen does
(the same BFF list endpoint with the parameters of that address) and compares the two. The fake
backends answer by parameters, so a counter that asks another question than its screen gets another
number.
"""

from typing import Any
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest

from tests.conftest import ContractChecker, Web
from tests.consts import ERP_URL
from tests.eds_letters_support import row as letter_row
from tests.feeds_support import FeedBackends, Moments, deal, lead
from tests.test_erp_stock import order_row
from tests.test_queue_erp_work import receivable, task

#: counters whose rows no screen lists (own approval steps): the menu shows no number for them
NO_VIEW = {("eds", "drafts"), ("eds", "approvals"), ("dashboard", "projects")}
#: where the menu item with this number led before a counter named its view (the walk is then red
#: on the number, not only on the missing field)
ITEM_ADDRESS = {
    ("dashboard", "queue"): "/dashboard/queue",
    ("crm", "messages"): "/crm/leads",
    ("eds", "projects"): "/eds/projects",
    ("eds", "inbox"): "/eds/inbox",
    ("eds", "mail"): "/eds/mail",
    ("eds", "payments"): "/eds/payments",
    ("erp", "calc"): "/erp/requests",
    ("erp", "stock"): "/erp/catalog",
}
CATALOG_ROWS = 10
#: more letters than one page of the list holds
LETTERS = 73


@pytest.fixture
def fb(web: Web) -> FeedBackends:
    return FeedBackends(web.be.router, Moments(web.clock))


def _page(count: int) -> httpx.Response:
    return httpx.Response(200, json={"count": count, "results": []})


def _calc(request: httpx.Request) -> httpx.Response:
    params = request.url.params
    if not params.get("mine"):  # the register: «Мои» 5 of 9 open requests
        return _page(9)
    rows = [task(), task(105, number="ЗВ-2027-105")]
    return httpx.Response(200, json={"count": 5, "results": rows, "orphans": []})


def _projects(request: httpx.Request) -> httpx.Response:
    return _page(3 if request.url.params.get("mine") == "true" else 7)


def _work(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"contract": [], "payment": [], "claim": [], "mine_total": 3})


def _orders(request: httpx.Request) -> httpx.Response:
    rows = [order_row(overdue=True, days_overdue=4)]
    if not request.url.params.get("overdue"):
        rows += [order_row(id=32, number="ЗП-2026-032")]
    return httpx.Response(200, json={"results": rows})


def _mail(request: httpx.Request) -> httpx.Response:
    view = request.url.params.get("view", "new")
    tabs = ("new", "history", "mine", "in_work", "done", "spam", "all", "unread_new")
    counts = {key: int(key in ("new", "mine", "in_work")) for key in tabs}
    total = {"tasks": 2, "new": 1, "mine": 1}.get(view, 0)
    mailbox = {"configured": True}
    return httpx.Response(
        200, json={"items": [], "total": total, "mailbox": mailbox, "counts": counts}
    )


def _letters(request: httpx.Request) -> httpx.Response:
    params = request.url.params
    limit = int(params.get("limit", 50))
    start = int(params.get("cursor", 0))
    rows = [letter_row(number=f"ВХ-{n}/27") for n in range(start, min(start + limit, LETTERS))]
    return httpx.Response(
        200,
        json={
            "items": rows,
            "next_cursor": str(start + limit) if start + limit < LETTERS else None,
            "total": LETTERS,
        },
    )


def company(web: Web, fb: FeedBackends) -> None:
    fb.state["lead_view_counts"].update(waiting=6, unassigned=2, overdue=2, all=9)
    fb.state["inbox"]["mine"] = [lead(1, "А", unread=True)]
    fb.state["deals"]["results"] = [deal(5, "CLOSED_WON"), deal(9, "CONTRACT_SIGNED")]
    fb.state["overdue"] = {"results": [order_row(overdue=True, days_overdue=4)]}
    fb.state["receivables"] = {
        "proofs": [receivable(142, "proof_received")],
        "to_issue": [receivable(150, "draft"), receivable(151, "draft")],
    }
    fb.state["receivable_counts"] = {"to_issue": 2, "awaiting": 4, "proofs": 1, "overdue": 0}
    fb.erp["calc_tasks"].mock(side_effect=_calc)
    fb.erp["projects"].mock(side_effect=_work)
    web.be.router.get(f"{ERP_URL}/api/v1/crm/projects/").mock(side_effect=_projects)
    fb.crm["mail"].mock(side_effect=_mail)
    fb.eds["letters"].mock(side_effect=_letters)
    web.be.router.get(f"{ERP_URL}/api/v1/stock/orders/").mock(side_effect=_orders)


async def rows_of(web: Web, address: str) -> int:
    """Rows of the view at this Platform address, read as its screen reads them."""
    parts = urlsplit(address)
    query = dict(parse_qsl(parts.query))

    async def get(path: str, **params: Any) -> dict[str, Any]:
        response = await web.client.get(f"/api/v1{path}", params=params)
        assert response.status_code == 200, f"{path} {params}: {response.text}"
        body: dict[str, Any] = response.json()
        return body

    match parts.path:
        case "/dashboard/queue":
            return len((await get("/queue"))["items"])
        case "/crm/leads":
            return int((await get("/crm/leads/view-counts"))[query.get("view", "waiting")])
        case "/eds/inbox":
            page = await get("/eds/letters", status="awaiting_resolution")
            shown = len(page["items"])
            while page["next_cursor"]:
                page = await get(
                    "/eds/letters", status="awaiting_resolution", cursor=page["next_cursor"]
                )
                shown += len(page["items"])
            return shown
        case "/eds/projects":
            mine = {"mine": "true"} if query.get("scope") == "mine" else {}
            return int((await get("/eds/projects", **mine))["total"])
        case "/eds/payments":
            return int((await get("/eds/payments", tab=query.get("show", "awaiting")))["count"])
        case "/eds/mail":
            return int((await get("/inbound-mail", view=query.get("tab", "new")))["total"])
        case "/erp/requests":
            mine = {"mine": "true"} if query.get("mine") == "1" else {}
            return int((await get("/erp/calc/requests", state="open", **mine))["total"])
        case "/erp/stock":
            overdue = {"overdue": "true"} if query.get("overdue") == "1" else {}
            return len((await get("/erp/stock/orders", **overdue))["items"])
        case "/erp/catalog":
            return CATALOG_ROWS
    raise AssertionError(f"no screen reader for {address}")


@pytest.mark.parametrize("role", ["DIRECTOR", "MANAGER", "ACCOUNTANT", "SUPPLY", "REGISTRAR"])
async def test_every_menu_number_equals_the_rows_of_the_view_it_opens(
    web: Web, fb: FeedBackends, check: ContractChecker, role: str
) -> None:
    company(web, fb)
    await web.login([role])

    response = await web.client.get("/api/v1/menu-counters")

    check(response, "/menu-counters", "get")
    wrong: list[str] = []
    shown = 0
    for counter in response.json()["items"]:
        key = (counter["module"], counter["section"])
        if key in NO_VIEW or counter["count"] == 0:
            assert key not in NO_VIEW or "view" not in counter
            continue
        address = counter.get("view") or ITEM_ADDRESS[key]
        rows = await rows_of(web, address)
        shown += 1
        if rows != counter["count"] or "view" not in counter:
            wrong.append(f"{key} shows {counter['count']}, {address} has {rows} rows")
    assert shown, "the walk saw no number at all"
    assert not wrong, "; ".join(wrong)


async def test_mail_number_is_absent_while_receiving_is_off(web: Web, fb: FeedBackends) -> None:
    company(web, fb)
    off = {
        "items": [],
        "total": 40,
        "mailbox": {"configured": False},
        "counts": {"new": 40, "mine": 3},
    }
    fb.crm["mail"].mock(side_effect=None, return_value=httpx.Response(200, json=off))
    await web.login(["REGISTRAR"])

    response = await web.client.get("/api/v1/menu-counters")

    mail = [c for c in response.json()["items"] if c["section"] == "mail"]
    assert [c["count"] for c in mail] == [0], mail

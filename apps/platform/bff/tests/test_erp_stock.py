"""Склад и закупки (D2-2, контракт 0.27.0, теги `stock` и `calc`): `/erp/stock*` и
`/erp/calc/{номер}/…reserve|price-requests` поверх ERP `/api/v1/stock/*`.

ERP — на respx; ответы BFF сверяются со схемами platform-bff.yaml. Остаток, резерв, переходы
статусов, приёмку и отгрузку решает ERP: здесь проверяются доступ к разделам каталога (403 до ERP),
оркестрация (заявка и заказ ищутся по бизнес-номеру, резерв строки — два вызова ERP), вырезание цен
поставщиков, перевод ошибок ERP, вид очереди `supplier_overdue` и уведомление.
"""

import json
from typing import Any
from urllib.parse import quote

import httpx
import pytest
import respx

from app.schemas_erp_stock import to_order
from tests.backends import Backends
from tests.conftest import ContractChecker, Web
from tests.consts import ERP_URL
from tests.feeds_support import FeedBackends, Moments, notification
from tests.test_erp_calc import CALC, ENCODED, NUMBER, deal, line, refs, sheet

API = f"{ERP_URL}/api/v1"
STOCK = f"{API}/stock"
ORDER = "ЗП-2026-031"
ORDER_ENCODED = "%D0%97%D0%9F-2026-031"


def ref(**extra: Any) -> dict[str, Any]:
    return {"id": 104, "number": NUMBER, "client_name": "ООО Пример Логистик", **extra}


def order_row(**extra: Any) -> dict[str, Any]:
    return {
        "id": 31,
        "number": ORDER,
        "status": "confirmed",
        "supplier": {"id": 5, "name": "ООО Вымышленный Поставщик"},
        "expected_date": "2026-11-20",
        "overdue": False,
        "days_overdue": None,
        "currency": "UZS",
        "lines_count": 1,
        "quantity": 10,
        "received_quantity": 4,
        "receipt_state": "partial",
        "total": "900000.00",
        "projects": [ref()],
        "created_at": "2026-10-20T09:00:00+00:00",
        "created_by_name": "Демо Снабженцев",
        "actions": {
            "edit": False,
            "send": False,
            "confirm": False,
            "receive": True,
            "cancel": False,
        },
        **extra,
    }


def order_detail(**extra: Any) -> dict[str, Any]:
    return {
        **order_row(),
        "supplier": {"id": 5, "name": "ООО Вымышленный Поставщик", "email": "sales@vendor.example"},
        "note": "",
        "sent_at": "2026-10-21T09:00:00+00:00",
        "sent_to": "sales@vendor.example",
        "mail": {"state": "sent", "reason": None},
        "confirmed_at": "2026-10-22T09:00:00+00:00",
        "received_at": None,
        "cancelled_at": None,
        "cancel_reason": None,
        "lines": [
            {
                "id": 77,
                "position": 1,
                "product_id": 3,
                "name": "Насос центробежный Н65 1/11",
                "article": "НЦ-Н65-11",
                "unit": "шт.",
                "quantity": 10,
                "received_quantity": 4,
                "unit_price": "90000.00",
                "line_total": "900000.00",
                "deal": ref(),
                "quote_item_id": 7,
                "needs_partner_name": True,
            }
        ],
        "receipts": [
            {
                "id": 9,
                "received_at": "2026-10-25T09:00:00+00:00",
                "received_by_name": "Демо Снабженцев",
                "supplier_doc": "НП-77",
                "note": None,
                "lines": [
                    {
                        "order_line_id": 77,
                        "name": "Насос центробежный Н65 1/11",
                        "quantity": 4,
                        "cell": "B-02",
                    }
                ],
            }
        ],
        "log": [
            {
                "kind": "created",
                "at": "2026-10-20T09:00:00+00:00",
                "by_name": "Демо Снабженцев",
                "detail": None,
            }
        ],
        "rights": {"manage": True, "ship": True, "prices": True},
        **extra,
    }


def stock_row(**extra: Any) -> dict[str, Any]:
    return {
        "product_id": 3,
        "name": "Насос центробежный Н65 1/11",
        "article": "НЦ-Н65-11",
        "unit": "шт.",
        "on_hand": 5,
        "reserved": 2,
        "free": 3,
        "incoming": 6,
        "next_expected": "2026-11-20",
        "cells": [{"cell": "B-04-1", "on_hand": 5}],
        **extra,
    }


def reservation(**extra: Any) -> dict[str, Any]:
    return {
        "id": 41,
        "product_id": 3,
        "product_name": "Насос центробежный Н65 1/11",
        "deal": ref(),
        "quote_item_id": 7,
        "quantity": 2,
        "shipped_quantity": 0,
        "remaining": 2,
        "status": "active",
        "created_at": "2026-10-26T09:00:00+00:00",
        "created_by_name": "Демо Снабженцев",
        **extra,
    }


@pytest.fixture
def erp(be: Backends) -> respx.MockRouter:
    """ERP: заявка найдена в лёгком справочнике, заказ — отбором по номеру."""
    be.router.get(f"{CALC}/deals/").mock(return_value=httpx.Response(200, json=refs(deal())))
    be.router.get(f"{STOCK}/orders/").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [order_row()],
                "rights": {"manage": True, "ship": True, "prices": True},
            },
        )
    )
    return be.router


def stock_calls(router: respx.MockRouter) -> list[Any]:
    return [
        c
        for c in router.calls
        if c.request.url.host == "erp.test" and "/api/v1/stock" in c.request.url.path
    ]


async def call(web: Web, method: str, path: str, body: Any = None) -> httpx.Response:
    return await web.client.request(
        method, f"/api/v1{path}", json=body, headers={"X-CSRF-Token": web.csrf}
    )


# --- доступ: 403 до ERP ------------------------------------------------------------------------

ACTIONS: list[tuple[str, str, Any]] = [
    ("POST", "/erp/stock/adjustments", {"product_id": "3", "quantity": 1}),
    ("DELETE", "/erp/stock/reservations/41", None),
    ("PUT", f"/erp/calc/{NUMBER}/lines/7/reserve", {"quantity": 1}),
    ("DELETE", f"/erp/calc/{NUMBER}/lines/7/reserve", None),
    ("POST", f"/erp/calc/{NUMBER}/price-requests", {"supplier_id": "5", "line_ids": ["7"]}),
    ("POST", f"/erp/calc/{NUMBER}/price-requests/preview", {"supplier_id": "5", "line_ids": ["7"]}),
    ("POST", "/erp/price-requests/3/answer", {}),
    (
        "POST",
        "/erp/price-requests/3/answer-on-behalf",
        {
            "lines": [{"id": "1", "no_offer": True}],
            **{"channel": "phone", "from_name": "А", "occurred_on": "2026-11-29"},
        },
    ),
    ("POST", "/erp/price-requests/3/partner-links/revoke", None),
    ("POST", f"/erp/stock/orders/{ORDER}/partner-links/revoke", None),
    (
        "POST",
        "/erp/stock/orders",
        {"supplier_id": "5", "lines": [{"product_id": "3", "quantity": 1}]},
    ),
    ("POST", "/erp/stock/orders/from-request", {"request": NUMBER, "supplier_id": "5"}),
    ("PATCH", f"/erp/stock/orders/{ORDER}", {"note": "x"}),
    ("POST", f"/erp/stock/orders/{ORDER}/send", {}),
    ("POST", f"/erp/stock/orders/{ORDER}/confirm", {}),
    (
        "POST",
        f"/erp/stock/orders/{ORDER}/ship",
        {
            "supplier_doc": "TN-1",
            "source": "phone",
            "person": "Петров П.",
            "occurred_on": "2026-11-29",
        },
    ),
    ("POST", f"/erp/stock/orders/{ORDER}/cancel", {"reason": "x"}),
    (
        "POST",
        f"/erp/stock/orders/{ORDER}/expected-date",
        {"expected_date": "2027-01-20", "reason": "x"},
    ),
    (
        "POST",
        f"/erp/stock/orders/{ORDER}/receipts",
        {"lines": [{"order_line_id": "77", "quantity": 1}]},
    ),
    (
        "POST",
        "/erp/stock/shipments",
        {"request": NUMBER, "lines": [{"reservation_id": "41", "quantity": 1}]},
    ),
    ("GET", "/erp/stock/overdue", None),
]
READS = [
    "/erp/stock/balances",
    "/erp/stock/balances/3",
    "/erp/stock/reservations",
    "/erp/stock/suppliers",
    "/erp/stock/orders",
    f"/erp/stock/orders/{ORDER}",
    "/erp/stock/receipts",
    "/erp/stock/shipments",
]


@pytest.mark.parametrize("role", ["ADMIN"])
async def test_without_the_stock_section_everything_is_403_and_erp_is_untouched(
    web: Web, erp: respx.MockRouter, role: str
) -> None:
    await web.login([role])
    for path in READS:
        assert (await web.client.get(f"/api/v1{path}")).status_code == 403, path
    for method, path, body in ACTIONS:
        assert (await call(web, method, path, body)).status_code == 403, (method, path)
    assert stock_calls(erp) == []


@pytest.mark.parametrize("role", ["MANAGER", "ACCOUNTANT"])
async def test_read_only_roles_read_the_warehouse_but_cannot_act(
    web: Web, erp: respx.MockRouter, role: str
) -> None:
    """`erp.stock: read` (менеджер, бухгалтер) — чтение; любое действие — 403 до ERP."""
    await web.login([role])
    erp.get(f"{STOCK}/balances/").mock(
        return_value=httpx.Response(
            200, json={"results": [stock_row()], "rights": {"manage": False, "ship": False}}
        )
    )
    assert (await web.client.get("/api/v1/erp/stock/balances")).status_code == 200
    before = len(stock_calls(erp))
    for method, path, body in ACTIONS:
        assert (await call(web, method, path, body)).status_code == 403, (method, path)
    assert len(stock_calls(erp)) == before, "ни одного вызова ERP по действию"


# --- чтение ------------------------------------------------------------------------------------


async def test_balances_and_product(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    erp.get(f"{STOCK}/balances/").mock(
        return_value=httpx.Response(
            200, json={"results": [stock_row()], "rights": {"manage": True, "ship": True}}
        )
    )
    erp.get(f"{STOCK}/balances/3/").mock(
        return_value=httpx.Response(
            200,
            json={
                **stock_row(),
                "reservations": [reservation()],
                "incoming_orders": [
                    {
                        "order_id": 31,
                        "number": ORDER,
                        "status": "confirmed",
                        "supplier_name": "ООО Вымышленный Поставщик",
                        "expected_date": "2026-11-20",
                        "quantity_left": 6,
                    }
                ],
                "movements": [
                    {
                        "kind": "receipt",
                        "quantity": 4,
                        "cell": "B-02",
                        "at": "2026-10-25T09:00:00+00:00",
                        "by_name": "Демо",
                        "note": ORDER,
                    }
                ],
                "rights": {"manage": True, "ship": True},
            },
        )
    )

    listing = await web.client.get(
        "/api/v1/erp/stock/balances", params={"q": "насос", "only": "reserved"}
    )
    assert listing.status_code == 200, listing.json()
    check(listing, "/erp/stock/balances", "get")
    (row,) = listing.json()["items"]
    assert (row["product_id"], row["on_hand"], row["reserved"], row["free"], row["incoming"]) == (
        "3",
        5,
        2,
        3,
        6,
    )
    assert dict(erp.calls.last.request.url.params) == {"q": "насос", "only": "reserved"}

    detail = await web.client.get("/api/v1/erp/stock/balances/3")
    check(detail, "/erp/stock/balances/{product_id}", "get")
    body = detail.json()
    assert body["reservations"][0]["request"] == {
        "number": NUMBER,
        "client": "ООО Пример Логистик",
        "path": f"/erp/calc/{ENCODED}",
    }
    assert body["incoming_orders"][0]["path"] == f"/erp/stock/{ORDER_ENCODED}"
    assert body["movements"][0]["by"] == {"id": "", "name": "Демо", "initials": "Д"}


async def test_a_project_reservation_links_to_the_project_in_eds(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    erp.get(f"{STOCK}/reservations/").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    reservation(deal=ref(number="PRJ-2026-104", stage_code="CONTRACT_SIGNED"))
                ]
            },
        )
    )
    response = await web.client.get("/api/v1/erp/stock/reservations")
    check(response, "/erp/stock/reservations", "get")
    assert response.json()["items"][0]["request"]["path"] == "/eds/projects/PRJ-2026-104"


async def test_request_kind_comes_from_the_stage_not_from_the_number_prefix(
    web: Web, erp: respx.MockRouter
) -> None:
    """СЦ-5: номер непрозрачен. «ПР-…» без стадии проекта — всё равно заявка, «RQ-…» на стадии
    проекта — проект."""
    await web.login(["SUPPLY"])
    erp.get(f"{STOCK}/reservations/").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    reservation(deal=ref(number="ПР-2026-104")),
                    reservation(deal=ref(number="RQ-2026-105", stage_code="CONTRACT_SIGNED")),
                ]
            },
        )
    )
    paths = [
        i["request"]["path"]
        for i in (await web.client.get("/api/v1/erp/stock/reservations")).json()["items"]
    ]
    assert paths == [
        "/erp/calc/%D0%9F%D0%A0-2026-104",
        "/eds/projects/RQ-2026-105",
    ]


async def test_reservations_of_a_request_are_found_by_its_number(
    web: Web, erp: respx.MockRouter
) -> None:
    await web.login(["SUPPLY"])
    route = erp.get(f"{STOCK}/reservations/").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    response = await web.client.get("/api/v1/erp/stock/reservations", params={"request": NUMBER})
    assert response.status_code == 200
    assert dict(route.calls.last.request.url.params) == {"deal_id": "104"}


# --- резерв строки: оркестрация ----------------------------------------------------------------


async def test_reserve_posts_to_stock_then_returns_the_fresh_sheet(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    reserve = erp.post(f"{STOCK}/reservations/").mock(
        return_value=httpx.Response(201, json=reservation())
    )
    fresh = sheet(
        lines=[line(stock={"on_hand": 5, "free": 3, "cell": "B-04-1", "reserved": 2}, kind="goods")]
    )
    fresh["rights"] = {**fresh["rights"], "stock": True}
    read = erp.get(f"{CALC}/104/").mock(return_value=httpx.Response(200, json=fresh))

    response = await call(web, "PUT", f"/erp/calc/{ENCODED}/lines/7/reserve", {"quantity": 2})

    assert response.status_code == 200, response.json()
    check(response, "/erp/calc/{number}/lines/{line_id}/reserve", "put")
    assert json.loads(reserve.calls.last.request.content) == {
        "deal_id": 104,
        "quote_item_id": 7,
        "quantity": 2,
    }
    assert read.called
    goods = response.json()["lines"][0]
    assert goods["stock"] == {"on_hand": 5, "free": 3, "cell": "B-04-1", "reserved": 2}
    assert response.json()["rights"]["stock"] is True


async def test_release_finds_the_reservation_of_the_line_among_the_requests(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    listing = erp.get(f"{STOCK}/reservations/").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    reservation(id=40, quote_item_id=6),
                    reservation(id=41, quote_item_id=7),
                ]
            },
        )
    )
    release = erp.delete(f"{STOCK}/reservations/41/").mock(
        return_value=httpx.Response(200, json=reservation(status="released"))
    )
    erp.get(f"{CALC}/104/").mock(return_value=httpx.Response(200, json=sheet()))

    response = await call(web, "DELETE", f"/erp/calc/{ENCODED}/lines/7/reserve")

    assert response.status_code == 200, response.json()
    check(response, "/erp/calc/{number}/lines/{line_id}/reserve", "delete")
    assert dict(listing.calls.last.request.url.params) == {"deal_id": "104"}
    assert release.called
    missing = await call(web, "DELETE", f"/erp/calc/{ENCODED}/lines/99/reserve")
    assert missing.status_code == 404
    assert missing.json()["details"]["reason"] == "reservation_not_found"


async def test_reserve_refusals_are_translated(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    route = erp.post(f"{STOCK}/reservations/")
    route.mock(return_value=httpx.Response(409, json={"detail": "NOT_ENOUGH_STOCK", "free": 1}))
    response = await call(web, "PUT", f"/erp/calc/{ENCODED}/lines/7/reserve", {"quantity": 5})
    assert response.status_code == 409
    check(response, "/erp/calc/{number}/lines/{line_id}/reserve", "put")
    body = response.json()
    assert body["code"] == "CONFLICT"
    assert body["source"] == "erp"
    assert body["details"]["reason"] == "not_enough_stock"
    assert body["details"]["free"] == 1

    route.mock(return_value=httpx.Response(400, json={"detail": "QUANTITY_OUT_OF_RANGE", "max": 2}))
    over = await call(web, "PUT", f"/erp/calc/{ENCODED}/lines/7/reserve", {"quantity": 5})
    assert over.status_code == 422
    assert over.json()["details"]["max"] == 2

    route.mock(return_value=httpx.Response(403, json={"detail": "ROLE_NOT_PERMITTED"}))
    refused = await call(web, "PUT", f"/erp/calc/{ENCODED}/lines/7/reserve", {"quantity": 1})
    assert refused.status_code == 403
    assert refused.json()["details"]["reason"] == "role_not_permitted"

    route.mock(side_effect=httpx.ConnectError("down"))
    down = await call(web, "PUT", f"/erp/calc/{ENCODED}/lines/7/reserve", {"quantity": 1})
    assert down.status_code == 503


# --- запрос цены -------------------------------------------------------------------------------


def price_request(**extra: Any) -> dict[str, Any]:
    return {
        "id": 3,
        "supplier": {"id": 5, "name": "ООО Вымышленный Поставщик"},
        "deal_id": 104,
        "deal_number": NUMBER,
        "requested_at": "2026-10-28T09:00:00+00:00",
        "requested_by_name": "Демо Снабженцев",
        "to_email": "sales@vendor.example",
        "subject": f"Запрос цены и срока поставки — {NUMBER}",
        "note": "Нужны сертификаты",
        "status": "sent",
        "error": None,
        "answered_at": None,
        "answered_by_name": None,
        "answer_note": None,
        "answer_currency": None,
        "answer_source": None,
        "lines": [
            {
                "id": 31,
                "quote_item_id": 7,
                "name": "Насос центробежный Н65 1/11",
                "article": "НЦ-Н65-11",
                "quantity": 2,
                "unit": "шт.",
                "answer_price": None,
                "answer_lead_days": None,
                "answer_availability": None,
                "answer_analogue": None,
                "answer_no_offer": False,
            }
        ],
        **extra,
    }


async def test_price_request_goes_through_erp_and_is_listed(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    create = erp.post(f"{STOCK}/price-requests/").mock(
        return_value=httpx.Response(201, json=price_request())
    )
    journal = erp.get(f"{STOCK}/price-requests/").mock(
        return_value=httpx.Response(200, json={"results": [price_request()]})
    )

    created = await call(
        web,
        "POST",
        f"/erp/calc/{ENCODED}/price-requests",
        {"supplier_id": "5", "line_ids": ["7"], "note": "Нужны сертификаты"},
    )
    assert created.status_code == 200, created.json()
    check(created, "/erp/calc/{number}/price-requests", "post")
    assert json.loads(create.calls.last.request.content) == {
        "deal_id": 104,
        "supplier_id": 5,
        "line_ids": [7],
        "note": "Нужны сертификаты",
    }
    assert created.json()["lines"][0]["line_id"] == "7"
    assert created.json()["request"] == NUMBER

    listed = await web.client.get(f"/api/v1/erp/calc/{ENCODED}/price-requests")
    check(listed, "/erp/calc/{number}/price-requests", "get")
    assert dict(journal.calls.last.request.url.params) == {"deal_id": "104"}
    assert listed.json()["items"][0]["status"] == "sent"


async def test_price_request_preview_and_confirmed_partner_names(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    """В-2: предпросмотр — что увидит партнёр; названия сотрудника уходят в ERP."""
    await web.login(["SUPPLY"])
    preview = erp.post(f"{STOCK}/price-requests/preview/").mock(
        return_value=httpx.Response(
            200,
            json={
                "subject": "Запрос цены и срока поставки — Насос",
                "supplier": {"id": 5, "name": "ООО Вымышленный Поставщик"},
                "to_email": "sales@vendor.example",
                "note": "Срочно",
                "ready": False,
                "lines": [
                    {
                        "quote_item_id": 7,
                        "name": None,
                        "article": "",
                        "source": "missing",
                        "client_name": "Насос для объекта Чиланзар",
                        "quantity": 2,
                        "unit": "шт.",
                    }
                ],
            },
        )
    )
    body = {
        "supplier_id": "5",
        "line_ids": ["7"],
        "note": "Срочно",
        "partner_names": [{"line_id": "7", "name": "Насос Н65", "article": "Н-65"}],
    }
    response = await call(web, "POST", f"/erp/calc/{ENCODED}/price-requests/preview", body)
    assert response.status_code == 200, response.json()
    check(response, "/erp/calc/{number}/price-requests/preview", "post")
    assert json.loads(preview.calls.last.request.content)["partner_names"] == [
        {"line_id": 7, "name": "Насос Н65", "article": "Н-65"}
    ]
    assert response.json()["lines"][0]["source"] == "missing"
    assert response.json()["ready"] is False
    erp.post(f"{STOCK}/price-requests/").mock(
        return_value=httpx.Response(409, json={"detail": "PARTNER_NAME_REQUIRED"})
    )
    refused = await call(
        web, "POST", f"/erp/calc/{ENCODED}/price-requests", {"supplier_id": "5", "line_ids": ["7"]}
    )
    assert refused.status_code == 409


async def test_price_request_refusals(web: Web, erp: respx.MockRouter) -> None:
    await web.login(["SUPPLY"])
    route = erp.post(f"{STOCK}/price-requests/")
    route.mock(return_value=httpx.Response(409, json={"detail": "SUPPLIER_EMAIL_REQUIRED"}))
    no_mail = await call(
        web, "POST", f"/erp/calc/{ENCODED}/price-requests", {"supplier_id": "5", "line_ids": ["7"]}
    )
    assert no_mail.status_code == 409
    assert no_mail.json()["details"]["reason"] == "supplier_email_required"
    route.mock(return_value=httpx.Response(403, json={"detail": "ROLE_NOT_PERMITTED"}))
    assert (
        await call(
            web,
            "POST",
            f"/erp/calc/{ENCODED}/price-requests",
            {"supplier_id": "5", "line_ids": ["7"]},
        )
    ).status_code == 403
    bad = await call(
        web, "POST", f"/erp/calc/{ENCODED}/price-requests", {"supplier_id": "5", "line_ids": ["x"]}
    )
    assert bad.status_code == 422
    nothing = await call(
        web, "POST", f"/erp/calc/{ENCODED}/price-requests", {"supplier_id": "5", "line_ids": []}
    )
    assert nothing.status_code == 422


async def test_answer_is_forwarded(web: Web, erp: respx.MockRouter, check: ContractChecker) -> None:
    await web.login(["SUPPLY"])
    route = erp.post(f"{STOCK}/price-requests/3/answer/").mock(
        return_value=httpx.Response(
            200, json=price_request(answered_at="2026-10-28T10:00:00+00:00", answer_note="90 млн")
        )
    )
    response = await call(web, "POST", "/erp/price-requests/3/answer", {"note": "90 млн"})
    assert response.status_code == 200
    check(response, "/erp/price-requests/{request_id}/answer", "post")
    assert json.loads(route.calls.last.request.content) == {"note": "90 млн"}


ANSWER_SOURCE = {"channel": "phone", "from_name": "Иванов И.", "occurred_on": "2026-11-29"}


async def test_answer_on_behalf_is_forwarded_with_the_source(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    answered = price_request(
        answered_at="2026-11-29T10:00:00+00:00",
        answer_currency="USD",
        answer_source={**ANSWER_SOURCE, "recorded_by": None, "recorded_by_name": "Демо Снабженцев"},
    )
    answered["lines"][0].update(
        answer_price="12.50", answer_availability="to_order", answer_lead_days=14
    )
    route = erp.post(f"{STOCK}/price-requests/3/answer-on-behalf/").mock(
        return_value=httpx.Response(200, json=answered)
    )
    body = {
        "lines": [
            {"id": "31", "unit_price": "12.50", "lead_days": 14, "availability": "to_order"},
            {"id": "32", "no_offer": True},
            {"id": "33", "unit_price": "9.00", "analogue": "Болт А-9"},
        ],
        "currency": "USD",
        "valid_until": "2026-12-31",
        **ANSWER_SOURCE,
    }

    response = await call(web, "POST", "/erp/price-requests/3/answer-on-behalf", body)

    assert response.status_code == 200, response.json()
    check(response, "/erp/price-requests/{request_id}/answer-on-behalf", "post")
    sent = json.loads(route.calls.last.request.content)
    assert sent["lines"][0] == {
        "id": 31,
        "no_offer": False,
        "unit_price": "12.50",
        "lead_days": 14,
        "availability": "to_order",
    }
    assert sent["lines"][1] == {"id": 32, "no_offer": True}
    assert sent["lines"][2]["analogue"] == "Болт А-9"
    assert (sent["channel"], sent["from_name"], sent["occurred_on"]) == (
        "phone",
        "Иванов И.",
        "2026-11-29",
    )
    assert (sent["currency"], sent["valid_until"]) == ("USD", "2026-12-31")
    shown = response.json()
    assert shown["answer_source"]["from_name"] == "Иванов И."
    assert shown["lines"][0]["answer_price"] == "12.50"


@pytest.mark.parametrize(
    "patch",
    [
        {"lines": []},
        {"channel": "pigeon"},
        {"from_name": ""},
        {"occurred_on": "вчера"},
        {"currency": "usd"},
        {"lines": [{"id": "x", "no_offer": True}]},
        {"lines": [{"id": "31", "unit_price": "1.234"}]},
    ],
)
async def test_answer_on_behalf_refuses_a_bad_body(
    web: Web, erp: respx.MockRouter, patch: dict[str, Any]
) -> None:
    await web.login(["SUPPLY"])
    route = erp.post(f"{STOCK}/price-requests/3/answer-on-behalf/")
    body = {"lines": [{"id": "31", "no_offer": True}], **ANSWER_SOURCE, **patch}
    response = await call(web, "POST", "/erp/price-requests/3/answer-on-behalf", body)
    assert response.status_code == 422
    assert not route.called


async def test_answer_on_behalf_conflict_and_forbidden_prices_come_from_erp(
    web: Web, erp: respx.MockRouter
) -> None:
    await web.login(["SUPPLY"])
    body = {"lines": [{"id": "31", "unit_price": "1.00"}], "currency": "USD", **ANSWER_SOURCE}
    erp.post(f"{STOCK}/price-requests/3/answer-on-behalf/").mock(
        return_value=httpx.Response(409, json={"detail": "ALREADY_ANSWERED"})
    )
    conflict = await call(web, "POST", "/erp/price-requests/3/answer-on-behalf", body)
    assert conflict.status_code == 409
    assert conflict.json()["details"]["reason"] == "already_answered"
    erp.post(f"{STOCK}/price-requests/3/answer-on-behalf/").mock(
        return_value=httpx.Response(403, json={"detail": "PRICES_FORBIDDEN"})
    )
    forbidden = await call(web, "POST", "/erp/price-requests/3/answer-on-behalf", body)
    assert forbidden.status_code == 403


# --- ссылки партнёра на запрос цены и заказ (ДК-5) -----------------------------------------------


def partner_links(**extra: Any) -> dict[str, Any]:
    return {
        "links": [
            {
                "id": 9,
                "recipient_hint": "d***@vendor.example",
                "sent_at": "2026-11-24T09:00:00+00:00",
                "first_opened_at": None,
                "last_opened_at": None,
                "expires_at": "2026-12-24T09:00:00+00:00",
                "state": "active",
            }
        ],
        "can_revoke": True,
        "new_link_possible": True,
        **extra,
    }


async def test_partner_links_of_an_order_are_listed_and_revoked_by_number(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    listed = erp.get(f"{STOCK}/orders/31/partner-links/").mock(
        return_value=httpx.Response(200, json=partner_links())
    )
    revoked = erp.post(f"{STOCK}/orders/31/revoke-partner-links/").mock(
        return_value=httpx.Response(
            200,
            json=partner_links(
                can_revoke=False, links=[{**partner_links()["links"][0], "state": "revoked"}]
            ),
        )
    )
    got = await web.client.get(f"/api/v1/erp/stock/orders/{ORDER_ENCODED}/partner-links")
    assert got.status_code == 200, got.json()
    check(got, "/erp/stock/orders/{order_number}/partner-links", "get")
    assert got.json()["links"][0]["recipient_hint"] == "d***@vendor.example"
    assert "id" not in got.json()["links"][0], "id ссылки наружу не уходит"
    assert listed.called
    done = await call(web, "POST", f"/erp/stock/orders/{ORDER_ENCODED}/partner-links/revoke")
    assert done.status_code == 200
    check(done, "/erp/stock/orders/{order_number}/partner-links/revoke", "post")
    assert done.json()["can_revoke"] is False
    assert done.json()["links"][0]["state"] == "revoked"
    assert revoked.called


async def test_price_requests_of_an_order_are_listed_by_the_order_not_the_deal(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    """Запрос из черновика без сделки виден на экране заказа: ERP спрашивают по заказу."""
    await web.login(["SUPPLY"])
    journal = erp.get(f"{STOCK}/price-requests/").mock(
        return_value=httpx.Response(200, json={"results": [price_request()]})
    )
    got = await web.client.get(f"/api/v1/erp/stock/orders/{ORDER_ENCODED}/price-requests")
    assert got.status_code == 200, got.json()
    check(got, "/erp/stock/orders/{order_number}/price-requests", "get")
    assert dict(journal.calls.last.request.url.params) == {"supplier_order_id": "31"}
    assert len(got.json()["items"]) == 1


async def test_partner_links_of_a_price_request(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    erp.get(f"{STOCK}/price-requests/3/partner-links/").mock(
        return_value=httpx.Response(200, json=partner_links())
    )
    route = erp.post(f"{STOCK}/price-requests/3/revoke-partner-links/").mock(
        return_value=httpx.Response(200, json=partner_links(can_revoke=False, links=[]))
    )
    got = await web.client.get("/api/v1/erp/price-requests/3/partner-links")
    assert got.status_code == 200
    check(got, "/erp/price-requests/{request_id}/partner-links", "get")
    done = await call(web, "POST", "/erp/price-requests/3/partner-links/revoke")
    assert done.status_code == 200
    assert route.called
    check(done, "/erp/price-requests/{request_id}/partner-links/revoke", "post")


async def test_partner_links_without_the_supply_right_are_hidden_not_failed(
    web: Web, erp: respx.MockRouter
) -> None:
    await web.login(["SUPPLY"])
    erp.get(f"{STOCK}/price-requests/3/partner-links/").mock(
        return_value=httpx.Response(403, json={"detail": "ROLE_NOT_PERMITTED"})
    )
    erp.post(f"{STOCK}/price-requests/3/revoke-partner-links/").mock(
        return_value=httpx.Response(403, json={"detail": "ROLE_NOT_PERMITTED"})
    )
    got = await web.client.get("/api/v1/erp/price-requests/3/partner-links")
    assert got.status_code == 200
    assert got.json() == {"links": [], "can_revoke": False, "new_link_possible": False}
    refused = await call(web, "POST", "/erp/price-requests/3/partner-links/revoke")
    assert refused.status_code == 403, "отзыв без права — отказ, а не пустой ответ"


# --- заказы поставщикам ------------------------------------------------------------------------


async def test_orders_list_and_card_found_by_number(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    logos = erp.get(f"{ERP_URL}/api/v1/parties/organizations/logos/").mock(
        return_value=httpx.Response(200, json={"results": {"5": "v5"}})
    )
    listing = await web.client.get(
        "/api/v1/erp/stock/orders", params={"status": "confirmed", "overdue": "true"}
    )
    assert listing.status_code == 200, listing.json()
    check(listing, "/erp/stock/orders", "get")
    (asked,) = (c for c in stock_calls(erp) if c.request.url.path.endswith("/orders/"))
    assert dict(asked.request.url.params) == {"status": "confirmed", "overdue": "1"}
    (row,) = listing.json()["items"]
    # ЕД-3: логотип поставщика — одним пакетным запросом на список, адрес наш, не хранилища
    assert row["supplier"]["logo_url"] == "/api/v1/people/counterparties/5/logo?v=v5"
    assert logos.call_count == 1
    assert row["number"] == ORDER
    assert row["path"] == f"/erp/stock/{ORDER_ENCODED}"
    assert row["requests"][0]["number"] == NUMBER
    assert row["total"] == "900000.00"

    erp.get(f"{STOCK}/orders/31/").mock(return_value=httpx.Response(200, json=order_detail()))
    card = await web.client.get(f"/api/v1/erp/stock/orders/{ORDER_ENCODED}")
    assert card.status_code == 200, card.json()
    check(card, "/erp/stock/orders/{order_number}", "get")
    body = card.json()
    assert body["lines"][0]["id"] == "77"
    assert body["lines"][0]["line_id"] == "7"
    assert body["receipts"][0]["lines"][0]["cell"] == "B-02"
    # заказ нашли отбором по номеру, id из номера не разбирался
    assert any(c.request.url.params.get("number") == ORDER for c in stock_calls(erp))


async def test_order_card_passes_what_the_partner_gets_on_receiving(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    """OUT-A2: отметка в Кабинете партнёра названа до «Принять»."""
    await web.login(["SUPPLY"])
    told = {
        "code": "partner_goods_received",
        "title": "Склад принял поставку",
        "attachment_pdf": False,
        "recipients": [
            {"name": "Демо Партнёр", "address": "p@vendor.example", "channels": ["cabinet"]}
        ],
        "reaches_nobody": False,
    }
    erp.get(f"{STOCK}/orders/31/").mock(
        return_value=httpx.Response(200, json=order_detail(client_receives=told))
    )

    card = await web.client.get(f"/api/v1/erp/stock/orders/{ORDER_ENCODED}")

    check(card, "/erp/stock/orders/{order_number}", "get")
    assert card.json()["client_receives"] == told


async def test_order_card_tells_the_real_mail_result(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    """0.10 (FR-12): итог письма партнёру — из ERP, мусорный код причины не проходит."""
    await web.login(["SUPPLY"])
    failed = order_detail(mail={"state": "failed", "reason": "smtp_not_configured"})
    erp.get(f"{STOCK}/orders/31/").mock(return_value=httpx.Response(200, json=failed))
    card = await web.client.get(f"/api/v1/erp/stock/orders/{ORDER_ENCODED}")
    check(card, "/erp/stock/orders/{order_number}", "get")
    assert card.json()["mail"] == {"state": "failed", "reason": "smtp_not_configured"}

    odd = order_detail(mail={"state": "failed", "reason": "Bad Reason!"})
    erp.get(f"{STOCK}/orders/31/").mock(return_value=httpx.Response(200, json=odd))
    card = await web.client.get(f"/api/v1/erp/stock/orders/{ORDER_ENCODED}")
    assert card.json()["mail"] == {"state": "failed", "reason": None}

    draft = order_detail(mail=None)
    erp.get(f"{STOCK}/orders/31/").mock(return_value=httpx.Response(200, json=draft))
    card = await web.client.get(f"/api/v1/erp/stock/orders/{ORDER_ENCODED}")
    assert card.json()["mail"] is None


async def test_order_status_row_carries_the_mail_state(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    """СНАБ-1: карточка отправленного заказа несёт итог письма; мусорное значение не проходит."""
    await web.login(["SUPPLY"])
    for state in ("queued", "sent", "failed"):
        erp.get(f"{STOCK}/orders/31/").mock(
            return_value=httpx.Response(200, json=order_detail(mail_state=state))
        )
        card = await web.client.get(f"/api/v1/erp/stock/orders/{ORDER_ENCODED}")
        check(card, "/erp/stock/orders/{order_number}", "get")
        assert card.json()["mail_state"] == state
    erp.get(f"{STOCK}/orders/31/").mock(
        return_value=httpx.Response(200, json=order_detail(mail_state="weird"))
    )
    card = await web.client.get(f"/api/v1/erp/stock/orders/{ORDER_ENCODED}")
    assert card.json()["mail_state"] is None


async def test_order_for_a_supplier_the_erp_refuses_says_why(
    web: Web, erp: respx.MockRouter
) -> None:
    """СНАБ-1: отказ ERP «партнёр не принят» доходит до экрана с подкодом, а не молчит."""
    await web.login(["SUPPLY"])
    erp.post(f"{STOCK}/orders/from-deal/").mock(
        return_value=httpx.Response(404, json={"detail": "SUPPLIER_NOT_FOUND"})
    )
    refused = await call(
        web, "POST", "/erp/stock/orders/from-request", {"request": NUMBER, "supplier_id": "4"}
    )
    assert refused.status_code == 404
    assert refused.json()["details"]["reason"] == "supplier_not_found"


async def test_resend_action_of_an_order_comes_from_erp(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    """Б-5: «Отправить ещё раз» — действие карточки от ERP; без него (старый ERP) выключено."""
    await web.login(["SUPPLY"])
    actions = {"edit": False, "send": False, "confirm": True, "receive": False, "cancel": True}
    failed = order_detail(
        status="sent",
        mail={"state": "failed", "reason": "smtp_not_configured"},
        actions={**actions, "resend": True},
    )
    erp.get(f"{STOCK}/orders/31/").mock(return_value=httpx.Response(200, json=failed))
    card = await web.client.get(f"/api/v1/erp/stock/orders/{ORDER_ENCODED}")
    check(card, "/erp/stock/orders/{order_number}", "get")
    assert card.json()["actions"]["resend"] is True

    old = order_detail(status="sent", actions=actions)
    erp.get(f"{STOCK}/orders/31/").mock(return_value=httpx.Response(200, json=old))
    card = await web.client.get(f"/api/v1/erp/stock/orders/{ORDER_ENCODED}")
    assert card.json()["actions"]["resend"] is False


async def test_unknown_order_number_is_404(web: Web, be: Backends) -> None:
    await web.login(["SUPPLY"])
    be.router.get(f"{STOCK}/orders/").mock(return_value=httpx.Response(200, json={"results": []}))
    response = await web.client.get(f"/api/v1/erp/stock/orders/{ORDER_ENCODED}")
    assert response.status_code == 404
    assert response.json()["details"]["reason"] == "order_not_found"


@pytest.mark.parametrize(
    ("role", "visible"),
    [
        ("SUPPLY", True),
        ("DIRECTOR", True),
        ("ENGINEER", False),
        ("MANAGER", False),
        ("ACCOUNTANT", False),
    ],
)
async def test_supplier_prices_are_cut_for_roles_without_them(
    web: Web, erp: respx.MockRouter, check: ContractChecker, role: str, visible: bool
) -> None:
    """Цены поставщиков в заказе — `supplier_prices`, `cost_margin` или зона товаров. ERP режет
    сам; BFF режет ещё раз, даже если ERP по ошибке отдал цену (защита в глубину)."""
    await web.login([role])
    erp.get(f"{STOCK}/orders/31/").mock(return_value=httpx.Response(200, json=order_detail()))

    card = await web.client.get(f"/api/v1/erp/stock/orders/{ORDER_ENCODED}")
    listing = await web.client.get("/api/v1/erp/stock/orders")

    check(card, "/erp/stock/orders/{order_number}", "get")
    body = card.json()
    assert (body["total"] is not None) == visible
    assert (body["lines"][0]["unit_price"] is not None) == visible
    assert (body["lines"][0]["line_total"] is not None) == visible
    assert body["rights"]["prices"] is (visible and True)
    assert (listing.json()["items"][0]["total"] is not None) == visible
    if not visible:
        assert "900000" not in card.text
        assert "90000.00" not in card.text


async def test_create_order_resolves_the_request_number_and_cuts_nothing_else(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    create = erp.post(f"{STOCK}/orders/").mock(
        return_value=httpx.Response(201, json=order_detail(status="draft", number=ORDER))
    )
    response = await call(
        web,
        "POST",
        "/erp/stock/orders",
        {
            "supplier_id": "5",
            "expected_date": "2026-11-20",
            "lines": [
                {
                    "product_id": "3",
                    "quantity": 10,
                    "unit_price": "90000.00",
                    "request": NUMBER,
                    "line_id": "7",
                },
                {"product_id": "4", "quantity": 1},
            ],
        },
    )
    assert response.status_code == 201, response.json()
    check(response, "/erp/stock/orders", "post")
    sent = json.loads(create.calls.last.request.content)
    assert sent["supplier_id"] == 5
    assert sent["expected_date"] == "2026-11-20"
    assert sent["lines"][0] == {
        "product_id": 3,
        "quantity": 10,
        "unit_price": "90000.00",
        "deal_id": 104,
        "quote_item_id": 7,
    }
    assert sent["lines"][1] == {"product_id": 4, "quantity": 1}

    lonely = await call(
        web,
        "POST",
        "/erp/stock/orders",
        {"supplier_id": "5", "lines": [{"product_id": "3", "quantity": 1, "line_id": "7"}]},
    )
    assert lonely.status_code == 422
    assert lonely.json()["details"]["reason"] == "request_and_line_together"
    empty = await call(web, "POST", "/erp/stock/orders", {"supplier_id": "5", "lines": []})
    assert empty.status_code == 422


async def test_price_in_a_line_without_the_right_is_refused_by_erp_and_reported_on_the_field(
    web: Web, erp: respx.MockRouter
) -> None:
    await web.login(["ENGINEER"])
    erp.post(f"{STOCK}/orders/").mock(
        return_value=httpx.Response(403, json={"detail": "PRICES_FORBIDDEN"})
    )
    response = await call(
        web,
        "POST",
        "/erp/stock/orders",
        {"supplier_id": "5", "lines": [{"product_id": "3", "quantity": 1, "unit_price": "1.00"}]},
    )
    assert response.status_code == 403
    assert response.json()["details"]["reason"] == "prices_forbidden"
    assert response.json()["details"]["fields"] == ["unit_price"]


async def test_order_from_request_resolves_the_number(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    route = erp.post(f"{STOCK}/orders/from-deal/").mock(
        return_value=httpx.Response(201, json=order_detail(status="draft"))
    )
    response = await call(
        web, "POST", "/erp/stock/orders/from-request", {"request": NUMBER, "supplier_id": "5"}
    )
    assert response.status_code == 201
    check(response, "/erp/stock/orders/from-request", "post")
    assert json.loads(route.calls.last.request.content) == {"deal_id": 104, "supplier_id": 5}
    erp.post(f"{STOCK}/orders/from-deal/").mock(
        return_value=httpx.Response(409, json={"detail": "NO_SHORTAGE"})
    )
    again = await call(
        web, "POST", "/erp/stock/orders/from-request", {"request": NUMBER, "supplier_id": "5"}
    )
    assert again.status_code == 409
    assert again.json()["details"]["reason"] == "no_shortage"
    assert "orders" not in again.json()["details"]
    assert again.json().get("next") is None

    covering = [{"number": "PO-2026-001", "status": "draft"}]
    erp.post(f"{STOCK}/orders/from-deal/").mock(
        return_value=httpx.Response(409, json={"detail": "NO_SHORTAGE", "orders": covering})
    )
    named = await call(
        web, "POST", "/erp/stock/orders/from-request", {"request": NUMBER, "supplier_id": "5"}
    )
    check(named, "/erp/stock/orders/from-request", "post")
    assert named.json()["details"]["orders"] == covering
    assert named.json()["next"] == {"action": "open", "target": "/erp/stock/PO-2026-001"}


async def test_transitions_are_posted_to_erp_by_order_id(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    routes = {
        action: erp.post(f"{STOCK}/orders/31/{action}/").mock(
            return_value=httpx.Response(200, json=order_detail())
        )
        for action in ("send", "confirm", "cancel", "receipts", "expected-date")
    }
    expected = {
        "send": ({"to_email": "orders@vendor.example"}, {"to_email": "orders@vendor.example"}),
        "confirm": ({"expected_date": "2026-11-25"}, {"expected_date": "2026-11-25"}),
        "cancel": ({"reason": "Передумали"}, {"reason": "Передумали"}),
        "expected-date": (
            {"expected_date": "2027-01-20", "reason": " Партнёр сообщил по телефону "},
            {"expected_date": "2027-01-20", "reason": "Партнёр сообщил по телефону"},
        ),
        "receipts": (
            {
                "lines": [{"order_line_id": "77", "quantity": 4, "cell": "B-02"}],
                "supplier_doc": "НП-77",
            },
            {
                "lines": [{"order_line_id": 77, "quantity": 4, "cell": "B-02"}],
                "supplier_doc": "НП-77",
            },
        ),
    }
    for action, (body, sent) in expected.items():
        response = await call(web, "POST", f"/erp/stock/orders/{ORDER_ENCODED}/{action}", body)
        assert response.status_code == 200, (action, response.json())
        check(response, f"/erp/stock/orders/{{order_number}}/{action}", "post")
        assert json.loads(routes[action].calls.last.request.content) == sent, action
    # СНАБ-2: названия строк для партнёра — вместе с адресом, номер строки заказа — числом
    named = await call(
        web,
        "POST",
        f"/erp/stock/orders/{ORDER_ENCODED}/send",
        {
            "to_email": "orders@vendor.example",
            "partner_names": [{"line_id": "77", "name": "Насос Н65", "article": "Н-65"}],
        },
    )
    assert named.status_code == 200, named.json()
    assert json.loads(routes["send"].calls.last.request.content) == {
        "to_email": "orders@vendor.example",
        "partner_names": [{"line_id": 77, "name": "Насос Н65", "article": "Н-65"}],
    }
    # без тела — пустое действие
    assert (await call(web, "POST", f"/erp/stock/orders/{ORDER_ENCODED}/send")).status_code == 200
    assert json.loads(routes["send"].calls.last.request.content) == {"to_email": ""}


async def test_the_new_date_action_comes_only_from_erp(web: Web, erp: respx.MockRouter) -> None:
    await web.login(["SUPPLY"])
    card = erp.get(f"{STOCK}/orders/31/")
    actions = order_detail()["actions"]
    card.mock(return_value=httpx.Response(200, json=order_detail()))
    shown = await web.client.get(f"/api/v1/erp/stock/orders/{ORDER_ENCODED}")
    assert shown.json()["actions"]["reschedule"] is False
    card.mock(
        return_value=httpx.Response(200, json=order_detail(actions={**actions, "reschedule": True}))
    )
    shown = await web.client.get(f"/api/v1/erp/stock/orders/{ORDER_ENCODED}")
    assert shown.json()["actions"]["reschedule"] is True


async def test_transition_refusals_keep_the_reason(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    send = erp.post(f"{STOCK}/orders/31/send/")
    for status, detail, reason in (
        (409, "TRANSITION_NOT_ALLOWED", "transition_not_allowed"),
        (409, "SUPPLIER_EMAIL_REQUIRED", "supplier_email_required"),
        (409, "EMAIL_FAILED", "email_failed"),
    ):
        send.mock(return_value=httpx.Response(status, json={"detail": detail}))
        response = await call(web, "POST", f"/erp/stock/orders/{ORDER_ENCODED}/send", {})
        assert response.status_code == 409, detail
        check(response, "/erp/stock/orders/{order_number}/send", "post")
        assert response.json()["details"]["reason"] == reason
    erp.post(f"{STOCK}/orders/31/receipts/").mock(
        return_value=httpx.Response(400, json={"detail": "QUANTITY_OUT_OF_RANGE", "max": 2})
    )
    over = await call(
        web,
        "POST",
        f"/erp/stock/orders/{ORDER_ENCODED}/receipts",
        {"lines": [{"order_line_id": "77", "quantity": 9}]},
    )
    assert over.status_code == 422
    assert over.json()["details"]["max"] == 2
    erp.post(f"{STOCK}/orders/31/receipts/").mock(
        return_value=httpx.Response(404, json={"detail": "LINE_NOT_FOUND"})
    )
    foreign = await call(
        web,
        "POST",
        f"/erp/stock/orders/{ORDER_ENCODED}/receipts",
        {"lines": [{"order_line_id": "5", "quantity": 1}]},
    )
    assert foreign.status_code == 404
    assert foreign.json()["details"]["reason"] == "line_not_found"


async def test_order_send_refusal_names_the_partner_name_way_and_the_line_flag_passes(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    erp.post(f"{STOCK}/orders/31/send/").mock(
        return_value=httpx.Response(409, json={"detail": "PARTNER_NAME_REQUIRED"})
    )
    refused = await call(web, "POST", f"/erp/stock/orders/{ORDER_ENCODED}/send", {})
    assert refused.status_code == 409
    assert refused.json()["details"]["reason"] == "partner_name_required"
    assert refused.json()["message"] == "Укажите, как назвать строки партнёру."
    erp.get(f"{STOCK}/orders/31/").mock(return_value=httpx.Response(200, json=order_detail()))
    card = await call(web, "GET", f"/erp/stock/orders/{ORDER_ENCODED}")
    assert card.json()["lines"][0]["needs_partner_name"] is True


async def test_patch_needs_something_and_sends_only_what_changed(
    web: Web, erp: respx.MockRouter
) -> None:
    await web.login(["SUPPLY"])
    route = erp.patch(f"{STOCK}/orders/31/").mock(
        return_value=httpx.Response(200, json=order_detail())
    )
    nothing = await call(web, "PATCH", f"/erp/stock/orders/{ORDER_ENCODED}", {})
    assert nothing.status_code == 422
    ok = await call(
        web,
        "PATCH",
        f"/erp/stock/orders/{ORDER_ENCODED}",
        {"expected_date": "2026-12-01", "note": "Перенос"},
    )
    assert ok.status_code == 200
    assert json.loads(route.calls.last.request.content) == {
        "expected_date": "2026-12-01",
        "note": "Перенос",
    }
    clear = await call(web, "PATCH", f"/erp/stock/orders/{ORDER_ENCODED}", {"expected_date": None})
    assert clear.status_code == 200
    assert json.loads(route.calls.last.request.content) == {"expected_date": None}


async def test_internal_note_and_partner_comment_travel_separately(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    """СЦ-10: внутреннее примечание и комментарий партнёру — разные поля в создании и правке."""
    await web.login(["SUPPLY"])
    create = erp.post(f"{STOCK}/orders/").mock(
        return_value=httpx.Response(
            201,
            json=order_detail(
                status="draft",
                number=ORDER,
                note="Дефицит проекта PRJ-2026-001",
                partner_note="Отгрузка до станции Сергели",
            ),
        )
    )
    created = await call(
        web,
        "POST",
        "/erp/stock/orders",
        {
            "supplier_id": "5",
            "note": "Дефицит проекта PRJ-2026-001",
            "partner_note": "Отгрузка до станции Сергели",
            "lines": [{"product_id": "4", "quantity": 1}],
        },
    )
    assert created.status_code == 201, created.json()
    check(created, "/erp/stock/orders", "post")
    sent = json.loads(create.calls.last.request.content)
    assert sent["note"] == "Дефицит проекта PRJ-2026-001"
    assert sent["partner_note"] == "Отгрузка до станции Сергели"
    assert created.json()["note"] == "Дефицит проекта PRJ-2026-001"
    assert created.json()["partner_note"] == "Отгрузка до станции Сергели"

    route = erp.patch(f"{STOCK}/orders/31/").mock(
        return_value=httpx.Response(200, json=order_detail(partner_note="Две партии"))
    )
    patched = await call(
        web, "PATCH", f"/erp/stock/orders/{ORDER_ENCODED}", {"partner_note": "Две партии"}
    )
    assert patched.status_code == 200
    assert json.loads(route.calls.last.request.content) == {"partner_note": "Две партии"}
    assert patched.json()["partner_note"] == "Две партии"

    erp.patch(f"{STOCK}/orders/31/").mock(
        return_value=httpx.Response(409, json={"detail": "ORDER_NOT_DRAFT"})
    )
    refused = await call(
        web, "PATCH", f"/erp/stock/orders/{ORDER_ENCODED}", {"partner_note": "После"}
    )
    assert refused.status_code == 409
    assert refused.json()["details"]["reason"] == "order_not_draft"


# --- приёмка, отгрузки, поставщики -------------------------------------------------------------


async def test_receipts_suppliers_and_shipments(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    erp.get(f"{STOCK}/receipts/").mock(
        return_value=httpx.Response(
            200,
            json={
                "pending": [
                    {
                        "order_id": 31,
                        "order_number": ORDER,
                        "supplier_name": "ООО Вымышленный Поставщик",
                        "expected_date": "2026-11-20",
                        "overdue": False,
                        "order_line_id": 77,
                        "name": "Насос центробежный Н65 1/11",
                        "article": "НЦ-Н65-11",
                        "unit": "шт.",
                        "quantity": 10,
                        "received_quantity": 4,
                        "deal": ref(),
                    }
                ],
                "done": [
                    {
                        "id": 9,
                        "order_id": 31,
                        "order_number": ORDER,
                        "supplier_name": "ООО Вымышленный Поставщик",
                        "received_at": "2026-10-25T09:00:00+00:00",
                        "received_by_name": "Демо",
                        "supplier_doc": "НП-77",
                        "quantity": 4,
                        "lines": [{"name": "Перевод", "quantity": 4, "cell": "B-02"}],
                    }
                ],
                "rights": {"manage": True, "ship": True},
            },
        )
    )
    receipts = await web.client.get("/api/v1/erp/stock/receipts")
    check(receipts, "/erp/stock/receipts", "get")
    assert receipts.json()["pending"][0]["order_line_id"] == "77"
    assert receipts.json()["done"][0]["order_path"] == f"/erp/stock/{ORDER_ENCODED}"

    erp.get(f"{STOCK}/suppliers/").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": 5,
                        "name": "ООО Вымышленный Поставщик",
                        "inn": "7700000302",
                        "email": "sales@vendor.example",
                    }
                ]
            },
        )
    )
    suppliers = await web.client.get("/api/v1/erp/stock/suppliers", params={"q": "Вымыш"})
    check(suppliers, "/erp/stock/suppliers", "get")
    assert suppliers.json()["items"][0] == {
        "id": "5",
        "name": "ООО Вымышленный Поставщик",
        "inn": "7700000302",
        "email": "sales@vendor.example",
    }

    shipment = {
        "id": 12,
        "number": "ОТГ-2026-014",
        "deal": ref(number="PRJ-2026-104", stage_code="CONTRACT_SIGNED"),
        "tracking": "TRK-1",
        "carrier": "ООО Перевозка",
        "note": None,
        "shipped_at": "2026-10-28T09:00:00+00:00",
        "shipped_by_name": "Демо",
        "lines": [{"product_id": 3, "name": "Перевод", "quantity": 2, "cell": "B-04-1"}],
    }
    listing = erp.get(f"{STOCK}/shipments/").mock(
        return_value=httpx.Response(
            200, json={"results": [shipment], "rights": {"manage": True, "ship": True}}
        )
    )
    shipments = await web.client.get("/api/v1/erp/stock/shipments", params={"request": NUMBER})
    check(shipments, "/erp/stock/shipments", "get")
    assert dict(listing.calls.last.request.url.params) == {"deal_id": "104"}
    assert shipments.json()["items"][0]["request"]["path"] == "/eds/projects/PRJ-2026-104"

    create = erp.post(f"{STOCK}/shipments/").mock(return_value=httpx.Response(201, json=shipment))
    created = await call(
        web,
        "POST",
        "/erp/stock/shipments",
        {
            "request": NUMBER,
            "lines": [{"reservation_id": "41", "quantity": 2}],
            "tracking": "TRK-1",
            "carrier": "ООО Перевозка",
        },
    )
    assert created.status_code == 201, created.json()
    check(created, "/erp/stock/shipments", "post")
    assert json.loads(create.calls.last.request.content) == {
        "deal_id": 104,
        "lines": [{"reservation_id": 41, "quantity": 2}],
        "tracking": "TRK-1",
        "carrier": "ООО Перевозка",
    }
    create.mock(return_value=httpx.Response(409, json={"detail": "FULFILLMENT_NOT_READY"}))
    early = await call(
        web,
        "POST",
        "/erp/stock/shipments",
        {"request": NUMBER, "lines": [{"reservation_id": "41", "quantity": 1}]},
    )
    assert early.status_code == 409
    assert early.json()["details"]["reason"] == "fulfillment_not_ready"


async def test_unknown_request_number_is_404_before_any_stock_call(web: Web, be: Backends) -> None:
    await web.login(["SUPPLY"])
    be.router.get(f"{CALC}/deals/").mock(return_value=httpx.Response(200, json={"results": []}))
    response = await web.client.get(
        "/api/v1/erp/stock/shipments", params={"request": "ЗВ-2026-999"}
    )
    assert response.status_code == 404
    assert response.json()["details"]["reason"] == "calc_task_not_found"


# --- «Мои задачи»: вид supplier_overdue --------------------------------------------------------


@pytest.fixture
def fb(web: Web) -> FeedBackends:
    return FeedBackends(web.be.router, Moments(web.clock))


def overdue_row(**extra: Any) -> dict[str, Any]:
    return {
        "id": 31,
        "number": ORDER,
        "status": "confirmed",
        "supplier_name": "ООО Вымышленный Поставщик",
        "expected_date": "2027-01-10",
        "days_overdue": 5,
        **extra,
    }


async def test_overdue_order_is_a_queue_row_that_opens_the_order(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    fb.state["overdue"] = {
        "results": [overdue_row(), overdue_row(id=32, number="ЗП-2026-032", days_overdue=1)]
    }
    await web.login(["SUPPLY"])

    response = await web.client.get("/api/v1/queue")

    assert response.status_code == 200, response.json()
    check(response, "/queue", "get")
    items = [i for i in response.json()["items"] if i["kind"] == "supplier_overdue"]
    assert [i["object"]["number"] for i in items] == [ORDER, "ЗП-2026-032"]
    first = items[0]
    assert first["title"] == f"Просрочен заказ {ORDER}"
    assert "5 дн. просрочки" in first["subtitle"]
    assert "ООО Вымышленный Поставщик" in first["subtitle"]
    assert first["due_label"] == "overdue"
    assert first["object"] == {
        "kind": "supplier_order",
        "number": ORDER,
        "title": "ООО Вымышленный Поставщик",
        "path": f"/erp/stock/{ORDER_ENCODED}",
    }
    assert response.json()["sources"]["erp"] == "ok"


@pytest.mark.parametrize("role", ["SUPPLY", "ENGINEER", "DIRECTOR"])
async def test_the_row_goes_to_roles_with_the_stock_section_in_full(
    web: Web, fb: FeedBackends, role: str
) -> None:
    fb.state["overdue"] = {"results": [overdue_row()]}
    await web.login([role])
    kinds = [i["kind"] for i in (await web.client.get("/api/v1/queue")).json()["items"]]
    assert kinds.count("supplier_overdue") == 1


@pytest.mark.parametrize("role", ["MANAGER", "ACCOUNTANT"])
async def test_read_only_roles_get_no_row_and_erp_is_not_asked(
    web: Web, fb: FeedBackends, role: str
) -> None:
    fb.state["overdue"] = {"results": [overdue_row()]}
    await web.login([role])
    response = await web.client.get("/api/v1/queue")
    assert "supplier_overdue" not in [i["kind"] for i in response.json()["items"]]
    assert fb.calls(fb.erp["overdue"]) == 0


async def test_when_erp_fails_the_queue_is_partial_not_an_error(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    """Источники не зависят друг от друга: ERP не ответил — 200, `sources.erp = unavailable`,
    строки CRM на месте."""
    from tests.feeds_support import escalation, lead

    fb.state["inbox"] = {
        "escalations": [
            lead(2041, "Демо Клиентов", escalation=escalation(), last_msg=fb.m.ago(minutes=5))
        ],
        "mine": [],
        "unassigned": [],
    }
    fb.state["overdue"] = {"results": [overdue_row()]}
    fb.erp_down = httpx.ConnectError("erp down")
    await web.login(
        [
            {
                "id": 91,
                "name": "Снабженец-лидов",
                "system": False,
                "code": None,
                "access": {"erp.stock": "full", "crm.leads": "full", "dashboard.queue": "full"},
                "restricted_fields": [],
            }
        ]
    )

    response = await web.client.get("/api/v1/queue")

    assert response.status_code == 200, response.json()
    check(response, "/queue", "get")
    body = response.json()
    assert body["sources"]["erp"] == "unavailable"
    assert body["sources"]["crm"] == "ok"
    assert [i["kind"] for i in body["items"]] == ["take_lead"], (
        "строки CRM остались, просроченных заказов нет"
    )

    cards = await web.client.get("/api/v1/queue/cards")
    check(cards, "/queue/cards", "get")
    counters = await web.client.get("/api/v1/menu-counters")
    check(counters, "/menu-counters", "get")
    assert counters.json()["sources"]["erp"] == "unavailable"


async def test_counter_counts_the_overdue_orders(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    # ERP answers both from one rule: `stock/overdue` is the list's `overdue=1`
    fb.state["overdue"] = {"results": [overdue_row(), overdue_row(id=32, number="ЗП-2026-032")]}
    await web.login(["SUPPLY"])

    counters = await web.client.get("/api/v1/menu-counters")
    check(counters, "/menu-counters", "get")
    stock = next(
        i for i in counters.json()["items"] if (i["module"], i["section"]) == ("erp", "purchases")
    )
    assert stock == {
        "module": "erp",
        "section": "purchases",
        "count": 2,
        "attention": True,
        "view": "/erp/stock?view=orders&overdue=1",
    }
    assert fb.calls(fb.erp["orders"]) == 0  # the queue's own read is enough


async def test_the_overdue_notification_opens_the_order(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    note = notification(5, "supplier_order.overdue", f"Заказ {ORDER} просрочен")
    note["event_params"] = {"number": ORDER, "supplier": "ООО Вымышленный Поставщик", "days": 3}
    fb.state["notifications"] = {"count": 1, "next": None, "previous": None, "results": [note]}
    await web.login(["SUPPLY"])

    response = await web.client.get("/api/v1/notifications")

    assert response.status_code == 200, response.json()
    check(response, "/notifications", "get")
    (item,) = response.json()["items"]
    assert item["tab"] == "decisions"
    assert item["object"] == {
        "kind": "supplier_order",
        "number": ORDER,
        "title": "ООО Вымышленный Поставщик",
        "path": f"/erp/stock/{ORDER_ENCODED}",
    }


# ── План 0.7 (FR-6): дела снабженца из ERP `/stock/tasks/` ────────────────────────────────────


def supply_task_rows() -> list[dict[str, Any]]:
    return [
        {
            "kind": "send_order",
            "id": 40,
            "number": "ЗП-2026-040",
            "supplier_name": "ООО Вымышленный Поставщик",
            "since": "2027-01-09T10:00:00+05:00",
        },
        {
            "kind": "partner_date_change",
            "id": 41,
            "number": "ЗП-2026-041",
            "supplier_name": "ООО Вымышленный Поставщик",
            "since": "2027-01-09T11:00:00+05:00",
            "date": "2027-01-25",
            "note": "нет машин",
        },
        {
            "kind": "receive_goods",
            "id": 42,
            "number": "ЗП-2026-042",
            "supplier_name": "ООО Вымышленный Поставщик",
            "since": "2027-01-09T12:00:00+05:00",
            "note": "ТТН-5",
        },
        {
            "kind": "partner_application",
            "id": 7,
            "number": None,
            "supplier_name": "ООО Завод Металл",
            "since": "2027-01-08T09:00:00+05:00",
            "status": "candidate_agreed",
        },
    ]


async def test_a_draft_without_a_supplier_asks_to_choose_one(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    fb.state["supply_tasks"] = {
        "results": [
            {
                "kind": "send_order",
                "id": 43,
                "number": "ЗП-2026-043",
                "supplier_name": "Поставщик не выбран",
                "since": "2027-01-09T10:00:00+05:00",
                "status": "auto",
                "needs_supplier": True,
            }
        ]
    }
    await web.login(["SUPPLY"])
    response = await web.client.get("/api/v1/queue")
    check(response, "/queue", "get")
    [row] = [i for i in response.json()["items"] if i["kind"] == "send_supplier_order"]
    assert row["title"] == "Выбрать поставщика для заказа ЗП-2026-043"
    assert (row["action_key"], row["action_label"]) == ("choose_supplier", "Выбрать поставщика")
    assert row["subtitle"] == "черновик создан системой"
    assert row["object"]["path"] == "/erp/stock/" + quote("ЗП-2026-043", safe="")


async def test_supply_tasks_are_queue_rows(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    fb.state["supply_tasks"] = {"results": supply_task_rows()}
    await web.login(["SUPPLY"])

    response = await web.client.get("/api/v1/queue")

    assert response.status_code == 200, response.json()
    check(response, "/queue", "get")
    rows = {i["kind"]: i for i in response.json()["items"]}
    assert rows["send_supplier_order"]["title"] == "Отправить заказ ЗП-2026-040 партнёру"
    assert rows["send_supplier_order"]["object"]["path"] == "/erp/stock/" + quote(
        "ЗП-2026-040", safe=""
    )
    assert rows["partner_date_change"]["title"] == "Партнёр просит перенести ЗП-2026-041 на 25.01"
    assert "нет машин" in rows["partner_date_change"]["subtitle"]
    assert rows["receive_goods"]["title"] == "Принять товар по ЗП-2026-042"
    assert "накладная ТТН-5" in rows["receive_goods"]["subtitle"]
    assert rows["partner_application"]["title"] == "Заявка на партнёрство: ООО Завод Металл"
    assert rows["partner_application"]["object"] == {
        "kind": "partner_application",
        "number": "ООО Завод Металл",
        "path": "/crm/clients?view=waiting",
    }


def shortage_and_ship_rows() -> list[dict[str, Any]]:
    base = {"number": "ПР-2026-007", "client_name": "ООО Вымышленный Заказчик"}
    return [
        {
            "kind": "order_shortage",
            "id": 70,
            "since": "2027-01-09T10:00:00+05:00",
            "note": "Болт М22: 5 шт.",
            **base,
        },
        {
            "kind": "ship_project",
            "id": 71,
            "since": "2027-01-09T11:00:00+05:00",
            "note": "в резерве 40 т",
            **base,
        },
    ]


async def test_shortage_and_ship_rows_name_the_project_and_open_prefilled_screens(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    """СЦ-9: строки снабжения по проекту — заголовок с номером ПР, ссылка с предзаполнением."""
    fb.state["supply_tasks"] = {"results": shortage_and_ship_rows()}
    await web.login(["SUPPLY"])

    response = await web.client.get("/api/v1/queue")

    assert response.status_code == 200, response.json()
    check(response, "/queue", "get")
    rows = {i["kind"]: i for i in response.json()["items"]}
    short, ship = rows["order_shortage"], rows["ship_project"]
    number = quote("ПР-2026-007", safe="")
    assert short["title"] == "Заказать недостающее по ПР-2026-007"
    assert short["subtitle"] == "ООО Вымышленный Заказчик · Болт М22: 5 шт."
    assert short["due_label"] == "later"  # ГЛ-1: срока нет — «сегодня» не выдумываем
    assert short["object"]["path"] == f"/erp/stock/new?mode=shortage&request={number}"
    assert ship["title"] == "Отгрузить товар по ПР-2026-007"
    assert ship["subtitle"] == "ООО Вымышленный Заказчик · в резерве 40 т"
    assert ship["object"]["path"] == f"/erp/stock?view=shipments&request={number}"


async def test_shortage_covered_by_free_stock_asks_to_reserve(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    """WAY-3: задача и шаг карточки проекта называют одно действие."""
    short = {**shortage_and_ship_rows()[0], "status": "reserve"}
    fb.state["supply_tasks"] = {"results": [short]}
    await web.login(["SUPPLY"])

    response = await web.client.get("/api/v1/queue")

    assert response.status_code == 200, response.json()
    check(response, "/queue", "get")
    row = next(i for i in response.json()["items"] if i["kind"] == "order_shortage")
    assert row["title"] == "Зарезервировать товар по ПР-2026-007"
    assert row["object"]["path"] == "/erp/calc/" + quote("ПР-2026-007", safe="")


@pytest.mark.parametrize(
    ("mark", "shipped_by_viewer", "title", "reason", "action"),
    [
        (
            "in_transit",
            True,
            "Отметить «В пути» по ПР-2026-007",
            "вы отгрузили этот товар",
            "Отметить «В пути»",
        ),
        (
            "delivered",
            False,
            "Отметить поставку по ПР-2026-007",
            "у вас право отмечать поставку",
            "Отметить поставку",
        ),
    ],
)
async def test_a_shipped_project_asks_for_the_delivery_mark(
    web: Web,
    fb: FeedBackends,
    check: ContractChecker,
    mark: str,
    shipped_by_viewer: bool,
    title: str,
    reason: str,
    action: str,
) -> None:
    """SHIP-NEXT-1: после отгрузки строка ведёт прямо в окно отметки на карточке проекта."""
    ship = {**shortage_and_ship_rows()[1], "status": mark, "date": "2027-01-09", "note": "TRK-1"}
    if shipped_by_viewer:
        ship["shipped_by_viewer"] = True
    fb.state["supply_tasks"] = {"results": [ship]}
    await web.login(["SUPPLY"])

    response = await web.client.get("/api/v1/queue")

    assert response.status_code == 200, response.json()
    check(response, "/queue", "get")
    (row,) = [i for i in response.json()["items"] if i["kind"] == "ship_project"]
    assert (row["title"], row["reason"], row["action_label"]) == (title, reason, action)
    assert row["subtitle"] == "ООО Вымышленный Заказчик · отгружено 09.01 · TRK-1"
    number = quote("ПР-2026-007", safe="")
    assert row["object"]["path"] == f"/eds/projects/{number}?mark={mark}"


async def test_a_project_shipped_in_parts_names_the_number_of_waybills(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    """WAY-ACCEPT-1: дело одно на проект — одну накладную из четырёх оно не показывает."""
    ship = {
        **shortage_and_ship_rows()[1],
        "status": "delivered",
        "note": None,
        "shipment_count": 4,
    }
    fb.state["supply_tasks"] = {"results": [ship]}
    await web.login(["SUPPLY"])

    response = await web.client.get("/api/v1/queue")

    check(response, "/queue", "get")
    (row,) = [i for i in response.json()["items"] if i["kind"] == "ship_project"]
    assert row["subtitle"] == "ООО Вымышленный Заказчик · отгрузок: 4"


async def test_shortage_and_ship_rows_do_not_reach_the_system_director(
    web: Web, fb: FeedBackends
) -> None:
    """Исполнение (заказать, отгрузить) — не решения: у системного директора этих строк нет."""
    fb.state["supply_tasks"] = {"results": supply_task_rows() + shortage_and_ship_rows()}
    await web.login(["DIRECTOR"])
    kinds = {i["kind"] for i in (await web.client.get("/api/v1/queue")).json()["items"]}
    assert not {"order_shortage", "ship_project"} & kinds
    assert {"send_supplier_order", "receive_goods"} <= kinds


@pytest.mark.parametrize("role", ["MANAGER", "ACCOUNTANT"])
async def test_supply_tasks_are_not_asked_for_roles_without_the_stock_section(
    web: Web, fb: FeedBackends, role: str
) -> None:
    fb.state["supply_tasks"] = {"results": supply_task_rows()}
    await web.login([role])
    response = await web.client.get("/api/v1/queue")
    assert not {"send_supplier_order", "receive_goods"} & {
        i["kind"] for i in response.json()["items"]
    }
    assert fb.calls(fb.erp["supply_tasks"]) == 0


def covered_supply_rows() -> dict[str, Any]:
    own, colleague = supply_task_rows()[0], shortage_and_ship_rows()[1]
    return {"results": [own, {**colleague, "acting_for": 604}]}


@pytest.mark.parametrize("role", ["SUPPLY", "MANAGER"])
async def test_deputy_gets_the_supply_rows_of_the_absent_colleague(
    web: Web, fb: FeedBackends, check: ContractChecker, role: str
) -> None:
    """WAY-3: the general deputy rule (CRM `/me/covering`) reaches the supply rows of ERP too."""
    fb.state["covering"] = [{"user_id": 604, "full_name": "Нодир Алиев"}]
    fb.state["supply_tasks"] = covered_supply_rows()
    await web.login([role])

    response = await web.client.get("/api/v1/queue")

    assert response.status_code == 200, response.json()
    check(response, "/queue", "get")
    assert fb.erp["supply_tasks"].calls.last.request.url.params.get_list("covering") == ["604"]
    rows = {i["kind"]: i for i in response.json()["items"]}
    ship = rows["ship_project"]
    assert ship["id"] == "ship_project:71:for:604"
    assert ship["on_behalf_of"] == {"id": "604", "name": "Нодир Алиев"}
    assert ship["reason"].startswith("вы замещаете Нодир Алиев")
    # own rows stay what the role gives
    assert ("send_supplier_order" in rows) is (role == "SUPPLY")
    # CRM is asked for the deputy list only: a role without CRM sections stays `not_applicable`
    crm = response.json()["sources"]["crm"]
    assert crm == ("not_applicable" if role == "SUPPLY" else "ok")


async def test_incomplete_order_is_refused_with_what_is_missing(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    """СЦ-10: заказ без цены или даты партнёру не уходит — BFF передаёт, чего не хватает."""
    await web.login(["SUPPLY"])
    erp.post(f"{STOCK}/orders/31/send/").mock(
        return_value=httpx.Response(
            409, json={"detail": "ORDER_INCOMPLETE", "missing_prices": 2, "missing_date": True}
        )
    )

    response = await call(web, "POST", f"/erp/stock/orders/{ORDER_ENCODED}/send", {})

    assert response.status_code == 409
    check(response, "/erp/stock/orders/{order_number}/send", "post")
    details = response.json()["details"]
    assert (details["reason"], details["missing_prices"], details["missing_date"]) == (
        "order_incomplete",
        2,
        True,
    )
    assert response.json()["message"] == "Не хватает цены или ожидаемой даты."


async def test_order_card_says_what_the_draft_lacks(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    erp.get(f"{STOCK}/orders/31/").mock(
        return_value=httpx.Response(
            200,
            json=order_detail(
                status="draft", number=ORDER, send_missing={"prices": 1, "date": True}
            ),
        )
    )

    response = await web.client.get(f"/api/v1/erp/stock/orders/{ORDER_ENCODED}")

    assert response.status_code == 200, response.json()
    check(response, "/erp/stock/orders/{order_number}", "get")
    assert response.json()["send_missing"] == {"prices": 1, "date": True}


async def test_request_a_price_from_a_draft_order(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    """СЦ-10: «Запросить цену» из черновика — номер → id, строки числами, в ответе номер заказа."""
    await web.login(["SUPPLY"])
    route = erp.post(f"{STOCK}/orders/31/price-request/").mock(
        return_value=httpx.Response(
            201,
            json={
                "id": 9,
                "supplier": {"id": 5, "name": "ООО Вымышленный Поставщик"},
                "deal_id": None,
                "deal_number": None,
                "supplier_order_id": 31,
                "supplier_order_number": ORDER,
                "requested_at": "2026-11-20T09:00:00+00:00",
                "requested_by_name": None,
                "requested_by": None,
                "to_email": "sales@vendor.example",
                "subject": "Запрос цены и срока поставки — Болт",
                "note": None,
                "status": "sent",
                "error": None,
                "answered_at": None,
                "answered_by_name": None,
                "answered_by": None,
                "answer_note": None,
                "lines": [],
            },
        )
    )

    response = await call(
        web, "POST", f"/erp/stock/orders/{ORDER_ENCODED}/price-request", {"line_ids": ["77"]}
    )

    assert response.status_code == 200, response.json()
    check(response, "/erp/stock/orders/{order_number}/price-request", "post")
    assert json.loads(route.calls.last.request.content) == {"line_ids": [77]}
    assert response.json()["order"] == ORDER


async def test_nothing_to_price_is_a_conflict(web: Web, erp: respx.MockRouter) -> None:
    await web.login(["SUPPLY"])
    erp.post(f"{STOCK}/orders/31/price-request/").mock(
        return_value=httpx.Response(409, json={"detail": "NOTHING_TO_PRICE"})
    )

    response = await call(web, "POST", f"/erp/stock/orders/{ORDER_ENCODED}/price-request", {})

    assert response.status_code == 409
    assert response.json()["details"]["reason"] == "nothing_to_price"
    assert response.json()["message"] == "У всех строк уже есть цена."


@pytest.mark.parametrize("blank", ["  ", "\t "])
async def test_a_blank_request_never_reaches_the_deal_lookup(
    web: Web, erp: respx.MockRouter, blank: str
) -> None:
    """ERP treats an empty `number` filter as no filter: a blank request must stop in the BFF."""
    await web.login(["SUPPLY"])
    deals = erp.get(f"{CALC}/deals/")

    response = await call(
        web,
        "POST",
        "/erp/stock/shipments",
        {"request": blank, "lines": [{"reservation_id": "41", "quantity": 1}]},
    )

    assert response.status_code == 404
    assert response.json()["details"]["reason"] == "calc_task_not_found"
    assert not deals.called


async def test_confirm_of_an_unsent_order_names_how_the_partner_got_it(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    """ЗАКАЗ-2: письмо не ушло — подтверждение идёт с «передан вручную» и заметкой."""
    await web.login(["SUPPLY"])
    route = erp.post(f"{STOCK}/orders/31/confirm/")
    route.mock(return_value=httpx.Response(409, json={"detail": "DELIVERY_REQUIRED"}))
    refused = await call(web, "POST", f"/erp/stock/orders/{ORDER_ENCODED}/confirm", {})
    assert refused.status_code == 409
    assert refused.json()["details"]["reason"] == "delivery_required"
    assert refused.json()["message"] == "Письмо не ушло: укажите, как партнёр получил заказ."

    route.mock(return_value=httpx.Response(200, json=order_detail(handed_manually=True)))
    done = await call(
        web,
        "POST",
        f"/erp/stock/orders/{ORDER_ENCODED}/confirm",
        {"expected_date": "2026-11-30", "delivery": "manual", "delivery_note": "по телефону"},
    )
    check(done, "/erp/stock/orders/{order_number}/confirm", "post")
    assert done.json()["handed_manually"] is True
    assert json.loads(route.calls.last.request.content) == {
        "expected_date": "2026-11-30",
        "delivery": "manual",
        "delivery_note": "по телефону",
    }
    bad = await call(
        web, "POST", f"/erp/stock/orders/{ORDER_ENCODED}/confirm", {"delivery": "mail"}
    )
    assert bad.status_code == 422


async def test_staff_records_confirm_and_shipment_on_behalf_of_the_partner(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    """ПАРТНЁР-ЗА-2: источник и автор доходят до ERP и обратно, лишнее отклоняется."""
    await web.login(["SUPPLY"])
    person = {"id": "7", "name": "Демо Снабженцев", "initials": "ДС"}
    confirm = erp.post(f"{STOCK}/orders/31/confirm/").mock(
        return_value=httpx.Response(
            200,
            json=order_detail(
                confirm_source="phone",
                confirmed_by=person,
                confirm_person="Петров П.",
                confirm_occurred_on="2026-11-27",
                confirm_comment="обещал к пятнице",
            ),
        )
    )
    done = await call(
        web,
        "POST",
        f"/erp/stock/orders/{ORDER_ENCODED}/confirm",
        {
            "expected_date": "2026-11-30",
            "source": "phone",
            "person": "Петров П.",
            "occurred_on": "2026-11-27",
            "comment": "обещал к пятнице",
        },
    )
    check(done, "/erp/stock/orders/{order_number}/confirm", "post")
    assert done.json()["confirm_source"] == "phone"
    assert done.json()["confirm_person"] == "Петров П."
    assert done.json()["confirm_occurred_on"] == "2026-11-27"
    assert done.json()["confirm_comment"] == "обещал к пятнице"
    assert done.json()["confirmed_by"]["name"] == person["name"]
    assert json.loads(confirm.calls.last.request.content) == {
        "expected_date": "2026-11-30",
        "source": "phone",
        "person": "Петров П.",
        "occurred_on": "2026-11-27",
        "comment": "обещал к пятнице",
    }
    for bad in (
        {"source": "cabinet", "person": "П", "occurred_on": "2026-11-27"},
        {"source": "letter", "person": "П", "occurred_on": "2026-11-27"},
        {"source": "phone"},
        {"source": "phone", "person": "  ", "occurred_on": "2026-11-27"},
        {"source": "phone", "person": "П"},
    ):
        assert (
            await call(web, "POST", f"/erp/stock/orders/{ORDER_ENCODED}/confirm", bad)
        ).status_code == 422

    shipment = {
        "id": 1,
        "supplier_doc": "TN-1",
        "carrier": "DHL",
        "tracking_number": None,
        "shipped_on": "2026-11-29",
        "source": "messenger",
        "source_person": "Сидоров С.",
        "occurred_on": "2026-11-28",
        "comment": "внутреннее",
        "recorded_by": person,
        "at": "2026-11-29T10:00:00+00:00",
    }
    ship = erp.post(f"{STOCK}/orders/31/ship/").mock(
        return_value=httpx.Response(200, json=order_detail(shipments=[shipment]))
    )
    sent = await call(
        web,
        "POST",
        f"/erp/stock/orders/{ORDER_ENCODED}/ship",
        {
            "supplier_doc": " TN-1 ",
            "source": "messenger",
            "person": " Сидоров С. ",
            "occurred_on": "2026-11-28",
            "comment": "внутреннее",
            "carrier": "DHL",
            "shipped_on": "2026-11-29",
        },
    )
    check(sent, "/erp/stock/orders/{order_number}/ship", "post")
    row = sent.json()["shipments"][0]
    assert row["source"] == "messenger"
    assert (row["source_person"], row["occurred_on"], row["comment"]) == (
        "Сидоров С.",
        "2026-11-28",
        "внутреннее",
    )
    assert row["recorded_by"]["name"] == person["name"]
    assert json.loads(ship.calls.last.request.content) == {
        "supplier_doc": "TN-1",
        "source": "messenger",
        "person": "Сидоров С.",
        "occurred_on": "2026-11-28",
        "comment": "внутреннее",
        "carrier": "DHL",
        "shipped_on": "2026-11-29",
    }
    who = {"person": "П", "occurred_on": "2026-11-28"}
    for bad in (
        {"supplier_doc": "TN-1"},
        {"supplier_doc": "TN-1", "source": "cabinet", **who},
        {"supplier_doc": "TN-1", "source": "call", **who},
        {"supplier_doc": "TN-1", "source": "phone"},
        {"supplier_doc": "TN-1", "source": "phone", "person": "П"},
        {"source": "phone", **who},
    ):
        assert (
            await call(web, "POST", f"/erp/stock/orders/{ORDER_ENCODED}/ship", bad)
        ).status_code == 422
    ship.mock(return_value=httpx.Response(409, json={"detail": "SHIPMENT_NOTICE_DUPLICATE"}))
    again = await call(
        web,
        "POST",
        f"/erp/stock/orders/{ORDER_ENCODED}/ship",
        {"supplier_doc": "TN-1", "source": "phone", "person": "П", "occurred_on": "2026-11-28"},
    )
    assert again.status_code == 409
    assert again.json()["message"] == "Эта накладная уже записана."


async def test_cancel_requires_a_reason_and_shows_the_erp_refusal(
    web: Web, erp: respx.MockRouter
) -> None:
    """ЗАКАЗ-2: пустая причина и из пробелов не доходит до ERP; отказ ERP виден человеку."""
    await web.login(["SUPPLY"])
    route = erp.post(f"{STOCK}/orders/31/cancel/")
    for body in ({}, {"reason": ""}, {"reason": "   \n "}):
        refused = await call(web, "POST", f"/erp/stock/orders/{ORDER_ENCODED}/cancel", body)
        assert refused.status_code == 422, body
    assert route.call_count == 0

    route.mock(return_value=httpx.Response(409, json={"detail": "CANCEL_REASON_REQUIRED"}))
    erp_refusal = await call(
        web, "POST", f"/erp/stock/orders/{ORDER_ENCODED}/cancel", {"reason": "x"}
    )
    assert erp_refusal.status_code == 409
    assert erp_refusal.json()["details"]["reason"] == "cancel_reason_required"
    assert erp_refusal.json()["message"] == "Укажите причину отмены."


# ── WAY-3: снабжению называют, что пора отгружать, и автоматический черновик ──────────────────


async def test_automatic_draft_row_says_it_was_created_for_the_project(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    row = {**supply_task_rows()[0], "status": "auto", "note": "ПР-2026-007"}
    fb.state["supply_tasks"] = {"results": [row]}
    await web.login(["SUPPLY"])

    response = await web.client.get("/api/v1/queue")

    check(response, "/queue", "get")
    (item,) = [i for i in response.json()["items"] if i["kind"] == "send_supplier_order"]
    subtitle = "ООО Вымышленный Поставщик · черновик создан системой по ПР-2026-007"
    assert item["subtitle"] == subtitle


def test_order_detail_keeps_the_ready_to_ship_hint_without_contacts() -> None:
    ready = {
        "number": "ПР-2026-007",
        "wait": "shipment",
        "can_ship": False,
        "who": [{"name": "Демо Складов", "position": "Кладовщик", "email": "x@demo.example"}],
    }
    order = to_order(order_detail(ready_to_ship=[ready]), prices=True)

    (hint,) = order.ready_to_ship
    assert hint.path == f"/erp/stock?view=shipments&request={quote('ПР-2026-007', safe='')}"
    assert [p.model_dump(exclude_none=True) for p in hint.who] == [
        {"name": "Демо Складов", "position": "Кладовщик"}
    ]
    unbilled = to_order(order_detail(ready_to_ship=[{**ready, "wait": "invoice"}]), prices=True)
    assert unbilled.ready_to_ship[0].path == f"/eds/projects/{quote('ПР-2026-007', safe='')}"
    unsigned = {key: ready[key] for key in ("number", "can_ship", "who")}
    detail = to_order(order_detail(awaiting_contract=[unsigned]), prices=True)
    (waiting,) = detail.ready_to_ship
    assert waiting.wait == "contract"
    assert waiting.path == f"/eds/projects/{quote('ПР-2026-007', safe='')}"
    held = {"reserved": "4", "total": "10", "unit": "шт"}
    partly = to_order(order_detail(ready_to_ship=[{**ready, "part": held}]), prices=True)
    part = partly.ready_to_ship[0].part
    assert part is not None
    assert part.model_dump() == held
    assert hint.part is None
    request = {**unsigned, "number": "RQ-2026-007", "is_project": False, "who": []}
    (early,) = to_order(order_detail(awaiting_contract=[request]), prices=True).ready_to_ship
    assert (early.wait, early.path) == ("quote", f"/erp/calc/{quote('RQ-2026-007', safe='')}")


@pytest.mark.parametrize(
    ("code", "reason", "message"),
    [
        ("CONTRACT_NOT_SIGNED", "contract", "Отгрузка ждёт: нужно отметить договор подписанным."),
        ("INVOICE_NOT_ISSUED", "invoice", "Отгрузка ждёт счёта: нужно выставить счёт."),
    ],
)
async def test_a_blocked_shipment_names_the_way_out(
    web: Web,
    erp: respx.MockRouter,
    check: ContractChecker,
    code: str,
    reason: str,
    message: str,
) -> None:
    """SHIP-NEXT-1: отгружать рано — причина, кто её снимает и проект, до нажатия и в отказе."""
    await web.login(["SUPPLY"])
    way = {"who_can": [{"id": 7, "name": "Демо Директор", "position": None}], "project": NUMBER}
    erp.get(f"{STOCK}/reservations/").mock(
        return_value=httpx.Response(
            200, json={"results": [], "ship_blocked": {"reason": reason, **way}}
        )
    )
    erp.post(f"{STOCK}/shipments/").mock(
        return_value=httpx.Response(409, json={"detail": code, **way})
    )

    listed = await web.client.get("/api/v1/erp/stock/reservations", params={"request": NUMBER})
    check(listed, "/erp/stock/reservations", "get")
    assert listed.json()["ship_blocked"] == {
        "reason": reason,
        "who_can": [{"name": "Демо Директор"}],
        "project": NUMBER,
    }

    refused = await call(
        web,
        "POST",
        "/erp/stock/shipments",
        {"request": NUMBER, "lines": [{"reservation_id": "41", "quantity": 1}]},
    )
    body = refused.json()
    assert (refused.status_code, body["message"]) == (409, message)
    assert body["details"]["reason"] == code.lower()
    assert body["who_can"][0]["name"] == "Демо Директор"
    assert body["next"]["target"] == f"/eds/projects/{ENCODED}"

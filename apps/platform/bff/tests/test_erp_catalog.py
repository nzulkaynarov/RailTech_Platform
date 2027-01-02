"""Расчёт · Номенклатура и поставщики, бригады, справочники и Техдокументация (контракт BFF 0.26.0,
тег `erp-catalog`; D2-3).

ERP — на respx; ответы BFF проверяются по схемам platform-bff.yaml. Решения о правах на операции —
за ERP; здесь проверяются: раздел `erp.stock` (без него и при уровне `read` изменений BFF в ERP не
отправляет), перевод ответов и отказов ERP, и вырезание закрытых полей по каталогу ролей — цена
закупки без `supplier_prices`, ставка бригады без `cost_margin` и без `erp.calc.services` — даже
если ERP их прислала (администратор ERP видит всё)."""

import json
from typing import Any

import httpx
import pytest
import respx

from tests.conftest import ContractChecker, Web
from tests.consts import ERP_URL
from tests.roles import custom

API = f"{ERP_URL}/api/v1"

OFFER = {
    "id": 31,
    "supplier": {"id": 9, "name": "ООО Поставщик Север"},
    "product": {"id": 4, "name": "Кабель силовой ВВГнг 3×2,5", "sku": "RT-0001"},
    "supplier_sku": "N-77",
    "price": {"amount": "12.50", "currency": "USD"},
    "quota_qty": 500,
    "min_order_qty": 10,
    "in_stock_lead_days": 2,
    "order_lead_days": 14,
    "stock_status": "IN_STOCK",
    "delivery_basis": "FCA",
    "lead_time": "14 дн.",
    "source": "price_list",
    "updated_at": "2026-11-01T10:00:00+05:00",
    "valid_from": None,
    "valid_until": "2026-12-31",
    "is_active": True,
    "validity": "ok",
}
ITEM = {
    "id": 4,
    "sku": "RT-0001",
    "name": "Кабель силовой ВВГнг 3×2,5",
    "kind": "stock",
    "is_service": False,
    "unit": {"id": 1, "code": "pcs", "name": "шт"},
    "vat_rate": None,
    "vat_effective": "12.00",
    "category": {"id": 2, "name": "Электрооборудование"},
    "status": "PUBLISHED",
    "offers_count": 1,
    "nearest_valid_until": "2026-12-31",
    "docs_count": 1,
    "proposals_count": 0,
}
ITEM_DETAIL = {
    **ITEM,
    "can_manage": True,
    "description": "Кабель",
    "gost_drawing": "ГОСТ 31996",
    "hs_code": "8544",
    "manufacturer_part_number": "",
    "brand": None,
    "brand_id": None,
    "source_supplier": None,
    "offers": [OFFER],
    "prices_visible": True,
    "tech_docs": [
        {
            "id": 5,
            "title": "Паспорт кабеля",
            "kind": "certificate",
            "kind_name": "Сертификат соответствия",
            "number": "RU-1",
            "issued_by": "Орган",
            "issued_at": "2026-01-10",
            "valid_until": None,
            "is_expired": False,
            "client_visible": True,
            "original_name": "cert.pdf",
            "size_bytes": 10,
            "previewable": True,
        }
    ],
    "images": [
        {
            "id": 8,
            "url": "/media/products/4/images/a.png",
            "is_main": True,
            "sort_order": 0,
            "alt": "",
        }
    ],
    "origin": {
        "own": None,
        "effective": {"id": 3, "name": "Узбекистан"},
        "brand": {"id": 3, "name": "Узбекистан"},
        "source": "brand",
    },
    "warranty": {
        "months": None,
        "terms": "",
        "effective_months": 12,
        "company_months": 12,
        "source": "company",
    },
    "proposals": [],
    "publish": {
        "publishable": False,
        "missing": ["hs_code"],
        "sale_missing": ["hs_full", "mxik_code"],
    },
}
SUPPLIER = {
    "id": 9,
    "name": "ООО Поставщик Север",
    "tin": "300000777",
    "registration_number": "",
    "country": "Узбекистан",
    "country_id": 3,
    "currency": "USD",
    "is_manufacturer": False,
    "offers_count": 3,
    "expired_count": 1,
    "expiring_count": 1,
    "nearest_valid_until": "2026-11-02",
}
BRIGADE = {
    "id": 3,
    "name": "Бригада монтажа №1",
    "kind": "brigade",
    "specialization": "Монтаж",
    "headcount": 4,
    "rate": {"amount": "800000.00", "currency": "UZS", "unit": "day"},
    "rate_visible": True,
    "note": "",
    "is_active": True,
}


def page(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {"count": len(rows), "next": None, "previous": None, "results": rows}


def mock(be: Any) -> respx.MockRouter:
    router: respx.MockRouter = be.router
    return router


def body_of(route: respx.Route) -> Any:
    return json.loads(route.calls.last.request.content)


READS = (
    ("GET", "/erp/catalog/lookups"),
    ("GET", "/erp/catalog/review-scope"),
    ("GET", "/erp/catalog/items"),
    ("GET", "/erp/catalog/items/4"),
    ("GET", "/erp/catalog/suppliers"),
    ("GET", "/erp/catalog/suppliers/9"),
    ("GET", "/erp/catalog/brigades"),
    ("GET", "/erp/catalog/category-requests"),
    ("GET", "/erp/catalog/exchange-rates"),
    ("GET", "/erp/catalog/hs-codes"),
    ("GET", "/erp/catalog/manufacturers"),
    ("GET", "/erp/docs/files"),
    ("GET", "/erp/docs/files/5/content"),
    ("GET", "/erp/docs/deals"),
    ("GET", "/erp/catalog/items/4/images/8/content"),
)
WRITES = (
    ("POST", "/erp/catalog/items"),
    ("PATCH", "/erp/catalog/items/4"),
    ("PATCH", "/erp/catalog/suppliers/9/offers/31"),
    ("POST", "/erp/catalog/brigades"),
    ("PATCH", "/erp/catalog/brigades/3"),
    ("POST", "/erp/catalog/category-requests"),
    ("POST", "/erp/catalog/hs-codes"),
    ("PATCH", "/erp/catalog/hs-codes/8"),
    ("POST", "/erp/catalog/manufacturers"),
    ("PATCH", "/erp/catalog/manufacturers/2"),
    ("POST", "/erp/docs/files"),
    ("PATCH", "/erp/docs/files/5"),
    ("DELETE", "/erp/docs/files/5"),
    ("POST", "/erp/catalog/items/4/images"),
    ("PATCH", "/erp/catalog/items/4/images/8"),
    ("DELETE", "/erp/catalog/items/4/images/8"),
    ("POST", "/erp/catalog/items/4/merge"),
    ("POST", "/erp/catalog/items/4/archive"),
    ("POST", "/erp/catalog/items/4/restore"),
    ("DELETE", "/erp/catalog/items/4"),
    ("POST", "/erp/catalog/items/bulk-archive"),
    ("POST", "/erp/catalog/items/bulk-restore"),
    ("POST", "/erp/catalog/items/bulk-category"),
    ("POST", "/erp/catalog/items/bulk-publish"),
    ("POST", "/erp/catalog/items/bulk-return"),
    ("POST", "/erp/catalog/items/bulk-decision-preview"),
)


async def call(web: Web, method: str, path: str, body: Any = None) -> httpx.Response:
    return await web.client.request(
        method,
        f"/api/v1{path}",
        json=body if body is not None else ({} if method not in ("GET", "DELETE") else None),
        headers={"X-CSRF-Token": web.csrf},
    )


def erp_data_calls(router: respx.MockRouter) -> list[Any]:
    return [
        c
        for c in router.calls
        if c.request.url.host == "erp.test" and "/auth/" not in c.request.url.path
    ]


# --- доступ: раздел erp.stock -----------------------------------------------------------------


async def test_administrator_has_no_erp_stock_and_never_reaches_erp(web: Web, be: Any) -> None:
    await web.login(["ADMIN"])
    for method, path in (*READS, *WRITES):
        response = await call(web, method, path)
        assert response.status_code == 403, (method, path)
        assert response.json()["details"]["resource"] == "erp.stock", (method, path)
    assert erp_data_calls(be.router) == []


@pytest.mark.parametrize("role", ["MANAGER", "ACCOUNTANT"])
async def test_read_level_cannot_change_and_erp_is_not_called_for_writes(
    web: Web, be: Any, role: str
) -> None:
    """У менеджера и бухгалтера `erp.stock` только на чтение: изменения отсекает BFF."""
    await web.login([role])
    for method, path in WRITES:
        response = await call(web, method, path)
        assert response.status_code == 403, (method, path)
        assert response.json()["details"] == {"resource": "erp.stock", "need": "full"}, (
            method,
            path,
        )
    assert erp_data_calls(be.router) == []


async def test_write_without_csrf_is_rejected(web: Web, be: Any) -> None:
    await web.login(["SUPPLY"])
    response = await web.client.post(
        "/api/v1/erp/catalog/items", json={"name": "Х", "kind": "stock"}
    )
    assert response.status_code == 403
    assert response.json()["code"] == "CSRF_FAILED"


# --- позиции ----------------------------------------------------------------------------------


async def test_items_list_forwards_filters_and_builds_the_page(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["MANAGER"])
    route = (
        mock(be)
        .get(f"{API}/catalog/items/")
        .mock(return_value=httpx.Response(200, json={**page([ITEM]), "count": 41}))
    )

    response = await web.client.get(
        "/api/v1/erp/catalog/items",
        params={"q": "кабель", "kind": "stock", "category_id": "2", "page": 2, "page_size": 10},
    )

    assert response.status_code == 200
    check(response, "/erp/catalog/items", "get")
    body = response.json()
    assert (body["total"], body["page"], body["page_size"]) == (41, 2, 10)
    assert body["items"][0]["kind"] == "stock"
    assert body["items"][0]["unit"]["code"] == "pcs"
    assert body["items"][0]["category"] == {"id": "2", "name": "Электрооборудование"}
    sent = dict(route.calls.last.request.url.params)
    assert sent == {"q": "кабель", "kind": "stock", "category": "2", "page": "2", "page_size": "10"}
    assert route.calls.last.request.headers["authorization"].startswith("Bearer ")


async def test_requests_queue_carries_demand_requests_and_duplicate(
    web: Web, be: Any, check: ContractChecker
) -> None:
    """ADR-0027: «Новые из заявок» — спрос, номера заявок и подсказка слияния в строке."""
    await web.login(["MANAGER"])
    row = {
        **ITEM,
        "status": "DRAFT",
        "demand": 3,
        "asked_in": ["ЗВ-2026-014", "ЗВ-2026-009", "ЗВ-2026-002"],
        "asked_total": 3,
        "duplicate": {"id": 102, "name": "Подшипник 6205-2RS", "sku": "RT-00102", "by": "name"},
        "completeness": 40,
    }
    route = (
        mock(be)
        .get(f"{API}/catalog/items/")
        .mock(return_value=httpx.Response(200, json=page([row])))
    )

    response = await web.client.get("/api/v1/erp/catalog/items", params={"review": "requests"})

    assert response.status_code == 200
    check(response, "/erp/catalog/items", "get")
    item = response.json()["items"][0]
    assert item["demand"] == 3
    assert item["asked_total"] == 3
    assert item["duplicate"] == {
        "id": "102",
        "name": "Подшипник 6205-2RS",
        "sku": "RT-00102",
        "by": "name",
    }
    assert dict(route.calls.last.request.url.params)["review"] == "requests"


async def test_merge_sends_the_target_and_reports_refusals(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["ENGINEER"])
    router = mock(be)
    post = router.post(f"{API}/catalog/items/4/merge/").mock(
        return_value=httpx.Response(200, json=ITEM_DETAIL)
    )
    merged = await call(web, "POST", "/erp/catalog/items/4/merge", {"into": "102"})
    assert merged.status_code == 200
    check(merged, "/erp/catalog/items/{id}/merge", "post")
    assert body_of(post) == {"into": 102}

    router.post(f"{API}/catalog/items/4/merge/").mock(
        return_value=httpx.Response(400, json={"detail": "MERGE_SAME_PRODUCT"})
    )
    same = await call(web, "POST", "/erp/catalog/items/4/merge", {"into": "4"})
    assert same.status_code == 409
    assert same.json()["details"]["reason"] == "merge_same_product"


BAD_BULK_BODIES: list[dict[str, Any]] = [
    {"ids": []},
    {"ids": ["x"]},
    {"ids": [str(i) for i in range(501)]},
]
USED_IN = [
    {"kind": "quote", "count": 2, "refs": [{"id": 71, "number": "Q-2026-0071"}]},
    {"kind": "warehouse", "count": 3, "refs": []},
]


async def test_archive_and_restore_forward_and_return_the_card(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    router = mock(be)
    archived = {**ITEM_DETAIL, "status": "ARCHIVED", "used_in": USED_IN}
    router.post(f"{API}/catalog/items/4/archive/").mock(
        return_value=httpx.Response(200, json=archived)
    )
    router.post(f"{API}/catalog/items/4/restore/").mock(
        return_value=httpx.Response(200, json={**ITEM_DETAIL, "status": "DRAFT"})
    )
    done = await call(web, "POST", "/erp/catalog/items/4/archive")
    assert done.status_code == 200
    check(done, "/erp/catalog/items/{id}/archive", "post")
    assert done.json()["status"] == "ARCHIVED"
    assert done.json()["used_in"][0] == {
        "kind": "quote",
        "count": 2,
        "refs": [{"id": "71", "number": "Q-2026-0071"}],
    }
    back = await call(web, "POST", "/erp/catalog/items/4/restore")
    check(back, "/erp/catalog/items/{id}/restore", "post")
    assert back.json()["status"] == "DRAFT"

    router.post(f"{API}/catalog/items/4/archive/").mock(
        return_value=httpx.Response(400, json={"detail": "PRODUCT_ALREADY_ARCHIVED"})
    )
    again = await call(web, "POST", "/erp/catalog/items/4/archive")
    assert again.status_code == 422
    assert again.json()["details"]["reason"] == "product_already_archived"


async def test_delete_forwards_and_a_used_card_names_where(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    router = mock(be)
    router.delete(f"{API}/catalog/items/4/").mock(return_value=httpx.Response(204))
    done = await call(web, "DELETE", "/erp/catalog/items/4")
    assert done.status_code == 204
    check(done, "/erp/catalog/items/{id}", "delete")

    router.delete(f"{API}/catalog/items/4/").mock(
        return_value=httpx.Response(
            409, json={"detail": "PRODUCT_IN_DOCUMENTS", "used_in": USED_IN}
        )
    )
    refused = await call(web, "DELETE", "/erp/catalog/items/4")
    assert refused.status_code == 409
    check(refused, "/erp/catalog/items/{id}", "delete")
    assert refused.json()["code"] == "CONFLICT"
    assert refused.json()["details"]["reason"] == "product_in_documents"
    assert refused.json()["details"]["used_in"][0]["refs"] == [
        {"id": "71", "number": "Q-2026-0071"}
    ]
    # старый ответ ERP (400) читается так же
    router.delete(f"{API}/catalog/items/4/").mock(
        return_value=httpx.Response(400, json={"detail": "PRODUCT_IN_DOCUMENTS"})
    )
    legacy = await call(web, "DELETE", "/erp/catalog/items/4")
    assert (legacy.status_code, legacy.json()["details"]["used_in"]) == (409, [])


async def test_bulk_archive_converts_ids_and_reports_line_by_line(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    router = mock(be)
    post = router.post(f"{API}/catalog/items/bulk-archive/").mock(
        return_value=httpx.Response(
            200,
            json={
                "done": [4, 5],
                "skipped": [{"product_id": 6, "error": "PRODUCT_ALREADY_ARCHIVED"}],
            },
        )
    )
    done = await call(web, "POST", "/erp/catalog/items/bulk-archive", {"ids": ["4", "5", "6"]})
    assert done.status_code == 200
    check(done, "/erp/catalog/items/bulk-archive", "post")
    assert body_of(post) == {"ids": [4, 5, 6]}
    assert done.json() == {
        "done": ["4", "5"],
        "drafted": [],
        "skipped": [{"product_id": "6", "error": "product_already_archived"}],
    }
    restored = router.post(f"{API}/catalog/items/bulk-restore/").mock(
        return_value=httpx.Response(200, json={"done": [4, 5], "drafted": [5], "skipped": []})
    )
    back = await call(web, "POST", "/erp/catalog/items/bulk-restore", {"ids": ["4", "5"]})
    check(back, "/erp/catalog/items/bulk-restore", "post")
    assert body_of(restored) == {"ids": [4, 5]}
    assert back.json() == {"done": ["4", "5"], "drafted": ["5"], "skipped": []}
    for bad in BAD_BULK_BODIES:
        assert (await call(web, "POST", "/erp/catalog/items/bulk-archive", bad)).status_code == 422


async def test_items_list_asks_for_the_archive(web: Web, be: Any) -> None:
    await web.login(["SUPPLY"])
    route = (
        mock(be)
        .get(f"{API}/catalog/items/")
        .mock(return_value=httpx.Response(200, json={"count": 0, "results": []}))
    )
    assert (await call(web, "GET", "/erp/catalog/items?status=archived")).status_code == 200
    assert route.calls.last.request.url.params["status"] == "archived"
    assert (await call(web, "GET", "/erp/catalog/items?status=other")).status_code == 422


async def test_items_list_forwards_the_allow_listed_order_as_ordering(web: Web, be: Any) -> None:
    """Х-15: `sort` позиций — только поля из `ordering_fields` ERP, цену сортировкой не раскрыть."""
    await web.login(["MANAGER"])
    route = (
        mock(be)
        .get(f"{API}/catalog/items/")
        .mock(return_value=httpx.Response(200, json=page([ITEM])))
    )
    assert (
        await web.client.get("/api/v1/erp/catalog/items", params={"sort": "-name"})
    ).status_code == 200
    assert route.calls.last.request.url.params["ordering"] == "-name"
    calls = len(route.calls)
    for sort in ("offers__base_price", "-price", "demand_count", "name,sku"):
        response = await web.client.get("/api/v1/erp/catalog/items", params={"sort": sort})
        assert response.status_code == 422, sort
    assert len(route.calls) == calls


async def test_items_list_rejects_unknown_kind_before_erp(web: Web, be: Any) -> None:
    await web.login(["SUPPLY"])
    response = await web.client.get("/api/v1/erp/catalog/items", params={"kind": "ghost"})
    assert response.status_code == 422
    assert erp_data_calls(be.router) == []


@pytest.mark.parametrize(
    ("role", "sees_price"),
    [
        ("SUPPLY", True),
        ("DIRECTOR", True),
        ("ENGINEER", False),
        ("MANAGER", False),
        ("ACCOUNTANT", False),  # после D2-1 у бухгалтера только totals_only
    ],
)
async def test_item_card_supplier_price_follows_the_role_even_if_erp_sent_it(
    web: Web, be: Any, check: ContractChecker, role: str, sees_price: bool
) -> None:
    """Каталог ролей решает, кто видит цены; ERP присылает цену всегда (как администратору)."""
    await web.login([role])
    mock(be).get(f"{API}/catalog/items/4/").mock(return_value=httpx.Response(200, json=ITEM_DETAIL))

    response = await web.client.get("/api/v1/erp/catalog/items/4")

    assert response.status_code == 200
    check(response, "/erp/catalog/items/{id}", "get")
    body = response.json()
    assert body["prices_visible"] is sees_price
    if sees_price:
        assert body["offers"][0]["price"] == {"amount": "12.50", "currency": "USD"}
    else:
        assert body["offers"][0]["price"] is None
        assert "12.50" not in response.text
    assert body["offers"][0]["quota_qty"] == 500
    assert body["offers"][0]["validity"] == "ok"
    assert [(d["id"], d["title"], d["kind"]) for d in body["tech_docs"]] == [
        ("5", "Паспорт кабеля", "certificate")
    ]


async def test_item_card_passes_both_completeness_groups(
    web: Web, be: Any, check: ContractChecker
) -> None:
    """МХИК-1: «для публикации» и «к продаже» — два списка; второй публикацию не закрывает."""
    await web.login(["SUPPLY"])
    foreign = {
        **ITEM_DETAIL,
        "publish": {"publishable": True, "missing": [], "sale_missing": ["mxik_code"]},
    }
    mock(be).get(f"{API}/catalog/items/4/").mock(return_value=httpx.Response(200, json=foreign))

    response = await web.client.get("/api/v1/erp/catalog/items/4")

    check(response, "/erp/catalog/items/{id}", "get")
    assert response.json()["publish"] == {
        "publishable": True,
        "missing": [],
        "sale_missing": ["mxik_code"],
    }


async def test_item_card_passes_what_the_partner_gets_on_publishing(
    web: Web, be: Any, check: ContractChecker
) -> None:
    """OUT-A2: письмо партнёру названо до «Опубликовать»; старый ERP без поля — null."""
    await web.login(["SUPPLY"])
    told = {
        "code": "partner_card_published",
        "title": "Карточка опубликована",
        "attachment_pdf": False,
        "recipients": [
            {"name": "Демо Партнёр", "address": "p@vendor.example", "channels": ["email"]}
        ],
        "reaches_nobody": False,
    }
    route = mock(be).get(f"{API}/catalog/items/4/")
    route.mock(return_value=httpx.Response(200, json={**ITEM_DETAIL, "client_receives": told}))

    response = await web.client.get("/api/v1/erp/catalog/items/4")

    check(response, "/erp/catalog/items/{id}", "get")
    assert response.json()["client_receives"] == told
    letter = {
        "sent_at": "2026-11-20T09:00:00Z",
        "decision": "published",
        "recipients": ["Демо"],
        "mail": {"state": "failed", "reason": "refused", "queued_on": None},  # SEND-TRUE-2
    }
    route.mock(return_value=httpx.Response(200, json={**ITEM_DETAIL, "partner_letter": letter}))
    later = await web.client.get("/api/v1/erp/catalog/items/4")
    check(later, "/erp/catalog/items/{id}", "get")
    assert later.json()["partner_letter"] == letter
    route.mock(return_value=httpx.Response(200, json=ITEM_DETAIL))
    assert (await web.client.get("/api/v1/erp/catalog/items/4")).json()["client_receives"] is None


async def test_item_card_without_sale_list_from_older_erp_is_empty(web: Web, be: Any) -> None:
    await web.login(["SUPPLY"])
    older = {**ITEM_DETAIL, "publish": {"publishable": True, "missing": []}}
    mock(be).get(f"{API}/catalog/items/4/").mock(return_value=httpx.Response(200, json=older))

    response = await web.client.get("/api/v1/erp/catalog/items/4")

    assert response.json()["publish"]["sale_missing"] == []


async def test_item_card_hides_price_when_erp_itself_withholds_it(web: Web, be: Any) -> None:
    await web.login(["SUPPLY"])
    cut = {**ITEM_DETAIL, "prices_visible": False, "offers": [{**OFFER, "price": None}]}
    mock(be).get(f"{API}/catalog/items/4/").mock(return_value=httpx.Response(200, json=cut))

    body = (await web.client.get("/api/v1/erp/catalog/items/4")).json()

    assert body["prices_visible"] is False
    assert body["offers"][0]["price"] is None


async def test_item_create_and_update_translate_ids_and_report_erp_refusals(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["ENGINEER"])
    router = mock(be)
    post = router.post(f"{API}/catalog/items/").mock(
        return_value=httpx.Response(201, json={**ITEM_DETAIL, "offers": []})
    )
    patch = router.patch(f"{API}/catalog/items/4/").mock(
        return_value=httpx.Response(200, json={**ITEM_DETAIL, "offers": []})
    )

    created = await call(
        web,
        "POST",
        "/erp/catalog/items",
        {
            "name": "Реле",
            "kind": "service_time",
            "unit_id": "1",
            "category_id": "2",
            "vat_rate": "12.00",
        },
    )
    assert created.status_code == 201
    check(created, "/erp/catalog/items", "post")
    assert body_of(post) == {
        "name": "Реле",
        "kind": "service_time",
        "unit_id": 1,
        "category_id": 2,
        "vat_rate": "12.00",
    }

    cleared = await call(web, "PATCH", "/erp/catalog/items/4", {"vat_rate": None, "unit_id": None})
    assert cleared.status_code == 200
    check(cleared, "/erp/catalog/items/{id}", "patch")
    assert body_of(patch) == {"vat_rate": None, "unit_id": None}

    router.patch(f"{API}/catalog/items/4/").mock(
        return_value=httpx.Response(400, json={"detail": "VAT_RATE_INVALID"})
    )
    refused = await call(web, "PATCH", "/erp/catalog/items/4", {"vat_rate": "999"})
    assert refused.status_code == 422
    assert refused.json()["details"]["fields"] == ["vat_rate"]
    assert refused.json()["details"]["reason"] == "vat_rate_invalid"

    empty = await call(web, "PATCH", "/erp/catalog/items/4", {})
    assert empty.status_code == 422


async def test_erp_role_refusal_is_forbidden_from_erp_not_a_server_error(web: Web, be: Any) -> None:
    await web.login(["SUPPLY"])
    mock(be).post(f"{API}/catalog/items/").mock(
        return_value=httpx.Response(403, json={"detail": "ROLE_NOT_PERMITTED"})
    )
    response = await call(web, "POST", "/erp/catalog/items", {"name": "Х", "kind": "stock"})
    assert response.status_code == 403
    assert response.json()["source"] == "erp"
    assert response.json()["details"]["backend_code"] == "ROLE_NOT_PERMITTED"


# --- поставщики -------------------------------------------------------------------------------


async def test_suppliers_list_and_card_cut_prices_for_roles_without_the_field(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["ENGINEER"])
    router = mock(be)
    router.get(f"{API}/catalog/suppliers/").mock(
        return_value=httpx.Response(200, json=page([SUPPLIER]))
    )
    router.get(f"{API}/catalog/suppliers/9/").mock(
        return_value=httpx.Response(
            200,
            json={
                **SUPPLIER,
                "contact_person": "Менеджер",
                "phone": "+998 00 000 00 00",
                "email": "s@example.test",
                "website": "",
                "legal_address": "Ташкент",
                "offers": [OFFER],
                "prices_visible": True,
                "brands": [{"id": 2, "name": "Аквилон"}],
                "manufactured_brands": [],
            },
        )
    )

    listed = await web.client.get("/api/v1/erp/catalog/suppliers", params={"q": "север"})
    assert listed.status_code == 200
    check(listed, "/erp/catalog/suppliers", "get")
    assert listed.json()["items"][0]["expiring_count"] == 1

    card = await web.client.get("/api/v1/erp/catalog/suppliers/9")
    assert card.status_code == 200
    check(card, "/erp/catalog/suppliers/{id}", "get")
    assert card.json()["prices_visible"] is False
    assert card.json()["offers"][0]["price"] is None
    assert "12.50" not in card.text
    assert card.json()["offers"][0]["valid_until"] == "2026-12-31"


async def test_offer_update_forwards_terms_and_keeps_the_price_cut(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["ENGINEER"])
    route = (
        mock(be)
        .patch(f"{API}/catalog/suppliers/9/offers/31/")
        .mock(return_value=httpx.Response(200, json=OFFER))
    )

    response = await call(
        web,
        "PATCH",
        "/erp/catalog/suppliers/9/offers/31",
        {"quota_qty": 250, "valid_until": "2027-01-31", "stock_status": None},
    )

    assert response.status_code == 200
    check(response, "/erp/catalog/suppliers/{id}/offers/{offer_id}", "patch")
    assert response.json()["price"] is None  # у гл. инженера нет supplier_prices
    assert body_of(route) == {"quota_qty": 250, "valid_until": "2027-01-31", "stock_status": None}


async def test_offer_price_without_the_right_is_refused_before_erp(web: Web, be: Any) -> None:
    await web.login(["ENGINEER"])  # у гл. инженера нет supplier_prices
    route = (
        mock(be)
        .patch(f"{API}/catalog/suppliers/9/offers/31/")
        .mock(return_value=httpx.Response(200, json=OFFER))
    )
    response = await call(
        web,
        "PATCH",
        "/erp/catalog/suppliers/9/offers/31",
        {"price": {"amount": "1.00", "currency": "USD"}},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"
    assert response.json()["details"]["restricted"] == "supplier_prices"
    assert not route.called


async def test_offer_price_with_the_right_goes_to_erp(web: Web, be: Any) -> None:
    await web.login(["SUPPLY"])
    route = (
        mock(be)
        .patch(f"{API}/catalog/suppliers/9/offers/31/")
        .mock(return_value=httpx.Response(200, json=OFFER))
    )
    response = await call(
        web,
        "PATCH",
        "/erp/catalog/suppliers/9/offers/31",
        {"price": {"amount": "1.00", "currency": "USD"}},
    )
    assert response.status_code == 200
    assert route.called
    assert response.json()["price"] == {"amount": "12.50", "currency": "USD"}


async def test_offer_price_refusal_by_erp_is_still_forwarded_as_forbidden(
    web: Web, be: Any
) -> None:
    await web.login(["SUPPLY"])
    mock(be).patch(f"{API}/catalog/suppliers/9/offers/31/").mock(
        return_value=httpx.Response(403, json={"detail": "SUPPLIER_PRICES_REQUIRED"})
    )
    response = await call(
        web,
        "PATCH",
        "/erp/catalog/suppliers/9/offers/31",
        {"price": {"amount": "1.00", "currency": "USD"}},
    )
    assert response.status_code == 403
    assert response.json()["details"]["backend_code"] == "SUPPLIER_PRICES_REQUIRED"


# --- бригады ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("roles", "sees_rate"),
    [
        (["SUPPLY"], True),  # cost_margin
        (["DIRECTOR"], True),
        (["ENGINEER"], True),  # erp.calc.services
        (["MANAGER"], False),
        (["ACCOUNTANT"], False),
        ([custom(70, "Каталог без полей", {"erp.stock": "full"})], False),
    ],
)
async def test_brigade_rate_is_for_cost_margin_or_services_zone_only(
    web: Web, be: Any, check: ContractChecker, roles: list[Any], sees_rate: bool
) -> None:
    await web.login(roles)
    mock(be).get(f"{API}/catalog/brigades/").mock(
        return_value=httpx.Response(200, json=page([BRIGADE]))
    )

    response = await web.client.get("/api/v1/erp/catalog/brigades", params={"kind": "brigade"})

    assert response.status_code == 200
    check(response, "/erp/catalog/brigades", "get")
    row = response.json()["items"][0]
    assert row["rate_visible"] is sees_rate
    assert (row["rate"] is not None) is sees_rate
    if not sees_rate:
        assert "800000" not in response.text
    assert row["headcount"] == 4


async def test_brigade_create_and_update_pass_rate_and_deactivate(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["ENGINEER"])
    router = mock(be)
    post = router.post(f"{API}/catalog/brigades/").mock(
        return_value=httpx.Response(201, json=BRIGADE)
    )
    patch = router.patch(f"{API}/catalog/brigades/3/").mock(
        return_value=httpx.Response(200, json={**BRIGADE, "is_active": False})
    )

    created = await call(
        web,
        "POST",
        "/erp/catalog/brigades",
        {"name": "Бригада", "headcount": 4, "rate": {"amount": "800000", "currency": "UZS"}},
    )
    assert created.status_code == 201
    check(created, "/erp/catalog/brigades", "post")
    assert body_of(post)["rate"] == {"amount": "800000", "currency": "UZS"}

    off = await call(web, "PATCH", "/erp/catalog/brigades/3", {"is_active": False, "rate": None})
    assert off.status_code == 200
    assert off.json()["is_active"] is False
    check(off, "/erp/catalog/brigades/{id}", "patch")
    assert body_of(patch) == {"is_active": False, "rate": None}

    router.post(f"{API}/catalog/brigades/").mock(
        return_value=httpx.Response(403, json={"detail": "CREW_RATES_REQUIRED"})
    )
    refused = await call(
        web,
        "POST",
        "/erp/catalog/brigades",
        {"name": "Б", "rate": {"amount": "1", "currency": "UZS"}},
    )
    assert refused.status_code == 403


# --- запросы на категории ---------------------------------------------------------------------

REQUEST = {
    "id": 12,
    "company": 1,
    "company_name": "Своя компания",
    "requested_by_email": "supply@example.test",
    "proposed_name": "Кабельные лотки",
    "parent": None,
    "parent_name": "",
    "domain_type": None,
    "domain_type_code": "",
    "justification": "Не нашёл подходящей",
    "status": "PENDING",
    "resulting_category": None,
    "resulting_category_name": "",
    "review_notes": "",
    "reviewed_at": None,
    "created_at": "2026-10-28T09:00:00Z",
}


async def test_category_request_is_submitted_by_the_stock_holder_and_listed(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    router = mock(be)
    post = router.post(f"{API}/catalog/category-requests/").mock(
        return_value=httpx.Response(201, json=REQUEST)
    )
    router.get(f"{API}/catalog/category-requests/").mock(
        return_value=httpx.Response(200, json=page([REQUEST]))
    )

    created = await call(
        web,
        "POST",
        "/erp/catalog/category-requests",
        {"name": " Кабельные лотки ", "parent_id": "2", "justification": "Не нашёл подходящей"},
    )
    assert created.status_code == 201
    check(created, "/erp/catalog/category-requests", "post")
    assert body_of(post) == {
        "proposed_name": "Кабельные лотки",
        "parent": 2,
        "justification": "Не нашёл подходящей",
    }

    listed = await web.client.get(
        "/api/v1/erp/catalog/category-requests", params={"status": "pending"}
    )
    assert listed.status_code == 200
    check(listed, "/erp/catalog/category-requests", "get")
    assert listed.json()["items"][0]["proposed_name"] == "Кабельные лотки"
    assert dict(router.calls.last.request.url.params)["status"] == "PENDING"


async def test_duplicate_pending_request_is_a_conflict(web: Web, be: Any) -> None:
    await web.login(["SUPPLY"])
    mock(be).post(f"{API}/catalog/category-requests/").mock(
        return_value=httpx.Response(400, json={"detail": "CATEGORY_REQUEST_ALREADY_PENDING"})
    )
    response = await call(
        web, "POST", "/erp/catalog/category-requests", {"name": "Кабельные лотки"}
    )
    assert response.status_code == 409
    assert response.json()["code"] == "CONFLICT"
    assert response.json()["details"]["reason"] == "already_pending"


# --- справочники ------------------------------------------------------------------------------


async def test_lookups_collect_units_categories_currencies_and_countries(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["ENGINEER"])
    router = mock(be)
    router.get(f"{API}/master-data/units/").mock(
        return_value=httpx.Response(200, json=[{"id": 1, "code": "pcs", "name": "шт"}])
    )
    router.get(f"{API}/catalog/categories/").mock(
        return_value=httpx.Response(
            200,
            json=page(
                [{"id": 2, "name": "Электро", "parent": None, "domain_type": 1, "icon": None}]
            ),
        )
    )
    router.get(f"{API}/master-data/currencies/").mock(
        return_value=httpx.Response(200, json=[{"id": 1, "code": "USD", "symbol": "$"}])
    )
    router.get(f"{API}/master-data/countries/").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "id": 3,
                    "code": "UZ",
                    "name": "Узбекистан",
                    "name_uz": "O‘zbekiston",
                    "name_en": "Uzbekistan",
                }
            ],
        )
    )
    router.get(f"{API}/master-data/delivery-basis/").mock(
        return_value=httpx.Response(
            200, json=page([{"id": 1, "code": "FCA", "name": "Free Carrier"}])
        )
    )
    router.get(f"{API}/catalog/document-kinds/").mock(
        return_value=httpx.Response(
            200,
            json=page(
                [
                    {
                        "id": 1,
                        "code": "certificate",
                        "name": "Сертификат соответствия",
                        "name_uz": "Muvofiqlik sertifikati",
                        "name_en": "",
                        "has_validity": True,
                        "client_visible_default": True,
                        "sort_order": 10,
                    }
                ]
            ),
        )
    )

    response = await web.client.get("/api/v1/erp/catalog/lookups")

    assert response.status_code == 200
    check(response, "/erp/catalog/lookups", "get")
    body = response.json()
    assert body["units"] == [{"id": "1", "code": "pcs", "name": "шт"}]
    assert body["categories"] == [{"id": "2", "name": "Электро", "parent_id": None}]
    assert body["currencies"] == [{"code": "USD", "symbol": "$"}]
    # Название на языке интерфейса выбирает экран (план справочников, PR 6)
    assert body["countries"] == [
        {
            "id": "3",
            "name": "Узбекистан",
            "names": {"ru": "Узбекистан", "uz": "O‘zbekiston", "en": "Uzbekistan"},
        }
    ]
    assert body["delivery_bases"] == [{"code": "FCA", "name": "Free Carrier"}]
    assert body["document_kinds"] == [
        {
            "code": "certificate",
            "name": "Сертификат соответствия",
            # название на языке интерфейса выбирает экран; пустое английское — русское
            "names": {
                "ru": "Сертификат соответствия",
                "uz": "Muvofiqlik sertifikati",
                "en": "",
            },
            "has_validity": True,
            "client_visible_default": True,
        }
    ]


HS = {
    "id": 8,
    "code": "8536",
    "name": "Аппаратура для коммутации",
    "unit_name": "кг",
    "extra_unit_name": "",
    "level": 4,
    "valid_from": None,
    "valid_until": None,
    "is_active": True,
    "source": "manual",
}


async def test_hs_codes_exchange_rates_and_manufacturers(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    router = mock(be)
    router.get(f"{API}/master-data/hs-codes/").mock(
        return_value=httpx.Response(200, json=page([HS]))
    )
    post = router.post(f"{API}/master-data/hs-codes/").mock(
        return_value=httpx.Response(201, json=HS)
    )
    router.patch(f"{API}/master-data/hs-codes/8/").mock(
        return_value=httpx.Response(200, json={**HS, "is_active": False})
    )
    router.get(f"{API}/exchange-rates/").mock(
        return_value=httpx.Response(
            200,
            json=page(
                [
                    {
                        "id": 1,
                        "currency": "USD",
                        "rate_to_uzs": "12650.5",
                        "rate_date": "2026-10-28",
                        "source": "CBU",
                    }
                ]
            ),
        )
    )
    brand = {
        "id": 2,
        "name": "Brand",
        "country": 3,
        "country_name": "Узбекистан",
        "website": "",
        "company": 9,
        "company_name": "АО «Пример Логистик»",
        "company_roles": ["MANUFACTURER", "SUPPLIER"],
        "products_count": 12,
        "is_active": True,
    }
    router.get(f"{API}/catalog/manufacturers/").mock(
        return_value=httpx.Response(200, json=page([brand]))
    )
    mpost = router.post(f"{API}/catalog/manufacturers/").mock(
        return_value=httpx.Response(201, json=brand)
    )
    router.patch(f"{API}/catalog/manufacturers/2/").mock(
        return_value=httpx.Response(200, json={**brand, "is_active": False})
    )

    listed = await web.client.get(
        "/api/v1/erp/catalog/hs-codes", params={"q": "85", "level": 4, "active": True}
    )
    check(listed, "/erp/catalog/hs-codes", "get")
    assert listed.json()["items"][0]["code"] == "8536"
    assert dict(router.calls.last.request.url.params) == {
        "q": "85",
        "level": "4",
        "active": "1",
        "page": "1",
        "page_size": "25",
    }
    created = await call(
        web, "POST", "/erp/catalog/hs-codes", {"code": "8536", "name": "Аппаратура"}
    )
    check(created, "/erp/catalog/hs-codes", "post")
    assert body_of(post) == {"code": "8536", "name": "Аппаратура"}
    closed = await call(web, "PATCH", "/erp/catalog/hs-codes/8", {"valid_until": "2026-10-27"})
    check(closed, "/erp/catalog/hs-codes/{id}", "patch")
    assert closed.json()["is_active"] is False

    rates = await web.client.get("/api/v1/erp/catalog/exchange-rates", params={"currency": "usd"})
    check(rates, "/erp/catalog/exchange-rates", "get")
    assert rates.json()["items"][0]["source"] == "CBU"

    brands = await web.client.get("/api/v1/erp/catalog/manufacturers", params={"q": "br"})
    check(brands, "/erp/catalog/manufacturers", "get")
    assert dict(router.calls.last.request.url.params)["search"] == "br"
    row = brands.json()["items"][0]
    assert (row["company_id"], row["company_name"], row["products_count"]) == (
        "9",
        "АО «Пример Логистик»",
        12,
    )
    assert row["company_roles"] == ["MANUFACTURER", "SUPPLIER"]
    made = await call(
        web, "POST", "/erp/catalog/manufacturers", {"name": "Brand", "country_id": "3"}
    )
    check(made, "/erp/catalog/manufacturers", "post")
    assert body_of(mpost) == {"name": "Brand", "country": 3}
    off = await call(
        web, "PATCH", "/erp/catalog/manufacturers/2", {"is_active": False, "country_id": None}
    )
    check(off, "/erp/catalog/manufacturers/{id}", "patch")


async def test_duplicate_reference_rows_are_conflicts_with_a_reason(web: Web, be: Any) -> None:
    await web.login(["SUPPLY"])
    router = mock(be)
    router.post(f"{API}/master-data/hs-codes/").mock(
        return_value=httpx.Response(409, json={"detail": "HS_CODE_EXISTS"})
    )
    router.post(f"{API}/catalog/manufacturers/").mock(
        return_value=httpx.Response(400, json={"detail": "MANUFACTURER_EXISTS"})
    )

    hs = await call(web, "POST", "/erp/catalog/hs-codes", {"code": "8536", "name": "x"})
    assert hs.status_code == 409
    assert hs.json()["details"]["reason"] == "hs_code_exists"
    brand = await call(web, "POST", "/erp/catalog/manufacturers", {"name": "Brand"})
    assert brand.status_code == 409
    assert brand.json()["details"]["reason"] == "manufacturer_exists"

    # CATALOG-CARD-STD: ERP называет бренд-двойник, экран выбирает его, а не заводит второй
    router.post(f"{API}/catalog/manufacturers/").mock(
        return_value=httpx.Response(
            400,
            json={
                "detail": "MANUFACTURER_EXISTS",
                "existing_id": 7,
                "existing": {"id": 7, "name": "Demo Brand"},
            },
        )
    )
    twin = await call(web, "POST", "/erp/catalog/manufacturers", {"name": " demo  brand"})
    assert twin.status_code == 409
    assert twin.json()["details"]["existing_id"] == "7"
    assert twin.json()["details"]["existing"] == {"id": 7, "name": "Demo Brand"}

    router.post(f"{API}/master-data/hs-codes/").mock(
        return_value=httpx.Response(400, json={"detail": "HS_CODE_INVALID"})
    )
    bad = await call(web, "POST", "/erp/catalog/hs-codes", {"code": "853", "name": "x"})
    assert bad.status_code == 422
    assert bad.json()["details"]["fields"] == ["code"]


async def test_erp_outage_is_service_unavailable(web: Web, be: Any) -> None:
    await web.login(["SUPPLY"])
    mock(be).get(f"{API}/catalog/items/").mock(side_effect=httpx.ConnectError("down"))
    response = await web.client.get("/api/v1/erp/catalog/items")
    assert response.status_code == 503


async def test_lookups_skip_a_document_kind_with_a_code_outside_the_contract_pattern(
    web: Web, be: Any, check: ContractChecker
) -> None:
    """Вид с кодом `ISO9001` не валит справочники форм: он пропущен, в логе — предупреждение."""
    await web.login(["ENGINEER"])
    router = mock(be)
    for path in (
        "master-data/units/",
        "catalog/categories/",
        "master-data/currencies/",
        "master-data/countries/",
        "master-data/delivery-basis/",
    ):
        router.get(f"{API}/{path}").mock(return_value=httpx.Response(200, json=[]))
    kind = {"has_validity": False, "client_visible_default": False, "sort_order": 1}
    router.get(f"{API}/catalog/document-kinds/").mock(
        return_value=httpx.Response(
            200,
            json=page(
                [
                    {"id": 1, "code": "ISO9001", "name": "Сертификат ISO", **kind},
                    {"id": 2, "code": "iso-9001", "name": "Сертификат ISO, строчный", **kind},
                    {"id": 3, "code": "x" * 40, "name": "Слишком длинный", **kind},
                ]
            ),
        )
    )

    response = await web.client.get("/api/v1/erp/catalog/lookups")

    assert response.status_code == 200
    check(response, "/erp/catalog/lookups", "get")
    assert [k["code"] for k in response.json()["document_kinds"]] == ["iso-9001"]


# --- план 1.8: МХИК (ИКПУ) ------------------------------------------------------------------------

MXIK_CODE = "08544001001000000"


async def test_mxik_search_and_card_and_manual_code(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    router = mock(be)
    hit = {
        "code": MXIK_CODE,
        "name": "Кабели силовые",
        "group": "Кабели",
        "path": "Кабели › Кабельная продукция",
        "unit": "метр",
        "package": "барабан",
    }
    router.get(f"{API}/master-data/mxik/").mock(
        return_value=httpx.Response(200, json={"results": [hit]})
    )
    found = await web.client.get("/api/v1/erp/catalog/mxik", params={"q": "кабель"})
    assert found.status_code == 200, found.json()
    check(found, "/erp/catalog/mxik", "get")
    assert found.json() == {"items": [hit]}

    mxik = {"code": MXIK_CODE, "name": "Кабели силовые", "unit": "метр", "package": "барабан"}
    router.get(f"{API}/catalog/items/4/").mock(
        return_value=httpx.Response(200, json={**ITEM_DETAIL, "mxik": mxik})
    )
    card = await web.client.get("/api/v1/erp/catalog/items/4")
    check(card, "/erp/catalog/items/{id}", "get")
    assert card.json()["mxik"] == mxik

    router.get(f"{API}/catalog/items/4/").mock(
        return_value=httpx.Response(200, json={**ITEM_DETAIL, "mxik": None})
    )
    empty = await web.client.get("/api/v1/erp/catalog/items/4")
    check(empty, "/erp/catalog/items/{id}", "get")
    assert empty.json()["mxik"] is None, "без кода — null"

    patch = router.patch(f"{API}/catalog/items/4/").mock(
        return_value=httpx.Response(200, json={**ITEM_DETAIL, "offers": []})
    )
    manual = await call(web, "PATCH", "/erp/catalog/items/4", {"mxik_code": MXIK_CODE})
    assert manual.status_code == 200
    assert body_of(patch) == {"mxik_code": MXIK_CODE}
    bad = await call(web, "PATCH", "/erp/catalog/items/4", {"mxik_code": "0854"})
    assert bad.status_code == 422


async def test_mxik_classifier_down_is_503_with_a_reason(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    mock(be).get(f"{API}/master-data/mxik/").mock(
        return_value=httpx.Response(503, json={"detail": "MXIK_UNAVAILABLE"})
    )
    response = await web.client.get("/api/v1/erp/catalog/mxik", params={"q": "кабель"})
    assert response.status_code == 503
    check(response, "/erp/catalog/mxik", "get")
    assert response.json()["details"]["reason"] == "mxik_unavailable"


async def test_confirm_offers_on_behalf_goes_to_erp_with_the_source(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    route = (
        mock(be)
        .post(f"{API}/catalog/suppliers/9/offers/confirm/")
        .mock(return_value=httpx.Response(200, json={"confirmed": 2, "expired": 1}))
    )
    body = {
        "offer_ids": ["31", "32"],
        "channel": "email",
        "from_name": "Отдел продаж",
        "occurred_on": "2026-11-29",
    }

    response = await call(web, "POST", "/erp/catalog/suppliers/9/offers/confirm", body)

    assert response.status_code == 200, response.json()
    check(response, "/erp/catalog/suppliers/{id}/offers/confirm", "post")
    assert response.json() == {"confirmed": 2, "expired": 1}
    assert body_of(route) == {
        "offer_ids": [31, 32],
        "channel": "email",
        "from_name": "Отдел продаж",
        "occurred_on": "2026-11-29",
    }


async def test_confirm_all_offers_sends_no_list_and_needs_the_price_field(
    web: Web, be: Any
) -> None:
    source = {"channel": "phone", "from_name": "Иванов И.", "occurred_on": "2026-11-29"}
    await web.login(["ENGINEER"])  # у гл. инженера нет supplier_prices
    route = (
        mock(be)
        .post(f"{API}/catalog/suppliers/9/offers/confirm/")
        .mock(return_value=httpx.Response(200, json={"confirmed": 0, "expired": 0}))
    )
    refused = await call(web, "POST", "/erp/catalog/suppliers/9/offers/confirm", source)
    assert refused.status_code == 403
    assert not route.called

    await web.login(["SUPPLY"])
    allowed = await call(web, "POST", "/erp/catalog/suppliers/9/offers/confirm", source)
    assert allowed.status_code == 200
    assert "offer_ids" not in body_of(route)
    bad = await call(
        web, "POST", "/erp/catalog/suppliers/9/offers/confirm", {**source, "channel": "fax"}
    )
    assert bad.status_code == 422


def test_an_archived_card_refusal_says_what_to_do_next() -> None:
    """Архивная карточка в новой строке: 422 по полю `product_id` и словами, что делать дальше."""
    from app.api.erp_calc import calc_error
    from app.clients.erp_company import erp_error

    for error in (erp_error, calc_error):
        refused = error(httpx.Response(400, json={"detail": "PRODUCT_ARCHIVED"}))
        assert refused.status_code == 422
        assert (refused.body.details or {})["fields"] == ["product_id"]
        assert (refused.body.details or {})["reason"] == "product_archived"
        assert "Верните её из архива" in refused.body.message


async def test_review_batches_go_to_erp_and_keep_every_refusal(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    router = mock(be)
    report = {
        "done": [4],
        "skipped": [
            {
                "product_id": 5,
                "name": "Болт",
                "error": "PRODUCT_INCOMPLETE",
                "missing": ["category"],
            },
            {"product_id": 6, "name": None, "error": "SOMETHING_NEW", "missing": []},
        ],
    }
    cases: tuple[tuple[str, dict[str, object], dict[str, object]], ...] = (
        ("bulk-category", {"ids": ["4", "5", "6"], "category_id": "3"}, {"category_id": 3}),
        ("bulk-publish", {"ids": ["4", "5", "6"]}, {}),
        ("bulk-return", {"ids": ["4", "5", "6"], "reason": " Фото "}, {"reason": "Фото"}),
    )
    for action, body, extra in cases:
        route = router.post(f"{API}/catalog/items/{action}/").mock(
            return_value=httpx.Response(200, json=report)
        )
        done = await call(web, "POST", f"/erp/catalog/items/{action}", body)
        assert done.status_code == 200, done.text
        check(done, f"/erp/catalog/items/{action}", "post")
        assert body_of(route) == {"ids": [4, 5, 6], **extra}
        assert done.json()["done"] == ["4"]
        assert [(r["product_id"], r["error"], r["missing"]) for r in done.json()["skipped"]] == [
            ("5", "product_incomplete", ["category"]),
            ("6", "refused", []),
        ]
    many = {"ids": [str(n) for n in range(1, 502)]}
    assert (await call(web, "POST", "/erp/catalog/items/bulk-publish", many)).status_code == 422
    no_reason = {"ids": ["4"], "reason": ""}
    assert (await call(web, "POST", "/erp/catalog/items/bulk-return", no_reason)).status_code == 422


async def test_review_scope_and_preview_answer_by_the_contract(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    router = mock(be)
    scope = router.get(f"{API}/catalog/items/review-scope/").mock(
        return_value=httpx.Response(
            200,
            json={
                "partners": [{"id": 9, "name": "Завод Север", "count": 2}],
                "ids": [4, 5],
                "can_edit": True,
                "can_publish": False,
            },
        )
    )
    got = await call(web, "GET", "/erp/catalog/review-scope?partner_id=9")
    check(got, "/erp/catalog/review-scope", "get")
    assert scope.calls.last.request.url.params["partner"] == "9"
    assert got.json() == {
        "partners": [{"id": "9", "name": "Завод Север", "count": 2}],
        "ids": ["4", "5"],
        "can_edit": True,
        "can_publish": False,
    }
    receives = {
        "code": "partner_card_published",
        "title": "Опубликованы карточки: 2",
        "attachment_pdf": False,
        "recipients": [{"name": "Контакт", "address": "a@plant.example", "channels": ["email"]}],
        "reaches_nobody": False,
        "unreachable": [],
    }
    router.post(f"{API}/catalog/items/bulk-decision-preview/").mock(
        return_value=httpx.Response(
            200,
            json={
                "count": 2,
                "partners": [
                    {
                        "partner": {"id": 9, "name": "Завод Север"},
                        "count": 2,
                        "client_receives": receives,
                    }
                ],
                "skipped": [
                    {
                        "product_id": 6,
                        "name": "Кружка",
                        "error": "PRODUCT_INCOMPLETE",
                        "missing": ["category"],
                    }
                ],
            },
        )
    )
    preview = await call(
        web,
        "POST",
        "/erp/catalog/items/bulk-decision-preview",
        {"ids": ["4", "5"], "decision": "published"},
    )
    assert preview.status_code == 200, preview.text
    check(preview, "/erp/catalog/items/bulk-decision-preview", "post")
    assert preview.json()["partners"][0]["client_receives"]["title"] == "Опубликованы карточки: 2"
    assert preview.json()["skipped"] == [
        {
            "product_id": "6",
            "name": "Кружка",
            "error": "product_incomplete",
            "missing": ["category"],
        }
    ]

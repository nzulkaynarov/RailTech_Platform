"""Расчёт по заявке (D2-1, контракт 0.24.0, тег `calc`): `/erp/calc*` поверх ERP `/api/v1/calc/*`.

ERP — на respx; ответы BFF сверяются со схемами platform-bff.yaml. Решения (зона строки, визы,
«Расчёт готов») — за ERP: здесь проверяются доступ к разделам каталога (403 до ERP), поиск заявки по
номеру ЗВ, вырезание полей `cost_margin`, `totals_only`, `supplier_prices`, перевод ошибок ERP и
разбор ответа ИИ-разбора.
"""

import json
from typing import Any
from urllib.parse import quote

import httpx
import pytest
import respx

from tests.backends import Backends
from tests.conftest import ContractChecker, Web
from tests.consts import CRM_URL, ERP_URL
from tests.roles import custom

API = f"{ERP_URL}/api/v1"
CALC = f"{API}/calc"
NUMBER = "ЗВ-2026-104"
ENCODED = "%D0%97%D0%92-2026-104"


def deal(**extra: Any) -> dict[str, Any]:
    return {
        "id": 104,
        "number": NUMBER,
        "title": "Насосные агрегаты",
        "created_at": "2026-10-20T09:00:00+05:00",
        "stage_code": "CALCULATING",
        "client_name": "ООО Пример Логистик",
        "manager_name": "Демо Менеджеров",
        **extra,
    }


def task_row(**extra: Any) -> dict[str, Any]:
    return {
        "deal": deal(),
        "letter_number": "ВХ-104/26",
        "due": "2026-10-30",
        "state": "in_progress",
        "lines": 2,
        "visas": {"stock": "none", "supply": "done", "engineer": "waiting"},
        "assignees": [
            {"crm_user_id": 11, "zone": "goods", "name": "Демо Снабженцев"},
            {"crm_user_id": 12, "zone": "services", "name": None},
        ],
        **extra,
    }


def line(**extra: Any) -> dict[str, Any]:
    return {
        "id": 7,
        "position": 1,
        "name": "Насос центробежный Н65 1/11",
        "article": "НЦ-Н65-11",
        "product_id": 3,
        "product_name": "Насос центробежный Н65 1/11",
        "kind": "goods_to_order",
        "zone": "goods",
        "quantity": 2,
        "unit": "шт.",
        "stock": {"on_hand": 1, "cell": None, "reserved": None},
        "supplier": {
            "name": "ООО Вымышленный Поставщик",
            "lead_days": 45,
            "min_order_qty": 1,
            "price_valid_until": "2026-12-31",
            "offer_price": "90000000.00",
            "offer_currency": "UZS",
        },
        "lead_days": 45,
        "purchase_price": "90000000.00",
        "purchase_currency": "UZS",
        "crew_rate": None,
        "crew_days": None,
        "cost": "90000000.00",
        "client_price": "99000000.00",
        "price_mode": "margin",
        "margin_target_pct": "9.1",
        "markup_pct": "10.0",
        "margin_pct": "9.1",
        "margin_below": False,
        "visa": {"by": "Демо Снабженцев", "at": "2026-10-27T10:00:00+00:00"},
        "group": "supply",
        "can_edit": True,
        **extra,
    }


def service_line() -> dict[str, Any]:
    return line(
        id=8,
        name="Монтаж насосного агрегата",
        article="",
        product_id=None,
        product_name=None,
        kind="service",
        zone="services",
        stock={"on_hand": None, "cell": None, "reserved": None},
        supplier=None,
        lead_days=None,
        purchase_price=None,
        crew_rate="1500000.00",
        crew_days="3.0",
        cost="4500000.00",
        client_price="5400000.00",
        markup_pct="20.0",
        visa=None,
        group="engineer",
        can_edit=False,
    )


def sheet(**extra: Any) -> dict[str, Any]:
    return {
        "deal": deal(),
        "task": {
            "letter_number": "ВХ-104/26",
            "letter_subject": "Запрос КП",
            "resolution_text": "Рассчитать до пятницы, маржа не ниже 15%",
            "decided_at": "2026-10-27T06:30:00+00:00",
            "decided_by_name": "Демо Директоров",
            "due": "2026-10-30",
            "min_margin_pct": "15.00",
            "assignees": task_row()["assignees"],
        },
        "request": {"text": "Нужны 2 насосных агрегата", "lines": 0},
        "quote": {
            "id": 5,
            "version": 1,
            "number": None,
            "state": "in_progress",
            "director_comment": None,
            "vat_rate": "12.00",
        },
        "lines": [line(), service_line()],
        "totals": {
            "purchase": "189000000.00",
            "client": "208800000.00",
            "markup_pct": "10.5",
            "margin_pct": "9.5",
            "deal_margin_pct": "8.96",
            "threshold_pct": "9.0",
            "margin_below": True,
            "target_pct": "9.1",
            "rounding_step": "1000",
            "vat_included": False,
        },
        "visas": {
            "stock": {"state": "none", "total": 0, "signed": 0, "by": []},
            "supply": {"state": "done", "total": 1, "signed": 1, "by": ["Демо Снабженцев"]},
            "engineer": {"state": "waiting", "total": 1, "signed": 0, "by": []},
        },
        "ready": {"allowed": False, "blocker": "visas_missing", "missing": 1},
        "rights": {"goods": True, "services": False, "build": True, "cost": True},
        **extra,
    }


@pytest.fixture
def erp(be: Backends) -> respx.MockRouter:
    """ERP: заявка с заданием расчёта в списке и в лёгком справочнике для поиска по номеру."""
    be.router.get(f"{CALC}/tasks/").mock(
        return_value=httpx.Response(200, json={"results": [task_row()]})
    )
    be.router.get(f"{CALC}/deals/").mock(return_value=httpx.Response(200, json=refs(deal())))
    return be.router


def refs(*deals: dict[str, Any]) -> dict[str, Any]:
    return {
        "results": [
            {
                "id": d["id"],
                "number": d.get("number"),
                "created_at": d["created_at"],
                "stage_code": d["stage_code"],
            }
            for d in deals
        ]
    }


def erp_data_calls(router: respx.MockRouter) -> list[Any]:
    return [
        c
        for c in router.calls
        if c.request.url.host == "erp.test" and c.request.url.path.startswith("/api/v1/calc")
    ]


async def call(web: Web, method: str, path: str, body: Any = None) -> httpx.Response:
    return await web.client.request(
        method,
        f"/api/v1{path}",
        json=body,
        headers={"X-CSRF-Token": web.csrf},
    )


# --- список ------------------------------------------------------------------------------------


async def test_requests_list(web: Web, erp: respx.MockRouter, check: ContractChecker) -> None:
    await web.login(["SUPPLY"])

    response = await web.client.get("/api/v1/erp/calc/requests", params={"mine": "true"})

    assert response.status_code == 200
    check(response, "/erp/calc/requests", "get")
    (row,) = response.json()["items"]
    assert row["number"] == NUMBER
    assert row["path"] == f"/erp/calc/{ENCODED}"
    assert row["step"] == "CALCULATION"
    assert row["client"] == "ООО Пример Логистик"
    assert row["visas"] == {"stock": "none", "supply": "done", "engineer": "waiting"}
    assert row["responsible"] == "Демо Менеджеров"
    assert row["assignees"][1] == {"zone": "services", "name": None}
    assert erp.calls.last.request.url.params["mine"] == "1"


async def test_requests_registry_passes_state_search_and_paging(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    """ЗАЯВ-1: вкладки «Закрытые / Все», поиск и страницы уходят в ERP, `total` возвращается."""
    be.router.get(f"{CALC}/tasks/").mock(
        return_value=httpx.Response(200, json={"results": [task_row()], "count": 41})
    )
    await web.login(["SUPPLY"])

    response = await web.client.get(
        "/api/v1/erp/calc/requests",
        params={"state": "closed", "q": " Пример ", "limit": 20, "offset": 40},
    )

    assert response.status_code == 200
    check(response, "/erp/calc/requests", "get")
    assert response.json()["total"] == 41
    sent = be.router.calls.last.request.url.params
    assert dict(sent) == {"state": "closed", "q": "Пример", "limit": "20", "offset": "40"}


async def test_a_request_without_calc_task_is_listed_with_no_due_date(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    """Заявка ждёт резолюции (задания расчёта нет): строка реестра без срока, но со строками."""
    waiting = task_row(
        letter_number="", due="2026-10-20", waiting=True, state="not_started", lines=2, assignees=[]
    )
    be.router.get(f"{CALC}/tasks/").mock(
        return_value=httpx.Response(200, json={"results": [waiting], "count": 1})
    )
    await web.login(["SUPPLY"])

    response = await web.client.get("/api/v1/erp/calc/requests", params={"state": "open"})

    assert response.status_code == 200
    check(response, "/erp/calc/requests", "get")
    (row,) = response.json()["items"]
    assert row["due"] is None
    assert row["lines"] == 2
    assert row["state"] == "not_started"
    assert row["path"] == f"/erp/calc/{ENCODED}"


async def test_a_request_waiting_for_the_crm_client_says_so_in_the_row(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    """IMP-2E: заявка без расчёта ждёт клиента CRM, а не резолюции — шаг доходит до реестра."""
    waiting = task_row(
        letter_number="",
        due="2026-10-20",
        waiting=True,
        state="not_started",
        lines=2,
        assignees=[],
        crm_wait="conflict",
    )
    be.router.get(f"{CALC}/tasks/").mock(
        return_value=httpx.Response(200, json={"results": [waiting], "count": 1})
    )
    await web.login(["SUPPLY"])

    response = await web.client.get("/api/v1/erp/calc/requests", params={"state": "open"})

    check(response, "/erp/calc/requests", "get")
    (row,) = response.json()["items"]
    assert (row["due"], row["crm_wait"]) == (None, "conflict")


async def test_requests_registry_needs_the_calc_section(web: Web, erp: respx.MockRouter) -> None:
    """Видимость не шире прежней: без раздела «Расчёт» закрытые заявки не отдаются."""
    await web.login(["REGISTRAR"])

    response = await web.client.get("/api/v1/erp/calc/requests", params={"state": "closed"})

    assert response.status_code == 403
    assert erp_data_calls(erp) == []


@pytest.mark.parametrize("role", ["REGISTRAR", "ADMIN"])  # 0.3: у менеджера расчёт есть
async def test_without_calc_section_everything_is_403_and_erp_is_untouched(
    web: Web, erp: respx.MockRouter, role: str
) -> None:
    await web.login([role])
    for method, path in (
        ("GET", "/erp/calc/requests"),
        ("GET", f"/erp/calc/{NUMBER}"),
        ("GET", "/erp/calc/catalog?q=перевод"),
        ("POST", f"/erp/calc/{NUMBER}/start"),
        ("POST", f"/erp/calc/{NUMBER}/ready"),
        ("POST", f"/erp/calc/{NUMBER}/lines/7/visa"),
        ("PATCH", f"/erp/calc/{NUMBER}/lines/7"),
        ("GET", f"/erp/calc-request/{NUMBER}"),
        ("POST", f"/erp/calc/{NUMBER}/close"),
        ("POST", f"/erp/calc/{NUMBER}/contact"),
        ("GET", f"/erp/calc-request/{NUMBER}/executors"),
        ("POST", f"/erp/calc-request/{NUMBER}/executor"),
    ):
        body = (
            {"quantity": 2}
            if method == "PATCH"
            else {"reason": "TEST"}
            if path.endswith("/close")
            else {"contact_id": "5"}
            if path.endswith("/contact")
            else {"executor": 5}
            if path.endswith("/executor")
            else None
        )
        response = await call(web, method, path, body)
        assert response.status_code == 403, (method, path)
    assert erp_data_calls(erp) == []


# --- экран расчёта и поля с ограничением -------------------------------------------------------


async def test_sheet_for_supply_has_cost_and_supplier_prices(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    route = erp.get(f"{CALC}/104/").mock(return_value=httpx.Response(200, json=sheet()))

    response = await web.client.get(f"/api/v1/erp/calc/{ENCODED}")

    assert response.status_code == 200, response.json()
    check(response, "/erp/calc/{number}", "get")
    body = response.json()
    assert route.called
    assert body["number"] == NUMBER
    assert body["step"] == "CALCULATION"
    assert body["task"]["min_margin_pct"] == "15.00"
    assert body["task"]["decided_by"] == "Демо Директоров"
    goods = body["lines"][0]
    assert goods["id"] == "7"
    assert goods["product_id"] == "3"
    assert goods["cost"] == "90000000.00"
    assert goods["markup_pct"] == "10.0"
    assert goods["margin_pct"] == "9.1"
    assert goods["price_mode"] == "margin"
    assert goods["margin_target_pct"] == "9.1"
    assert goods["margin_below"] is False
    assert goods["supplier"]["offer_price"] == "90000000.00"
    assert body["totals"] == {
        "client": "208800000.00",
        "purchase": "189000000.00",
        "markup_pct": "10.5",
        # РАСЧ-3 (3): сделка 8.96 ниже порога 9.0 при марже строк 9.5 — поле проходит как есть
        "margin_pct": "9.5",
        "deal_margin_pct": "8.96",
        "threshold_pct": "9.0",
        "margin_below": True,
        "target_pct": "9.1",
        "rounding_step": "1000",
        "vat_included": False,
    }


async def test_sheet_carries_the_request_number_next_to_the_project_number(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    """A3: у принятой сделки `number` уже PRJ-…, а «Расчёт по заявке» подписан номером заявки."""
    await web.login(["SUPPLY"])
    erp.get(f"{CALC}/104/").mock(
        return_value=httpx.Response(
            200, json=sheet(deal=deal(number="PRJ-2026-104", request_number="RQ-2026-104"))
        )
    )

    response = await web.client.get(f"/api/v1/erp/calc/{ENCODED}")

    assert response.status_code == 200, response.json()
    check(response, "/erp/calc/{number}", "get")
    body = response.json()
    assert body["number"] == "PRJ-2026-104"
    assert body["request_number"] == "RQ-2026-104"


async def test_registry_row_carries_the_request_number_of_an_accepted_deal(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    """A3: у принятой сделки `number` уже PRJ-…, столбец «Номер заявки» берёт `request_number`."""
    be.router.get(f"{CALC}/tasks/").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    task_row(deal=deal(number="PRJ-2026-104", request_number="RQ-2026-104")),
                    task_row(deal=deal(id=105, number="ЗВ-2026-105")),
                ]
            },
        )
    )
    await web.login(["SUPPLY"])

    response = await web.client.get("/api/v1/erp/calc/requests")

    assert response.status_code == 200, response.json()
    check(response, "/erp/calc/requests", "get")
    items = response.json()["items"]
    assert (items[0]["number"], items[0]["request_number"]) == ("PRJ-2026-104", "RQ-2026-104")
    assert items[1]["request_number"] is None


async def test_engineer_sees_cost_of_services_only(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    """Q-D2-1-2: держатель зоны услуг видит себестоимость своих строк (ставка, дни), но не товаров,
    не цены поставщиков, не наценку и не итоги себестоимости."""
    await web.login(["ENGINEER"])
    erp.get(f"{CALC}/104/").mock(return_value=httpx.Response(200, json=sheet()))

    response = await web.client.get(f"/api/v1/erp/calc/{ENCODED}")

    check(response, "/erp/calc/{number}", "get")
    body = response.json()
    assert body["rights"]["cost"] is False
    goods, service = body["lines"]
    assert service["crew_rate"] == "1500000.00"
    assert service["crew_days"] == "3.0"
    assert service["cost"] == "4500000.00"
    assert "markup_pct" not in service
    text = json.dumps(goods, ensure_ascii=False)
    for key in ("purchase_price", '"cost"', "markup_pct", "offer_price"):
        assert key not in text, key
    assert "90000000" not in json.dumps(body, ensure_ascii=False)
    assert "min_margin_pct" not in body["task"]
    assert body["totals"] == {"client": "208800000.00", "vat_included": False}


async def test_accountant_sees_client_prices_and_totals_only(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    """Q-D2-1-4: бухгалтер — цены клиенту, итоги и НДС; без цен поставщика, себестоимости, маржи."""
    await web.login(["ACCOUNTANT"])
    erp.get(f"{CALC}/104/").mock(return_value=httpx.Response(200, json=sheet()))

    response = await web.client.get(f"/api/v1/erp/calc/{ENCODED}")

    check(response, "/erp/calc/{number}", "get")
    body = response.json()
    assert body["totals"] == {"client": "208800000.00", "vat_included": False}
    assert body["quote"]["vat_rate"] == "12.00"
    for line in body["lines"]:
        assert line["crew_rate"] is None
        assert line["crew_days"] is None
        for key in ("purchase_price", "cost", "markup_pct"):
            assert key not in line, key
    assert "offer_price" not in body["lines"][0]["supplier"]
    assert "1500000" not in json.dumps(body, ensure_ascii=False)


async def test_number_is_found_in_the_light_reference_of_erp(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    """Заявка по номеру — лёгкий справочник ERP (без строк и виз), и ушедшая дальше расчёта."""
    await web.login(["SUPPLY"])
    done = deal(stage_code="QUOTE_SENT")
    route = be.router.get(f"{CALC}/deals/").mock(return_value=httpx.Response(200, json=refs(done)))
    be.router.get(f"{CALC}/104/").mock(return_value=httpx.Response(200, json=sheet(deal=done)))

    response = await web.client.get(f"/api/v1/erp/calc/{ENCODED}")

    assert response.status_code == 200
    assert response.json()["step"] == "QUOTE"
    assert route.call_count == 1
    assert route.calls.last.request.url.params["number"] == NUMBER


async def test_request_number_finds_the_project_with_the_same_nnn(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    """СЦ-5: номер уходит в ERP как набран (BFF не переписывает и не разбирает обозначение), ERP
    находит сделку по году и порядковому номеру: старая ссылка `RQ-…` открывает проект `PRJ-…`,
    выданный раньше `ЗВ-…` — тоже."""
    await web.login(["SUPPLY"])
    project = deal(id=7, number="PRJ-2026-104", stage_code="CONTRACT_SIGNED")
    route = be.router.get(f"{CALC}/deals/").mock(
        return_value=httpx.Response(200, json=refs(project))
    )
    be.router.get(f"{CALC}/7/").mock(return_value=httpx.Response(200, json=sheet(deal=project)))

    for typed in ("RQ-2026-104", "ЗВ-2026-104", "zv 2026 104"):
        response = await web.client.get(f"/api/v1/erp/calc/{typed}")

        assert response.status_code == 200
        check(response, "/erp/calc/{number}", "get")
        assert response.json()["number"] == "PRJ-2026-104"
        assert route.calls.last.request.url.params["number"] == typed


async def test_unknown_number_is_404(web: Web, be: Backends, check: ContractChecker) -> None:
    await web.login(["SUPPLY"])
    be.router.get(f"{CALC}/deals/").mock(return_value=httpx.Response(200, json={"results": []}))

    response = await web.client.get("/api/v1/erp/calc/ЗВ-2026-999")

    assert response.status_code == 404
    check(response, "/erp/calc/{number}", "get")
    assert response.json()["details"]["reason"] == "calc_task_not_found"


@pytest.mark.parametrize("blank", ["%20", "%20%20"])
async def test_a_blank_number_is_404_and_erp_is_not_asked(
    web: Web, be: Backends, blank: str
) -> None:
    """ERP treats an empty `number` filter as no filter and would return the latest deal."""
    await web.login(["SUPPLY"])
    route = be.router.get(f"{CALC}/deals/").mock(
        return_value=httpx.Response(200, json=refs(deal(id=7)))
    )

    for method, suffix in (("GET", ""), ("POST", "/start")):
        response = await web.client.request(
            method,
            f"/api/v1/erp/calc/{blank}{suffix}",
            headers={"x-csrf-token": web.csrf} if method == "POST" else None,
        )

        assert response.status_code == 404, (method, suffix)
        assert response.json()["details"]["reason"] == "calc_task_not_found"
    assert not route.called


# --- строки, визы, «Расчёт готов» ---------------------------------------------------------------


async def test_role_without_zone_cannot_sign_or_edit_and_erp_is_untouched(
    web: Web, erp: respx.MockRouter
) -> None:
    """Бухгалтер читает расчёт (`erp.calc` — чтение), но без разделов зон строки не трогает."""
    await web.login(["ACCOUNTANT"])
    for method, path in (
        ("POST", f"/erp/calc/{NUMBER}/lines/7/visa"),
        ("PATCH", f"/erp/calc/{NUMBER}/lines/7"),
        ("DELETE", f"/erp/calc/{NUMBER}/lines/7"),
        ("POST", f"/erp/calc/{NUMBER}/lines"),
        ("POST", f"/erp/calc/{NUMBER}/ready"),
    ):
        body = (
            {"quantity": 3}
            if method == "PATCH"
            else ({"lines": [{"name": "Х"}]} if path.endswith("lines") else None)
        )
        response = await call(web, method, path, body)
        assert response.status_code == 403, (method, path)
    assert erp_data_calls(erp) == []


async def test_sign_is_proxied_and_zone_refusal_of_erp_keeps_its_reason(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    ok = erp.post(f"{CALC}/104/lines/7/visa/").mock(return_value=httpx.Response(200, json=sheet()))
    refused = erp.post(f"{CALC}/104/lines/8/visa/").mock(
        return_value=httpx.Response(403, json={"detail": "ZONE_NOT_PERMITTED", "zone": "services"})
    )

    signed = await call(web, "POST", f"/erp/calc/{ENCODED}/lines/7/visa")
    assert signed.status_code == 200
    assert ok.called
    check(signed, "/erp/calc/{number}/lines/{line_id}/visa", "post")

    denied = await call(web, "POST", f"/erp/calc/{ENCODED}/lines/8/visa")
    assert denied.status_code == 403
    assert refused.called
    check(denied, "/erp/calc/{number}/lines/{line_id}/visa", "post")
    assert denied.json()["details"]["reason"] == "zone_not_permitted"


async def test_zone_refusal_carries_who_can_without_contacts(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    """RESP-CALC: отказ называет, кто может, — имя и должность; почта и телефон наружу не идут."""
    await web.login(["SUPPLY"])
    erp.post(f"{CALC}/104/lines/8/visa/").mock(
        return_value=httpx.Response(
            403,
            json={
                "detail": "ZONE_NOT_PERMITTED",
                "zone": "services",
                "reason": "zone_not_permitted",
                "who_can": [
                    {"name": "Демо Инженеров", "position": "Главный инженер", "email": "x@y.test"}
                ],
            },
        )
    )
    denied = await call(web, "POST", f"/erp/calc/{ENCODED}/lines/8/visa")
    assert denied.status_code == 403
    body = denied.json()
    assert body["details"]["reason"] == "zone_not_permitted"
    # WAY-OUT: общая форма отказа — `who_can` на верхнем уровне `Error`
    assert body["who_can"] == [{"name": "Демо Инженеров", "position": "Главный инженер"}]
    assert "x@y.test" not in denied.text


async def test_ready_without_all_visas_is_409_from_erp(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["ENGINEER"])
    erp.post(f"{CALC}/104/ready/").mock(
        return_value=httpx.Response(409, json={"detail": "VISAS_MISSING", "missing": 1})
    )

    response = await call(web, "POST", f"/erp/calc/{ENCODED}/ready")

    assert response.status_code == 409
    check(response, "/erp/calc/{number}/ready", "post")
    body = response.json()
    assert body["code"] == "CONFLICT"
    assert body["details"]["reason"] == "visas_missing"
    assert body["details"]["missing"] == 1
    assert "Расчёт готов" in body["message"]


async def test_ready_sends_the_quote_to_the_director(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["ENGINEER"])
    done = sheet(
        quote={**sheet()["quote"], "state": "at_director", "number": "КП-2026/115"},
        ready={"allowed": False, "blocker": "not_draft", "missing": 0},
    )
    route = erp.post(f"{CALC}/104/ready/").mock(return_value=httpx.Response(200, json=done))

    response = await call(web, "POST", f"/erp/calc/{ENCODED}/ready")

    assert response.status_code == 200
    assert route.called
    check(response, "/erp/calc/{number}/ready", "post")
    assert response.json()["quote"] == {
        "number": "КП-2026/115",
        "version": 1,
        "state": "at_director",
        "quote_state": None,
        "director_comment": None,
        "rejected_by": None,
        "reject_reason": None,
        "can_revise": False,
        "can_revise_before_send": False,
        "who_can_revise": [],
        "vat_rate": "12.00",
    }


# --- клиент отклонил КП: новая версия или отказ (D26G-3) -----------------------------------------


def rejected_sheet(**quote: Any) -> dict[str, Any]:
    return sheet(
        quote={
            **sheet()["quote"],
            "number": "КП-2026/115",
            "state": "rejected",
            "rejected_by": "client",
            "reject_reason": "Дорого",
            "can_revise": True,
            **quote,
        },
        ready={"allowed": False, "blocker": "not_draft", "missing": 0},
    )


async def test_sheet_says_the_client_rejected_with_the_reason(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["MANAGER_ALL"])
    erp.get(f"{CALC}/104/").mock(return_value=httpx.Response(200, json=rejected_sheet()))

    response = await call(web, "GET", f"/erp/calc/{ENCODED}")

    assert response.status_code == 200
    check(response, "/erp/calc/{number}", "get")
    quote = response.json()["quote"]
    assert quote["rejected_by"] == "client"
    assert quote["reject_reason"] == "Дорого"
    assert quote["can_revise"] is True


async def test_sheet_passes_the_quote_state_of_a_sent_quote(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["MANAGER_ALL"])
    body = sheet(
        quote={
            **sheet()["quote"],
            "number": "КП-2026/115",
            "state": "approved",
            "quote_state": "sent",
        }
    )
    erp.get(f"{CALC}/104/").mock(return_value=httpx.Response(200, json=body))

    response = await call(web, "GET", f"/erp/calc/{ENCODED}")

    assert response.status_code == 200
    check(response, "/erp/calc/{number}", "get")
    assert response.json()["quote"]["quote_state"] == "sent"


async def test_new_version_is_proxied_and_conflict_keeps_the_reason(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["MANAGER_ALL"])
    reopened = sheet(quote={**sheet()["quote"], "version": 2})
    route = erp.post(f"{CALC}/104/new-version/").mock(
        side_effect=[
            httpx.Response(200, json=reopened),
            httpx.Response(409, json={"detail": "QUOTE_NOT_REJECTED_BY_CLIENT"}),
        ]
    )

    ok = await call(web, "POST", f"/erp/calc/{ENCODED}/new-version")
    assert ok.status_code == 200
    assert route.called
    check(ok, "/erp/calc/{number}/new-version", "post")
    assert ok.json()["quote"]["version"] == 2

    again = await call(web, "POST", f"/erp/calc/{ENCODED}/new-version")
    assert again.status_code == 409
    check(again, "/erp/calc/{number}/new-version", "post")
    assert again.json()["details"]["reason"] == "quote_not_rejected_by_client"
    assert "клиент отклонил КП" in again.json()["message"]


async def test_withdraw_needs_a_reason_and_is_proxied_with_erp_refusal_in_words(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["MANAGER_ALL"])
    reopened = sheet(quote={**sheet()["quote"], "version": 2})
    route = erp.post(f"{CALC}/104/withdraw/").mock(
        side_effect=[
            httpx.Response(200, json=reopened),
            httpx.Response(409, json={"detail": "QUOTE_NOT_AWAITING_CLIENT"}),
        ]
    )

    blank = await call(
        web, "POST", f"/erp/calc/{ENCODED}/withdraw", {"reason": "   ", "quote_id": 77}
    )
    assert blank.status_code == 422
    check(blank, "/erp/calc/{number}/withdraw", "post")
    assert not route.called

    ok = await call(
        web, "POST", f"/erp/calc/{ENCODED}/withdraw", {"reason": " Ошибка в цене ", "quote_id": 77}
    )
    assert ok.status_code == 200
    check(ok, "/erp/calc/{number}/withdraw", "post")
    assert json.loads(route.calls[0].request.content) == {"reason": "Ошибка в цене", "quote_id": 77}
    assert ok.json()["quote"]["version"] == 2

    again = await call(
        web, "POST", f"/erp/calc/{ENCODED}/withdraw", {"reason": "Ещё раз", "quote_id": 77}
    )
    assert again.status_code == 409
    check(again, "/erp/calc/{number}/withdraw", "post")
    assert json.loads(route.calls[1].request.content) == {"reason": "Ещё раз", "quote_id": 77}, (
        "id КП из карточки уходит в ERP: другую версию отозвать нельзя"
    )
    assert again.json()["details"]["reason"] == "quote_not_awaiting_client"
    assert "не ждёт решения клиента" in again.json()["message"]


async def test_revise_before_send_is_proxied_reason_optional_and_refusals_in_words(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["MANAGER_ALL"])
    reopened = sheet(quote={**sheet()["quote"], "version": 2})
    route = erp.post(f"{CALC}/104/revise/").mock(
        side_effect=[
            httpx.Response(200, json=reopened),
            httpx.Response(409, json={"detail": "QUOTE_ALREADY_SENT", "use": "withdraw"}),
        ]
    )
    ok = await call(web, "POST", f"/erp/calc/{ENCODED}/revise", {"quote_id": 77})
    assert ok.status_code == 200
    check(ok, "/erp/calc/{number}/revise", "post")
    assert json.loads(route.calls[0].request.content) == {"quote_id": 77}, "причина необязательна"
    assert ok.json()["quote"]["version"] == 2

    sent = await call(
        web,
        "POST",
        f"/erp/calc/{ENCODED}/revise",
        {"quote_id": 77, "reason": " Лист вместо упаковки "},
    )
    assert sent.status_code == 409
    check(sent, "/erp/calc/{number}/revise", "post")
    assert json.loads(route.calls[1].request.content) == {
        "quote_id": 77,
        "reason": "Лист вместо упаковки",
    }
    assert sent.json()["details"]["reason"] == "quote_already_sent"
    assert "Отозвать и исправить" in sent.json()["message"]

    missing = await call(web, "POST", f"/erp/calc/{ENCODED}/revise", {"reason": "x"})
    assert missing.status_code == 422


async def test_withdraw_without_the_quote_id_is_refused_before_the_erp(
    web: Web, erp: respx.MockRouter
) -> None:
    """Без id КП ERP не сверит версию устаревшей карточки: запрос не уходит."""
    await web.login(["MANAGER_ALL"])
    route = erp.post(f"{CALC}/104/withdraw/").mock(return_value=httpx.Response(200, json=sheet()))
    response = await call(web, "POST", f"/erp/calc/{ENCODED}/withdraw", {"reason": "Ошибка в цене"})
    assert response.status_code == 422
    assert not route.called


async def test_lost_needs_a_reason_and_is_proxied(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["MANAGER_ALL"])
    closed = sheet(deal={**deal(), "stage_code": "CLOSED_LOST"})
    route = erp.post(f"{CALC}/104/lost/").mock(return_value=httpx.Response(200, json=closed))

    blank = await call(web, "POST", f"/erp/calc/{ENCODED}/lost", {"reason": "   "})
    assert blank.status_code == 422
    check(blank, "/erp/calc/{number}/lost", "post")
    assert not route.called

    ok = await call(web, "POST", f"/erp/calc/{ENCODED}/lost", {"reason": " Ушёл к конкуренту "})
    assert ok.status_code == 200
    check(ok, "/erp/calc/{number}/lost", "post")
    assert json.loads(route.calls[0].request.content) == {"reason": "Ушёл к конкуренту"}


async def test_close_reasons_and_close_request_are_proxied_with_erp_refusals(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["MANAGER_ALL"])
    erp.get(f"{CALC}/close-reasons/").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "code": "OTHER",
                        "name": {
                            "ru": "Другое — комментарий",
                            "uz": "Boshqa — izoh",
                            "en": "Other",
                        },
                        "requires_comment": True,
                        "allowed_after_quote_sent": True,
                        "preselect_after_client_rejection": False,
                    }
                ]
            },
        )
    )
    listed = await web.client.get("/api/v1/erp/calc-close-reasons")
    assert listed.status_code == 200
    check(listed, "/erp/calc-close-reasons", "get")
    assert listed.json()["items"][0]["code"] == "OTHER"

    closed = {
        "deal": {**deal(), "stage_code": "CLOSED_LOST"},
        "has_task": True,
        "request": {"text": "Нужны 2 насосных агрегата", "lines": 0},
        "close": {"allowed": False, "quote_sent": False, "reason": "OTHER", "comment": "Передали"},
    }
    route = erp.post(f"{CALC}/104/close/").mock(
        side_effect=[
            httpx.Response(200, json=closed),
            httpx.Response(409, json={"detail": "REASON_NOT_ALLOWED_AFTER_QUOTE"}),
            httpx.Response(400, json={"detail": "COMMENT_REQUIRED"}),
            httpx.Response(403, json={"detail": "ROLE_NOT_PERMITTED"}),
        ]
    )
    ok = await call(
        web, "POST", f"/erp/calc/{ENCODED}/close", {"reason": "OTHER", "comment": " Передали "}
    )
    assert ok.status_code == 200
    check(ok, "/erp/calc/{number}/close", "post")
    assert ok.json()["step"] == "LOST"
    assert ok.json()["close"]["reason"] == "OTHER"
    assert route.calls[0].request.url.path.endswith("/104/close/")
    assert json.loads(route.calls[0].request.content) == {"reason": "OTHER", "comment": "Передали"}

    conflict = await call(web, "POST", f"/erp/calc/{ENCODED}/close", {"reason": "TEST"})
    assert conflict.status_code == 409
    assert conflict.json()["details"]["reason"] == "reason_not_allowed_after_quote"
    check(conflict, "/erp/calc/{number}/close", "post")
    invalid = await call(web, "POST", f"/erp/calc/{ENCODED}/close", {"reason": "OTHER"})
    assert invalid.status_code == 422
    assert invalid.json()["details"]["fields"] == ["comment"]
    forbidden = await call(web, "POST", f"/erp/calc/{ENCODED}/close", {"reason": "TEST"})
    assert forbidden.status_code == 403


async def test_request_contact_is_changed_through_erp_and_refusals_pass_through(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["MANAGER_ALL"])
    card = {
        "deal": deal(),
        "has_task": True,
        "request": {"text": "Нужны 2 насосных агрегата", "lines": 0},
        "close": {"allowed": True, "quote_sent": False, "reason": None, "comment": None},
        "contact": {
            "id": 5,
            "name": "Анна",
            "is_archived": False,
            "company_id": 31,
            "can_change": True,
        },
    }
    route = erp.post(f"{CALC}/104/contact/").mock(
        side_effect=[
            httpx.Response(200, json=card),
            httpx.Response(409, json={"detail": "CONTACT_ARCHIVED"}),
            httpx.Response(409, json={"detail": "CONTACT_NOT_OF_COMPANY"}),
            httpx.Response(403, json={"detail": "ROLE_NOT_PERMITTED"}),
            httpx.Response(409, json={"detail": "REQUEST_CLOSED"}),
        ]
    )
    ok = await call(web, "POST", f"/erp/calc/{ENCODED}/contact", {"contact_id": "5"})
    assert ok.status_code == 200, ok.text
    check(ok, "/erp/calc/{number}/contact", "post")
    assert ok.json()["contact"] == {
        "id": "5",
        "name": "Анна",
        "is_archived": False,
        "company_id": "31",
        "can_change": True,
    }
    assert json.loads(route.calls[0].request.content) == {"contact_id": 5}

    archived = await call(web, "POST", f"/erp/calc/{ENCODED}/contact", {"contact_id": "6"})
    assert archived.status_code == 409
    assert archived.json()["details"]["reason"] == "contact_archived"
    check(archived, "/erp/calc/{number}/contact", "post")
    stranger = await call(web, "POST", f"/erp/calc/{ENCODED}/contact", {"contact_id": "7"})
    assert stranger.json()["details"]["reason"] == "contact_not_of_company"
    forbidden = await call(web, "POST", f"/erp/calc/{ENCODED}/contact", {"contact_id": "5"})
    assert forbidden.status_code == 403
    closed = await call(web, "POST", f"/erp/calc/{ENCODED}/contact", {"contact_id": "5"})
    assert closed.status_code == 409
    assert closed.json()["details"]["reason"] == "request_closed"
    assert "закрыта" in closed.json()["message"]
    bad = await call(web, "POST", f"/erp/calc/{ENCODED}/contact", {"contact_id": "abc"})
    assert bad.status_code == 422


async def test_markup_without_cost_margin_is_refused_and_with_it_is_proxied(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["ENGINEER"])
    refused = await call(web, "PATCH", f"/erp/calc/{ENCODED}/lines/8", {"markup_pct": "20"})
    assert refused.status_code == 422
    check(refused, "/erp/calc/{number}/lines/{line_id}", "patch")
    assert refused.json()["details"] == {"reason": "cost_forbidden", "fields": ["markup_pct"]}
    assert erp_data_calls(erp) == []


@pytest.mark.parametrize(("field", "value"), [("margin_pct", "30"), ("price_mode", "margin")])
async def test_line_margin_and_return_to_margin_need_cost_margin(
    web: Web, erp: respx.MockRouter, check: ContractChecker, field: str, value: str
) -> None:
    """РАСЧ-3: своя маржа строки и «вернуть N %» — только группе `cost_margin`, как наценка."""
    await web.login(["ENGINEER"])
    refused = await call(web, "PATCH", f"/erp/calc/{ENCODED}/lines/8", {field: value})
    assert refused.status_code == 422
    check(refused, "/erp/calc/{number}/lines/{line_id}", "patch")
    assert refused.json()["details"] == {"reason": "cost_forbidden", "fields": [field]}
    assert erp_data_calls(erp) == []


async def test_purchase_without_cost_margin_is_refused_in_bff(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["ENGINEER"])

    response = await call(web, "PATCH", f"/erp/calc/{ENCODED}/lines/8", {"purchase_price": "1"})

    assert response.status_code == 422
    check(response, "/erp/calc/{number}/lines/{line_id}", "patch")
    assert response.json()["details"] == {"reason": "cost_forbidden", "fields": ["purchase_price"]}
    assert erp_data_calls(erp) == []


async def test_patch_is_proxied_with_numbers_and_validation_maps_to_fields(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    route = erp.patch(f"{CALC}/104/lines/7/").mock(
        side_effect=[
            httpx.Response(200, json=sheet()),
            httpx.Response(400, json={"detail": "CLIENT_PRICE_BELOW_COST"}),
        ]
    )

    ok = await call(
        web,
        "PATCH",
        f"/erp/calc/{ENCODED}/lines/7",
        {"product_id": "3", "client_price": "99000000"},
    )
    assert ok.status_code == 200
    assert json.loads(route.calls[0].request.content) == {
        "product_id": 3,
        "client_price": "99000000",
    }

    bad = await call(web, "PATCH", f"/erp/calc/{ENCODED}/lines/7", {"client_price": "1"})
    assert bad.status_code == 422
    check(bad, "/erp/calc/{number}/lines/{line_id}", "patch")
    assert bad.json()["details"]["fields"] == ["client_price"]
    assert bad.json()["details"]["reason"] == "client_price_below_cost"


async def test_free_service_line_needs_services_section(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    denied = await call(
        web, "POST", f"/erp/calc/{ENCODED}/lines", {"lines": [{"name": "ПНР", "kind": "service"}]}
    )
    assert denied.status_code == 403
    assert denied.json()["details"] == {"resource": "erp.calc.services", "need": "full"}
    assert erp_data_calls(erp) == []

    route = erp.post(f"{CALC}/104/lines/").mock(return_value=httpx.Response(201, json=sheet()))
    added = await call(
        web, "POST", f"/erp/calc/{ENCODED}/lines", {"lines": [{"name": "Болт М24", "quantity": 4}]}
    )
    assert added.status_code == 200
    check(added, "/erp/calc/{number}/lines", "post")
    assert json.loads(route.calls.last.request.content) == {
        "lines": [{"name": "Болт М24", "quantity": 4}]
    }


# --- ИИ-разбор и каталог -----------------------------------------------------------------------


async def test_parse_returns_job_and_result_is_a_proposal(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    erp.post(f"{CALC}/104/parse/").mock(return_value=httpx.Response(202, json={"task_id": "job-1"}))
    status = erp.get(f"{API}/sourcing/ai-status/job-1/").mock(
        side_effect=[
            httpx.Response(200, json={"task_id": "job-1", "status": "PENDING", "result": None}),
            httpx.Response(
                200,
                json={
                    "task_id": "job-1",
                    "status": "SUCCESS",
                    "result": {
                        "proposal": [
                            {
                                "name": "Насос Н65",
                                "quantity": 2,
                                "unit": "шт.",
                                "article": "",
                                "note": "",
                            },
                            {
                                "name": "Насос Н65",
                                "quantity": 12.5,
                                "unit": "т",
                                "unit_code": "TNE",
                                "article": "",
                                "note": "",
                            },
                        ],
                        "recognized": 1,
                        "truncated": False,
                    },
                },
            ),
            httpx.Response(
                200,
                json={
                    "task_id": "job-1",
                    "status": "SUCCESS",
                    "result": {"error": "AI_EXTRACT_FAILED"},
                },
            ),
        ]
    )

    queued = await call(web, "POST", f"/erp/calc/{ENCODED}/parse", {})
    assert queued.status_code == 202
    check(queued, "/erp/calc/{number}/parse", "post")
    assert queued.json() == {"job_id": "job-1"}

    pending = await web.client.get("/api/v1/erp/calc-jobs/job-1")
    check(pending, "/erp/calc-jobs/{job_id}", "get")
    assert pending.json() == {"status": "pending", "lines": []}
    done = await web.client.get("/api/v1/erp/calc-jobs/job-1")
    check(done, "/erp/calc-jobs/{job_id}", "get")
    assert done.json()["status"] == "done"
    assert done.json()["lines"][0]["name"] == "Насос Н65"
    # СЦ-10: старый ERP без кода — пусто; дробное количество и код единицы доходят как есть.
    assert done.json()["lines"][0]["unit_code"] == ""
    assert (done.json()["lines"][1]["quantity"], done.json()["lines"][1]["unit_code"]) == (
        12.5,
        "TNE",
    )
    failed = await web.client.get("/api/v1/erp/calc-jobs/job-1")
    assert failed.json() == {"status": "failed", "lines": [], "reason": "ai_extract_failed"}
    assert status.call_count == 3


async def test_parse_when_ai_is_off_is_409(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    erp.post(f"{CALC}/104/parse/").mock(
        return_value=httpx.Response(409, json={"detail": "AI_DISABLED"})
    )

    response = await call(web, "POST", f"/erp/calc/{ENCODED}/parse", {})

    assert response.status_code == 409
    check(response, "/erp/calc/{number}/parse", "post")
    assert response.json()["details"]["reason"] == "ai_disabled"


async def test_foreign_parse_job_is_404(web: Web, erp: respx.MockRouter) -> None:
    await web.login(["SUPPLY"])
    erp.get(f"{API}/sourcing/ai-status/job-2/").mock(
        return_value=httpx.Response(403, json={"detail": "TASK_ACCESS_DENIED"})
    )
    assert (await web.client.get("/api/v1/erp/calc-jobs/job-2")).status_code == 404


async def test_catalog_search(web: Web, erp: respx.MockRouter, check: ContractChecker) -> None:
    await web.login(["ENGINEER"])
    erp.get(f"{CALC}/catalog/").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": 3,
                        "name": "Насос центробежный Н65 1/11",
                        "article": "НЦ-Н65-11",
                        "kind": "goods",
                        "on_hand": 1,
                        "supplier_name": "ООО Вымышленный Поставщик",
                        "lead_days": 45,
                    }
                ]
            },
        )
    )

    response = await web.client.get("/api/v1/erp/calc/catalog", params={"q": "Н65"})

    assert response.status_code == 200
    check(response, "/erp/calc/catalog", "get")
    assert response.json()["items"][0]["id"] == "3"
    assert erp.calls.last.request.url.params["q"] == "Н65"


async def test_ready_on_a_closed_deal_is_409_with_words(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    erp.post(f"{CALC}/104/ready/").mock(
        return_value=httpx.Response(
            409, json={"detail": "DEAL_NOT_IN_CALCULATION", "stage": "CLOSED_LOST"}
        )
    )

    response = await call(web, "POST", f"/erp/calc/{ENCODED}/ready")

    assert response.status_code == 409
    check(response, "/erp/calc/{number}/ready", "post")
    assert response.json()["details"]["reason"] == "deal_not_in_calculation"
    assert "Заявка закрыта" in response.json()["message"]


async def test_sheet_blocker_not_in_calculation_passes_through(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    blocked = sheet(ready={"allowed": False, "blocker": "not_in_calculation", "missing": 0})
    erp.get(f"{CALC}/104/").mock(return_value=httpx.Response(200, json=blocked))

    response = await web.client.get(f"/api/v1/erp/calc/{ENCODED}")

    check(response, "/erp/calc/{number}", "get")
    assert response.json()["ready"]["blocker"] == "not_in_calculation"


TERMS = {
    "payment_terms": "100% предоплата",
    "valid_until": "2026-12-31",
    "delivery_days": None,
    "delivery_days_lines": 45,
    "delivery_note": None,
}


async def test_terms_are_shown_and_patched_with_empty_text_clearing_the_value(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    with_terms = sheet()
    with_terms["quote"]["terms"] = TERMS
    route = erp.patch(f"{CALC}/104/terms/").mock(
        side_effect=[
            httpx.Response(200, json=with_terms),
            httpx.Response(400, json={"detail": "VALID_UNTIL_IN_PAST"}),
            httpx.Response(409, json={"detail": "QUOTE_NOT_DRAFT"}),
        ]
    )

    ok = await call(
        web,
        "PATCH",
        f"/erp/calc/{ENCODED}/terms",
        {"payment_terms": None, "delivery_days": 30, "valid_until": "2026-12-31"},
    )
    assert ok.status_code == 200
    check(ok, "/erp/calc/{number}/terms", "patch")
    assert ok.json()["quote"]["terms"] == TERMS
    assert json.loads(route.calls[0].request.content) == {
        "payment_terms": "",
        "delivery_days": 30,
        "valid_until": "2026-12-31",
    }

    past = await call(web, "PATCH", f"/erp/calc/{ENCODED}/terms", {"valid_until": "2020-01-01"})
    assert past.status_code == 422
    assert past.json()["details"]["fields"] == ["valid_until"]

    locked = await call(web, "PATCH", f"/erp/calc/{ENCODED}/terms", {"payment_terms": "x"})
    assert locked.status_code == 409
    check(locked, "/erp/calc/{number}/terms", "patch")

    empty = await call(web, "PATCH", f"/erp/calc/{ENCODED}/terms", {})
    assert empty.status_code == 422
    assert len(route.calls) == 3


async def test_cover_text_of_the_quote_is_shown_per_language_and_patched_as_is(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    """TEMPLATES-QUOTE-KIND: правка текста этого КП идёт в ERP как есть, чужой язык отклоняется."""
    await web.login(["SUPPLY"])
    cover = {"ru": "Свой текст", "uz": "Salom", "en": "Hello"}
    with_terms = sheet()
    with_terms["quote"]["terms"] = {**TERMS, "cover_text": cover, "cover_text_edited": ["ru"]}
    route = erp.patch(f"{CALC}/104/terms/").mock(return_value=httpx.Response(200, json=with_terms))

    ok = await call(
        web, "PATCH", f"/erp/calc/{ENCODED}/terms", {"cover_text": {"ru": "Свой текст"}}
    )
    bad = await call(web, "PATCH", f"/erp/calc/{ENCODED}/terms", {"cover_text": {"de": "x"}})

    assert ok.status_code == 200
    check(ok, "/erp/calc/{number}/terms", "patch")
    assert ok.json()["quote"]["terms"]["cover_text"] == cover
    assert ok.json()["quote"]["terms"]["cover_text_edited"] == ["ru"]
    assert json.loads(route.calls[0].request.content) == {"cover_text": {"ru": "Свой текст"}}
    assert bad.status_code == 422
    assert len(route.calls) == 1


async def test_terms_need_the_full_calc_section(web: Web, erp: respx.MockRouter) -> None:
    await web.login(["ACCOUNTANT"])
    route = erp.patch(f"{CALC}/104/terms/")
    denied = await call(web, "PATCH", f"/erp/calc/{ENCODED}/terms", {"payment_terms": "x"})
    assert denied.status_code == 403
    assert not route.called


# --- план 1.1: разбор файла заявки ------------------------------------------------------------


async def test_parse_file_goes_to_erp_as_multipart_and_returns_a_job(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    route = erp.post(f"{CALC}/104/parse/").mock(
        return_value=httpx.Response(202, json={"task_id": "job-7"})
    )

    response = await web.client.post(
        f"/api/v1/erp/calc/{ENCODED}/parse-file",
        files={"file": ("заявка.xlsx", b"PK\x03\x04 xlsx", "application/vnd.ms-excel")},
        headers={"X-CSRF-Token": web.csrf},
    )

    assert response.status_code == 202, response.json()
    check(response, "/erp/calc/{number}/parse-file", "post")
    assert response.json() == {"job_id": "job-7"}
    sent = route.calls.last.request
    assert sent.headers["content-type"].startswith("multipart/form-data; boundary=")
    assert b"PK\x03\x04 xlsx" in sent.content


async def test_parse_file_of_a_wrong_type_is_422_with_the_file_field(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    erp.post(f"{CALC}/104/parse/").mock(
        return_value=httpx.Response(400, json={"detail": "FILE_TYPE_UNSUPPORTED"})
    )
    response = await web.client.post(
        f"/api/v1/erp/calc/{ENCODED}/parse-file",
        files={"file": ("virus.exe", b"MZ", "application/octet-stream")},
        headers={"X-CSRF-Token": web.csrf},
    )
    assert response.status_code == 422
    check(response, "/erp/calc/{number}/parse-file", "post")
    assert response.json()["details"]["fields"] == ["file"]
    assert response.json()["details"]["reason"] == "file_type_unsupported"


async def test_parse_file_needs_multipart_and_the_calc_section(
    web: Web, erp: respx.MockRouter
) -> None:
    await web.login(["SUPPLY"])
    plain = await call(web, "POST", f"/erp/calc/{ENCODED}/parse-file", {"text": "x"})
    assert plain.status_code == 422
    assert plain.json()["details"]["reason"] == "multipart_required"
    await web.login(["ACCOUNTANT"])
    refused = await web.client.post(
        f"/api/v1/erp/calc/{ENCODED}/parse-file",
        files={"file": ("заявка.txt", b"x", "text/plain")},
        headers={"X-CSRF-Token": web.csrf},
    )
    assert refused.status_code == 403


def idle(erp: respx.MockRouter, file_id: int = 7) -> None:
    """ERP: разбор этого файла сейчас не идёт."""
    erp.get(f"{CALC}/104/parse-request-file/{file_id}/").mock(
        return_value=httpx.Response(
            200, json={"running": False, "task_id": None, "import_id": None}
        )
    )


def stored_file(erp: respx.MockRouter, file_id: int = 7, status: int = 200) -> respx.Route:
    """ERP отдаёт сохранённый файл заявки (скачивание, права на файл решает она)."""
    return erp.get(f"{API}/crm/deals/104/request-files/{file_id}/").mock(
        return_value=httpx.Response(
            status,
            content=b"PK\x03\x04 stored",
            headers={"content-disposition": "attachment; filename*=UTF-8''%D0%B7.xlsx"},
        )
    )


async def test_parse_request_file_takes_the_stored_file_and_runs_the_same_job(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    idle(erp)
    stored = stored_file(erp)
    route = erp.post(f"{CALC}/104/parse-request-file/7/").mock(
        return_value=httpx.Response(202, json={"task_id": "job-9"})
    )

    response = await web.client.post(
        f"/api/v1/erp/calc/{ENCODED}/parse-request-file/7", headers={"X-CSRF-Token": web.csrf}
    )

    assert response.status_code == 202, response.json()
    check(response, "/erp/calc/{number}/parse-request-file/{file_id}", "post")
    assert response.json() == {
        "job_id": "job-9"
    }  # EDS в этом тесте не отвечает: импорта нет, разбор идёт
    assert stored.call_count == 1
    assert route.call_count == 1
    assert (
        route.calls.last.request.content == b""
    )  # байты в ERP не передаются: она читает свой файл


async def test_parse_request_file_of_another_request_is_404(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    idle(erp, 99)
    stored_file(erp, 99, status=404)
    response = await web.client.post(
        f"/api/v1/erp/calc/{ENCODED}/parse-request-file/99", headers={"X-CSRF-Token": web.csrf}
    )
    assert response.status_code == 404
    check(response, "/erp/calc/{number}/parse-request-file/{file_id}", "post")


async def test_parse_request_file_needs_the_calc_section(web: Web, erp: respx.MockRouter) -> None:
    await web.login(["ACCOUNTANT"])
    refused = await web.client.post(
        f"/api/v1/erp/calc/{ENCODED}/parse-request-file/7", headers={"X-CSRF-Token": web.csrf}
    )
    assert refused.status_code == 403


# --- план 1.5: «Как в прошлой заявке» --------------------------------------------------------


PREVIOUS = {
    "results": [
        {
            "deal_id": 77,
            "number": "ЗВ-2026-077",
            "title": "Насосные агрегаты",
            "created_at": "2026-09-01T10:00:00+05:00",
            "lines": 3,
            "names": ["Насос Н65", "Монтаж", "Задвижка"],
        }
    ]
}


async def test_previous_calcs_and_copy_by_number(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    erp.get(f"{CALC}/104/previous/").mock(return_value=httpx.Response(200, json=PREVIOUS))
    listed = await web.client.get(f"/api/v1/erp/calc/{ENCODED}/previous")
    assert listed.status_code == 200, listed.json()
    check(listed, "/erp/calc/{number}/previous", "get")
    assert listed.json()["items"][0]["number"] == "ЗВ-2026-077"
    assert "deal_id" not in listed.json()["items"][0], "внутренний id наружу не идёт"

    copy = erp.post(f"{CALC}/104/copy/").mock(
        return_value=httpx.Response(201, json={**sheet(), "created": [1, 2], "skipped": 1})
    )
    response = await call(web, "POST", f"/erp/calc/{ENCODED}/copy", {"source": "ЗВ-2026-077"})
    assert response.status_code == 201, response.json()
    check(response, "/erp/calc/{number}/copy", "post")
    assert response.json()["skipped"] == 1
    assert json.loads(copy.calls.last.request.content) == {"from_deal_id": 77}


async def test_copy_from_a_request_not_in_the_list_is_404(web: Web, erp: respx.MockRouter) -> None:
    await web.login(["SUPPLY"])
    erp.get(f"{CALC}/104/previous/").mock(return_value=httpx.Response(200, json=PREVIOUS))
    copy = erp.post(f"{CALC}/104/copy/")
    response = await call(web, "POST", f"/erp/calc/{ENCODED}/copy", {"source": "ЗВ-2026-999"})
    assert response.status_code == 404
    assert response.json()["details"]["reason"] == "previous_not_found"
    assert not copy.called


# --- файлы заявки клиента (СЦ-10) -----------------------------------------------------------------

SPEC = {"id": 7, "name": "spec.pdf", "uploaded_at": "2026-11-20T08:00:00Z"}


async def test_sheet_lists_the_request_files_and_old_erp_gives_an_empty_list(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    request = {"text": "Нужны 2 насосных агрегата", "lines": 0, "files": [SPEC, {"id": "x"}]}
    erp.get(f"{CALC}/104/").mock(return_value=httpx.Response(200, json=sheet(request=request)))

    response = await web.client.get(f"/api/v1/erp/calc/{ENCODED}")

    assert response.status_code == 200, response.json()
    check(response, "/erp/calc/{number}", "get")
    assert response.json()["request"]["files"] == [
        {"id": 7, "name": "spec.pdf", "uploaded_at": "2026-11-20T08:00:00Z"}
    ]

    erp.get(f"{CALC}/104/").mock(return_value=httpx.Response(200, json=sheet()))
    assert (await web.client.get(f"/api/v1/erp/calc/{ENCODED}")).json()["request"]["files"] == []


async def test_request_file_is_streamed_from_the_deal_as_a_download(
    web: Web, erp: respx.MockRouter
) -> None:
    await web.login(["SUPPLY"])
    route = erp.get(f"{API}/crm/deals/104/request-files/7/").mock(
        return_value=httpx.Response(
            200,
            content=b"%PDF-1.4 spec",
            headers={"content-disposition": "attachment; filename*=utf-8''spec.pdf"},
        )
    )

    response = await web.client.get(f"/api/v1/erp/calc/{ENCODED}/request-files/7")

    assert response.status_code == 200
    assert route.called
    assert response.content == b"%PDF-1.4 spec"
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"] == "attachment; filename*=utf-8''spec.pdf"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in response.headers["content-security-policy"]
    assert response.headers["cache-control"] == "private, no-store"


async def test_inline_disposition_from_erp_becomes_a_plain_attachment(
    web: Web, erp: respx.MockRouter
) -> None:
    await web.login(["SUPPLY"])
    erp.get(f"{API}/crm/deals/104/request-files/7/").mock(
        return_value=httpx.Response(
            200, content=b"<html>", headers={"content-disposition": "inline; filename=x.html"}
        )
    )

    response = await web.client.get(f"/api/v1/erp/calc/{ENCODED}/request-files/7")

    assert response.headers["content-disposition"] == "attachment"


async def test_request_file_missing_in_erp_is_404(web: Web, erp: respx.MockRouter) -> None:
    await web.login(["SUPPLY"])
    erp.get(f"{API}/crm/deals/104/request-files/8/").mock(
        return_value=httpx.Response(404, json={"detail": "Not found."})
    )

    response = await web.client.get(f"/api/v1/erp/calc/{ENCODED}/request-files/8")

    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


async def test_unknown_number_is_404_without_asking_for_the_file(
    web: Web, erp: respx.MockRouter
) -> None:
    await web.login(["SUPPLY"])
    erp.get(f"{CALC}/deals/").mock(return_value=httpx.Response(200, json={"results": []}))
    file_route = erp.get(url__regex=r".*/request-files/.*").mock(
        return_value=httpx.Response(200, content=b"x")
    )

    response = await web.client.get("/api/v1/erp/calc/ЗВ-2026-999/request-files/7")

    assert response.status_code == 404
    assert not file_route.called


@pytest.mark.parametrize("role", ["REGISTRAR", "ADMIN"])
async def test_request_file_needs_the_calc_section(
    web: Web, erp: respx.MockRouter, role: str
) -> None:
    await web.login([role])

    response = await web.client.get(f"/api/v1/erp/calc/{ENCODED}/request-files/7")

    assert response.status_code == 403
    assert erp_data_calls(erp) == []


# --- подсказка похожей карточки каталога (СЦ-10) -------------------------------------------------


async def test_line_carries_the_catalog_hint(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    hinted = line(
        product_id=None,
        product_name=None,
        catalog_hint={"id": 12, "name": "Насос Н65 ГОСТ 8240"},
    )
    erp.get(f"{CALC}/104/").mock(
        return_value=httpx.Response(200, json=sheet(lines=[hinted, service_line()]))
    )

    response = await web.client.get(f"/api/v1/erp/calc/{ENCODED}")

    assert response.status_code == 200, response.json()
    check(response, "/erp/calc/{number}", "get")
    lines = response.json()["lines"]
    assert lines[0]["catalog_hint"] == {
        "id": "12",
        "name": "Насос Н65 ГОСТ 8240",
        "mismatch": [],
    }
    assert lines[1]["catalog_hint"] is None


async def test_mismatch_signal_reaches_hint_matched_line_and_search(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    """СОПОСТ-1: расхождение чисел с единицами идёт из ERP как есть; `asked` уходит в ERP."""
    await web.login(["SUPPLY"])
    miss = [{"unit": "А", "asked": "250", "card": "63"}]
    hinted = line(
        product_id=None,
        product_name=None,
        catalog_hint={"id": 12, "name": "Автомат 63 А", "mismatch": miss},
    )
    matched = line(match_mismatch=miss)
    erp.get(f"{CALC}/104/").mock(
        return_value=httpx.Response(200, json=sheet(lines=[hinted, matched]))
    )
    erp.get(f"{CALC}/catalog/").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": 12,
                        "name": "Автомат 63 А",
                        "article": "",
                        "kind": "goods",
                        "on_hand": 0,
                        "supplier_name": None,
                        "lead_days": None,
                        "mismatch": miss,
                    }
                ]
            },
        )
    )

    response = await web.client.get(f"/api/v1/erp/calc/{ENCODED}")
    found = await web.client.get(
        "/api/v1/erp/calc/catalog", params={"q": "Автомат", "asked": "автомат 250 А"}
    )

    check(response, "/erp/calc/{number}", "get")
    check(found, "/erp/calc/catalog", "get")
    lines = response.json()["lines"]
    assert lines[0]["catalog_hint"]["mismatch"] == miss
    assert lines[1]["match_mismatch"] == miss
    assert found.json()["items"][0]["mismatch"] == miss
    assert erp.calls.last.request.url.params["asked"] == "автомат 250 А"


async def test_sign_before_the_catalog_decision_is_409(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    erp.post(f"{CALC}/104/lines/7/visa/").mock(
        return_value=httpx.Response(409, json={"detail": "CATALOG_MATCH_PENDING"})
    )

    response = await call(web, "POST", f"/erp/calc/{ENCODED}/lines/7/visa")

    assert response.status_code == 409
    check(response, "/erp/calc/{number}/lines/{line_id}/visa", "post")
    body = response.json()
    assert body["details"]["reason"] == "catalog_match_pending"
    assert body["message"] == "Сначала выберите позицию каталога или «Новая позиция»."


async def test_a_draft_request_without_a_calc_task_opens_a_card_and_is_closed(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    """ЛХ-2: черновик без задания расчёта ищется среди всех заявок (`any=1`) и закрывается."""
    await web.login(["MANAGER_ALL"])
    draft = deal(id=777, number="ЗВ-2026-120", request_number="RQ-2026-120", stage_code="DRAFT")
    refs_route = be.router.get(f"{CALC}/deals/").mock(
        return_value=httpx.Response(200, json=refs(draft))
    )
    card = {
        "deal": draft,
        "has_task": False,
        "request": {"text": "Передача из CRM", "lines": 0},
        "close": {"allowed": True, "quote_sent": False, "reason": None, "comment": None},
    }
    be.router.get(f"{CALC}/777/request/").mock(return_value=httpx.Response(200, json=card))
    shut = be.router.post(f"{CALC}/777/close/").mock(
        return_value=httpx.Response(
            200,
            json={
                **card,
                "deal": {**draft, "stage_code": "CLOSED_LOST"},
                "close": {"allowed": False, "quote_sent": False, "reason": "TEST", "comment": None},
            },
        )
    )
    number = "ЗВ-2026-120"
    got = await web.client.get(f"/api/v1/erp/calc-request/{quote(number, safe='')}")
    assert got.status_code == 200
    check(got, "/erp/calc-request/{number}", "get")
    assert got.json()["request_number"] == draft["request_number"], (
        "«По образцу» подписывает номером заявки"
    )
    assert got.json()["has_task"] is False
    assert got.json()["close"]["allowed"] is True
    assert refs_route.calls.last.request.url.params["any"] == "1"

    done = await call(web, "POST", f"/erp/calc/{quote(number, safe='')}/close", {"reason": "TEST"})
    assert done.status_code == 200
    check(done, "/erp/calc/{number}/close", "post")
    assert done.json()["step"] == "LOST"
    assert shut.called


async def test_request_card_without_task_returns_the_request_lines(web: Web, be: Backends) -> None:
    """Карточка заявки без расчёта показывает строки заявки: текст, количество, единица."""
    await web.login(["MANAGER_ALL"])
    waiting = deal(id=778, number="ЗВ-2026-121", stage_code="DRAFT")
    be.router.get(f"{CALC}/deals/").mock(return_value=httpx.Response(200, json=refs(waiting)))
    items = [
        {"text": "Подшипник 6205", "quantity": "10.000", "unit": "шт."},
        {"text": "Кабель ВВГ", "quantity": None, "unit": ""},
    ]
    card = {
        "deal": waiting,
        "has_task": False,
        "request": {"text": "Нужны подшипники и кабель", "lines": 2, "items": items},
        "close": {"allowed": True, "quote_sent": False, "reason": None, "comment": None},
    }
    be.router.get(f"{CALC}/778/request/").mock(return_value=httpx.Response(200, json=card))

    got = await web.client.get(f"/api/v1/erp/calc-request/{quote('ЗВ-2026-121', safe='')}")

    assert got.status_code == 200
    assert got.json()["request"]["items"] == items


async def test_request_card_carries_the_crm_wait_step(web: Web, be: Backends) -> None:
    await web.login(["MANAGER_ALL"])
    waiting = deal(id=779, number="ЗВ-2026-122", stage_code="DRAFT")
    be.router.get(f"{CALC}/deals/").mock(return_value=httpx.Response(200, json=refs(waiting)))
    card = {
        "deal": waiting,
        "has_task": False,
        "request": {"text": "Нужны подшипники", "lines": 1, "items": []},
        "crm_wait": "requested",
        "close": {"allowed": True, "quote_sent": False, "reason": None, "comment": None},
    }
    be.router.get(f"{CALC}/779/request/").mock(return_value=httpx.Response(200, json=card))

    got = await web.client.get(f"/api/v1/erp/calc-request/{quote('ЗВ-2026-122', safe='')}")

    assert got.status_code == 200
    assert got.json()["crm_wait"] == "requested"


async def test_close_is_for_the_full_calc_section_only_and_read_only_roles_get_403(
    web: Web, erp: respx.MockRouter
) -> None:
    """Бухгалтер читает расчёт, но заявку закрыть не может: 403, ERP не вызывается."""
    await web.login(["ACCOUNTANT"])
    erp.get(f"{CALC}/104/").mock(return_value=httpx.Response(200, json=sheet()))
    assert (await web.client.get(f"/api/v1/erp/calc/{ENCODED}")).status_code == 200
    before = len(erp_data_calls(erp))
    refused = await call(web, "POST", f"/erp/calc/{ENCODED}/close", {"reason": "TEST"})
    assert refused.status_code == 403
    assert len(erp_data_calls(erp)) == before


async def test_request_file_of_a_draft_without_a_calc_task_is_streamed(
    web: Web, be: Backends
) -> None:
    """ЛХ-2: файл черновика без задания расчёта: номер ищется среди всех заявок (`any=1`)."""
    await web.login(["SUPPLY"])
    draft = deal(id=777, number="ЗВ-2026-120", request_number="RQ-2026-120", stage_code="DRAFT")
    refs_route = be.router.get(f"{CALC}/deals/").mock(
        return_value=httpx.Response(200, json=refs(draft))
    )
    file_route = be.router.get(f"{API}/crm/deals/777/request-files/9/").mock(
        return_value=httpx.Response(
            200,
            content=b"draft file",
            headers={"content-disposition": "attachment; filename*=utf-8''zayavka.pdf"},
        )
    )

    response = await web.client.get(
        f"/api/v1/erp/calc/{quote('ЗВ-2026-120', safe='')}/request-files/9"
    )

    assert response.status_code == 200
    assert response.content == b"draft file"
    assert file_route.called
    assert refs_route.calls.last.request.url.params["any"] == "1"


PARTNER_PRICE = {
    "source": {
        "offer_id": 31,
        "supplier": "ООО Вымышленный Поставщик",
        "price": "7000.00",
        "currency": "USD",
        "price_date": "2026-11-20",
        "valid_until": "2026-12-31",
        "freshness": "ok",
        "chosen": True,
    },
    "options": [
        {
            "offer_id": 31,
            "supplier": "ООО Вымышленный Поставщик",
            "price": "7000.00",
            "currency": "USD",
            "price_date": "2026-11-20",
            "valid_until": "2026-12-31",
            "freshness": "ok",
            "chosen": True,
        }
    ],
    "expired": None,
    "can_request": False,
}


async def test_line_carries_the_partner_price_source_and_choice_only_for_price_holders(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    """РАСЧ-1: источник и список цен партнёров — держателю цен поставщиков; инженеру не видно."""
    erp.get(f"{CALC}/104/").mock(
        return_value=httpx.Response(
            200, json=sheet(lines=[line(partner_price=PARTNER_PRICE), service_line()])
        )
    )
    await web.login(["SUPPLY"])
    response = await web.client.get(f"/api/v1/erp/calc/{ENCODED}")
    check(response, "/erp/calc/{number}", "get")
    part = response.json()["lines"][0]["partner_price"]
    assert part["source"]["offer_id"] == "31"
    assert part["source"]["currency"] == "USD"
    assert part["options"][0]["chosen"] is True
    assert part["can_request"] is False

    await web.login(["ENGINEER"])
    hidden = await web.client.get(f"/api/v1/erp/calc/{ENCODED}")
    assert "partner_price" not in json.dumps(hidden.json()["lines"][0])
    assert "7000" not in json.dumps(hidden.json(), ensure_ascii=False)


async def test_patch_offer_id_goes_to_erp_as_a_number(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])
    route = erp.patch(f"{CALC}/104/lines/7/").mock(
        side_effect=[
            httpx.Response(200, json=sheet()),
            httpx.Response(409, json={"detail": "OFFER_NOT_AVAILABLE"}),
        ]
    )
    ok = await call(web, "PATCH", f"/erp/calc/{ENCODED}/lines/7", {"offer_id": "31"})
    assert ok.status_code == 200
    assert json.loads(route.calls[0].request.content) == {"offer_id": 31}
    gone = await call(web, "PATCH", f"/erp/calc/{ENCODED}/lines/7", {"offer_id": "32"})
    assert gone.status_code == 409
    check(gone, "/erp/calc/{number}/lines/{line_id}", "patch")


async def test_request_executor_is_listed_and_handed_over_through_erp(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    """REQ-EXECUTOR: «кому передать» и «Передать коллеге» — право и допустимость решает ERP."""
    await web.login(["MANAGER_ALL"])
    draft = deal(id=778, number="ЗВ-2026-130", request_number="RQ-2026-130", stage_code="DRAFT")
    be.router.get(f"{CALC}/deals/").mock(return_value=httpx.Response(200, json=refs(draft)))
    be.router.get(f"{CALC}/778/executors/").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {"id": 5, "name": "Коллега Первый", "position": "Менеджер", "current": False},
                    {"id": 6, "name": "Коллега Второй", "position": None, "current": True},
                ]
            },
        )
    )
    card = {
        "deal": draft,
        "has_task": False,
        "request": {"text": "Передача из CRM", "lines": 0},
        "close": {"allowed": True, "quote_sent": False, "reason": None, "comment": None},
        "executor": {"id": 5, "name": "Коллега Первый"},
        "can_hand_over": True,
    }
    handed = be.router.post(f"{CALC}/778/executor/").mock(
        side_effect=[
            httpx.Response(200, json=card),
            httpx.Response(400, json={"detail": "EXECUTOR_NOT_ELIGIBLE"}),
            httpx.Response(409, json={"detail": "REQUEST_NOT_EDITABLE"}),
            httpx.Response(403, json={"detail": "ROLE_NOT_PERMITTED"}),
        ]
    )
    number = quote("ЗВ-2026-130", safe="")
    listed = await web.client.get(f"/api/v1/erp/calc-request/{number}/executors")
    assert listed.status_code == 200
    check(listed, "/erp/calc-request/{number}/executors", "get")
    assert [row["id"] for row in listed.json()["items"]] == [5, 6]

    ok = await call(web, "POST", f"/erp/calc-request/{number}/executor", {"executor": 5})
    assert ok.status_code == 200
    check(ok, "/erp/calc-request/{number}/executor", "post")
    assert ok.json()["executor"] == {"id": 5, "name": "Коллега Первый"}
    assert ok.json()["can_hand_over"] is True
    assert json.loads(handed.calls[0].request.content) == {"executor": 5}

    not_eligible = await call(web, "POST", f"/erp/calc-request/{number}/executor", {"executor": 9})
    assert not_eligible.status_code == 422
    assert not_eligible.json()["details"]["fields"] == ["executor"]
    assert not_eligible.json()["details"]["reason"] == "executor_not_eligible"
    check(not_eligible, "/erp/calc-request/{number}/executor", "post")
    closed = await call(web, "POST", f"/erp/calc-request/{number}/executor", {"executor": 5})
    assert closed.status_code == 409
    check(closed, "/erp/calc-request/{number}/executor", "post")
    forbidden = await call(web, "POST", f"/erp/calc-request/{number}/executor", {"executor": 5})
    assert forbidden.status_code == 403


async def test_handover_is_for_the_full_calc_section_only(web: Web, erp: respx.MockRouter) -> None:
    """Бухгалтер читает расчёт, но передать заявку не может: 403, ERP не вызывается."""
    await web.login(["ACCOUNTANT"])
    before = len(erp_data_calls(erp))
    refused = await call(web, "POST", f"/erp/calc-request/{NUMBER}/executor", {"executor": 5})
    assert refused.status_code == 403
    assert len(erp_data_calls(erp)) == before


WAITING = {
    "step": "calc",
    "holders": [{"crm_user_id": 12, "name": "Демо Инженеров", "zone": "services"}],
    "missing_zones": [],
    "since": "2026-10-27T06:30:00+00:00",
    "last_reminded_at": None,
    "remind_available_at": None,
    "remindable": True,
}


async def test_sheet_carries_who_the_calculation_waits_for(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    """REQ-WAITING: «Сейчас ждём» приходит из ERP как есть; когда ход за ответственным — null."""
    await web.login(["MANAGER_ALL"])
    erp.get(f"{CALC}/104/").mock(
        side_effect=[
            httpx.Response(200, json=sheet(waiting=WAITING)),
            httpx.Response(200, json=sheet(waiting=None)),
        ]
    )
    held = await web.client.get(f"/api/v1/erp/calc/{ENCODED}")
    check(held, "/erp/calc/{number}", "get")
    assert held.json()["waiting"]["holders"][0]["name"] == "Демо Инженеров"
    assert held.json()["waiting"]["remindable"] is True
    free = await web.client.get(f"/api/v1/erp/calc/{ENCODED}")
    assert free.json().get("waiting") is None


async def test_remind_is_proxied_and_the_hourly_limit_is_429_with_the_time(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["MANAGER_ALL"])
    route = erp.post(f"{CALC}/104/remind/").mock(
        side_effect=[
            httpx.Response(200, json={"reminded_at": "2026-10-28T08:00:00+00:00"}),
            httpx.Response(
                429,
                json={
                    "detail": "REMIND_TOO_SOON",
                    "available_at": "2026-10-28T09:00:00+00:00",
                    "retry_after_seconds": 1800,
                },
            ),
            httpx.Response(409, json={"detail": "NO_ONE_TO_REMIND"}),
        ]
    )
    ok = await call(web, "POST", f"/erp/calc/{ENCODED}/remind")
    assert ok.status_code == 200
    check(ok, "/erp/calc/{number}/remind", "post")
    assert ok.json()["reminded_at"].startswith("2026-10-28T08:00")

    soon = await call(web, "POST", f"/erp/calc/{ENCODED}/remind")
    assert soon.status_code == 429
    check(soon, "/erp/calc/{number}/remind", "post")
    assert soon.json()["details"]["reason"] == "remind_rate_limited"
    assert soon.json()["details"]["retry_after_seconds"] == 1800
    assert soon.headers["Retry-After"] == "1800"

    nobody = await call(web, "POST", f"/erp/calc/{ENCODED}/remind")
    assert nobody.status_code == 409
    assert nobody.json()["details"]["reason"] == "no_one_to_remind"
    assert route.call_count == 3


async def test_request_waiting_for_resolution_names_who_resolves(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    """WAY-OUT #7: «Ждёт резолюции» называет тех, кто её накладывает (без контактов)."""
    await web.login(["MANAGER_ALL"])
    draft = deal(id=781, number="ЗВ-2026-124", stage_code="DRAFT")
    be.router.get(f"{CALC}/deals/").mock(return_value=httpx.Response(200, json=refs(draft)))
    waiting: dict[str, Any] = {
        "step": "resolution",
        "holders": [],
        "missing_zones": [],
        "since": "2026-10-20T09:00:00+05:00",
        "last_reminded_at": None,
        "remind_available_at": None,
        "remindable": False,
    }
    card = {
        "deal": draft,
        "has_task": False,
        "request": {"text": "Передача из CRM", "lines": 0},
        "close": {"allowed": True, "quote_sent": False, "reason": None, "comment": None},
        "waiting": waiting,
    }
    be.router.get(f"{CALC}/781/request/").mock(return_value=httpx.Response(200, json=card))
    holders = be.router.get(f"{CRM_URL}/api/v1/team/holders").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "id": 3,
                    "full_name": "Дина Директорова",
                    "position": "Директор",
                    "email": "d@example.test",
                }
            ],
        )
    )

    got = await web.client.get(f"/api/v1/erp/calc-request/{quote('ЗВ-2026-124', safe='')}")

    assert got.status_code == 200, got.text
    check(got, "/erp/calc-request/{number}", "get")
    assert got.json()["waiting"]["who_can"] == [
        {"name": "Дина Директорова", "position": "Директор"}
    ]
    assert holders.calls.last.request.url.params["section"] == "eds.inbox"
    assert "d@example.test" not in got.text


async def test_line_rights_follow_the_zone_sections_the_server_checks(
    web: Web, erp: respx.MockRouter
) -> None:
    """WAY-1a: ERP-флаг зоны у суперпользователя — «да», но без раздела зоны BFF отказал бы:
    кнопок строк нет. Держателю раздела флаг остаётся."""
    await web.login(["ENGINEER"])  # раздела `erp.calc.goods` у роли нет
    raw = sheet()
    raw["rights"] = {"goods": True, "services": True, "build": True, "cost": True, "stock": True}
    erp.get(f"{CALC}/104/").mock(return_value=httpx.Response(200, json=raw))

    engineer = (await web.client.get(f"/api/v1/erp/calc/{ENCODED}")).json()["rights"]

    assert engineer["goods"] is False
    assert engineer["services"] is True

    await web.login(["SUPPLY"])  # раздел товаров — есть
    supply = (await web.client.get(f"/api/v1/erp/calc/{ENCODED}")).json()["rights"]
    assert supply["goods"] is True
    assert supply["services"] is False


async def test_buttons_follow_the_route_guards_not_the_erp_flags_alone(
    web: Web, erp: respx.MockRouter
) -> None:
    """WAY-1a: ERP-суперпользователь без разделов расчёта по Платформе: сервер отказал бы и в строке
    (`ZoneHolder`), и в «Добавить строку» (`Builder`), поэтому кнопок нет. Тот же флаг ERP у
    держателя зоны и `erp.calc: full` остаётся."""
    raw = sheet()
    raw["rights"] = {"goods": True, "services": True, "build": True, "cost": True, "stock": True}
    erp.get(f"{CALC}/104/").mock(return_value=httpx.Response(200, json=raw))

    await web.login([custom(901, "Только чтение расчёта", {"erp.calc": "read"})])
    reader = (await web.client.get(f"/api/v1/erp/calc/{ENCODED}")).json()
    assert reader["rights"]["build"] is False
    assert reader["rights"]["goods"] is False
    assert all(line["can_edit"] is False for line in reader["lines"])

    await web.login(
        [custom(902, "Расчёт и товары", {"erp.calc": "full", "erp.calc.goods": "full"})]
    )
    holder = (await web.client.get(f"/api/v1/erp/calc/{ENCODED}")).json()
    assert holder["rights"]["build"] is True
    assert holder["rights"]["goods"] is True
    assert any(line["can_edit"] is True for line in holder["lines"])


@pytest.mark.parametrize("lang", ["ru", "uz", "en"])
def test_every_calc_refusal_code_has_a_text_on_the_screen(lang: str) -> None:
    """WAY-1a: код отказа расчёта без текста экрана даёт общие слова вместо подсказки. У кода
    из `_MESSAGES` есть ключ `calc:errors.<код>` на всех трёх языках."""
    from pathlib import Path

    from app.api.erp_calc import _MESSAGES

    path = Path(__file__).parents[2] / "web" / "src" / "shared" / "i18n" / lang / "calc.json"
    keys = json.loads(path.read_text(encoding="utf-8"))["errors"]

    assert [code for code in _MESSAGES if code.lower() not in keys] == []


def _zone_sheet(**flags: Any) -> dict[str, Any]:
    body = sheet()
    body["task"]["zones"] = [
        {
            "zone": "services",
            "assignee": None,
            "free": True,
            "can_act": True,
            "who_can": [{"name": "Демо Инженеров", "position": None}],
            **flags,
        }
    ]
    return body


async def test_take_is_proxied_and_the_sheet_says_what_the_viewer_may_do(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    """ZONE-EXEC-1: «Взять расчёт» — пустое тело; «можно взять» — только при разделе зоны."""
    await web.login(["ENGINEER"])
    erp.get(f"{CALC}/104/").mock(
        return_value=httpx.Response(
            200, json=_zone_sheet(awaits_executor=True, can_take=True, can_assign=False)
        )
    )
    route = erp.post(f"{CALC}/104/zones/services/executor/").mock(
        return_value=httpx.Response(200, json=_zone_sheet(awaits_executor=False))
    )
    before = await web.client.get(f"/api/v1/erp/calc/{ENCODED}")
    zone = before.json()["task"]["zones"][0]
    assert (zone["awaits_executor"], zone["can_take"], zone["can_assign"]) == (True, True, False)

    taken = await call(web, "POST", f"/erp/calc/{ENCODED}/zones/services/executor", body={})
    assert taken.status_code == 200, taken.text
    check(taken, "/erp/calc/{number}/zones/{zone}/executor", "post")
    assert json.loads(route.calls.last.request.content) == {}


async def test_taking_a_zone_without_its_section_is_403_before_erp(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["ACCOUNTANT"])
    route = erp.post(f"{CALC}/104/zones/services/executor/")
    erp.get(f"{CALC}/104/").mock(
        return_value=httpx.Response(200, json=_zone_sheet(awaits_executor=True, can_take=True))
    )
    refused = await call(web, "POST", f"/erp/calc/{ENCODED}/zones/services/executor", body={})
    assert refused.status_code == 403
    assert not route.called


async def test_assign_sends_the_person_and_lists_candidates_by_name(
    web: Web, erp: respx.MockRouter, check: ContractChecker
) -> None:
    await web.login(["MANAGER_ALL"])
    erp.get(f"{CALC}/104/zones/services/candidates/").mock(
        return_value=httpx.Response(200, json={"results": [{"id": 9, "name": "Демо Инженеров"}]})
    )
    route = erp.post(f"{CALC}/104/zones/services/executor/").mock(
        return_value=httpx.Response(200, json=_zone_sheet())
    )
    listed = await web.client.get(f"/api/v1/erp/calc/{ENCODED}/zones/services/candidates")
    assert listed.status_code == 200, listed.text
    check(listed, "/erp/calc/{number}/zones/{zone}/candidates", "get")
    assert listed.json() == {"items": [{"id": 9, "name": "Демо Инженеров"}]}

    named = await call(
        web, "POST", f"/erp/calc/{ENCODED}/zones/services/executor", body={"executor": 9}
    )
    assert named.status_code == 200, named.text
    assert json.loads(route.calls.last.request.content) == {"executor": 9}


@pytest.mark.parametrize(
    ("status", "body", "expected", "reason"),
    [
        (409, {"detail": "ZONE_TAKEN", "executor": "Демо Коллегов"}, 409, "zone_taken"),
        (409, {"detail": "ZONE_ALREADY_SIGNED"}, 409, "zone_already_signed"),
        (409, {"detail": "ZONE_REQUEST_CLOSED"}, 409, "zone_request_closed"),
        (409, {"detail": "ZONE_NOT_NEEDED"}, 409, "zone_not_needed"),
        (400, {"detail": "ZONE_CANDIDATE_NOT_ELIGIBLE"}, 422, "zone_candidate_not_eligible"),
    ],
)
async def test_zone_refusals_keep_their_reason_and_name_the_executor(
    web: Web,
    erp: respx.MockRouter,
    check: ContractChecker,
    status: int,
    body: dict[str, Any],
    expected: int,
    reason: str,
) -> None:
    await web.login(["ENGINEER"])
    erp.post(f"{CALC}/104/zones/services/executor/").mock(
        return_value=httpx.Response(status, json=body)
    )
    answer = await call(web, "POST", f"/erp/calc/{ENCODED}/zones/services/executor", body={})
    assert answer.status_code == expected, answer.text
    check(answer, "/erp/calc/{number}/zones/{zone}/executor", "post")
    assert answer.json()["details"]["reason"] == reason
    if "executor" in body:
        assert answer.json()["details"]["executor"] == "Демо Коллегов"
        assert "Демо Коллегов" in answer.json()["message"]
    assert "Обновите" not in answer.json()["message"]  # the screen re-reads the calculation itself


@pytest.mark.parametrize(("flag", "unnamed"), [("true", True), ("false", False)])
async def test_waiting_on_a_resolution_says_when_only_the_unnamed_decide(
    web: Web, be: Backends, check: ContractChecker, flag: str, unnamed: bool
) -> None:
    """WHO-CAN-TRUE-1: «Сейчас ждём» of a step without a person in ERP."""
    await web.login(["MANAGER_ALL"])
    draft = deal(id=781, number="ЗВ-2026-124", stage_code="DRAFT")
    be.router.get(f"{CALC}/deals/").mock(return_value=httpx.Response(200, json=refs(draft)))
    waiting: dict[str, Any] = {
        "step": "resolution",
        "holders": [],
        "missing_zones": [],
        "since": None,
        "last_reminded_at": None,
        "remind_available_at": None,
        "remindable": False,
    }
    card = {
        "deal": draft,
        "has_task": False,
        "request": {"text": "Передача из CRM", "lines": 0},
        "close": {"allowed": True, "quote_sent": False, "reason": None, "comment": None},
        "waiting": waiting,
    }
    be.router.get(f"{CALC}/781/request/").mock(return_value=httpx.Response(200, json=card))
    be.router.get(f"{CRM_URL}/api/v1/team/holders").mock(
        return_value=httpx.Response(200, json=[], headers={"X-Unnamed-Holders": flag})
    )

    got = await web.client.get(f"/api/v1/erp/calc-request/{quote('ЗВ-2026-124', safe='')}")

    check(got, "/erp/calc-request/{number}", "get")
    assert got.json()["waiting"]["who_can"] == []
    assert got.json()["waiting"]["unnamed_holders"] is unnamed

"""ИМП-2А (ADR-0034): окно проверки импорта в BFF.

Права раздела до обращения в ERP, форма ответов по контракту, отказы ERP с кодом причины
(`import_closed`, `import_in_use` со списком мест). ERP — на respx; решения за ERP.
"""

import json
from typing import Any

import httpx
import pytest

from tests.conftest import ContractChecker, Web
from tests.consts import ERP_URL
from tests.eds_letters_support import EdsFake, eds_error_body
from tests.roles import custom
from tests.test_erp_catalog import call, erp_data_calls, mock

API = f"{ERP_URL}/api/v1/ai/imports"
IMPORT_ID = "5b9d2f10-7c3e-4a68-8e41-0a1f6d3c9b27"
ROW_ID = "0c1d2e3f-4a5b-4c6d-8e7f-9a0b1c2d3e4f"
BASE = f"/erp/imports/{IMPORT_ID}"
CARD = {"id": 4, "name": "Реле Siemens", "brand": "Siemens", "mpn": "S-1"}
ROW = {
    "id": ROW_ID,
    "position": 1,
    "origin": "proposed",
    "accepted": False,
    "edited": [],
    "values": {"Наименование": "Реле Siemens", "Цена": "10", "Количество": 2},
    "problems": ["price_invalid"],
    "match": {"status": "exists", "product": CARD, "similar": []},
    "unit": None,
}
REVIEW: dict[str, Any] = {
    "import_id": IMPORT_ID,
    "number": "IMP-2026-0007",
    "state": "awaiting_review",
    "reason": None,
    "file_name": "price.xlsx",
    "type": {
        "code": "price_list",
        "proposed": "price_list",
        "confirmed": None,
        "options": ["price_list", "request"],
    },
    "header": {"supplier_company_id": 12, "valid_from": None, "valid_until": "2027-01-31"},
    "recognized_header": {},
    "rows": [ROW],
    "offset": 0,
    "revision": "0" * 32,
    "counts": {
        "rows": 1,
        "proposed": 1,
        "problems": 1,
        "exists": 1,
        "similar": 0,
        "accepted": 1,
        "units_missing": 0,
        "matched": 1,
    },
    "editable": True,
    "can_apply": True,
    "applied_at": None,
    "request": None,
    "result": None,
}
ENTRY = {
    "value": "10.00",
    "previous_value": None,
    "how": "document",
    "origin": {"kind": "import", "ref": {"import_id": IMPORT_ID}},
    "author": {"kind": "employee", "ref": "5"},
    "approved_by": None,
    "approved_at": None,
    "at": "2026-12-02T10:00:00Z",
}
TRAIL = {
    "record": {"type": "catalog.product", "id": 4},
    "beginning": {"kind": "import"},
    "fields": [{"field": "name", "current": ENTRY, "history": []}],
}
ALL = (
    ("GET", f"{BASE}/review"),
    ("POST", f"{BASE}/rows"),
    ("PATCH", f"{BASE}/rows/{ROW_ID}"),
    ("DELETE", f"{BASE}/rows/{ROW_ID}"),
    ("GET", f"{BASE}/rows/{ROW_ID}/compare?product_id=4"),
    ("POST", f"{BASE}/accept"),
    ("PUT", f"{BASE}/type"),
    ("PUT", f"{BASE}/header"),
    ("POST", f"{BASE}/jobs"),
    ("POST", f"{BASE}/apply"),
    ("POST", f"{BASE}/cancel-created"),
    ("GET", "/erp/catalog/items/4/provenance"),
)
BODIES: dict[str, Any] = {
    "rows": {"values": {"Цена": "12"}},
    "type": {"type_code": "request"},
    "header": {"supplier_company_id": 12},
    "jobs": {"kind": "check"},
}


def body_for(path: str) -> Any:
    leaf = path.split("?")[0].rsplit("/", 1)[-1]
    if leaf == ROW_ID:
        return BODIES["rows"]
    return BODIES.get(leaf)


@pytest.fixture(autouse=True)
def eds(be: Any) -> EdsFake:
    """Видимость импорта — решение реестра EDS; по умолчанию здесь «видно»."""
    fake = EdsFake(be)
    fake.answer("GET", f"imports/{IMPORT_ID}", httpx.Response(200, json={"import_id": IMPORT_ID}))
    return fake


async def test_roles_without_the_section_never_reach_erp(web: Web, be: Any) -> None:
    await web.login(["ADMIN"])
    for method, path in ALL:
        response = await call(web, method, path, body_for(path))
        assert response.status_code == 403, (method, path)
    assert erp_data_calls(be.router) == []


async def test_read_level_reads_but_cannot_change(web: Web, be: Any) -> None:
    mock(be).get(f"{API}/{IMPORT_ID}/review/").mock(return_value=httpx.Response(200, json=REVIEW))
    await web.login(["ACCOUNTANT"])
    assert (await call(web, "GET", f"{BASE}/review")).status_code == 200
    for method, path in ALL[1:-1]:
        if method == "GET":
            continue
        assert (await call(web, method, path, body_for(path))).status_code == 403, (method, path)
    assert len(erp_data_calls(be.router)) == 1


async def test_review_and_row_edits_follow_the_contract(
    web: Web, be: Any, check: ContractChecker
) -> None:
    router = mock(be)
    review_route = router.get(f"{API}/{IMPORT_ID}/review/").mock(
        return_value=httpx.Response(200, json=REVIEW)
    )
    router.post(f"{API}/{IMPORT_ID}/rows/").mock(return_value=httpx.Response(201, json=ROW))
    patch = router.patch(f"{API}/{IMPORT_ID}/rows/{ROW_ID}/").mock(
        return_value=httpx.Response(200, json=ROW)
    )
    router.delete(f"{API}/{IMPORT_ID}/rows/{ROW_ID}/").mock(return_value=httpx.Response(204))
    router.get(f"{API}/{IMPORT_ID}/rows/{ROW_ID}/compare/").mock(
        return_value=httpx.Response(
            200,
            json={
                "product": CARD,
                "fields": [{"field": "name", "row": "a", "card": "b", "differs": True}],
            },
        )
    )
    router.post(f"{API}/{IMPORT_ID}/accept/").mock(
        return_value=httpx.Response(200, json={"accepted": 1})
    )
    await web.login(["SUPPLY"])

    check(await call(web, "GET", f"{BASE}/review"), "/erp/imports/{id}/review", "get")
    assert dict(review_route.calls.last.request.url.params) == {"offset": "0", "limit": "100"}
    paged = await call(web, "GET", f"{BASE}/review?offset=200&limit=50")
    assert paged.status_code == 200
    assert dict(review_route.calls.last.request.url.params) == {"offset": "200", "limit": "50"}
    assert (await call(web, "GET", f"{BASE}/review?limit=0")).status_code == 422
    added = await call(web, "POST", f"{BASE}/rows", {"values": {"Наименование": "Контактор"}})
    assert added.status_code == 201
    check(added, "/erp/imports/{id}/rows", "post")
    edited = await call(web, "PATCH", f"{BASE}/rows/{ROW_ID}", {"values": {"Цена": "12"}})
    check(edited, "/erp/imports/{id}/rows/{row}", "patch")
    assert json.loads(patch.calls.last.request.content) == {"values": {"Цена": "12"}}
    deleted = await call(web, "DELETE", f"{BASE}/rows/{ROW_ID}")
    check(deleted, "/erp/imports/{id}/rows/{row}", "delete")
    compared = await call(web, "GET", f"{BASE}/rows/{ROW_ID}/compare?product_id=4")
    check(compared, "/erp/imports/{id}/rows/{row}/compare", "get")
    accepted = await call(web, "POST", f"{BASE}/accept", {})
    check(accepted, "/erp/imports/{id}/accept", "post")


async def test_type_header_apply_and_cancel_created(
    web: Web, be: Any, check: ContractChecker
) -> None:
    applied = {"state": "applied", "result": {"created": 1, "updated": 0}}
    router = mock(be)
    router.put(f"{API}/{IMPORT_ID}/type/").mock(return_value=httpx.Response(200, json=REVIEW))
    router.put(f"{API}/{IMPORT_ID}/header/").mock(return_value=httpx.Response(200, json=REVIEW))
    router.post(f"{API}/{IMPORT_ID}/apply/").mock(return_value=httpx.Response(200, json=applied))
    as_request = {
        **REVIEW,
        "type": {**REVIEW["type"], "code": "request"},
    }  # прайс синхронно не создаётся
    router.get(f"{API}/{IMPORT_ID}/review/").mock(return_value=httpx.Response(200, json=as_request))
    router.post(f"{API}/{IMPORT_ID}/cancel/").mock(
        return_value=httpx.Response(200, json={**REVIEW, "state": "cancelled", "editable": False})
    )
    router.get(f"{ERP_URL}/api/v1/catalog/products/4/provenance/").mock(
        return_value=httpx.Response(200, json={**TRAIL, "prices": [{**TRAIL, "supplier_id": 12}]})
    )
    await web.login(["SUPPLY"])

    for method, path, template in (
        ("PUT", f"{BASE}/type", "/erp/imports/{id}/type"),
        ("PUT", f"{BASE}/header", "/erp/imports/{id}/header"),
        ("POST", f"{BASE}/apply", "/erp/imports/{id}/apply"),
        ("POST", f"{BASE}/cancel-created", "/erp/imports/{id}/cancel-created"),
        ("GET", "/erp/catalog/items/4/provenance", "/erp/catalog/items/{id}/provenance"),
    ):
        response = await call(web, method, path, body_for(path))
        assert response.status_code == 200, (path, response.text)
        check(response, template, method.lower())


async def test_price_template_streams_from_erp_for_stock_readers(web: Web, be: Any) -> None:
    template = (
        mock(be)
        .get(f"{ERP_URL}/api/v1/sourcing/catalog-template/")
        .mock(return_value=httpx.Response(200, content=b"PK\x03\x04"))
    )
    await web.login(["SUPPLY"])
    response = await call(web, "GET", "/erp/imports/price-template")
    assert response.status_code == 200
    assert response.content == b"PK\x03\x04"
    assert "attachment" in response.headers["content-disposition"]
    assert template.calls.last.request.headers["accept-language"] == "ru"
    await web.client.get("/api/v1/erp/imports/price-template", headers={"Accept-Language": "uz"})
    assert template.calls.last.request.headers["accept-language"] == "uz"
    await web.login(["REGISTRAR"])  # раздела снабжения нет
    assert (await call(web, "GET", "/erp/imports/price-template")).status_code == 403


JOB = f"import-apply-{IMPORT_ID}"
STATUS = f"{API}/{IMPORT_ID}/jobs"


async def test_job_starts_at_once_and_needs_supplier_prices(
    web: Web, be: Any, check: ContractChecker
) -> None:
    """Проверка и применение прайса идут фоном: ответ 202 сразу; без цен ERP не зовётся."""
    route = (
        mock(be)
        .post(f"{API}/{IMPORT_ID}/jobs/")
        .mock(return_value=httpx.Response(202, json={"task_id": JOB, "joined": False}))
    )
    await web.login(["ENGINEER"])  # цен поставщиков не видит: ERP не вызывается
    refused = await call(web, "POST", f"{BASE}/jobs", {"kind": "check"})
    assert refused.status_code == 403
    assert refused.json()["details"]["restricted"] == "supplier_prices"
    assert not route.called
    await web.login(["SUPPLY"])
    response = await call(web, "POST", f"{BASE}/jobs", {"kind": "apply"})
    assert response.status_code == 202, response.text
    assert response.json() == {"job_id": JOB, "kind": "apply", "joined": False}
    check(response, "/erp/imports/{id}/jobs", "post")


async def test_job_state_running_done_and_failed(web: Web, be: Any, check: ContractChecker) -> None:
    """Опрос: идёт, итог проверки с причинами по строкам, итог применения, отказ с кодом."""
    router = mock(be)
    route = router.get(f"{STATUS}/{JOB}/")
    await web.login(["SUPPLY"])
    path = f"{BASE}/jobs/{JOB}"

    route.mock(
        return_value=httpx.Response(200, json={"task_id": JOB, "status": "STARTED", "result": None})
    )
    running = await call(web, "GET", path)
    assert running.json().get("state") == "running", running.text
    check(running, "/erp/imports/{id}/jobs/{job}", "get")

    # ход: «обработано N из M»; потерянная и запущенная снова — «Продолжаю…»
    route.mock(
        return_value=httpx.Response(
            200,
            json={
                "task_id": JOB,
                "status": "PROGRESS",
                "result": None,
                "progress": {"done": 40, "total": 300},
                "restarted": False,
            },
        )
    )
    progress = (await call(web, "GET", path)).json()
    assert (progress["state"], progress["done"], progress["total"]) == ("running", 40, 300)
    route.mock(
        return_value=httpx.Response(
            200,
            json={
                "task_id": JOB,
                "status": "PENDING",
                "result": None,
                "progress": None,
                "restarted": True,
            },
        )
    )
    again = (await call(web, "GET", path)).json()
    assert (again["state"], again["restarted"], again["done"]) == ("running", True, None)

    checked = {
        "report": {"dry_run": True, "created": 1, "skipped": 1},
        "rows": [{"row_id": ROW_ID, "errors": ["UNKNOWN_STOCK_STATUS:X"], "warnings": []}],
    }
    result = {"status": "success", "kind": "check", "payload": checked}
    route.mock(return_value=httpx.Response(200, json={"status": "SUCCESS", "result": result}))
    done = (await call(web, "GET", path)).json()
    assert done["state"] == "done"
    assert done["kind"] == "check"
    assert done["checked"]["rows"][0]["errors"] == ["UNKNOWN_STOCK_STATUS:X"]

    applied = {
        "status": "success",
        "kind": "apply",
        "payload": {"state": "applied", "result": {"created": 2}},
    }
    route.mock(return_value=httpx.Response(200, json={"status": "SUCCESS", "result": applied}))
    done = (await call(web, "GET", path)).json()
    assert done["applied"]["result"] == {"created": 2}

    refusal = {"status": "error", "kind": "apply", "message": "SUPPLIER_REQUIRED"}
    route.mock(return_value=httpx.Response(200, json={"status": "SUCCESS", "result": refusal}))
    failed = (await call(web, "GET", path)).json()
    assert (failed["state"], failed["error"]) == ("failed", "SUPPLIER_REQUIRED")

    route.mock(return_value=httpx.Response(200, json={"status": "FAILURE", "result": None}))
    assert (await call(web, "GET", path)).json()["error"] == "IMPORT_FAILED"

    lost = {"status": "error", "kind": "apply", "message": "JOB_LOST"}
    route.mock(return_value=httpx.Response(200, json={"status": "FAILURE", "result": lost}))
    assert (await call(web, "GET", path)).json()["error"] == "JOB_LOST"

    route.mock(return_value=httpx.Response(403, json={"detail": "ROLE_NOT_PERMITTED"}))
    assert (await call(web, "GET", path)).status_code == 403
    assert (await call(web, "GET", f"{BASE}/jobs/not-a-job")).status_code == 422


async def test_apply_needs_supplier_prices_before_erp(web: Web, be: Any) -> None:
    router = mock(be)
    router.get(f"{API}/{IMPORT_ID}/review/").mock(return_value=httpx.Response(200, json=REVIEW))
    route = router.post(f"{API}/{IMPORT_ID}/apply/").mock(return_value=httpx.Response(200, json={}))
    await web.login(["ENGINEER"])  # раздел полный, цен поставщиков не видит
    refused = await call(web, "POST", f"{BASE}/apply")
    assert refused.status_code == 403
    assert refused.json()["details"]["restricted"] == "supplier_prices"
    assert not route.called


async def test_request_apply_does_not_need_supplier_prices(web: Web, be: Any) -> None:
    router = mock(be)
    kind: dict[str, Any] = {
        "code": "request",
        "proposed": "request",
        "confirmed": None,
        "options": [],
    }
    request_review: dict[str, Any] = {**REVIEW, "type": kind}
    router.get(f"{API}/{IMPORT_ID}/review/").mock(
        return_value=httpx.Response(200, json=request_review)
    )
    made = {"created": 2, "request": {"id": 7, "number": "ZV-2026-007"}}
    applied = {"state": "applied", "result": made}
    route = router.post(f"{API}/{IMPORT_ID}/apply/").mock(
        return_value=httpx.Response(200, json=applied)
    )
    await web.login(["ENGINEER"])  # цен поставщиков не видит, но заявку из импорта создаёт
    response = await call(web, "POST", f"{BASE}/apply")
    assert route.called
    assert response.status_code == 200
    assert response.json()["result"]["request"]["number"] == "ZV-2026-007"


async def test_erp_refusals_keep_the_reason_and_the_places_of_use(web: Web, be: Any) -> None:
    router = mock(be)
    used = [{"kind": "quote_line", "price_id": 9, "product_id": 4, "count": 1}]
    router.post(f"{API}/{IMPORT_ID}/cancel/").mock(
        return_value=httpx.Response(409, json={"detail": "import_in_use", "used": used})
    )
    router.patch(f"{API}/{IMPORT_ID}/rows/{ROW_ID}/").mock(
        return_value=httpx.Response(409, json={"detail": "import_closed", "state": "applied"})
    )
    await web.login(["SUPPLY"])

    cancel = await call(web, "POST", f"{BASE}/cancel-created")
    assert cancel.status_code == 409
    assert cancel.json()["details"]["reason"] == "import_in_use"
    assert cancel.json()["details"]["used"] == used
    closed = await call(web, "PATCH", f"{BASE}/rows/{ROW_ID}", {"values": {"Цена": "1"}})
    assert closed.status_code == 409
    assert closed.json()["details"]["reason"] == "import_closed"


async def test_erp_import_not_found_keeps_the_reason_for_the_screen(web: Web, be: Any) -> None:
    router = mock(be)
    router.get(f"{API}/{IMPORT_ID}/review/").mock(
        return_value=httpx.Response(404, json={"detail": "import_not_found"})
    )
    await web.login(["SUPPLY"])

    missing = await call(web, "GET", f"{BASE}/review")
    assert missing.status_code == 404
    assert missing.json()["source"] == "erp"
    assert missing.json()["details"]["reason"] == "import_not_found"


async def test_row_values_are_checked_before_erp(web: Web, be: Any) -> None:
    await web.login(["SUPPLY"])
    nested = await call(web, "PATCH", f"{BASE}/rows/{ROW_ID}", {"values": {"Цена": {"a": 1}}})
    assert nested.status_code == 422
    assert erp_data_calls(be.router) == []


async def test_author_with_only_the_import_capability_opens_and_edits_own_import(
    web: Web, be: Any
) -> None:
    router = mock(be)
    router.get(f"{API}/{IMPORT_ID}/review/").mock(return_value=httpx.Response(200, json=REVIEW))
    router.patch(f"{API}/{IMPORT_ID}/rows/{ROW_ID}/").mock(
        return_value=httpx.Response(200, json=ROW)
    )
    await web.login([custom(71, "Только импорт", {"eds.inbox.register": "full"})])

    assert (await call(web, "GET", f"{BASE}/review")).status_code == 200
    edited = await call(web, "PATCH", f"{BASE}/rows/{ROW_ID}", {"values": {"Цена": "12"}})
    assert edited.status_code == 200


async def test_an_import_the_registry_hides_is_not_opened_from_erp(
    web: Web, be: Any, eds: EdsFake
) -> None:
    """Держатель `erp.calc` без доступа к чужим импортам: реестр отказал — до ERP не доходит."""
    eds.answer(
        "GET",
        f"imports/{IMPORT_ID}",
        httpx.Response(403, json=eds_error_body("forbidden", "Нет доступа к импорту.")),
    )
    route = (
        mock(be)
        .get(f"{API}/{IMPORT_ID}/review/")
        .mock(return_value=httpx.Response(200, json=REVIEW))
    )
    await web.login([custom(72, "Расчёт", {"erp.calc": "full"})])

    assert (await call(web, "GET", f"{BASE}/review")).status_code == 403
    changed = await call(web, "PUT", f"{BASE}/header", {"supplier_company_id": 12})
    assert changed.status_code == 403
    assert not route.called
    assert erp_data_calls(be.router) == []


async def test_job_state_is_read_by_anyone_who_sees_the_import(web: Web, be: Any) -> None:
    """Состояние видит любой, кому виден импорт, не только запустивший."""
    body = {"task_id": JOB, "status": "STARTED", "result": None}
    mock(be).get(f"{STATUS}/{JOB}/").mock(return_value=httpx.Response(200, json=body))
    await web.login(["SUPPLY"])
    assert (await call(web, "GET", f"{BASE}/jobs/{JOB}")).status_code == 200


async def test_job_state_is_closed_when_the_registry_hides_the_import(
    web: Web, be: Any, eds: EdsFake
) -> None:
    """Реестр скрыл импорт — до ERP не доходит."""
    eds.answer(
        "GET",
        f"imports/{IMPORT_ID}",
        httpx.Response(403, json=eds_error_body("forbidden", "Нет доступа к импорту.")),
    )
    body = {"task_id": JOB, "status": "STARTED", "result": None}
    route = mock(be).get(f"{STATUS}/{JOB}/").mock(return_value=httpx.Response(200, json=body))
    await web.login(["SUPPLY"])
    assert (await call(web, "GET", f"{BASE}/jobs/{JOB}")).status_code == 403
    assert not route.called


async def test_price_list_is_never_applied_synchronously(web: Web, be: Any) -> None:
    """Для прайса синхронного пути нет: 409 `apply_in_background`, запись в ERP не зовётся."""
    router = mock(be)
    price = {**REVIEW, "type": {**REVIEW["type"], "code": "price_list"}}
    router.get(f"{API}/{IMPORT_ID}/review/").mock(return_value=httpx.Response(200, json=price))
    route = router.post(f"{API}/{IMPORT_ID}/apply/").mock(return_value=httpx.Response(200, json={}))
    await web.login(["SUPPLY"])
    response = await call(web, "POST", f"{BASE}/apply")
    assert response.status_code == 409
    assert response.json()["details"]["reason"] == "apply_in_background"
    assert not route.called


DICT_REVIEW: dict[str, Any] = {
    **REVIEW,
    "file_name": "countries.xlsx",
    "type": {
        "code": "dictionary",
        "proposed": "dictionary",
        "confirmed": None,
        "options": ["price_list", "request", "dictionary"],
    },
    "header": {"dictionary_kind": "countries"},
    "rows": [],
    "dictionary": {
        "kind": "countries",
        "name": {"ru": "Страны", "uz": "Mamlakatlar", "en": "Countries"},
        "columns": [{"key": "code", "name": None}, {"key": "name_ru", "name": None}],
        "kinds": [{"kind": "countries", "name": {"ru": "Страны", "uz": "", "en": ""}}],
    },
}


async def test_dictionary_import_opens_for_the_dictionary_editor_only_for_its_own_type(
    web: Web, be: Any, eds: EdsFake, check: ContractChecker
) -> None:
    """IMPORT-DICT-1: держатель «Настройки компании» без снабжения и расчёта открывает импорт
    справочника, но не чужой тип; ERP до ответа реестра не зовётся."""
    route = (
        mock(be)
        .get(f"{API}/{IMPORT_ID}/review/")
        .mock(return_value=httpx.Response(200, json=DICT_REVIEW))
    )
    await web.login(["ADMIN"])
    eds.answer("GET", f"imports/{IMPORT_ID}", httpx.Response(200, json={"type_code": "price_list"}))
    assert (await call(web, "GET", f"{BASE}/review")).status_code == 403
    assert not route.called
    eds.answer("GET", f"imports/{IMPORT_ID}", httpx.Response(200, json={"type_code": "dictionary"}))
    response = await call(web, "GET", f"{BASE}/review")
    assert response.status_code == 200, response.text
    assert response.json()["dictionary"]["columns"][0]["key"] == "code"
    check(response, "/erp/imports/{id}/review", "get")


async def test_dictionary_job_runs_in_background_without_supplier_prices_and_apply_is_refused(
    web: Web, be: Any, eds: EdsFake
) -> None:
    route = (
        mock(be)
        .post(f"{API}/{IMPORT_ID}/jobs/")
        .mock(return_value=httpx.Response(202, json={"task_id": JOB, "joined": False}))
    )
    mock(be).get(f"{API}/{IMPORT_ID}/review/").mock(
        return_value=httpx.Response(200, json=DICT_REVIEW)
    )
    eds.answer("GET", f"imports/{IMPORT_ID}", httpx.Response(200, json={"type_code": "dictionary"}))
    await web.login(["DIRECTOR"])  # цен поставщиков не видит, справочники правит
    response = await call(web, "POST", f"{BASE}/jobs", {"kind": "check"})
    assert response.status_code == 202, response.text
    assert route.called
    refused = await call(web, "POST", f"{BASE}/apply")
    assert refused.status_code == 409
    assert refused.json()["details"]["reason"] == "apply_in_background"


async def test_dictionary_header_takes_the_kind(web: Web, be: Any, eds: EdsFake) -> None:
    route = (
        mock(be)
        .put(f"{API}/{IMPORT_ID}/header/")
        .mock(return_value=httpx.Response(200, json=DICT_REVIEW))
    )
    eds.answer("GET", f"imports/{IMPORT_ID}", httpx.Response(200, json={"type_code": "dictionary"}))
    await web.login(["ADMIN"])
    response = await call(web, "PUT", f"{BASE}/header", {"dictionary_kind": "countries"})
    assert response.status_code == 200, response.text
    assert json.loads(route.calls.last.request.content) == {"dictionary_kind": "countries"}


@pytest.mark.parametrize("route", ["type", "manual"])
async def test_dictionary_editor_cannot_move_an_import_to_another_type(
    web: Web, be: Any, eds: EdsFake, route: str
) -> None:
    """Раунд 2 IMPORT-DICT-1: тип, который назвал реестр, чужого права не открывает — смена типа
    проверяется по целевому типу; до ERP запрос не доходит."""
    erp = (
        mock(be)
        .put(f"{API}/{IMPORT_ID}/type/")
        .mock(return_value=httpx.Response(200, json=DICT_REVIEW))
    )
    manual = (
        mock(be)
        .post(f"{API}/{IMPORT_ID}/manual/")
        .mock(return_value=httpx.Response(200, json=DICT_REVIEW))
    )
    eds.answer("GET", f"imports/{IMPORT_ID}", httpx.Response(200, json={"type_code": "dictionary"}))
    editor = custom(41, "Справочники", {"company.settings": "full"})
    assert (await web.login([editor])).status_code == 200
    method = "PUT" if route == "type" else "POST"
    for target in ("request", "price_list"):
        response = await call(web, method, f"{BASE}/{route}", {"type_code": target})
        assert response.status_code == 403, (target, response.text)
    assert not erp.called
    assert not manual.called


async def test_section_holder_cannot_move_an_import_to_a_dictionary(
    web: Web, be: Any, eds: EdsFake
) -> None:
    erp = (
        mock(be)
        .put(f"{API}/{IMPORT_ID}/type/")
        .mock(return_value=httpx.Response(200, json=DICT_REVIEW))
    )
    eds.answer("GET", f"imports/{IMPORT_ID}", httpx.Response(200, json={"type_code": "price_list"}))
    calc = custom(42, "Расчёт", {"erp.calc": "full"})
    assert (await web.login([calc])).status_code == 200
    response = await call(web, "PUT", f"{BASE}/type", {"type_code": "dictionary"})
    assert response.status_code == 403
    assert not erp.called


async def test_import_holder_cannot_cancel_an_applied_price_list_but_can_cancel_an_open_one(
    web: Web, be: Any, eds: EdsFake
) -> None:
    """Раунд 3: отмена применённого прайса убирает цены и карточки — её держит снабжение; свой ещё
    не применённый импорт отменяет и автор с одной возможностью «Импорт»."""
    erp = (
        mock(be)
        .post(f"{API}/{IMPORT_ID}/cancel/")
        .mock(return_value=httpx.Response(200, json=DICT_REVIEW))
    )
    importer = custom(43, "Импорт", {"eds.inbox.register": "full"})
    assert (await web.login([importer])).status_code == 200
    eds.answer(
        "GET",
        f"imports/{IMPORT_ID}",
        httpx.Response(200, json={"type_code": "price_list", "state": "done"}),
    )
    refused = await call(web, "POST", f"{BASE}/cancel-created")
    assert refused.status_code == 403
    assert not erp.called
    eds.answer(
        "GET",
        f"imports/{IMPORT_ID}",
        httpx.Response(200, json={"type_code": "price_list", "state": "awaiting_review"}),
    )
    allowed = await call(web, "POST", f"{BASE}/cancel-created")
    assert allowed.status_code == 200, allowed.text
    assert erp.called


async def test_supply_holder_cancels_an_applied_price_list(web: Web, be: Any, eds: EdsFake) -> None:
    erp = (
        mock(be)
        .post(f"{API}/{IMPORT_ID}/cancel/")
        .mock(return_value=httpx.Response(200, json=DICT_REVIEW))
    )
    eds.answer(
        "GET",
        f"imports/{IMPORT_ID}",
        httpx.Response(200, json={"type_code": "price_list", "state": "done"}),
    )
    assert (await web.login(["SUPPLY"])).status_code == 200
    response = await call(web, "POST", f"{BASE}/cancel-created")
    assert response.status_code == 200, response.text
    assert erp.called

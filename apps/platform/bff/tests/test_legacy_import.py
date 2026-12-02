"""ИМП-1г-2 (ADR-0034): «Загрузить прайс» и «Разобрать заявку» регистрируют импорт в EDS (номер и
исходный файл) и идут дальше прежним путём. Источник — `platform` с ключом `legacy:price` или
`legacy:request` (по нему ERP не читает файл второй раз); отказ регистрации прежний вход не
ломает. EDS и ERP — на respx."""

import json

import httpx
import pytest
import respx

from tests.backends import Backends
from tests.conftest import ContractChecker, Web
from tests.consts import ERP_URL
from tests.eds_letters_support import EdsFake
from tests.test_eds_imports import EDS_IMPORT, IMPORT_ID
from tests.test_erp_calc import CALC, ENCODED, erp, sheet  # noqa: F401 — фикстура
from tests.test_erp_catalog import mock

API = f"{ERP_URL}/api/v1"
REGISTERED = {"import_id": IMPORT_ID, "number": "IMP-2026-0144"}


def eds_for(be: Backends, status: int = 201) -> EdsFake:
    fake = EdsFake(be)
    fake.answer("POST", "imports", httpx.Response(status, json=EDS_IMPORT))
    return fake


async def test_price_upload_registers_an_import_with_the_legacy_source_and_keeps_the_flow(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    eds = eds_for(be)
    await web.login(["SUPPLY", "REGISTRAR"])
    route = (
        mock(be)
        .post(f"{API}/sourcing/import-catalog/")
        .mock(return_value=httpx.Response(202, json={"task_id": "abc-123"}))
    )
    response = await web.client.post(
        "/api/v1/erp/catalog/price-import",
        params={"supplier_id": "12"},
        files={"file": ("price.xlsx", b"PK\x03\x04xlsx", "application/octet-stream")},
        headers={"X-CSRF-Token": web.csrf},
    )
    assert response.status_code == 202, response.text
    check(response, "/erp/catalog/price-import", "post")
    assert response.json() == {"job_id": "abc-123", "mode": "xlsx", "registered_import": REGISTERED}
    assert b"PK\x03\x04xlsx" in route.calls.last.request.content  # прежний путь — как был
    assert route.calls.last.request.url.params["import_id"] == IMPORT_ID, (
        "ERP знает номер и сообщит итог чтения"
    )
    [sent] = eds.made("POST", "imports")
    out = sent.read()
    assert b'name="source_kind"' in out
    assert b"platform" in out
    assert b"legacy:price" in out
    assert b"PK\x03\x04xlsx" in out
    assert b"price.xlsx" in out


async def test_price_check_then_apply_registers_one_import_per_upload(
    web: Web, be: Backends
) -> None:
    eds = eds_for(be)
    await web.login(["SUPPLY", "REGISTRAR"])
    mock(be).post(f"{API}/sourcing/import-catalog/").mock(
        return_value=httpx.Response(202, json={"task_id": "abc-123"})
    )
    files = {"file": ("price.xlsx", b"PK\x03\x04xlsx", "application/octet-stream")}
    headers = {"X-CSRF-Token": web.csrf}
    url = "/api/v1/erp/catalog/price-import"
    checked = await web.client.post(
        url, params={"supplier_id": "12", "check": "true"}, files=files, headers=headers
    )
    applied = await web.client.post(
        url, params={"supplier_id": "12", "check": "false"}, files=files, headers=headers
    )
    assert checked.json()["registered_import"] == REGISTERED
    assert "registered_import" not in applied.json()
    assert len(eds.made("POST", "imports")) == 1, (
        "проверка и применение одного файла — один номер IMP"
    )


async def test_price_upload_survives_a_refused_or_missing_registration(
    web: Web, be: Backends
) -> None:
    route = (
        mock(be)
        .post(f"{API}/sourcing/import-catalog/")
        .mock(return_value=httpx.Response(202, json={"task_id": "abc-123"}))
    )
    eds = eds_for(be, status=403)
    await web.login(["SUPPLY", "REGISTRAR"])
    files = {"file": ("price.xlsx", b"PK\x03\x04xlsx", "application/octet-stream")}
    headers = {"X-CSRF-Token": web.csrf}
    refused = await web.client.post(
        "/api/v1/erp/catalog/price-import",
        params={"supplier_id": "12"},
        files=files,
        headers=headers,
    )
    assert refused.status_code == 202
    assert refused.json() == {"job_id": "abc-123", "mode": "xlsx"}
    # IMP-OWN: снабженец без «Импорт» тоже получает номер своего импорта
    eds = eds_for(be)
    await web.login(["SUPPLY"])
    before = len(eds.made("POST", "imports"))
    plain = await web.client.post(
        "/api/v1/erp/catalog/price-import",
        params={"supplier_id": "12"},
        files=files,
        headers={"X-CSRF-Token": web.csrf},
    )
    assert plain.status_code == 202
    assert plain.json()["registered_import"] == REGISTERED
    assert len(eds.made("POST", "imports")) == before + 1
    assert route.call_count == 2


async def test_engineer_without_the_import_capability_gets_the_number_of_the_request_import(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
) -> None:
    """IMP-OWN: инженер без «Импорт» после «Разобрать заявку» получает номер импорта."""
    eds = eds_for(be)
    await web.login(["ENGINEER"])
    erp.post(f"{CALC}/104/parse/").mock(return_value=httpx.Response(202, json={"task_id": "job-7"}))
    response = await web.client.post(
        f"/api/v1/erp/calc/{ENCODED}/parse",
        json={"text": "Насос 2 шт"},
        headers={"X-CSRF-Token": web.csrf},
    )
    assert response.status_code == 202, response.text
    assert response.json()["registered_import"] == REGISTERED
    [sent] = eds.made("POST", "imports")
    assert b"legacy:request" in sent.read()


async def test_request_file_and_text_register_with_the_request_source(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
    check: ContractChecker,
) -> None:
    eds = eds_for(be)
    await web.login(["SUPPLY", "REGISTRAR"])
    erp.post(f"{CALC}/104/parse/").mock(return_value=httpx.Response(202, json={"task_id": "job-7"}))
    by_file = await web.client.post(
        f"/api/v1/erp/calc/{ENCODED}/parse-file",
        files={"file": ("заявка.xlsx", b"PK\x03\x04 xlsx", "application/vnd.ms-excel")},
        headers={"X-CSRF-Token": web.csrf},
    )
    assert by_file.status_code == 202, by_file.text
    check(by_file, "/erp/calc/{number}/parse-file", "post")
    assert by_file.json() == {"job_id": "job-7", "registered_import": REGISTERED}
    by_text = await web.client.post(
        f"/api/v1/erp/calc/{ENCODED}/parse",
        json={"text": "Насос 2 шт"},
        headers={"X-CSRF-Token": web.csrf},
    )
    assert by_text.status_code == 202, by_text.text
    check(by_text, "/erp/calc/{number}/parse", "post")
    assert by_text.json()["registered_import"] == REGISTERED
    parses = [c.request for c in erp.calls if c.request.url.path.endswith("/parse/")]
    assert len(parses) == 2
    assert all(r.url.params["import_id"] == IMPORT_ID for r in parses), "ERP получает номер импорта"
    first, second = (r.read() for r in eds.made("POST", "imports"))
    assert b"legacy:request" in first
    assert "заявка.xlsx".encode() in first
    assert b"legacy:request" in second
    assert b'name="text"' in second
    assert "Насос 2 шт".encode() in second


async def test_a_refusal_of_erp_after_registration_cancels_the_new_import(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
) -> None:
    """Регистрация идёт до запроса к ERP; отказ ERP не оставляет импорт «Разбирается» навсегда."""
    eds = eds_for(be)
    eds.answer("PATCH", f"imports/{IMPORT_ID}", httpx.Response(200, json=EDS_IMPORT))
    await web.login(["SUPPLY", "REGISTRAR"])
    erp.post(f"{CALC}/104/parse/").mock(
        return_value=httpx.Response(409, json={"detail": "AI_DISABLED"})
    )
    refused = await web.client.post(
        f"/api/v1/erp/calc/{ENCODED}/parse",
        json={"text": "Насос 2 шт"},
        headers={"X-CSRF-Token": web.csrf},
    )
    assert refused.status_code == 409, refused.text
    [patch] = eds.made("PATCH", f"imports/{IMPORT_ID}")
    assert json.loads(patch.read()) == {"state": "cancelled"}


# --- ИМП-1б-2: «Применить» и «Добавить выбранные» передают ERP номер импорта ---------


def own_import(**fields: object) -> httpx.Response:
    """Импорт из EDS: автор — сотрудник 7 (тот, кто вошёл), источник — прежний вход."""
    author = {"kind": "employee", "ref": 7, "person": {"crm_user_id": 7, "full_name": "Я Сам"}}
    return httpx.Response(
        200,
        json={
            **EDS_IMPORT,
            "author": author,
            "source_ref": "legacy:price",
            "state": "awaiting_review",
            **fields,
        },
    )


async def apply_price(web: Web, route: respx.Route, **params: str) -> httpx.Response:
    response = await web.client.post(
        "/api/v1/erp/catalog/price-import",
        params={"supplier_id": "12", "check": "false", **params},
        files={"file": ("price.xlsx", b"PK\x03\x04xlsx", "application/octet-stream")},
        headers={"X-CSRF-Token": web.csrf},
    )
    assert response.status_code == 202, response.text
    return response


async def test_price_apply_passes_the_import_id_of_the_own_legacy_import_to_erp(
    web: Web, be: Backends
) -> None:
    eds = eds_for(be)
    eds.answer("GET", f"imports/{IMPORT_ID}", own_import())
    route = (
        mock(be)
        .post(f"{API}/sourcing/import-catalog/")
        .mock(return_value=httpx.Response(202, json={"task_id": "abc-123"}))
    )
    await web.login(["SUPPLY", "REGISTRAR"])
    await apply_price(web, route, import_id=IMPORT_ID)
    assert route.calls.last.request.url.params["import_id"] == IMPORT_ID


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(own_import(source_ref=None), id="not-a-legacy-entry"),
        pytest.param(
            own_import(author={"kind": "employee", "ref": 4, "person": None}),
            id="someone-elses-import",
        ),
        pytest.param(httpx.Response(404, json={"code": "NOT_FOUND", "message": "x"}), id="unknown"),
        pytest.param(httpx.Response(503, json={}), id="eds-down"),
    ],
)
async def test_price_apply_drops_an_import_id_that_is_not_the_users_own_legacy_import(
    web: Web, be: Backends, answer: httpx.Response
) -> None:
    eds = eds_for(be)
    eds.answer("GET", f"imports/{IMPORT_ID}", answer)
    route = (
        mock(be)
        .post(f"{API}/sourcing/import-catalog/")
        .mock(return_value=httpx.Response(202, json={"task_id": "abc-123"}))
    )
    await web.login(["SUPPLY", "REGISTRAR"])
    await apply_price(web, route, import_id=IMPORT_ID)
    assert "import_id" not in route.calls.last.request.url.params, (
        "применение идёт как раньше, без начала import"
    )


async def test_apply_checked_and_added_request_lines_pass_the_import_id(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
    check: ContractChecker,
) -> None:
    eds = eds_for(be)
    eds.answer("GET", f"imports/{IMPORT_ID}", own_import())
    ai = (
        mock(be)
        .post(f"{API}/sourcing/import-catalog-ai/")
        .mock(return_value=httpx.Response(202, json={"task_id": "ai-1"}))
    )
    await web.login(["SUPPLY", "REGISTRAR"])
    headers = {"X-CSRF-Token": web.csrf}
    applied = await web.client.post(
        "/api/v1/erp/catalog/price-import/apply-checked",
        json={"supplier_id": "12", "rows_token": "a" * 32, "import_id": IMPORT_ID},
        headers=headers,
    )
    assert applied.status_code == 202, applied.text
    check(applied, "/erp/catalog/price-import/apply-checked", "post")
    assert ai.calls.last.request.url.params["import_id"] == IMPORT_ID

    lines = erp.post(f"{CALC}/104/lines/").mock(return_value=httpx.Response(201, json=sheet()))
    added = await web.client.post(
        f"/api/v1/erp/calc/{ENCODED}/lines",
        json={"lines": [{"name": "Насос", "quantity": 2}], "import_id": IMPORT_ID},
        headers=headers,
    )
    assert added.status_code == 200, added.text
    assert json.loads(lines.calls.last.request.content) == {
        "lines": [{"name": "Насос", "quantity": 2}],
        "import_id": IMPORT_ID,
    }

"""ИМП-1г-2 (ADR-0034): «Загрузить прайс» и «Разобрать заявку» регистрируют импорт в EDS (номер и
исходный файл) и идут дальше прежним путём. Источник — `platform` с ключом `legacy:price` или
`legacy:request` (по нему ERP не читает файл второй раз); отказ регистрации прежний вход не
ломает. EDS и ERP — на respx."""

import httpx
import respx

from tests.backends import Backends
from tests.conftest import ContractChecker, Web
from tests.consts import ERP_URL
from tests.eds_letters_support import EdsFake
from tests.test_eds_imports import EDS_IMPORT, IMPORT_ID
from tests.test_erp_calc import CALC, ENCODED, erp  # noqa: F401 — фикстура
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
    # без права «Импорт» в EDS даже не обращаются
    await web.login(["SUPPLY"])
    before = len(eds.made("POST", "imports"))
    plain = await web.client.post(
        "/api/v1/erp/catalog/price-import",
        params={"supplier_id": "12"},
        files=files,
        headers={"X-CSRF-Token": web.csrf},
    )
    assert plain.status_code == 202
    assert "registered_import" not in plain.json()
    assert len(eds.made("POST", "imports")) == before
    assert route.call_count == 2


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
    first, second = (r.read() for r in eds.made("POST", "imports"))
    assert b"legacy:request" in first
    assert "заявка.xlsx".encode() in first
    assert b"legacy:request" in second
    assert b'name="text"' in second
    assert "Насос 2 шт".encode() in second

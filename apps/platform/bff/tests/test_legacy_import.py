"""ИМП-1г-2 (ADR-0034): «Разобрать заявку» регистрирует импорт в EDS (номер и
исходный файл) и идёт дальше прежним путём (прайс — общее окно «Импорт»). Источник —
`platform` с ключом `legacy:request` (по нему ERP не читает файл второй раз); отказ
регистрации прежний вход не ломает. EDS и ERP — на respx."""

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import respx

from tests.backends import Backends
from tests.conftest import ContractChecker, Web
from tests.consts import ERP_URL
from tests.eds_letters_support import EdsFake
from tests.test_eds_imports import EDS_IMPORT, IMPORT_ID
from tests.test_erp_calc import CALC, ENCODED, erp, sheet  # noqa: F401 — фикстура

API = f"{ERP_URL}/api/v1"
REGISTERED = {"import_id": IMPORT_ID, "number": "IMP-2026-0144"}


def eds_for(be: Backends, status: int = 201) -> EdsFake:
    fake = EdsFake(be)
    fake.answer("POST", "imports", httpx.Response(status, json=EDS_IMPORT))
    return fake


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


async def test_added_request_lines_pass_the_import_id(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
    check: ContractChecker,
) -> None:
    eds = eds_for(be)
    eds.answer("GET", f"imports/{IMPORT_ID}", own_import())
    await web.login(["SUPPLY", "REGISTRAR"])
    headers = {"X-CSRF-Token": web.csrf}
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


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/v1/erp/catalog/price-import/template"),
        ("post", "/api/v1/erp/catalog/price-import"),
        ("post", "/api/v1/erp/catalog/price-import/apply-checked"),
        ("get", "/api/v1/erp/catalog/price-import/abc-123"),
    ],
)
async def test_old_price_entry_is_gone_the_common_window_is_the_only_way(
    web: Web, method: str, path: str
) -> None:
    """IMPORT-PRICE-2: прежний вход «Загрузить прайс» удалён: адреса прежнего входа не отвечают."""
    await web.login(["SUPPLY", "REGISTRAR"])
    response = await web.client.request(method, path, headers={"X-CSRF-Token": web.csrf})
    assert response.status_code in (404, 405), response.text


# --- CALC-PARSE-REQUEST-FILE: ключ источника называет заявку, карточка ведёт к расчёту ---


async def test_the_request_import_names_its_request_in_the_source_key(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
) -> None:
    eds = eds_for(be)
    await web.login(["SUPPLY", "REGISTRAR"])
    erp.post(f"{CALC}/104/parse/").mock(return_value=httpx.Response(202, json={"task_id": "job-7"}))
    for number in ("RQ-2026-104", ENCODED):
        sent = await web.client.post(
            f"/api/v1/erp/calc/{number}/parse",
            json={"text": "Насос 2 шт"},
            headers={"X-CSRF-Token": web.csrf},
        )
        assert sent.status_code == 202, sent.text
    latin, other = (r.read() for r in eds.made("POST", "imports"))
    assert b"legacy:request:RQ-2026-104" in latin
    assert b"legacy:request:" not in other  # номер неподходящего вида — без номера
    assert b"legacy:request" in other


def card(source_ref: str, **extra: object) -> httpx.Response:
    return httpx.Response(
        200, json={**EDS_IMPORT, "state": "awaiting_review", "source_ref": source_ref, **extra}
    )


async def test_the_card_of_a_request_import_has_the_type_and_a_link_to_the_calc(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
    check: ContractChecker,
) -> None:
    eds = eds_for(be)
    eds.answer("GET", f"imports/{IMPORT_ID}", card("legacy:request:RQ-2026-104"))
    erp.get(f"{API}/ai/imports/{IMPORT_ID}/access/").mock(
        return_value=httpx.Response(200, json={"can_review": True})
    )
    await web.login(["SUPPLY"])
    response = await web.client.get(f"/api/v1/eds/imports/{IMPORT_ID}")
    assert response.status_code == 200, response.text
    check(response, "/eds/imports/{id}", "get")
    body = response.json()
    assert (body["type_code"], body["request_number"]) == ("request", "RQ-2026-104")


async def test_no_link_when_the_calc_is_missing_or_unreadable_and_no_error(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
) -> None:
    eds = eds_for(be)
    eds.answer("GET", f"imports/{IMPORT_ID}", card("legacy:request:RQ-2026-104"))
    erp.get(f"{API}/ai/imports/{IMPORT_ID}/access/").mock(
        return_value=httpx.Response(200, json={"can_review": True})
    )
    await web.login(["SUPPLY"])
    erp.get(f"{CALC}/deals/").mock(return_value=httpx.Response(200, json={"results": []}))
    missing = await web.client.get(f"/api/v1/eds/imports/{IMPORT_ID}")
    assert missing.status_code == 200
    assert missing.json()["request_number"] is None
    erp.get(f"{CALC}/deals/").mock(return_value=httpx.Response(503))
    down = await web.client.get(f"/api/v1/eds/imports/{IMPORT_ID}")
    assert down.status_code == 200
    assert down.json()["request_number"] is None
    await web.login(["LAWYER"])  # без раздела расчёта ссылки нет, ERP не спрашивается
    erp.get(f"{CALC}/deals/").mock(
        return_value=httpx.Response(200, json={"results": [{"id": 104}]})
    )
    calls = len(erp.calls)
    nope = await web.client.get(f"/api/v1/eds/imports/{IMPORT_ID}")
    assert nope.status_code == 200
    assert nope.json()["request_number"] is None
    assert not any("/calc/deals/" in str(c.request.url) for c in list(erp.calls)[calls:])


# --- CALC-PARSE-REQUEST-FILE: приложенный к заявке файл регистрируется в архиве ---------


def stored(erp: respx.MockRouter) -> None:  # noqa: F811
    erp.get(f"{CALC}/104/parse-request-file/7/").mock(
        return_value=httpx.Response(
            200, json={"running": False, "task_id": None, "import_id": None}
        )
    )
    erp.get(f"{API}/crm/deals/104/request-files/7/").mock(
        return_value=httpx.Response(
            200,
            content=b"PK\x03\x04 stored",
            headers={"content-disposition": "attachment; filename*=UTF-8''request.xlsx"},
        )
    )


async def test_an_attached_file_is_registered_like_an_uploaded_one_with_the_import_number(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
    check: ContractChecker,
) -> None:
    eds = eds_for(be)
    stored(erp)
    await web.login(["SUPPLY", "REGISTRAR"])
    job = erp.post(f"{CALC}/104/parse-request-file/7/").mock(
        return_value=httpx.Response(202, json={"task_id": "job-7"})
    )
    response = await web.client.post(
        "/api/v1/erp/calc/RQ-2026-104/parse-request-file/7", headers={"X-CSRF-Token": web.csrf}
    )
    assert response.status_code == 202, response.text
    check(response, "/erp/calc/{number}/parse-request-file/{file_id}", "post")
    assert response.json() == {"job_id": "job-7", "registered_import": REGISTERED}
    [sent] = eds.made("POST", "imports")
    body = sent.read()
    assert b"legacy:request:RQ-2026-104" in body
    assert b"request.xlsx" in body
    assert b"PK\x03\x04 stored" in body  # файл взят у ERP, не от браузера
    assert job.calls.last.request.url.params["import_id"] == IMPORT_ID


async def test_a_repeat_while_the_job_runs_drops_the_second_import_and_keeps_the_first(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
) -> None:
    eds = eds_for(be)
    eds.answer("PATCH", f"imports/{IMPORT_ID}", httpx.Response(200, json=EDS_IMPORT))
    stored(erp)
    await web.login(["SUPPLY", "REGISTRAR"])
    erp.post(f"{CALC}/104/parse-request-file/7/").mock(
        return_value=httpx.Response(202, json={"task_id": "job-7", "running": True})
    )
    response = await web.client.post(
        "/api/v1/erp/calc/RQ-2026-104/parse-request-file/7", headers={"X-CSRF-Token": web.csrf}
    )
    assert response.status_code == 202, response.text
    assert response.json() == {"job_id": "job-7"}  # нового номера нет: идёт прежний разбор
    [patch] = eds.made("PATCH", f"imports/{IMPORT_ID}")
    assert json.loads(patch.read()) == {"state": "cancelled"}


async def test_a_refusal_of_erp_cancels_the_import_of_an_attached_file(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
) -> None:
    eds = eds_for(be)
    eds.answer("PATCH", f"imports/{IMPORT_ID}", httpx.Response(200, json=EDS_IMPORT))
    stored(erp)
    await web.login(["SUPPLY", "REGISTRAR"])
    erp.post(f"{CALC}/104/parse-request-file/7/").mock(
        return_value=httpx.Response(409, json={"detail": "AI_DISABLED"})
    )
    refused = await web.client.post(
        "/api/v1/erp/calc/RQ-2026-104/parse-request-file/7", headers={"X-CSRF-Token": web.csrf}
    )
    assert refused.status_code == 409
    assert len(eds.made("PATCH", f"imports/{IMPORT_ID}")) == 1


def running_state(router: respx.MockRouter, import_id: str | None = IMPORT_ID) -> None:
    router.get(f"{CALC}/104/parse-request-file/7/").mock(
        return_value=httpx.Response(
            200,
            json={"running": True, "state": "running", "task_id": "job-7", "import_id": import_id},
        )
    )


async def test_a_second_window_gets_the_live_import_of_the_running_job_and_registers_nothing(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
) -> None:
    """Два окна на один файл: второе получает идущий разбор и его импорт, новой записи нет."""
    eds = eds_for(be)
    eds.answer("GET", f"imports/{IMPORT_ID}", own_import(source_ref="legacy:request:RQ-2026-104"))
    stored_route = erp.get(f"{API}/crm/deals/104/request-files/7/")
    running_state(erp)
    post = erp.post(f"{CALC}/104/parse-request-file/7/")
    await web.login(["SUPPLY", "REGISTRAR"])
    response = await web.client.post(
        "/api/v1/erp/calc/RQ-2026-104/parse-request-file/7", headers={"X-CSRF-Token": web.csrf}
    )
    assert response.status_code == 202, response.text
    assert response.json() == {"job_id": "job-7", "registered_import": REGISTERED}
    assert eds.made("POST", "imports") == []
    assert stored_route.call_count == 0
    assert post.call_count == 0


async def test_a_closed_import_of_the_running_job_is_not_handed_to_the_second_window(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
) -> None:
    eds = eds_for(be)
    eds.answer(
        "GET",
        f"imports/{IMPORT_ID}",
        own_import(state="cancelled", source_ref="legacy:request:RQ-2026-104"),
    )
    running_state(erp)
    await web.login(["SUPPLY", "REGISTRAR"])
    response = await web.client.post(
        "/api/v1/erp/calc/RQ-2026-104/parse-request-file/7", headers={"X-CSRF-Token": web.csrf}
    )
    assert response.status_code == 202, response.text
    assert response.json() == {"job_id": "job-7"}


async def test_a_race_of_two_windows_cancels_the_extra_import_and_returns_the_live_one(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
) -> None:
    eds = eds_for(be)
    live_id = "0b1c2d3e-4f50-4a6b-8c7d-9e0f1a2b3c4d"
    eds.answer(
        "GET",
        f"imports/{live_id}",
        own_import(
            import_id=live_id, number="IMP-2026-0099", source_ref="legacy:request:RQ-2026-104"
        ),
    )
    eds.answer("PATCH", f"imports/{IMPORT_ID}", httpx.Response(200, json=EDS_IMPORT))
    stored(erp)
    erp.post(f"{CALC}/104/parse-request-file/7/").mock(
        return_value=httpx.Response(
            202, json={"task_id": "job-7", "running": True, "import_id": live_id}
        )
    )
    await web.login(["SUPPLY", "REGISTRAR"])
    response = await web.client.post(
        "/api/v1/erp/calc/RQ-2026-104/parse-request-file/7", headers={"X-CSRF-Token": web.csrf}
    )
    assert response.status_code == 202, response.text
    assert response.json() == {
        "job_id": "job-7",
        "registered_import": {"import_id": live_id, "number": "IMP-2026-0099"},
    }
    assert len(eds.made("PATCH", f"imports/{IMPORT_ID}")) == 1


@pytest.mark.parametrize("declared", [True, False])
async def test_a_file_over_the_limit_is_refused_before_it_is_registered_in_eds(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
    declared: bool,
) -> None:
    """Большой файл → 422 `file_too_large`, EDS не вызван: с заголовком длины и потоком без него."""
    eds = eds_for(be)
    limit = 10 * 1024 * 1024
    erp.get(f"{CALC}/104/parse-request-file/7/").mock(
        return_value=httpx.Response(
            200, json={"running": False, "task_id": None, "import_id": None}
        )
    )
    headers = {"content-disposition": "attachment; filename=big.xlsx"}
    if declared:
        headers["content-length"] = str(limit + 1)
        response = httpx.Response(200, content=b"x" * (limit + 1), headers=headers)
    else:
        # поток без длины: httpx не ставит content-length для итератора

        async def chunks() -> AsyncIterator[bytes]:
            for _ in range(11):
                yield b"x" * 1024 * 1024

        response = httpx.Response(200, content=chunks(), headers=headers)
        assert "content-length" not in response.headers
    erp.get(f"{API}/crm/deals/104/request-files/7/").mock(return_value=response)
    await web.login(["SUPPLY", "REGISTRAR"])
    result = await web.client.post(
        "/api/v1/erp/calc/RQ-2026-104/parse-request-file/7", headers={"X-CSRF-Token": web.csrf}
    )
    assert result.status_code == 422, result.text
    assert result.json()["details"]["reason"] == "file_too_large"
    assert eds.made("POST", "imports") == []


async def test_a_window_back_after_the_job_finished_gets_the_same_import_and_no_copy(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
) -> None:
    """Окно закрыли в ходе разбора, вернулись после: тот же импорт и задание, без копии и модели."""
    eds = eds_for(be)
    eds.answer("GET", f"imports/{IMPORT_ID}", own_import(source_ref="legacy:request:RQ-2026-104"))
    stored_route = erp.get(f"{API}/crm/deals/104/request-files/7/")
    erp.get(f"{CALC}/104/parse-request-file/7/").mock(
        return_value=httpx.Response(
            200,
            json={"running": False, "state": "done", "task_id": "job-7", "import_id": IMPORT_ID},
        )
    )
    post = erp.post(f"{CALC}/104/parse-request-file/7/")
    await web.login(["SUPPLY", "REGISTRAR"])
    result = await web.client.post(
        "/api/v1/erp/calc/RQ-2026-104/parse-request-file/7", headers={"X-CSRF-Token": web.csrf}
    )
    assert result.status_code == 202, result.text
    assert result.json() == {"job_id": "job-7", "registered_import": REGISTERED}
    assert eds.made("POST", "imports") == []
    assert stored_route.call_count == 0
    assert post.call_count == 0


async def test_a_finished_job_whose_import_was_cancelled_is_parsed_anew(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
) -> None:
    eds = eds_for(be)
    eds.answer(
        "GET",
        f"imports/{IMPORT_ID}",
        own_import(state="cancelled", source_ref="legacy:request:RQ-2026-104"),
    )
    erp.get(f"{API}/crm/deals/104/request-files/7/").mock(
        return_value=httpx.Response(
            200,
            content=b"PK\x03\x04 stored",
            headers={"content-disposition": "attachment; filename=request.xlsx"},
        )
    )
    erp.get(f"{CALC}/104/parse-request-file/7/").mock(
        return_value=httpx.Response(
            200,
            json={"running": False, "state": "done", "task_id": "job-6", "import_id": IMPORT_ID},
        )
    )
    post = erp.post(f"{CALC}/104/parse-request-file/7/").mock(
        return_value=httpx.Response(202, json={"task_id": "job-8"})
    )
    await web.login(["SUPPLY", "REGISTRAR"])
    result = await web.client.post(
        "/api/v1/erp/calc/RQ-2026-104/parse-request-file/7", headers={"X-CSRF-Token": web.csrf}
    )
    assert result.status_code == 202, result.text
    assert result.json()["job_id"] == "job-8"
    assert post.call_count == 1
    assert len(eds.made("POST", "imports")) == 1


def _file_and_post(router: respx.MockRouter, state: dict[str, Any]) -> respx.Route:
    router.get(f"{CALC}/104/parse-request-file/7/").mock(
        return_value=httpx.Response(200, json=state)
    )
    router.get(f"{API}/crm/deals/104/request-files/7/").mock(
        return_value=httpx.Response(
            200,
            content=b"PK\x03\x04 stored",
            headers={"content-disposition": "attachment; filename=request.xlsx"},
        )
    )
    return router.post(f"{CALC}/104/parse-request-file/7/").mock(
        return_value=httpx.Response(202, json={"task_id": "job-new"})
    )


@pytest.mark.parametrize(
    ("outcome", "import_state"),
    [("failed", "awaiting_review"), ("lost", "awaiting_review"), ("done", "unreadable")],
)
async def test_a_failed_lost_or_unreadable_parse_is_not_handed_out_again(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
    outcome: str,
    import_state: str,
) -> None:
    """Упавшее/потерянное задание или импорт «Не прочитан» не живые: новый разбор и новый импорт."""
    eds = eds_for(be)
    eds.answer(
        "GET",
        f"imports/{IMPORT_ID}",
        own_import(state=import_state, source_ref="legacy:request:RQ-2026-104"),
    )
    post = _file_and_post(
        erp,
        {"running": False, "state": outcome, "task_id": "job-old", "import_id": IMPORT_ID},
    )
    await web.login(["SUPPLY", "REGISTRAR"])
    result = await web.client.post(
        "/api/v1/erp/calc/RQ-2026-104/parse-request-file/7", headers={"X-CSRF-Token": web.csrf}
    )
    assert result.status_code == 202, result.text
    assert result.json()["job_id"] == "job-new"
    assert post.call_count == 1
    assert len(eds.made("POST", "imports")) == 1


async def test_an_import_of_another_author_is_never_handed_out_again(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
) -> None:
    """Живой импорт чужого автора не отдаётся: свой новый, задание заново."""
    eds = eds_for(be)
    stranger = {"kind": "employee", "ref": 99, "person": {"crm_user_id": 99, "full_name": "Чужой"}}
    eds.answer(
        "GET",
        f"imports/{IMPORT_ID}",
        own_import(author=stranger, source_ref="legacy:request:RQ-2026-104"),
    )
    post = _file_and_post(
        erp,
        {"running": False, "state": "done", "task_id": "job-old", "import_id": IMPORT_ID},
    )
    await web.login(["SUPPLY", "REGISTRAR"])
    result = await web.client.post(
        "/api/v1/erp/calc/RQ-2026-104/parse-request-file/7", headers={"X-CSRF-Token": web.csrf}
    )
    assert result.status_code == 202, result.text
    assert result.json()["job_id"] == "job-new"
    assert post.call_count == 1
    assert len(eds.made("POST", "imports")) == 1


async def test_a_lost_job_cancels_its_own_import_before_a_new_one_is_registered(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
) -> None:
    eds = eds_for(be)
    eds.answer(
        "GET",
        f"imports/{IMPORT_ID}",
        own_import(state="parsing", source_ref="legacy:request:RQ-2026-104"),
    )
    eds.answer("PATCH", f"imports/{IMPORT_ID}", httpx.Response(200, json=EDS_IMPORT))
    post = _file_and_post(
        erp,
        {"running": False, "state": "lost", "task_id": "job-old", "import_id": IMPORT_ID},
    )
    await web.login(["SUPPLY", "REGISTRAR"])
    result = await web.client.post(
        "/api/v1/erp/calc/RQ-2026-104/parse-request-file/7", headers={"X-CSRF-Token": web.csrf}
    )
    assert result.status_code == 202, result.text
    assert result.json()["job_id"] == "job-new"
    [patch] = eds.made("PATCH", f"imports/{IMPORT_ID}")
    assert json.loads(patch.read()) == {"state": "cancelled"}
    assert post.call_count == 1
    assert len(eds.made("POST", "imports")) == 1


async def test_the_author_of_a_legacy_import_can_cancel_it_without_the_import_capability(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
    check: ContractChecker,
) -> None:
    eds = eds_for(be)
    eds.answer(
        "GET",
        f"imports/{IMPORT_ID}",
        own_import(state="parsing", source_ref="legacy:request:RQ-2026-104"),
    )
    erp.get(f"{API}/ai/imports/{IMPORT_ID}/access/").mock(
        return_value=httpx.Response(200, json={"can_review": True})
    )
    await web.login(["SUPPLY"])  # без «Импорта»
    response = await web.client.get(f"/api/v1/eds/imports/{IMPORT_ID}")
    assert response.status_code == 200, response.text
    check(response, "/eds/imports/{id}", "get")
    assert response.json()["can_cancel"] is True


SOMEONE_ELSE = {"kind": "employee", "ref": 8, "person": {"crm_user_id": 8, "full_name": "Коллега"}}
USED_LINK = {"domain": "erp", "record_type": "request", "record_id": "104", "count": 2}


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({"author": SOMEONE_ELSE, "state": "parsing"}, id="someone-elses"),
        pytest.param({"state": "parsing", "links": [USED_LINK]}, id="own-but-used"),
        pytest.param({"state": "done"}, id="own-but-done"),
        pytest.param({"state": "cancelled"}, id="own-but-cancelled"),
    ],
)
async def test_without_the_import_capability_only_the_own_open_unused_legacy_import_is_cancellable(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811
    fields: dict[str, Any],
) -> None:
    eds = eds_for(be)
    eds.answer(
        "GET",
        f"imports/{IMPORT_ID}",
        own_import(source_ref="legacy:request:RQ-2026-104", **fields),
    )
    erp.get(f"{API}/ai/imports/{IMPORT_ID}/access/").mock(
        return_value=httpx.Response(200, json={"can_review": True})
    )
    await web.login(["SUPPLY"])  # без «Импорта»
    response = await web.client.get(f"/api/v1/eds/imports/{IMPORT_ID}")
    assert response.status_code == 200, response.text
    assert response.json()["can_cancel"] is False

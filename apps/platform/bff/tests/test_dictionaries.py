"""Справочники как данные (EDS-REG): каталог «вид → домен», чтение по разделам владельца, правка —
`admin: full`, тело и ответы EDS как есть, ошибки EDS в формате `Error`. EDS — на respx."""

import io
import json
from typing import Any

import httpx
import pytest
from openpyxl import load_workbook

from app import dictionary_files as files
from app.cookies import CSRF_HEADER
from app.schemas_dictionaries import Dictionary, DictionaryItem
from tests.backends import Backends
from tests.conftest import ContractChecker, Web
from tests.consts import CRM_URL, ERP_URL
from tests.eds_letters_support import EdsFake, eds_error_body

BASE = "/api/v1/dictionaries"
NAME = {"ru": "Письмо банка", "uz": "Bank xati", "en": "Bank letter"}
ITEM: dict[str, Any] = {
    "code": "bank",
    "name": NAME,
    "attrs": {"urgent": False, "due_days": None},
    "active": True,
    "position": 20,
    "used": True,
}
CATALOG = {
    "items": [
        {
            "kind": "letter-kinds",
            "name": {"ru": "Виды входящих документов", "uz": "Turlar", "en": "Types"},
            "closed": False,
            "attrs": [
                {
                    "key": "urgent",
                    "type": "boolean",
                    "name": NAME,
                    "minimum": None,
                    "maximum": None,
                },
                {"key": "due_days", "type": "integer", "name": NAME, "minimum": 1, "maximum": 365},
            ],
        },
        # Вид, о котором BFF не знает, на экран не попадает.
        {"kind": "secret-kinds", "name": NAME, "closed": False, "attrs": []},
    ]
}


CRM_CATALOG = {
    "items": [
        {
            "kind": "mail-types",
            "name": {"ru": "Типы входящих писем", "uz": "Turlar", "en": "Mail types"},
            "closed": False,
            "attrs": [
                {
                    "key": "default_action",
                    "type": "choice",
                    "name": NAME,
                    "minimum": None,
                    "maximum": None,
                    "options": [{"value": "create_lead", "name": NAME}],
                }
            ],
        }
    ]
}


ERP_CATALOG = {
    "items": [
        {
            "kind": "currencies",
            "name": {"ru": "Валюты", "uz": "Valyutalar", "en": "Currencies"},
            "closed": False,
            "codes": "given",
            "attrs": [{"key": "symbol", "type": "text", "name": NAME, "required": False}],
        }
    ]
}
ERP_ITEM: dict[str, Any] = {
    "code": "USD",
    "name": {"ru": "Доллар США", "uz": "AQSH dollari", "en": "US dollar"},
    "attrs": {"symbol": "$"},
    "active": True,
    "position": 10,
    "used": None,
}


@pytest.fixture
def eds(be: Backends) -> EdsFake:
    be.router.get(f"{CRM_URL}/api/v1/dictionaries").mock(
        return_value=httpx.Response(200, json=CRM_CATALOG)
    )
    be.router.get(f"{ERP_URL}/api/v1/dictionaries").mock(
        return_value=httpx.Response(200, json=ERP_CATALOG)
    )
    fake = EdsFake(be)
    fake.answer("GET", "dictionaries", httpx.Response(200, json=CATALOG))
    fake.answer("GET", "dictionaries/letter-kinds", httpx.Response(200, json={"items": [ITEM]}))
    fake.answer("POST", "dictionaries/letter-kinds", httpx.Response(201, json=ITEM))
    fake.answer("PATCH", "dictionaries/letter-kinds/bank", httpx.Response(200, json=ITEM))
    fake.answer(
        "PUT", "dictionaries/letter-kinds/order", httpx.Response(200, json={"items": [ITEM]})
    )
    fake.answer("DELETE", "dictionaries/letter-kinds/other", httpx.Response(204))
    return fake


async def test_catalog_adds_owner_and_area(web: Web, eds: EdsFake, check: ContractChecker) -> None:
    assert (await web.login(["ADMIN"])).status_code == 200
    response = await web.client.get(BASE)
    check(response, "/dictionaries", "get")
    assert response.json()["unavailable"] == []
    assert [(d["kind"], d["owner"], d["area"]) for d in response.json()["items"]] == [
        ("letter-kinds", "eds", "documents"),
        ("mail-types", "crm", "mail"),
        ("currencies", "erp", "calc"),
    ]
    erp = response.json()["items"][2]
    assert (erp["codes"], erp["attrs"][0]["type"]) == ("given", "text")
    [choice] = response.json()["items"][1]["attrs"]
    assert (choice["type"], choice["options"][0]["value"]) == ("choice", "create_lead")
    # Каждый видит те справочники, что ему положено читать: делопроизводитель — писем и почты,
    # снабженец без писем и настроек — ни одного (403).
    assert (await web.login(["REGISTRAR"])).status_code == 200
    registrar = await web.client.get(BASE)
    assert [d["kind"] for d in registrar.json()["items"]] == ["letter-kinds", "mail-types"]
    assert (await web.login(["SUPPLY"])).status_code == 200
    assert (await web.client.get(BASE)).status_code == 403


async def test_items_for_letter_workers_and_admin(
    web: Web, eds: EdsFake, check: ContractChecker
) -> None:
    for code in ("REGISTRAR", "DIRECTOR", "ADMIN", "MANAGER_ALL"):
        assert (await web.login([code])).status_code == 200
        response = await web.client.get(f"{BASE}/letter-kinds", params={"include_hidden": "true"})
        check(response, "/dictionaries/{kind}", "get")
        assert response.json() == {"items": [{**ITEM, "source": None}]}
    assert eds.made("GET", "dictionaries/letter-kinds")[-1].url.params["include_hidden"] == "true"
    assert (await web.login(["SUPPLY"])).status_code == 200
    assert (await web.client.get(f"{BASE}/letter-kinds")).status_code == 403
    assert (await web.client.get(f"{BASE}/secret-kinds")).status_code == 404


async def test_admin_changes_and_the_body_goes_to_eds(
    web: Web, eds: EdsFake, check: ContractChecker
) -> None:
    assert (await web.login(["ADMIN"])).status_code == 200
    created = await web.send(
        "POST",
        f"{BASE}/letter-kinds",
        json={"name": {"ru": " Претензия "}, "attrs": {"urgent": True}},
    )
    check(created, "/dictionaries/{kind}", "post")
    assert created.status_code == 201
    [sent] = eds.made("POST", "dictionaries/letter-kinds")
    assert sent.read() == (
        b'{"name":{"ru":"\xd0\x9f\xd1\x80\xd0\xb5\xd1\x82\xd0\xb5\xd0\xbd\xd0\xb7\xd0\xb8\xd1\x8f",'
        b'"uz":"","en":""},"attrs":{"urgent":true}}'
    )
    hidden = await web.send("PATCH", f"{BASE}/letter-kinds/bank", json={"active": False})
    check(hidden, "/dictionaries/{kind}/{code}", "patch")
    assert eds.made("PATCH", "dictionaries/letter-kinds/bank")[0].read() == b'{"active":false}'
    ordered = await web.send("PUT", f"{BASE}/letter-kinds/order", json={"codes": ["bank"]})
    check(ordered, "/dictionaries/{kind}/order", "put")
    removed = await web.send("DELETE", f"{BASE}/letter-kinds/other")
    assert removed.status_code == 204


async def test_eds_conflict_keeps_the_reason(web: Web, eds: EdsFake) -> None:
    eds.answer(
        "DELETE",
        "dictionaries/letter-kinds/bank",
        httpx.Response(
            409,
            json=eds_error_body(
                "CONFLICT",
                "Значение уже есть у писем — его можно только скрыть.",
                reason="value_in_use",
            ),
        ),
    )
    assert (await web.login(["ADMIN"])).status_code == 200
    response = await web.send("DELETE", f"{BASE}/letter-kinds/bank")
    assert response.status_code == 409
    assert response.json()["details"]["reason"] == "value_in_use"
    assert response.json()["message"] == "Значение уже есть у писем — его можно только скрыть."


async def test_only_admin_full_changes(web: Web, eds: EdsFake) -> None:
    for code in ("REGISTRAR", "DIRECTOR"):
        assert (await web.login([code])).status_code == 200
        response = await web.send("POST", f"{BASE}/letter-kinds", json={"name": {"ru": "X"}})
        assert response.status_code == 403
        assert (await web.send("DELETE", f"{BASE}/letter-kinds/other")).status_code == 403
    assert eds.made("POST", "dictionaries/letter-kinds") == []


async def test_catalog_is_partial_when_crm_is_down_and_all_down_is_an_error(
    web: Web, be: Backends, eds: EdsFake
) -> None:
    be.router.get(f"{CRM_URL}/api/v1/dictionaries").mock(return_value=httpx.Response(503))
    assert (await web.login(["ADMIN"])).status_code == 200
    response = await web.client.get(BASE)
    assert response.status_code == 200
    assert [d["kind"] for d in response.json()["items"]] == ["letter-kinds", "currencies"]
    assert response.json()["unavailable"] == ["crm"]

    eds.answer("GET", "dictionaries", httpx.Response(503))
    be.router.get(f"{ERP_URL}/api/v1/dictionaries").mock(return_value=httpx.Response(503))
    assert (await web.client.get(BASE)).status_code == 503


async def test_catalog_gives_the_letter_kind_field_options_from_eds(web: Web, eds: EdsFake) -> None:
    eds.answer(
        "GET",
        "dictionaries/letter-kinds",
        httpx.Response(
            200,
            json={
                "items": [
                    ITEM,
                    {**ITEM, "code": "old", "active": False, "name": {**NAME, "ru": "Старый"}},
                ]
            },
        ),
    )
    be_catalog = {
        "items": [
            {
                "kind": "mail-types",
                "name": NAME,
                "closed": False,
                "attrs": [
                    {
                        "key": "letter_kind",
                        "type": "choice",
                        "name": NAME,
                        "options": [],
                        "required": False,
                    }
                ],
            }
        ]
    }
    web.be.router.get(f"{CRM_URL}/api/v1/dictionaries").mock(
        return_value=httpx.Response(200, json=be_catalog)
    )
    assert (await web.login(["ADMIN"])).status_code == 200
    response = await web.client.get(BASE)
    mail = next(d for d in response.json()["items"] if d["kind"] == "mail-types")
    [attr] = mail["attrs"]
    assert (attr["required"], [o["value"] for o in attr["options"]]) == (False, ["bank"])


async def test_erp_values_have_codes_given_by_people(
    web: Web, be: Backends, eds: EdsFake, check: ContractChecker
) -> None:
    """Справочники «Расчёта» ERP (решение 2026-11-11): код задаёт человек и уходит в ERP."""
    listed = be.router.get(f"{ERP_URL}/api/v1/dictionaries/currencies").mock(
        return_value=httpx.Response(200, json={"items": [ERP_ITEM]})
    )
    created = be.router.post(f"{ERP_URL}/api/v1/dictionaries/currencies").mock(
        return_value=httpx.Response(201, json={**ERP_ITEM, "code": "KZT"})
    )
    patched = be.router.patch(f"{ERP_URL}/api/v1/dictionaries/currencies/USD").mock(
        return_value=httpx.Response(200, json=ERP_ITEM)
    )
    assert (await web.login(["ADMIN"])).status_code == 200
    response = await web.client.get(f"{BASE}/currencies", params={"include_hidden": "true"})
    check(response, "/dictionaries/{kind}", "get")
    assert response.json()["items"][0]["code"] == "USD"
    assert listed.calls.last.request.url.params["include_hidden"] == "true"
    made = await web.send(
        "POST", f"{BASE}/currencies", json={"code": "KZT", "name": {"ru": "Тенге"}, "attrs": {}}
    )
    check(made, "/dictionaries/{kind}", "post")
    assert json.loads(created.calls.last.request.content)["code"] == "KZT"
    changed = await web.send("PATCH", f"{BASE}/currencies/USD", json={"name": {"ru": "Доллар"}})
    check(changed, "/dictionaries/{kind}/{code}", "patch")
    assert patched.call_count == 1


async def test_document_kinds_of_a_product_are_an_erp_calc_list(
    web: Web, be: Backends, eds: EdsFake
) -> None:
    """CATALOG-CARD-STD: виды документов товара правятся в «Справочниках», не в админке ERP."""
    row = {**ERP_ITEM, "code": "quality-cert", "attrs": {"has_validity": True}}
    created = be.router.post(f"{ERP_URL}/api/v1/dictionaries/document-kinds").mock(
        return_value=httpx.Response(201, json=row)
    )
    refused = be.router.delete(f"{ERP_URL}/api/v1/dictionaries/document-kinds/quality-cert").mock(
        return_value=httpx.Response(
            409, json={"code": "CONFLICT", "message": "x", "details": {"reason": "value_in_use"}}
        )
    )
    assert (await web.login(["DIRECTOR"])).status_code == 200
    made = await web.send(
        "POST",
        f"{BASE}/document-kinds",
        json={
            "code": "quality-cert",
            "name": {"ru": "Сертификат"},
            "attrs": {"has_validity": True},
        },
    )
    assert made.status_code == 201, made.text
    assert json.loads(created.calls.last.request.content)["code"] == "quality-cert"
    used = await web.send("DELETE", f"{BASE}/document-kinds/quality-cert")
    assert used.status_code == 409
    assert used.json()["details"]["reason"] == "value_in_use"
    assert refused.call_count == 1
    await web.send("POST", "/auth/logout")
    assert (await web.login(["MANAGER"])).status_code == 200
    assert (
        await web.send("POST", f"{BASE}/document-kinds", json={"code": "x", "name": {"ru": "Х"}})
    ).status_code == 403


async def test_company_settings_holder_edits_calc_lists_but_not_letter_lists(
    web: Web, be: Backends, eds: EdsFake
) -> None:
    """Директор правил валюты и единицы и раньше (`company.settings: full`) — правит и теперь."""
    be.router.patch(f"{ERP_URL}/api/v1/dictionaries/currencies/USD").mock(
        return_value=httpx.Response(200, json=ERP_ITEM)
    )
    assert (await web.login(["DIRECTOR"])).status_code == 200
    kinds = [d["kind"] for d in (await web.client.get(BASE)).json()["items"]]
    assert "currencies" in kinds
    ok = await web.send("PATCH", f"{BASE}/currencies/USD", json={"name": {"ru": "Доллар"}})
    assert ok.status_code == 200, ok.text
    refused = await web.send("PATCH", f"{BASE}/letter-kinds/bank", json={"active": False})
    assert refused.status_code == 403


async def test_source_is_shown_and_only_admin_refreshes(
    web: Web, be: Backends, eds: EdsFake, check: ContractChecker
) -> None:
    """Источник «ЦБ» (решение 2026-11-11): список и строка показывают источник и дату, «Обновить» —
    только администратор, домен ставит обновление в очередь."""
    cbu = {"name": {"ru": "ЦБ", "uz": "MB", "en": "CBU"}, "synced_at": "2026-11-11T09:00:00+05:00"}
    be.router.get(f"{ERP_URL}/api/v1/dictionaries").mock(
        return_value=httpx.Response(
            200, json={"items": [{**ERP_CATALOG["items"][0], "source": cbu}]}
        )
    )
    be.router.get(f"{ERP_URL}/api/v1/dictionaries/currencies").mock(
        return_value=httpx.Response(
            200, json={"items": [{**ERP_ITEM, "source": {**cbu, "missing": False}}]}
        )
    )
    synced = be.router.post(f"{ERP_URL}/api/v1/dictionaries/currencies/sync").mock(
        return_value=httpx.Response(202, json={"queued": True})
    )
    assert (await web.login(["ADMIN"])).status_code == 200
    catalog = await web.client.get(BASE)
    check(catalog, "/dictionaries", "get")
    currencies = next(d for d in catalog.json()["items"] if d["kind"] == "currencies")
    assert currencies["source"]["name"]["ru"] == "ЦБ"
    letters = next(d for d in catalog.json()["items"] if d["kind"] == "letter-kinds")
    assert letters["source"] is None
    rows = await web.client.get(f"{BASE}/currencies")
    check(rows, "/dictionaries/{kind}", "get")
    assert rows.json()["items"][0]["source"]["missing"] is False
    queued = await web.send("POST", f"{BASE}/currencies/sync")
    check(queued, "/dictionaries/{kind}/sync", "post")
    assert (queued.status_code, queued.json(), synced.call_count) == (202, {"queued": True}, 1)
    assert (await web.login(["DIRECTOR"])).status_code == 200
    assert (await web.send("POST", f"{BASE}/currencies/sync")).status_code == 403
    assert synced.call_count == 1


# --- файл: выгрузка и загрузка с проверкой (решение владельца 2026-11-11) -------------------------


async def _upload(web: Web, body: bytes, *, dry_run: bool = True) -> httpx.Response:
    return await web.client.post(
        f"{BASE}/letter-kinds/import",
        params={"dry_run": str(dry_run).lower()},
        content=body,
        headers={CSRF_HEADER: web.csrf, "Content-Type": "application/octet-stream"},
    )


CSV = (
    "code;name_ru;name_uz;name_en;active;urgent;due_days\n"
    "bank;Письмо банка;Bank xati;Bank notice;да;да;\n"
    ";Претензия;;;;нет;10\n"
).encode()


async def test_export_is_the_import_template(web: Web, eds: EdsFake) -> None:
    assert (await web.login(["ADMIN"])).status_code == 200
    xlsx = await web.client.get(f"{BASE}/letter-kinds/export")
    assert xlsx.status_code == 200
    assert xlsx.headers["content-disposition"] == 'attachment; filename="letter-kinds.xlsx"'
    sheet = load_workbook(io.BytesIO(xlsx.content)).worksheets[0]
    rows = [list(r) for r in sheet.iter_rows(values_only=True)]
    assert rows[0] == ["code", "name_ru", "name_uz", "name_en", "active", "urgent", "due_days"]
    assert rows[1][:5] == ["bank", "Письмо банка", "Bank xati", "Bank letter", "да"]
    csv_file = await web.client.get(f"{BASE}/letter-kinds/export", params={"format": "csv"})
    assert csv_file.content.decode("utf-8-sig").splitlines()[1].startswith("bank;Письмо банка;")
    assert (await web.login(["SUPPLY"])).status_code == 200
    assert (await web.client.get(f"{BASE}/letter-kinds/export")).status_code == 403


async def test_dry_run_shows_the_difference_and_writes_nothing(
    web: Web, eds: EdsFake, check: ContractChecker
) -> None:
    assert (await web.login(["ADMIN"])).status_code == 200
    response = await _upload(web, CSV + b"nope;X;;;;;\n")
    check(response, "/dictionaries/{kind}/import", "post")
    body = response.json()
    assert (body["applied"], body["added"], body["updated"], body["failed"]) == (False, 1, 1, 1)
    update, add, bad = body["rows"]
    assert (update["code"], update["action"], update["fields"]) == (
        "bank",
        "update",
        ["name_en", "urgent"],
    )
    assert (add["line"], add["action"], add["name"]) == (3, "add", "Претензия")
    assert bad["errors"] == [{"field": "code", "reason": "unknown"}]
    # С ошибкой в файле «Применить» ничего не пишет.
    applied = await _upload(web, CSV + b"nope;X;;;;;\n", dry_run=False)
    assert applied.json()["applied"] is False
    assert eds.made("POST", "dictionaries/letter-kinds") == []
    assert eds.made("PATCH", "dictionaries/letter-kinds/bank") == []


async def test_apply_is_one_domain_transaction(web: Web, eds: EdsFake) -> None:
    """План 2.9: EDS применяет проверенные строки одним запросом — всё или ничего."""
    eds.answer(
        "POST",
        "dictionaries/letter-kinds/import",
        httpx.Response(
            200,
            json={
                "applied": True,
                "rows": [{"line": 2, "code": "bank"}, {"line": 3, "code": "pretenziya"}],
            },
        ),
    )
    assert (await web.login(["ADMIN"])).status_code == 200
    response = await _upload(web, CSV, dry_run=False)
    assert response.status_code == 200, response.text
    assert response.json()["applied"] is True
    assert [r["code"] for r in response.json()["rows"]] == ["bank", "pretenziya"]
    [sent] = eds.made("POST", "dictionaries/letter-kinds/import")
    assert json.loads(sent.read()) == {
        "rows": [
            {
                "line": 2,
                "code": "bank",
                "patch": {
                    "name": {"ru": "Письмо банка", "uz": "Bank xati", "en": "Bank notice"},
                    "attrs": {"urgent": True},
                },
            },
            {
                "line": 3,
                "code": None,
                "create": {
                    "name": {"ru": "Претензия", "uz": "", "en": ""},
                    "attrs": {"urgent": False, "due_days": 10},
                },
            },
        ]
    }
    assert eds.made("POST", "dictionaries/letter-kinds") == []
    assert eds.made("PATCH", "dictionaries/letter-kinds/bank") == []


async def test_domain_refusal_marks_the_row_and_nothing_is_written(web: Web, eds: EdsFake) -> None:
    eds.answer(
        "POST",
        "dictionaries/letter-kinds/import",
        httpx.Response(
            200,
            json={
                "applied": False,
                "rows": [
                    {"line": 2, "code": "bank"},
                    {"line": 3, "code": None, "field": "name", "reason": "name_taken"},
                ],
            },
        ),
    )
    assert (await web.login(["ADMIN"])).status_code == 200
    body = (await _upload(web, CSV, dry_run=False)).json()
    assert (body["applied"], body["failed"]) == (False, 1)
    assert body["rows"][1]["errors"] == [{"field": "name", "reason": "name_taken"}]


async def test_bad_file_names_the_problem_and_only_admin_uploads(web: Web, eds: EdsFake) -> None:
    assert (await web.login(["ADMIN"])).status_code == 200
    wrong = await _upload(web, b"code;title\nbank;X\n")
    assert wrong.status_code == 422
    assert wrong.json()["details"]["reason"] == "missing_columns"
    empty = await _upload(web, b"")
    assert empty.json()["details"]["reason"] == "empty_file"
    assert (await web.login(["DIRECTOR"])).status_code == 200
    assert (await _upload(web, CSV)).status_code == 403


@pytest.mark.parametrize("kind", ["currencies", "countries", "units", "banks", "delivery-basis"])
async def test_erp_dictionary_file_goes_only_through_the_import_window(
    web: Web, be: Backends, kind: str
) -> None:
    """IMPORT-DICT-1 (ADR-0034): прежний вход файлом закрыт для видов ERP (их загружает окно
    «Импорт», тесты — `ai/tests/test_import_dictionary.py` в ERP); до ERP запрос не доходит."""
    listed = be.router.get(f"{ERP_URL}/api/v1/dictionaries/{kind}").mock(
        return_value=httpx.Response(200, json={"items": [ERP_ITEM]})
    )
    written = be.router.post(f"{ERP_URL}/api/v1/dictionaries/{kind}").mock(
        return_value=httpx.Response(201, json=ERP_ITEM)
    )
    assert (await web.login(["ADMIN"])).status_code == 200
    for dry_run in ("true", "false"):
        response = await web.client.post(
            f"{BASE}/{kind}/import",
            params={"dry_run": dry_run},
            content="code;name_ru\nusd;Доллар\n".encode(),
            headers={CSRF_HEADER: web.csrf, "Content-Type": "application/octet-stream"},
        )
        assert response.status_code == 409, response.text
        assert response.json()["details"]["reason"] == "use_import_window"
    assert not written.called
    assert not listed.called


def test_decimal_cells_compare_as_numbers() -> None:
    """Десятичное поле: запятая допустима, `12` и `12.00` — одно значение, текст — ошибка."""
    countries = Dictionary.model_validate(
        {
            "kind": "countries",
            "owner": "erp",
            "area": "calc",
            "codes": "given",
            "closed": False,
            "name": NAME,
            "attrs": [{"key": "vat_rate", "type": "decimal", "name": NAME, "required": False}],
        }
    )
    uz = DictionaryItem.model_validate({**ERP_ITEM, "code": "UZ", "attrs": {"vat_rate": "12.00"}})
    header = ["code", "name_ru", "vat_rate"]
    rows = [
        (2, {"code": "UZ", "name_ru": "", "vat_rate": "12"}),
        (3, {"code": "KZ", "name_ru": "Казахстан", "vat_rate": "12,5"}),
        (4, {"code": "RU", "name_ru": "Россия", "vat_rate": "двадцать"}),
    ]
    same, added, bad = files.plan(countries, [uz], header, rows)
    assert same.action == "unchanged"
    assert added.create == {
        "name": {"ru": "Казахстан", "uz": "", "en": ""},
        "attrs": {"vat_rate": "12.5"},
        "code": "KZ",
    }
    assert bad.errors == [("vat_rate", "invalid")]


async def test_close_reasons_are_read_by_any_employee_and_listed_for_admin(
    web: Web, eds: EdsFake
) -> None:
    """«Закрыть без ответа»: причины читает любой исполнитель, администратор видит их в каталоге."""
    reasons = {
        "kind": "close-reasons",
        "name": {"ru": "Причины закрытия без ответа", "uz": "", "en": ""},
        "closed": False,
        "attrs": [],
    }
    eds.answer(
        "GET", "dictionaries", httpx.Response(200, json={"items": [*CATALOG["items"], reasons]})
    )
    eds.answer("GET", "dictionaries/close-reasons", httpx.Response(200, json={"items": []}))
    assert (await web.login(["ADMIN"])).status_code == 200
    kinds = [d["kind"] for d in (await web.client.get(BASE)).json()["items"]]
    assert "close-reasons" in kinds
    assert (await web.login(["SUPPLY"])).status_code == 200
    assert (await web.client.get(f"{BASE}/close-reasons")).status_code == 200


async def test_crm_types_are_imported_in_one_crm_transaction(
    web: Web, be: Backends, eds: EdsFake
) -> None:
    """План 2.9: типы писем CRM — тоже одним запросом; причина CRM — под именем справочника."""
    mail_item = {
        "code": "official",
        "name": {"ru": "Госорганы", "uz": "", "en": ""},
        "attrs": {"default_action": "create_lead"},
        "active": True,
        "position": 10,
        "used": None,
    }
    be.router.get(f"{CRM_URL}/api/v1/dictionaries/mail-types").mock(
        return_value=httpx.Response(200, json={"items": [mail_item]})
    )
    imported = be.router.post(f"{CRM_URL}/api/v1/dictionaries/mail-types/import").mock(
        return_value=httpx.Response(
            200,
            json={
                "applied": False,
                "rows": [
                    {"line": 2, "code": None, "field": "name", "reason": "mail_type_name_taken"}
                ],
            },
        )
    )
    assert (await web.login(["ADMIN"])).status_code == 200
    response = await web.client.post(
        f"{BASE}/mail-types/import",
        params={"dry_run": "false"},
        content="code;name_ru;name_uz;name_en;active;default_action\n;Жалоба;;;;create_lead\n".encode(),
        headers={CSRF_HEADER: web.csrf, "Content-Type": "application/octet-stream"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["applied"], body["failed"], imported.call_count) == (False, 1, 1)
    assert body["rows"][0]["errors"] == [{"field": "name", "reason": "name_taken"}]

"""EDS · Реестр импортов (ИМП-1г, ADR-0034): права раздела, multipart только `file`/`text`, виды
архива в фильтры EDS, ошибки EDS как есть, исходный файл потоком. EDS — на respx."""

import datetime as dt
import json
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from app.cookies import CSRF_HEADER
from app.import_types import IMPORT_FORMATS
from tests.backends import Backends
from tests.conftest import ContractChecker, Web
from tests.consts import ERP_URL
from tests.eds_letters_support import EdsFake, eds_error_body
from tests.roles import custom

BASE = "/api/v1/eds/imports"
IMPORT_ID = "6f1b8c1e-2d3a-4f55-9a66-0b7c8d9e1f23"
FILE_ID = "7b8c9d0e-1f2a-4b3c-9d4e-5f6a7b8c9d0e"
BOUNDARY = "imp-test-boundary"
EDS_FILE: dict[str, Any] = {
    "id": FILE_ID,
    "name": "Прайс насосы.xlsx",
    "content_type": "application/vnd.ms-excel",
    "size": 2048,
    "version": 1,
    "sha256": "a" * 64,
    "uploaded_at": "2026-12-01T08:00:00Z",
    "uploaded_by": {"crm_user_id": 4, "full_name": "Алия Каримова"},
}
EDS_IMPORT: dict[str, Any] = {
    "import_id": IMPORT_ID,
    "number": "IMP-2026-0144",
    "file": EDS_FILE,
    "type_code": None,
    "type_confirmed": False,
    "state": "parsing",
    "unread_reason": None,
    "source_kind": "platform",
    "source_ref": None,
    "author": {
        "kind": "employee",
        "ref": 4,
        "person": {"crm_user_id": 4, "full_name": "Алия Каримова"},
    },
    "created_at": "2026-12-01T08:00:00Z",
    "updated_at": "2026-12-01T08:00:00Z",
    "parts": [],
    "links": [],
    "duplicate_of": None,
}


@pytest.fixture
def access(be: Backends) -> Any:
    """ERP: откроет ли окно проверки (`access/`, N2); по умолчанию — да."""
    return be.router.get(f"{ERP_URL}/api/v1/ai/imports/{IMPORT_ID}/access/").mock(
        return_value=httpx.Response(200, json={"can_review": True})
    )


@pytest.fixture
def eds(be: Backends, access: Any) -> EdsFake:
    fake = EdsFake(be)
    fake.answer("POST", "imports", httpx.Response(201, json=EDS_IMPORT))
    fake.answer(
        "GET", "imports", httpx.Response(200, json={"items": [EDS_IMPORT], "next_cursor": None})
    )
    fake.answer(
        "GET",
        "imports/counts",
        httpx.Response(
            200,
            json={
                "all": 128,
                "waiting": 2,
                "mine": 14,
                "mine_waiting": 1,
                "partners": 1,
                "unread": 1,
            },
        ),
    )
    fake.answer("GET", f"imports/{IMPORT_ID}", httpx.Response(200, json=EDS_IMPORT))
    fake.answer(
        "PATCH",
        f"imports/{IMPORT_ID}",
        httpx.Response(200, json={**EDS_IMPORT, "state": "cancelled"}),
    )
    return fake


def form(*fields: tuple[str, str, bytes, str | None]) -> tuple[bytes, str]:
    """multipart: `(имя поля, имя файла или "", содержимое, тип)`."""
    body = b""
    for name, filename, content, kind in fields:
        disposition = f'form-data; name="{name}"' + (f'; filename="{filename}"' if filename else "")
        head = f"--{BOUNDARY}\r\nContent-Disposition: {disposition}\r\n"
        head += f"Content-Type: {kind}\r\n" if kind else ""
        body += head.encode() + b"\r\n" + content + b"\r\n"
    return body + f"--{BOUNDARY}--\r\n".encode(), f"multipart/form-data; boundary={BOUNDARY}"


async def upload(web: Web, body: bytes, content_type: str) -> httpx.Response:
    return await web.client.post(
        BASE, content=body, headers={"content-type": content_type, CSRF_HEADER: web.csrf}
    )


async def test_upload_needs_the_import_capability_and_reading_needs_the_archive(
    web: Web, eds: EdsFake
) -> None:
    body, content_type = form(("file", "a.xlsx", b"x", "application/octet-stream"))
    for code in ("MANAGER", "ADMIN"):
        assert (await web.login([code])).status_code == 200
        assert (await upload(web, body, content_type)).status_code == 403, code
    # администратор (`company.settings`) читает архив как автор справочника файлом (EDS отдаёт ему
    # только его импорты), но загрузить файл без типа не может
    assert (await web.login(["ADMIN"])).status_code == 200
    assert (await upload(web, body, content_type)).status_code == 403
    assert eds.made("POST", "imports") == []
    assert (await web.login(["SUPPLY"])).status_code == 200
    assert (await upload(web, body, content_type)).status_code == 403
    assert (await web.login(["MANAGER"])).status_code == 200
    assert (await web.client.get(BASE)).status_code == 200  # читает архив, но не загружает


async def test_author_without_the_import_capability_reads_own_imports_but_still_cannot_upload(
    web: Web, eds: EdsFake
) -> None:
    """IMP-OWN: снабженец (загружает прайс, `erp.stock`) без `eds.inbox.register` открывает архив:
    BFF пропускает его к EDS, а EDS отдаёт только его импорты. Загрузка и отмена — за «Импорт»."""
    assert (await web.login(["SUPPLY"])).status_code == 200
    eds.answer("GET", f"imports/{IMPORT_ID}/source", httpx.Response(200, content=b"x"))
    for path in ("", "/counts", f"/{IMPORT_ID}", f"/{IMPORT_ID}/source"):
        assert (await web.client.get(BASE + path)).status_code != 403, path
    body, content_type = form(("file", "a.xlsx", b"x", "application/octet-stream"))
    assert (
        await upload(web, body, content_type)
    ).status_code == 403  # без типа — «любой»: только «Импорт»
    assert eds.made("POST", "imports") == []


async def test_buyer_registers_a_price_list_by_section_but_not_other_types(
    web: Web, eds: EdsFake
) -> None:
    """Закупщик (`erp.stock`, без `eds.inbox.register`) регистрирует прайс через общее окно и
    получает номер; тип чужого
    раздела (заявка — `erp.calc`) и любой тип без указания закрыты. Ключ источника ставит BFF, не
    браузер (мутация:
    вернуть `Importer` вместо `Registrant` или убрать `may_register` — тест краснеет)."""
    assert (await web.login(["SUPPLY"])).status_code == 200
    body, content_type = form(
        ("source_ref", "", b"legacy:price", None),
        ("file", "a.xlsx", b"x", "application/octet-stream"),
    )

    async def go(kind: str) -> httpx.Response:
        return await web.client.post(
            f"{BASE}?type={kind}",
            content=body,
            headers={"content-type": content_type, CSRF_HEADER: web.csrf},
        )

    assert (await go("letter_in")).status_code == 403
    assert (await go("unknown_type")).status_code == 403
    assert (
        await web.login(["MANAGER"])
    ).status_code == 200  # `erp.stock` только чтение: прайс — не его раздел
    assert (await go("price_list")).status_code == 403
    assert (await web.client.get(f"{BASE}/types")).json() == types_of("request")
    assert (await web.login(["SUPPLY"])).status_code == 200
    assert eds.made("POST", "imports") == []
    ok = await go("price_list")
    assert ok.status_code == 201, ok.text
    assert ok.json()["number"] == "IMP-2026-0144"
    [sent] = eds.made("POST", "imports")
    out = sent.read()
    assert b'name="type_hint"' in out
    assert b"price_list" in out
    assert b"section:price_list" in out
    assert b"legacy:price" not in out
    types = (await web.client.get(f"{BASE}/types")).json()
    assert types == types_of("price_list", "request")
    assert (await web.send("POST", f"{BASE}/{IMPORT_ID}/cancel")).status_code != 403


def types_of(*codes: str, any_type: bool = False) -> dict[str, Any]:
    return {"any": any_type, "types": list(codes), "formats": list(IMPORT_FORMATS)}


async def test_import_holder_registers_any_type_offered_window_ones(web: Web, eds: EdsFake) -> None:
    assert (await web.login(["REGISTRAR"])).status_code == 200
    offered = (await web.client.get(f"{BASE}/types")).json()
    assert offered == types_of("price_list", "request", any_type=True)  # не справочник
    body, content_type = form(("file", "a.xlsx", b"x", "application/octet-stream"))
    response = await web.client.post(
        f"{BASE}?type=price_list",
        content=body,
        headers={"content-type": content_type, CSRF_HEADER: web.csrf},
    )
    assert response.status_code == 201
    out = eds.made("POST", "imports")[0].read()
    assert b"price_list" in out
    assert b"section:" not in out


async def test_author_without_the_import_capability_gets_no_cancel_button(
    web: Web, eds: EdsFake
) -> None:
    """Кнопка отмены: автору без «Импорт» — только у импорта «по разделу»; у прочих её нет."""
    assert (await web.login(["SUPPLY"])).status_code == 200
    mine = {**EDS_IMPORT, "author": {"kind": "employee", "ref": 7, "person": None}}
    eds.answer("GET", f"imports/{IMPORT_ID}", httpx.Response(200, json=mine))
    card = (await web.client.get(f"{BASE}/{IMPORT_ID}")).json()
    assert (card["mine"], card["can_cancel"]) == (True, False)
    # импорт «по разделу» своего типа отменяется: кнопка есть (отказ чужому — за EDS)
    eds.answer(
        "GET",
        f"imports/{IMPORT_ID}",
        httpx.Response(200, json={**mine, "source_ref": "section:price_list"}),
    )
    card = (await web.client.get(f"{BASE}/{IMPORT_ID}")).json()
    assert (card["mine"], card["can_cancel"]) == (True, True)


async def test_upload_forwards_only_file_or_text_and_never_the_source_fields(
    web: Web, eds: EdsFake, check: ContractChecker
) -> None:
    assert (await web.login(["REGISTRAR"])).status_code == 200
    body, content_type = form(
        ("source_kind", "", b"cabinet", None),
        ("import_id", "", b"00000000-0000-4000-8000-000000000001", None),
        ("file", "Прайс насосы.xlsx", b"PK\x03\x04 binary \xff\xfe", "application/vnd.ms-excel"),
    )
    response = await upload(web, body, content_type)
    assert response.status_code == 201, response.text
    check(response, "/eds/imports", "post")
    assert response.json()["id"] == IMPORT_ID
    assert response.json()["author"] == {"id": "4", "name": "Алия Каримова", "initials": "АК"}
    [sent] = eds.made("POST", "imports")
    out = sent.read()
    assert b'name="file"' in out
    assert "Прайс насосы.xlsx".encode() in out
    assert b"PK\x03\x04 binary \xff\xfe" in out
    assert b"source_kind" not in out
    assert b"import_id" not in out
    assert b"cabinet" not in out


async def test_pasted_text_goes_as_text_and_duplicate_hint_is_returned(
    web: Web, eds: EdsFake, check: ContractChecker
) -> None:
    assert (await web.login(["REGISTRAR"])).status_code == 200
    eds.answer(
        "POST",
        "imports",
        httpx.Response(
            201,
            json={
                **EDS_IMPORT,
                "duplicate_of": {"import_id": IMPORT_ID, "number": "IMP-2026-0100"},
            },
        ),
    )
    body, content_type = form(("text", "", "Болт М8 — 100 шт.".encode(), None))
    response = await upload(web, body, content_type)
    assert response.status_code == 201, response.text
    check(response, "/eds/imports", "post")
    assert response.json()["duplicate_of"] == {"id": IMPORT_ID, "number": "IMP-2026-0100"}
    out = eds.made("POST", "imports")[0].read()
    assert b'name="text"' in out
    assert "Болт М8".encode() in out
    assert b'name="file"' not in out


async def test_exactly_one_of_file_and_text_and_multipart_only(web: Web, eds: EdsFake) -> None:
    assert (await web.login(["REGISTRAR"])).status_code == 200
    both, ct = form(("text", "", b"x", None), ("file", "a.txt", b"y", "text/plain"))
    assert (await upload(web, both, ct)).status_code == 422
    nothing, ct = form(("source_ref", "", b"x", None))
    empty = await upload(web, nothing, ct)
    assert empty.status_code == 422
    assert empty.json()["details"]["reason"] == "file_or_text"
    plain = await web.client.post(BASE, json={}, headers={CSRF_HEADER: web.csrf})
    assert plain.status_code == 422
    assert plain.json()["details"]["reason"] == "multipart_required"
    big, ct = form(("file", "big.bin", b"0" * (26 * 1024 * 1024), "application/octet-stream"))
    assert (await upload(web, big, ct)).status_code == 413
    assert eds.made("POST", "imports") == []


async def test_eds_refusal_reaches_the_screen_with_its_text(web: Web, eds: EdsFake) -> None:
    assert (await web.login(["REGISTRAR"])).status_code == 200
    eds.answer(
        "POST",
        "imports",
        httpx.Response(
            415, json=eds_error_body("UNSUPPORTED_MEDIA_TYPE", "Такой файл не принимается.")
        ),
    )
    body, content_type = form(("file", "a.exe", b"MZ", "application/octet-stream"))
    response = await upload(web, body, content_type)
    assert response.status_code == 415
    assert response.json()["message"] == "Такой файл не принимается."


@pytest.mark.parametrize(
    ("view", "expected"),
    [
        ("all", {}),
        ("waiting", {"state": ["awaiting_review", "awaiting_decision"]}),
        ("mine", {"author": ["7"]}),
        ("mine_waiting", {"state": ["awaiting_review", "awaiting_decision"], "author": ["7"]}),
        ("partners", {"source": ["cabinet"]}),
        ("unread", {"state": ["unreadable"]}),
    ],
)
async def test_views_become_eds_filters(
    web: Web, eds: EdsFake, check: ContractChecker, view: str, expected: dict[str, list[str]]
) -> None:
    assert (await web.login(["MANAGER"])).status_code == 200
    response = await web.client.get(
        BASE,
        params={"view": view, "q": "прайс", "type": "price", "since": "2026-11-01", "limit": 20},
    )
    assert response.status_code == 200, response.text
    check(response, "/eds/imports", "get")
    [sent] = eds.made("GET", "imports")
    sent_params = parse_qs(sent.url.query.decode())
    assert {k: v for k, v in sent_params.items() if k in {"state", "author", "source"}} == expected
    assert sent_params["q"] == ["прайс"]
    assert sent_params["type"] == ["price"]
    assert sent_params["since"] == ["2026-11-01"]
    assert sent_params["limit"] == ["20"]
    item = response.json()["items"][0]
    assert (item["number"], item["state"], item["type_code"], item["source"]) == (
        "IMP-2026-0144",
        "parsing",
        None,
        "platform",
    )
    assert "sha256" not in item["file"]


async def test_counts_and_card_with_parts_links_and_cancel_right(
    web: Web, eds: EdsFake, check: ContractChecker
) -> None:
    assert (await web.login(["MANAGER"])).status_code == 200
    counts = await web.client.get(f"{BASE}/counts")
    check(counts, "/eds/imports/counts", "get")
    assert counts.json() == {
        "all": 128,
        "waiting": 2,
        "mine": 14,
        "mine_waiting": 1,
        "partners": 1,
        "unread": 1,
    }

    own = await web.client.get(f"{BASE}/{IMPORT_ID}")
    assert own.status_code == 200, own.text
    check(own, "/eds/imports/{id}", "get")
    # автор в EDS — сотрудник 4, а не спросивший: чужой импорт отменить нельзя
    assert (own.json()["mine"], own.json()["can_cancel"]) == (False, False)

    eds.answer(
        "GET",
        f"imports/{IMPORT_ID}",
        httpx.Response(
            200,
            json={
                **EDS_IMPORT,
                "author": {
                    "kind": "employee",
                    "ref": 7,
                    "person": {"crm_user_id": 7, "full_name": "Я Сам"},
                },
                "links": [
                    {"domain": "erp", "record_type": "request", "record_id": "12", "count": 9},
                    {
                        "domain": "erp",
                        "record_type": "supplier_price",
                        "record_id": "9054",
                        "count": 1,
                        "label": "Реле промежуточное, S-9",
                        "parent_ref": "4821",
                    },
                ],
                "parts": [{"number": "IMP-2026-0144/1", "position": 1, "file": EDS_FILE}],
            },
        ),
    )
    used = (await web.client.get(f"{BASE}/{IMPORT_ID}")).json()
    assert (used["mine"], used["can_cancel"]) == (True, False), "что-то создано — отмена закрыта"
    assert used["links"][0]["count"] == 9
    assert (used["links"][1]["label"], used["links"][1]["parent_ref"]) == (
        "Реле промежуточное, S-9",
        "4821",
    )
    assert used["parts"][0]["number"] == "IMP-2026-0144/1"


async def test_own_open_import_without_links_can_be_cancelled(web: Web, eds: EdsFake) -> None:
    assert (await web.login(["REGISTRAR"])).status_code == 200
    mine = {**EDS_IMPORT, "author": {"kind": "employee", "ref": 7, "person": None}}
    eds.answer("GET", f"imports/{IMPORT_ID}", httpx.Response(200, json=mine))
    card = (await web.client.get(f"{BASE}/{IMPORT_ID}")).json()
    assert (card["mine"], card["can_cancel"]) == (True, True)
    assert card["author"] is None  # имя в проекции EDS не нашлось: строка без выдуманного имени

    closed = {**mine, "state": "done"}
    eds.answer("GET", f"imports/{IMPORT_ID}", httpx.Response(200, json=closed))
    done = (await web.client.get(f"{BASE}/{IMPORT_ID}")).json()
    # завершённый импорт (и записанный из окна проверки): ни «Отменить импорт», ни «Не тот тип?»
    assert (done["can_cancel"], done["can_reread"]) == (False, False)


async def test_cancel_goes_as_patch_and_the_refusal_text_is_kept(
    web: Web, eds: EdsFake, check: ContractChecker
) -> None:
    assert (await web.login(["REGISTRAR"])).status_code == 200
    done = await web.send("POST", f"{BASE}/{IMPORT_ID}/cancel")
    assert done.status_code == 200, done.text
    check(done, "/eds/imports/{id}/cancel", "post")
    assert done.json()["state"] == "cancelled"
    [sent] = eds.made("PATCH", f"imports/{IMPORT_ID}")
    assert json.loads(sent.read()) == {"state": "cancelled"}

    eds.answer(
        "PATCH",
        f"imports/{IMPORT_ID}",
        httpx.Response(
            409,
            json=eds_error_body("CONFLICT", "По импорту уже создано — отмена закрыта.")
            | {"details": {"reason": "import_in_use"}},
        ),
    )
    refused = await web.send("POST", f"{BASE}/{IMPORT_ID}/cancel")
    assert refused.status_code == 409
    assert refused.json()["message"] == "По импорту уже создано — отмена закрыта."
    assert refused.json()["details"]["reason"] == "import_in_use"


async def test_stuck_own_import_can_be_reread_with_a_chosen_type(
    web: Web, eds: EdsFake, check: ContractChecker
) -> None:
    assert (await web.login(["REGISTRAR"])).status_code == 200
    stuck = {
        **EDS_IMPORT,
        "author": {"kind": "employee", "ref": 7, "person": None},
        "state": "unreadable",
        "unread_reason": "type_unknown",
        "type_code": None,
        "links": [],
    }
    eds.answer("GET", f"imports/{IMPORT_ID}", httpx.Response(200, json=stuck))
    card = (await web.client.get(f"{BASE}/{IMPORT_ID}")).json()
    assert (card["mine"], card["state"], card["can_reread"]) == (True, "unreadable", True)

    eds.answer(
        "POST",
        f"imports/{IMPORT_ID}/reread",
        httpx.Response(200, json={**stuck, "state": "parsing"}),
    )
    done = await web.send("POST", f"{BASE}/{IMPORT_ID}/reread", json={"type_code": "price_list"})
    assert done.status_code == 200, done.text
    check(done, "/eds/imports/{id}/reread", "post")
    assert done.json()["state"] == "parsing"
    [sent] = eds.made("POST", f"imports/{IMPORT_ID}/reread")
    assert json.loads(sent.read()) == {"type_code": "price_list"}
    again = await web.send("POST", f"{BASE}/{IMPORT_ID}/reread", json={})
    assert again.status_code == 200
    assert json.loads(eds.made("POST", f"imports/{IMPORT_ID}/reread")[-1].read()) == {}
    assert (
        await web.send("POST", f"{BASE}/{IMPORT_ID}/reread", json={"type_code": "Bad Code"})
    ).status_code == 422


def _now() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


async def test_reread_is_offered_only_where_it_can_help(web: Web, eds: EdsFake) -> None:
    assert (await web.login(["REGISTRAR"])).status_code == 200
    mine = {**EDS_IMPORT, "author": {"kind": "employee", "ref": 7, "person": None}, "links": []}
    cases: list[tuple[dict[str, Any], bool]] = [
        ({"state": "awaiting_review"}, True),
        (
            {"state": "parsing", "updated_at": _now()},
            False,
        ),  # только что загружен: ждать, а не нажимать
        (
            {"state": "parsing", "updated_at": "2026-12-01T08:00:00Z"},
            True,
        ),  # читается слишком долго — зависло
        ({"state": "done"}, False),
        ({"state": "cancelled"}, False),
        ({"state": "awaiting_decision"}, False),
        (
            {"state": "unreadable", "source_ref": "legacy:price"},
            False,
        ),  # прежний вход читает свой экран
        (
            {
                "state": "unreadable",
                "links": [{"domain": "erp", "record_type": "price", "record_id": "1", "count": 1}],
            },
            False,
        ),
    ]
    for change, expected in cases:
        eds.answer("GET", f"imports/{IMPORT_ID}", httpx.Response(200, json={**mine, **change}))
        card = (await web.client.get(f"{BASE}/{IMPORT_ID}")).json()
        assert card["can_reread"] is expected, change
    others = {**EDS_IMPORT, "state": "unreadable", "links": []}  # чужой импорт
    eds.answer("GET", f"imports/{IMPORT_ID}", httpx.Response(200, json=others))
    assert (await web.client.get(f"{BASE}/{IMPORT_ID}")).json()["can_reread"] is False


async def test_source_file_streams_as_attachment_and_has_no_cache(web: Web, eds: EdsFake) -> None:
    assert (await web.login(["MANAGER"])).status_code == 200
    eds.answer(
        "GET",
        f"imports/{IMPORT_ID}/source",
        httpx.Response(
            200,
            content=b"PK-demo-bytes",
            headers={"content-disposition": "attachment; filename*=UTF-8''price.xlsx"},
        ),
    )
    response = await web.client.get(f"{BASE}/{IMPORT_ID}/source")
    assert response.status_code == 200
    assert response.content == b"PK-demo-bytes"
    assert response.headers["content-disposition"].startswith("attachment")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "private, no-store"

    eds.answer(
        "GET",
        f"imports/{IMPORT_ID}/source",
        httpx.Response(404, json=eds_error_body("NOT_FOUND", "Файл не найден.")),
    )
    missing = await web.client.get(f"{BASE}/{IMPORT_ID}/source")
    assert missing.status_code == 404
    assert missing.json()["message"] == "Файл не найден."


@pytest.mark.parametrize(
    ("erp", "expected"),
    [
        (httpx.Response(200, json={"can_review": True}), True),
        (httpx.Response(200, json={"can_review": False}), False),
        (httpx.Response(403, json={"detail": "ROLE_NOT_PERMITTED"}), False),
        (httpx.Response(404, json={"detail": "import_not_found"}), False),
        (httpx.Response(503, json={}), None),
    ],
)
async def test_card_says_whether_erp_opens_the_review_window(
    web: Web, eds: EdsFake, access: Any, erp: httpx.Response, expected: bool | None
) -> None:
    """N2: «Открыть проверку» решает ERP (`_gate`), а не права раздела; нет ответа — `null`."""
    access.mock(return_value=erp)
    eds.answer(
        "GET",
        f"imports/{IMPORT_ID}",
        httpx.Response(200, json={**EDS_IMPORT, "state": "awaiting_review"}),
    )
    assert (await web.login(["MANAGER"])).status_code == 200

    card = (await web.client.get(f"{BASE}/{IMPORT_ID}")).json()

    assert card["can_review"] is expected


async def test_erp_is_not_asked_where_there_is_no_review_window(
    web: Web, eds: EdsFake, access: Any
) -> None:
    assert (await web.login(["MANAGER"])).status_code == 200

    card = (await web.client.get(f"{BASE}/{IMPORT_ID}")).json()  # «Читается»

    assert card["can_review"] is None
    assert access.call_count == 0


async def test_dictionary_editor_registers_a_dictionary_import_by_section(
    web: Web, eds: EdsFake
) -> None:
    """IMPORT-DICT-1: справочник файлом грузит тот, кто правит справочники вручную
    (`company.settings`), без «Импорта»; другой тип ему не открыт."""
    editor = custom(41, "Справочники", {"company.settings": "full"})
    assert (await web.login([editor])).status_code == 200
    types = (await web.client.get(f"{BASE}/types")).json()
    assert types == types_of()  # общее окно справочник не называет
    body, content_type = form(("file", "countries.xlsx", b"x", "application/octet-stream"))

    async def go(kind: str) -> httpx.Response:
        return await web.client.post(
            f"{BASE}?type={kind}",
            content=body,
            headers={"content-type": content_type, CSRF_HEADER: web.csrf},
        )

    assert (await go("price_list")).status_code == 403
    assert (await go("dictionary")).status_code == 201
    out = eds.made("POST", "imports")[0].read()
    assert b"section:dictionary" in out


async def test_a_refused_review_names_who_can(web: Web, eds: EdsFake, access: Any) -> None:
    """WAY-OUT-3: ERP does not open the window — the card says who reviews this import."""
    who = [{"name": "Вера Счетова", "position": None}]
    access.mock(return_value=httpx.Response(200, json={"can_review": False, "who_can": who}))
    eds.answer(
        "GET",
        f"imports/{IMPORT_ID}",
        httpx.Response(200, json={**EDS_IMPORT, "state": "awaiting_review"}),
    )
    assert (await web.login(["MANAGER"])).status_code == 200

    card = (await web.client.get(f"{BASE}/{IMPORT_ID}")).json()

    assert card["can_review"] is False
    assert [person["name"] for person in card["review_who_can"]] == ["Вера Счетова"]

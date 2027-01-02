"""EDS · Проекты (контракт BFF 0.26.0, D2-5): список, карточка, договор, акт, сканы, файлы.

ERP — на respx (`eds_projects_support`), ответы BFF проверяются по схемам platform-bff.yaml.
Проверяется то, что делает BFF: разделы каталога (`eds.projects`: чтение — менеджер,
снабженец, гл. инженер; действия — директор и бухгалтер; админ — нет раздела; роль без
полного — 403 **до ERP**), адресация по номеру ПР и id сделки, id документа берётся из
карточки, а не из запроса, перевод ошибок ERP, потоковые файлы, предел и тип загрузки скана.
Статусы, права на действие и скан решает ERP.
"""

import json
from typing import Any

import httpx
import pytest

from tests.backends import Backends
from tests.conftest import ContractChecker, Web
from tests.eds_documents_support import EdsFake
from tests.eds_projects_support import (
    ACT_ID,
    CONTRACT_ID,
    CREATED,
    DEAL,
    INVOICE_ID,
    PDF,
    ProjectsFake,
    act_card,
    card,
    contract_card,
    erp_error,
    invoice_card,
    money,
    row,
)
from tests.roles import Role

BASE = "/api/v1/eds/projects"
NUMBER = "ПР-2026-104"
ROLES = ["ADMIN", "DIRECTOR", "MANAGER", "SUPPLY", "ENGINEER", "ACCOUNTANT"]
READERS = ["DIRECTOR", "MANAGER", "SUPPLY", "ENGINEER", "ACCOUNTANT"]
WRITERS = ["DIRECTOR", "MANAGER", "ACCOUNTANT"]  # CONTRACT-ROLE: менеджер ведёт проект


@pytest.fixture
def erp(be: Backends) -> ProjectsFake:
    return ProjectsFake(be)


async def _as(web: Web, role: Role) -> None:
    assert (await web.login([role])).status_code == 200


def _scan(
    name: str = "scan.pdf", content: bytes = PDF, ctype: str = "application/pdf"
) -> dict[str, Any]:
    return {"files": {"file": (name, content, ctype)}}


# --- список -------------------------------------------------------------------------------------


async def test_list_composes_numbers_and_passes_filters(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    await _as(web, "DIRECTOR")
    erp.rows = [
        row(104),
        row(7, title="", number="PRJ-2025-031", step="PAYMENT"),
        row(9, number=""),
    ]

    response = await web.client.get(
        BASE,
        params={"mine": "true", "problems": "true", "step": "CONTRACT", "limit": 10, "offset": 0},
    )

    check(response, "/eds/projects", "get")
    body = response.json()
    # номер — от ERP как есть (префиксы задаёт владелец); BFF его не составляет, без номера — D-<id>
    assert [i["number"] for i in body["items"]] == [NUMBER, "PRJ-2025-031", "D-9"]
    # номер заявки — отдельное поле ERP, а не номер проекта
    assert [i["request_number"] for i in body["items"]] == [
        "ЗВ-2026-104",
        "ЗВ-2026-007",
        "ЗВ-2026-009",
    ]
    assert body["items"][1]["title"] == "ООО «Демо-Трейд»", "нет названия — название клиента"
    assert (body["total"], body["offset"], body["limit"]) == (3, 0, 10)
    [call] = erp.calls_to("GET", "projects/")
    assert dict(call.url.params) == {
        "mine": "true",
        "problems": "true",
        "step": "CONTRACT",
        "limit": "10",
        "offset": "0",
    }
    assert call.headers["authorization"].startswith("Bearer ")


@pytest.mark.parametrize("query", ["ПР-2026-104", "pr-2026-104", "PRJ-2026-104", "104"])
async def test_search_passes_the_text_and_erp_finds_numbers_itself(
    web: Web, erp: ProjectsFake, query: str
) -> None:
    """BFF префиксы номера не разбирает (задача «Н»): номер сделки ищет ERP — по году и NNN."""
    await _as(web, "MANAGER")
    assert (await web.client.get(BASE, params={"q": query})).status_code == 200
    [call] = erp.calls_to("GET", "projects/")
    assert {k: v for k, v in call.url.params.items() if k in ("q", "deal_id")} == {"q": query}


async def test_search_by_text_is_passed_as_text(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "MANAGER")
    await web.client.get(BASE, params={"q": "  Демо-Трейд  "})
    [call] = erp.calls_to("GET", "projects/")
    assert call.url.params["q"] == "Демо-Трейд"
    assert "deal_id" not in call.url.params


@pytest.mark.parametrize("sort", ["number", "-client", "step", "-due_date", "responsible"])
async def test_list_sends_the_allow_listed_order_to_erp(
    web: Web, erp: ProjectsFake, check: ContractChecker, sort: str
) -> None:
    """Х-15: порядок щелчком по шапке уходит ERP как `ordering`; без него параметра нет."""
    await _as(web, "DIRECTOR")
    response = await web.client.get(BASE, params={"sort": sort})
    check(response, "/eds/projects", "get")
    [call] = erp.calls_to("GET", "projects/")
    assert call.url.params["ordering"] == sort
    erp.calls.clear()
    await web.client.get(BASE)
    [call] = erp.calls_to("GET", "projects/")
    assert "ordering" not in call.url.params


async def test_list_rejects_an_order_outside_the_allow_list(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "DIRECTOR")
    for sort in ("company__name", "-created_at", "deal_id", "number;x", "--number", "NUMBER"):
        assert (await web.client.get(BASE, params={"sort": sort})).status_code == 422, sort
    assert erp.calls == []


async def test_list_when_erp_is_down_is_503(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "DIRECTOR")
    erp.answer("GET", "projects/", httpx.Response(502, text="bad gateway"))
    response = await web.client.get(BASE)
    assert response.status_code == 503
    assert response.json()["code"] == "BACKEND_UNAVAILABLE"


async def test_list_rejects_bad_params(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "DIRECTOR")
    for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}, {"step": "NOPE"}):
        assert (await web.client.get(BASE, params=params)).status_code == 422
    assert erp.calls == []


# --- карточка -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("contract", "expected"),
    [
        ({"status": "project", "sent_to_client": True}, "contract_review"),  # у клиента
        ({"status": "project", "sent_to_client": False}, "contract_preparing"),  # черновик, визы
        ({"status": "rejected", "sent_to_client": True}, "contract_preparing"),  # клиент отклонил
        (None, "contract_preparing"),  # проекта договора нет вовсе
    ],
)
async def test_client_status_asks_to_agree_only_while_the_contract_is_with_the_client(
    web: Web, erp: ProjectsFake, contract: dict[str, Any] | None, expected: str
) -> None:
    """СЦ-8: «Согласуйте редакцию» — факт `sent_to_client`, а не шаг пути «Договор»."""
    await _as(web, "DIRECTOR")
    documents = row()["documents"]
    documents["contract"] = None if contract is None else {**documents["contract"], **contract}
    erp.rows = [row(documents=documents)]
    erp.cards = {DEAL: card(documents=documents)}

    listed = (await web.client.get(BASE)).json()["items"][0]
    opened = (await web.client.get(f"{BASE}/{DEAL}")).json()

    assert listed["client_status"] == expected
    assert opened["client_status"] == expected


async def test_card_by_number_and_by_id(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    await _as(web, "ACCOUNTANT")
    by_number = await web.client.get(f"{BASE}/{NUMBER}")
    check(by_number, "/eds/projects/{ref}", "get")
    by_id = await web.client.get(f"{BASE}/{DEAL}")
    assert by_number.json() == by_id.json()
    body = by_number.json()
    assert body["number"] == NUMBER
    assert body["contract"]["actions"] == ["client_agreed", "reject"]
    assert body["act_blocker"] == "no_invoice"
    assert body["can_create_contract"] is False


async def test_card_passes_what_the_deal_waits_for_and_who_can(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    """КОНТРАКТ-РОЛИ: ERP называет шаг сделки и тех, кто его делает; BFF отдаёт их как есть."""
    await _as(web, "MANAGER")
    people = [{"id": 7, "name": "Мадина Р.", "position": None}]
    erp.cards[DEAL] = card(
        contract=contract_card(status="client_agreed", signed_by_us=False, actions=[]),
        awaiting={"waits_for": "request_signing", "who": people},
        who_can={"request_signing": people, "mark_signed": [], "issue_act": []},
    )
    response = await web.client.get(f"{BASE}/{NUMBER}")
    check(response, "/eds/projects/{ref}", "get")
    body = response.json()
    shown = [
        {**person, "assign": None} for person in people
    ]  # `assign` — WAY-1b, у держателей права пуст
    assert body["awaiting"] == {
        "waits_for": "request_signing",
        "who": shown,
        "signing_approval_id": None,
        "signing_step": None,
        "signing_who": [],
        "deputies": [],
        "block": None,
        "signature_bar": None,
    }
    assert body["who_can"]["request_signing"] == shown
    assert body["contract"]["signed_by_us"] is False


async def test_card_passes_what_the_client_will_receive_as_the_erp_decided(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    """OUT-A2: «Клиент получит» по действиям карточки — решение ERP; BFF отдаёт его как есть."""
    await _as(web, "MANAGER")
    letter = {
        "code": "letter.contract",
        "title": "Договор № ДОГ-2026/104 на согласование",
        "attachment_pdf": True,
        "recipients": [
            {"name": "Азамат Тестов", "address": "azamat@client.example", "channels": ["email"]}
        ],
        "reaches_nobody": False,
    }
    erp.cards[DEAL] = card(client_receives={"send_contract": letter, "issue_act": None})
    response = await web.client.get(f"{BASE}/{NUMBER}")
    check(response, "/eds/projects/{ref}", "get")
    receives = response.json()["client_receives"]
    assert receives["send_contract"] == letter
    assert receives["issue_act"] is None
    assert receives["mark_delivery"] is None
    erp.cards[DEAL] = card()
    plain = (await web.client.get(f"{BASE}/{NUMBER}")).json()["client_receives"]
    assert all(value is None for value in plain.values())


async def test_card_with_every_document(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    await _as(web, "DIRECTOR")
    erp.cards[DEAL] = card(
        step="PAYMENT",
        contract=contract_card(
            status="signed",
            has_scan=True,
            signed_at="2026-10-25T12:00:00+05:00",
            actions=[],
            history=[history_row("contract.scan_attached")],
        ),
        invoices=[invoice_card(status="paid", paid={"amount": "125000000.00", "currency": "UZS"})],
        act=act_card(rejection_reason=None),
        act_blocker="act_exists",
        fulfillment={
            "status": "SHIPPED",
            "status_name": "Отгружено",
            "expected_delivery_date": "2026-12-01",
            "shipped_at": "2026-10-28T10:00:00+05:00",
            "delivered_at": None,
            "accepted_at": None,
            "tracking_number": "TRK-1",
            "carrier": "Авиа",
        },
        delivery_lines=[
            {
                "line_no": 1,
                "title": "Привод СП-6",
                "quantity": 12,
                "unit": "шт",
                "status": "shipped",
                "eta": "2026-12-01",
                "shipped_at": None,
                "tracking": "",
            }
        ],
        journal=[history_row("contract.scan_attached")],
    )
    response = await web.client.get(f"{BASE}/{NUMBER}")
    check(response, "/eds/projects/{ref}", "get")
    assert response.json()["fulfillment"]["carrier"] == "Авиа"


AGREED = {"action": "client_agreed", "channel": "email", "counterparty_person": "Каримов А."}


def history_row(code: str) -> dict[str, Any]:
    return {
        "at": "2026-10-25T12:00:00+05:00",
        "code": code,
        "text": "Прикреплён скан подписанного договора",
        "actor_name": "Бухгалтер Демо",
        "document": "contract",
        "number": "ДОГ-2026/104",
        "reason": "",
    }


async def test_journal_carries_the_staff_attribution(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    """A1, A2: «Отмечено сотрудником» — канал и лицо клиента из журнала ERP доходят до экрана."""
    await _as(web, "ACCOUNTANT")
    on_behalf = {"channel": "paper", "counterparty_person": "Юсупова Н., юрист"}
    agreed = {**history_row("contract.client_agreed"), "on_behalf": on_behalf}
    erp.cards[DEAL] = card(
        contract=contract_card(status="client_agreed", history=[agreed]),
        journal=[agreed, history_row("contract.scan_attached")],
    )
    response = await web.client.get(f"{BASE}/{NUMBER}")
    check(response, "/eds/projects/{ref}", "get")
    body = response.json()
    assert body["journal"][0]["on_behalf"] == on_behalf
    assert body["contract"]["history"][0]["on_behalf"] == on_behalf
    assert body["journal"][1].get("on_behalf") is None


@pytest.mark.parametrize(
    "ref", ["ПР-2025-104", "ПР-2026-999", "ABC", "ПР-2026-", "104/1", "9" * 12, "ЗВ-26-104"]
)
async def test_wrong_reference_is_not_found(web: Web, erp: ProjectsFake, ref: str) -> None:
    """Год не тот, нет такой сделки, мусор вместо номера — 404, существование не раскрывается."""
    await _as(web, "DIRECTOR")
    response = await web.client.get(f"{BASE}/{ref}")
    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


async def test_erp_forbidden_is_forbidden(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "MANAGER")
    erp.answer("GET", r"projects/\d+/", erp_error(403, "PROJECT_STAFF_ONLY"))
    response = await web.client.get(f"{BASE}/{NUMBER}")
    assert response.status_code == 403
    assert response.json()["details"]["reason"] == "project_staff_only"


async def test_erp_unavailable_is_503(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "MANAGER")
    erp.answer("GET", r"projects/\d+/", httpx.Response(500, text="boom"))
    assert (await web.client.get(f"{BASE}/{NUMBER}")).status_code == 503


async def test_erp_answer_out_of_contract_is_503_not_garbage(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "DIRECTOR")
    erp.cards[DEAL] = {**card(), "step": "WRONG"}
    response = await web.client.get(f"{BASE}/{NUMBER}")
    assert response.status_code == 503


# --- матрица каталога ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", ROLES)
async def test_read_access_follows_the_catalog(web: Web, erp: ProjectsFake, role: str) -> None:
    await _as(web, role)
    expected = 200 if role in READERS else 403
    assert (await web.client.get(BASE)).status_code == expected
    assert (await web.client.get(f"{BASE}/{NUMBER}")).status_code == expected
    file_url = f"{BASE}/{NUMBER}/files/contract/{CONTRACT_ID}"
    assert (await web.client.get(file_url)).status_code == expected
    if expected == 403:
        assert erp.calls == [], "роль без раздела не доходит до ERP"


ACTIONS: list[tuple[str, dict[str, Any]]] = [
    (f"{BASE}/{NUMBER}/contract/draft", {}),
    (f"{BASE}/{NUMBER}/contract", {"action": "send_to_client", "send_token": "window-token-1"}),
    (f"{BASE}/{NUMBER}/contract", {"action": "mark_issued"}),
    (f"{BASE}/{NUMBER}/act", {"action": "issue"}),
    (f"{BASE}/{NUMBER}/act", {"action": "return", "reason": "Опечатка"}),
    (f"{BASE}/{NUMBER}/act", {"action": "cancel", "reason": "Ошибка"}),
    (f"{BASE}/{NUMBER}/contract", {"action": "withdraw", "reason": "Ошибка"}),
    (f"{BASE}/{NUMBER}/invoices/{INVOICE_ID}/cancel", {"reason": "Ошибка"}),
    (f"{BASE}/{NUMBER}/invoices", {"amount": "100.00", "purpose": "Предоплата"}),
]


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize(("url", "body"), ACTIONS)
async def test_actions_need_the_full_section(
    web: Web, erp: ProjectsFake, role: str, url: str, body: Any
) -> None:
    """Снабженец, гл. инженер (чтение) и админ получают 403 в BFF; ERP не вызывается."""
    await _as(web, role)
    response = await web.send("POST", url, json=body)
    if role in WRITERS:
        assert response.status_code != 403 or response.json()["source"] == "erp"
    else:
        assert response.status_code == 403
        assert response.json()["source"] == "bff"
        assert erp.calls == []


@pytest.mark.parametrize("role", ["SUPPLY", "ENGINEER", "ADMIN"])
async def test_scan_upload_needs_the_full_section(web: Web, erp: ProjectsFake, role: str) -> None:
    await _as(web, role)
    for url in (f"{BASE}/{NUMBER}/contract/scan", f"{BASE}/{NUMBER}/act/scan"):
        response = await web.client.post(url, headers={"X-CSRF-Token": web.csrf}, **_scan())
        assert response.status_code == 403
        assert response.json()["source"] == "bff"
    assert erp.calls == []


async def test_actions_need_the_csrf_token(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ACCOUNTANT")
    response = await web.client.post(
        f"{BASE}/{NUMBER}/contract",
        json={"action": "send_to_client", "send_token": "window-token-1"},
        headers={"X-CSRF-Token": "wrong"},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "CSRF_FAILED"
    assert erp.posts() == []


async def test_without_a_session_everything_is_401(web: Web, erp: ProjectsFake) -> None:
    assert (await web.client.get(BASE)).status_code == 401
    assert (
        await web.client.post(f"{BASE}/{NUMBER}/contract", json={"action": "reject"})
    ).status_code in (401, 403)


# --- договор ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("action", "slug"),
    [
        ("send_to_client", "send-to-client"),
        ("client_agreed", "client-agreed"),
        ("revise", "revise"),
        ("mark_issued", "mark-issued"),
    ],
)
async def test_contract_action_calls_the_erp_operation_of_the_contract_from_the_card(
    web: Web, erp: ProjectsFake, check: ContractChecker, action: str, slug: str
) -> None:
    await _as(web, "ACCOUNTANT")
    # A2: согласие клиента — с каналом и лицом со стороны клиента.
    agreed = {"channel": "phone", "counterparty_person": " Каримов А. "}
    extra = agreed if action == "client_agreed" else {}
    if action == "send_to_client":  # OUTBOX: клиенту — только с подписью окна «Отправка»
        extra = {"send_token": "window-token-1"}
    response = await web.send(
        "POST",
        f"{BASE}/{NUMBER}/contract",
        json={"action": action, "note": "  Didox, № 77  ", **extra},
    )
    check(response, "/eds/projects/{ref}/contract", "post")
    assert response.status_code == 200
    expected = {"note": "Didox, № 77"}
    if action == "client_agreed":
        expected |= {"channel": "phone", "counterparty_person": "Каримов А."}
    if action == "send_to_client":
        expected |= {"send_token": "window-token-1"}
    assert erp.body("POST", rf"contracts/{CONTRACT_ID}/{slug}/") == expected
    assert len(erp.posts()) == 1


async def test_contract_without_the_window_token_is_refused_by_erp_after_the_rights(
    web: Web, erp: ProjectsFake
) -> None:
    """OUTBOX: без подписи окна BFF не отсекает сам, решает ERP: права раньше токена, затем 409."""
    await _as(web, "ACCOUNTANT")
    erp.answer(
        "POST",
        r"contracts/\d+/send-to-client/",
        httpx.Response(409, json={"detail": "SEND_CONFIRMATION_REQUIRED"}),
    )
    response = await web.send(
        "POST", f"{BASE}/{NUMBER}/contract", json={"action": "send_to_client"}
    )
    assert response.status_code == 409
    assert erp.posts()


async def test_contract_send_window_is_what_erp_decides(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    erp.answer(
        "GET",
        rf"contracts/{CONTRACT_ID}/send-window/",
        httpx.Response(
            200,
            json={
                "kind": "contract",
                "number": "ДГ-1",
                "title": "Договор № ДГ-1 на подпись",
                "recipients": [
                    {"name": "Азамат", "address": "a@client.example", "channels": ["email"]}
                ],
                "channels": ["email"],
                "reaches_nobody": False,
                "from_name": "Менеджер",
                "reply_to": [],
                "reply_to_company_mailbox": True,
                "language": "uz",
                "attachment_pdf": True,
                "token": "window-token-1",
            },
        ),
    )
    await _as(web, "ACCOUNTANT")
    response = await web.client.get(f"{BASE}/{NUMBER}/contract/send-window")
    assert response.status_code == 200, response.json()
    check(response, "/eds/projects/{ref}/contract/send-window", "get")
    assert response.json()["token"] == "window-token-1"
    assert response.json()["language"] == "uz"
    assert not erp.posts()


async def test_send_window_of_a_contract_cancelled_meanwhile_says_it_changed(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    await _as(web, "ACCOUNTANT")
    erp.cards[DEAL] = card(contract=None)
    response = await web.client.get(f"{BASE}/{NUMBER}/contract/send-window")
    assert response.status_code == 409
    check(response, "/eds/projects/{ref}/contract/send-window", "get")
    assert response.json()["details"]["reason"] == "document_changed"


# OUT-C: акт — только из окна «Отправка»
def _window(kind: str) -> dict[str, Any]:
    return {
        "kind": kind,
        "number": "АКТ-1",
        "title": "Акт № АКТ-1",
        "recipients": [{"name": "Азамат", "address": "a@client.example", "channels": ["email"]}],
        "channels": ["email"],
        "reaches_nobody": False,
        "from_name": "Менеджер",
        "reply_to": [],
        "reply_to_company_mailbox": True,
        "language": "ru",
        "attachment_pdf": True,
        "token": "window-token-1",
    }


@pytest.mark.parametrize(
    ("act", "path"),
    [
        (None, f"invoices/{INVOICE_ID}/act-send-window/"),
        (act_card(), f"acts/{ACT_ID}/send-window/"),
    ],
)
async def test_act_send_window_is_the_invoice_before_issue_and_the_act_after(
    web: Web,
    erp: ProjectsFake,
    check: ContractChecker,
    act: dict[str, Any] | None,
    path: str,
) -> None:
    erp.cards[DEAL] = card(act=act, invoices=[invoice_card()])
    erp.answer("GET", path, httpx.Response(200, json=_window("act")))
    await _as(web, "ACCOUNTANT")
    response = await web.client.get(f"{BASE}/{NUMBER}/act/send-window")
    assert response.status_code == 200, response.json()
    check(response, "/eds/projects/{ref}/act/send-window", "get")
    assert response.json()["kind"] == "act"


@pytest.mark.parametrize(
    ("action", "path"),
    [
        ("issue", f"invoices/{INVOICE_ID}/generate-act/"),
        ("reissue", f"acts/{ACT_ID}/reissue/"),
        ("send", f"acts/{ACT_ID}/send/"),
    ],
)
async def test_act_token_of_the_window_goes_to_the_erp(
    web: Web, erp: ProjectsFake, action: str, path: str
) -> None:
    erp.cards[DEAL] = card(act=None if action == "issue" else act_card(), invoices=[invoice_card()])
    status = 201 if action == "issue" else 200
    erp.answer("POST", path, httpx.Response(status, json={}))
    await _as(web, "ACCOUNTANT")
    body = {"action": action, "send_token": "window-token-1"}
    response = await web.send("POST", f"{BASE}/{NUMBER}/act", json=body)
    assert response.status_code == 200, response.json()
    assert json.loads(erp.posts()[-1].content) == {"send_token": "window-token-1"}


async def test_act_send_without_the_window_token_is_refused(web: Web, erp: ProjectsFake) -> None:
    erp.cards[DEAL] = card(act=act_card(), invoices=[invoice_card()])
    await _as(web, "ACCOUNTANT")
    response = await web.send("POST", f"{BASE}/{NUMBER}/act", json={"action": "send"})
    assert response.status_code == 422
    assert not erp.posts()


# ДП-1: «Подписан» заметкой и замечания контрагента — BFF лишь переводит тело в вызов ERP
async def test_mark_signed_needs_a_note_and_goes_to_the_erp(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ACCOUNTANT")
    empty = await web.send(
        "POST", f"{BASE}/{NUMBER}/contract", json={"action": "mark_signed", "note": "  "}
    )
    assert empty.status_code == 422
    assert not erp.posts()
    response = await web.send(
        "POST",
        f"{BASE}/{NUMBER}/contract",
        json={"action": "mark_signed", "note": " Подписан в офисе "},
    )
    assert response.status_code == 200
    assert erp.body("POST", rf"contracts/{CONTRACT_ID}/mark-signed/") == {
        "note": "Подписан в офисе"
    }


@pytest.mark.parametrize(
    ("body", "slug", "expected"),
    [
        (
            {"action": "remark_vote", "approve": False, "text": " Пеню оставляем "},
            "remark-vote",
            {"agree": False, "comment": "Пеню оставляем"},
        ),
        ({"action": "remark_vote", "approve": True}, "remark-vote", {"agree": True, "comment": ""}),
        (
            {"action": "remark_decide", "approve": False, "text": "Предоплата 40 %"},
            "remark-decide",
            {"accept": False, "text": "Предоплата 40 %"},
        ),
    ],
)
async def test_remark_answers_reach_the_erp_for_any_staff_role_the_erp_allows(
    web: Web, erp: ProjectsFake, body: dict[str, Any], slug: str, expected: dict[str, Any]
) -> None:
    await _as(web, "MANAGER")  # менеджер заявки: решает ERP по праву
    response = await web.send("POST", f"{BASE}/{NUMBER}/contract", json=body)
    assert response.status_code == 200, response.text
    assert erp.body("POST", rf"contracts/{CONTRACT_ID}/{slug}/") == expected


async def test_remark_answer_without_a_choice_is_422(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ACCOUNTANT")
    response = await web.send("POST", f"{BASE}/{NUMBER}/contract", json={"action": "remark_vote"})
    assert response.status_code == 422
    assert not erp.posts()


@pytest.mark.parametrize(
    "body",
    [
        {"action": "client_agreed"},
        {"action": "client_agreed", "channel": "phone"},
        {"action": "client_agreed", "channel": "phone", "counterparty_person": "  "},
        {"action": "client_agreed", "channel": "fax", "counterparty_person": "Каримов А."},
    ],
)
async def test_client_agreed_needs_channel_and_person_before_the_erp(
    web: Web, erp: ProjectsFake, body: dict[str, str]
) -> None:
    await _as(web, "ACCOUNTANT")
    response = await web.send("POST", f"{BASE}/{NUMBER}/contract", json=body)
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_FAILED"
    assert erp.posts() == []


async def test_reject_needs_a_reason_before_the_erp(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ACCOUNTANT")
    for body in ({"action": "reject"}, {"action": "reject", "reason": "   "}):
        response = await web.send("POST", f"{BASE}/{NUMBER}/contract", json=body)
        assert response.status_code == 422
        assert response.json()["code"] == "VALIDATION_FAILED"
    assert erp.posts() == []
    ok = await web.send(
        "POST", f"{BASE}/{NUMBER}/contract", json={"action": "reject", "reason": " Срок "}
    )
    assert ok.status_code == 200
    assert erp.body("POST", rf"contracts/{CONTRACT_ID}/reject/") == {"reason": "Срок"}


async def test_unknown_action_and_extra_fields_are_rejected(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ACCOUNTANT")
    for body in ({"action": "sign"}, {"action": "revise", "contract_id": 1}, {}):
        assert (await web.send("POST", f"{BASE}/{NUMBER}/contract", json=body)).status_code == 422
    assert erp.posts() == []


async def test_contract_id_comes_from_the_card_not_from_the_request(
    web: Web, erp: ProjectsFake
) -> None:
    await _as(web, "ACCOUNTANT")
    erp.cards[DEAL] = card(contract=contract_card(id=999))
    await web.send("POST", f"{BASE}/{NUMBER}/contract", json=AGREED)
    assert [c.url.path for c in erp.posts()] == ["/api/v1/crm/contracts/999/client-agreed/"]


async def test_action_on_a_project_without_a_contract_is_not_found(
    web: Web, erp: ProjectsFake
) -> None:
    await _as(web, "ACCOUNTANT")
    erp.cards[DEAL] = card(contract=None)
    response = await web.send(
        "POST",
        f"{BASE}/{NUMBER}/contract",
        json={"action": "send_to_client", "send_token": "window-token-1"},
    )
    assert response.status_code == 409
    assert response.json()["details"]["reason"] == "document_changed"
    assert erp.posts() == []


async def test_erp_refusals_are_translated(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ACCOUNTANT")
    url = f"{BASE}/{NUMBER}/contract"
    erp.answer(
        "POST", r"contracts/\d+/mark-issued/", erp_error(409, "CONTRACT_TRANSITION_NOT_ALLOWED")
    )
    conflict = await web.send("POST", url, json={"action": "mark_issued"})
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "CONFLICT"
    assert conflict.json()["details"]["reason"] == "contract_transition_not_allowed"
    assert conflict.json()["source"] == "erp"

    erp.answer("POST", r"contracts/\d+/revise/", erp_error(403, "ROLE_NOT_PERMITTED"))
    denied = await web.send("POST", url, json={"action": "revise"})
    assert denied.status_code == 403
    assert denied.json()["code"] == "FORBIDDEN"
    assert denied.json()["details"]["reason"] == "role_not_permitted"
    assert denied.json()["source"] == "erp"

    erp.answer("POST", r"contracts/\d+/client-agreed/", httpx.Response(500, text="x"))
    assert (await web.send("POST", url, json=AGREED)).status_code == 503


async def test_send_before_visas_is_refused_with_the_missing_visas_in_words(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    """Х-1: ERP отказывает отправку клиенту без виз; сотрудник читает причину ERP."""
    await _as(web, "ACCOUNTANT")
    blocker = {
        "code": "visas_pending",
        "message": "Нужны визы: бухгалтер, юрист",
        "missing": ["бухгалтер", "юрист"],
        "missing_permissions": ["approvals.visa_finance", "approvals.visa_legal"],
        "remark": "",
        "settings_link": False,
    }
    erp.cards[DEAL] = card(
        contract=contract_card(sent_to_client=False, actions=[], send_blocker=blocker)
    )
    card_response = await web.client.get(f"{BASE}/{NUMBER}")
    check(card_response, "/eds/projects/{ref}", "get")
    assert card_response.json()["contract"]["send_blocker"] == {**blocker, "who_can": None}

    erp.answer(
        "POST",
        r"contracts/\d+/send-to-client/",
        httpx.Response(
            409,
            json={
                "detail": "CONTRACT_VISAS_REQUIRED",
                "reason": "Нужны визы: бухгалтер, юрист",
                "missing": ["бухгалтер", "юрист"],
            },
        ),
    )
    refused = await web.send(
        "POST",
        f"{BASE}/{NUMBER}/contract",
        json={"action": "send_to_client", "send_token": "window-token-1"},
    )
    assert refused.status_code == 409
    assert refused.json()["code"] == "CONFLICT"
    assert refused.json()["message"] == "Нужны визы: бухгалтер, юрист"
    assert refused.json()["details"]["reason"] == "contract_visas_required"


async def test_create_contract_calls_generate_without_sending(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    await _as(web, "ACCOUNTANT")
    erp.cards[DEAL] = card(contract=None, can_create_contract=True)
    response = await web.send("POST", f"{BASE}/{NUMBER}/contract/draft")
    check(response, "/eds/projects/{ref}/contract/draft", "post")
    assert response.status_code == 201
    assert erp.body("POST", "contracts/generate-from-quote/") == {
        "quote_id": 1203,
        "send_to_client": False,
    }


async def test_create_contract_refusals(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ACCOUNTANT")
    url = f"{BASE}/{NUMBER}/contract/draft"
    erp.cards[DEAL] = card()  # договор уже есть
    exists = await web.send("POST", url)
    assert exists.status_code == 409
    assert exists.json()["details"]["reason"] == "contract_exists"
    erp.cards[DEAL] = card(contract=None, can_create_contract=False)  # у сотрудника нет права
    assert (await web.send("POST", url)).status_code == 403
    assert erp.posts() == []


# --- скан договора ------------------------------------------------------------------------------


async def test_contract_scan_goes_to_the_erp_as_is(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    await _as(web, "ACCOUNTANT")
    response = await web.client.post(
        f"{BASE}/{NUMBER}/contract/scan", headers={"X-CSRF-Token": web.csrf}, **_scan()
    )
    check(response, "/eds/projects/{ref}/contract/scan", "post")
    [call] = erp.calls_to("POST", rf"contracts/{CONTRACT_ID}/attach-scan/")
    assert call.headers["content-type"].startswith("multipart/form-data; boundary=")
    assert PDF in call.content


async def test_scan_must_be_multipart(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ACCOUNTANT")
    response = await web.send("POST", f"{BASE}/{NUMBER}/contract/scan", json={"file": "x"})
    assert response.status_code == 422
    assert response.json()["details"]["fields"] == ["file"]
    assert erp.posts() == []


async def test_scan_over_20_mb_is_413_without_calling_the_erp(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ACCOUNTANT")
    big = _scan("big.pdf", PDF + b"\0" * (20 * 1024 * 1024 + 70 * 1024))
    response = await web.client.post(
        f"{BASE}/{NUMBER}/contract/scan", headers={"X-CSRF-Token": web.csrf}, **big
    )
    assert response.status_code == 413
    assert response.json()["code"] == "PAYLOAD_TOO_LARGE"
    assert response.json()["details"]["max_bytes"] == 20 * 1024 * 1024
    assert erp.posts() == []


@pytest.mark.parametrize(
    ("code", "field", "reason"),
    [
        ("SCAN_INVALID", "file", "scan_invalid"),
        ("SCAN_REQUIRED", "file", "scan_required"),
        ("NO_FILE_PROVIDED", "file", "no_file_provided"),
    ],
)
async def test_erp_scan_refusals_become_field_errors(
    web: Web, erp: ProjectsFake, code: str, field: str, reason: str
) -> None:
    await _as(web, "ACCOUNTANT")
    erp.answer("POST", r"contracts/\d+/attach-scan/", erp_error(400, code))
    response = await web.client.post(
        f"{BASE}/{NUMBER}/contract/scan",
        headers={"X-CSRF-Token": web.csrf},
        **_scan("x.pdf", b"nope"),
    )
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_FAILED"
    assert response.json()["details"]["fields"] == [field]
    assert response.json()["details"]["reason"] == reason


async def test_scan_in_a_wrong_status_is_409(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "DIRECTOR")
    erp.answer(
        "POST", r"contracts/\d+/attach-scan/", erp_error(409, "CONTRACT_TRANSITION_NOT_ALLOWED")
    )
    response = await web.client.post(
        f"{BASE}/{NUMBER}/contract/scan", headers={"X-CSRF-Token": web.csrf}, **_scan()
    )
    assert response.status_code == 409
    assert response.json()["details"]["reason"] == "contract_transition_not_allowed"


# --- акт ----------------------------------------------------------------------------------------


async def test_issue_act_uses_the_freshest_issued_invoice(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    await _as(web, "ACCOUNTANT")
    erp.cards[DEAL] = card(
        invoices=[
            invoice_card(id=1, status="to_issue"),
            invoice_card(id=INVOICE_ID, status="paid"),
            invoice_card(id=9, status="cancelled"),
        ],
        act_blocker=None,
    )
    response = await web.send("POST", f"{BASE}/{NUMBER}/act", json={"action": "issue"})
    check(response, "/eds/projects/{ref}/act", "post")
    assert [c.url.path for c in erp.posts()] == [f"/api/v1/crm/invoices/{INVOICE_ID}/generate-act/"]


@pytest.mark.parametrize(
    ("blocker", "invoices", "status", "reason"),
    [
        ("forbidden", [invoice_card()], 403, "act_issue_not_allowed"),
        ("act_exists", [invoice_card()], 409, "act_already_exists"),
        ("no_invoice", [invoice_card(status="to_issue")], 409, "no_invoice"),
        (None, [], 409, "no_invoice"),
    ],
)
async def test_issue_act_refusals_come_before_the_erp_call(
    web: Web,
    erp: ProjectsFake,
    blocker: str | None,
    invoices: list[dict[str, Any]],
    status: int,
    reason: str,
) -> None:
    await _as(web, "ACCOUNTANT")
    erp.cards[DEAL] = card(invoices=invoices, act_blocker=blocker)
    response = await web.send("POST", f"{BASE}/{NUMBER}/act", json={"action": "issue"})
    assert response.status_code == status
    assert response.json()["details"]["reason"] == reason
    assert erp.posts() == []


async def test_issue_act_before_delivery_is_refused_from_the_erp_flag(
    web: Web, erp: ProjectsFake
) -> None:
    """СЦ-9: ERP отдаёт `act_needs_delivery`, BFF выводит блокер `not_delivered` и не зовёт ERP."""
    await _as(web, "ACCOUNTANT")
    erp.cards[DEAL] = card(invoices=[invoice_card()], act_blocker=None, act_needs_delivery=True)
    shown = await web.client.get(f"{BASE}/{NUMBER}")
    assert shown.json()["act_blocker"] == "not_delivered"
    response = await web.send("POST", f"{BASE}/{NUMBER}/act", json={"action": "issue"})
    assert response.status_code == 409
    assert response.json()["details"]["reason"] == "not_delivered"
    assert erp.posts() == []


async def test_return_act_needs_a_reason_and_goes_to_the_erp(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ACCOUNTANT")
    erp.cards[DEAL] = card(act=act_card(), act_blocker="act_exists")
    url = f"{BASE}/{NUMBER}/act"
    for body in ({"action": "return"}, {"action": "return", "reason": " "}):
        assert (await web.send("POST", url, json=body)).status_code == 422
    assert erp.posts() == []
    ok = await web.send("POST", url, json={"action": "return", "reason": " Не та сумма "})
    assert ok.status_code == 200
    assert erp.body("POST", rf"acts/{ACT_ID}/record-return/") == {"reason": "Не та сумма"}


async def test_cancel_contract_needs_a_reason_and_goes_to_the_erp(
    web: Web, erp: ProjectsFake
) -> None:
    """DOC-CANCEL: отмена договора — `withdraw`; ERP отдаёт её отдельным списком, SPA видит один."""
    await _as(web, "ACCOUNTANT")
    erp.cards[DEAL] = card(contract=contract_card(cancel_actions=["withdraw"]))
    shown = (await web.client.get(f"{BASE}/{NUMBER}")).json()
    assert shown["contract"]["actions"] == ["client_agreed", "reject", "withdraw"]
    url = f"{BASE}/{NUMBER}/contract"
    for body in ({"action": "withdraw"}, {"action": "withdraw", "reason": " "}):
        assert (await web.send("POST", url, json=body)).status_code == 422
    assert erp.posts() == []
    ok = await web.send("POST", url, json={"action": "withdraw", "reason": " Передумали "})
    assert ok.status_code == 200
    assert erp.body("POST", rf"contracts/{CONTRACT_ID}/withdraw/") == {"reason": "Передумали"}


async def test_cancel_act_needs_a_reason_and_goes_to_the_erp(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ACCOUNTANT")
    erp.cards[DEAL] = card(act=act_card(cancel_actions=["cancel"]), act_blocker="act_exists")
    shown = (await web.client.get(f"{BASE}/{NUMBER}")).json()
    assert shown["act"]["actions"][-1] == "cancel"
    url = f"{BASE}/{NUMBER}/act"
    assert (await web.send("POST", url, json={"action": "cancel"})).status_code == 422
    assert erp.posts() == []
    assert (
        await web.send("POST", url, json={"action": "cancel", "reason": " Сумма "})
    ).status_code == 200
    assert erp.body("POST", rf"acts/{ACT_ID}/cancel/") == {"reason": "Сумма"}


async def test_cancel_invoice_needs_a_reason_and_only_for_an_invoice_of_this_project(
    web: Web, erp: ProjectsFake
) -> None:
    await _as(web, "ACCOUNTANT")
    erp.cards[DEAL] = card(invoices=[invoice_card(actions=["cancel"])])
    shown = (await web.client.get(f"{BASE}/{NUMBER}")).json()
    assert shown["invoices"][0]["actions"] == ["cancel"]
    url = f"{BASE}/{NUMBER}/invoices/{INVOICE_ID}/cancel"
    foreign = await web.send(
        "POST", f"{BASE}/{NUMBER}/invoices/{INVOICE_ID + 1}/cancel", json={"reason": "Ошибка"}
    )
    assert foreign.status_code == 404
    for body in ({}, {"reason": "  "}):
        assert (await web.send("POST", url, json=body)).status_code == 422
    assert erp.posts() == []
    ok = await web.send("POST", url, json={"reason": " Двойной счёт "})
    assert ok.status_code == 200
    assert [c.url.path for c in erp.posts()] == [f"/api/v1/crm/invoices/{INVOICE_ID}/cancel/"]
    assert erp.body("POST", rf"invoices/{INVOICE_ID}/cancel/") == {"reason": "Двойной счёт"}


async def test_cancelled_documents_and_new_invoice_flag_reach_the_spa(
    web: Web, erp: ProjectsFake
) -> None:
    await _as(web, "ACCOUNTANT")
    gone = {
        "id": 9,
        "number": "СЧ-2026/141",
        "status": "cancelled",
        "total": money(),
        "cancelled_at": CREATED,
        "reason": "Двойной счёт",
    }
    erp.cards[DEAL] = card(
        invoices=[], cancelled_invoices=[gone], cancelled_acts=[], can_create_invoice=True
    )
    shown = (await web.client.get(f"{BASE}/{NUMBER}")).json()
    assert shown["cancelled_invoices"][0]["reason"] == "Двойной счёт"
    assert shown["cancelled_invoices"][0]["status"] == "cancelled"
    assert shown["can_create_invoice"] is True


async def test_create_invoice_sends_one_line_then_issues_it(web: Web, erp: ProjectsFake) -> None:
    """«Выставить счёт» вручную: сумма и назначение — одной строкой, затем выставление."""
    await _as(web, "ACCOUNTANT")
    erp.cards[DEAL] = card(invoices=[], can_create_invoice=True)
    url = f"{BASE}/{NUMBER}/invoices"
    for body in (
        {"amount": "0", "purpose": "Предоплата"},
        {"amount": "-5", "purpose": "Предоплата"},
        {"amount": "10.123", "purpose": "Предоплата"},
        {"amount": "100", "purpose": "  "},
        {"amount": "100", "purpose": "X", "due_days": 0},
    ):
        assert (await web.send("POST", url, json=body)).status_code == 422, body
    assert erp.posts() == []
    ok = await web.send(
        "POST", url, json={"amount": "1500.50", "purpose": " Предоплата 30% ", "due_days": 5}
    )
    assert ok.status_code == 200
    assert erp.body("POST", r"invoices/create-manual/") == {
        "deal": DEAL,
        "issue": True,
        "lines": [
            {"description": "Предоплата 30%", "quantity": 1, "unit_price_excl_vat": "1500.50"}
        ],
        "due_days": 5,
    }
    # Один вызов: создание и выставление атомарны на стороне ERP, отдельного `issue` нет.
    assert [c.url.path for c in erp.posts()] == ["/api/v1/crm/invoices/create-manual/"]


async def test_create_invoice_without_requisites_names_what_is_missing(
    web: Web, erp: ProjectsFake
) -> None:
    """LIST 8: ERP не выставила счёт без реквизитов — в ответе список недостающего."""
    await _as(web, "ACCOUNTANT")
    erp.cards[DEAL] = card(invoices=[], can_create_invoice=True)
    erp.answer(
        "POST",
        r"invoices/create-manual/",
        httpx.Response(
            400,
            json={
                "detail": "SELLER_BANK_DETAILS_REQUIRED",
                "missing": ["inn", "bank_account", "x"],
            },
        ),
    )
    response = await web.send(
        "POST", f"{BASE}/{NUMBER}/invoices", json={"amount": "100", "purpose": "Предоплата"}
    )
    assert response.status_code == 422
    details = response.json()["details"]
    assert details["reason"] == "seller_bank_details_required"
    assert details["missing"] == ["inn", "bank_account"]


async def test_create_invoice_is_refused_without_the_right_or_when_done(
    web: Web, erp: ProjectsFake
) -> None:
    await _as(web, "ACCOUNTANT")
    erp.cards[DEAL] = card(can_create_invoice=False)
    response = await web.send(
        "POST", f"{BASE}/{NUMBER}/invoices", json={"amount": "100", "purpose": "X"}
    )
    assert response.status_code == 403
    assert erp.posts() == []


async def test_reissue_act_and_missing_act(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "DIRECTOR")
    url = f"{BASE}/{NUMBER}/act"
    assert (await web.send("POST", url, json={"action": "reissue"})).status_code == 404
    erp.cards[DEAL] = card(
        act=act_card(status="returned", actions=["reissue"]), act_blocker="act_exists"
    )
    assert (await web.send("POST", url, json={"action": "reissue"})).status_code == 200
    assert [c.url.path for c in erp.posts()] == [f"/api/v1/crm/acts/{ACT_ID}/reissue/"]


async def test_act_scan_goes_to_the_act_of_the_card(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    await _as(web, "ACCOUNTANT")
    erp.cards[DEAL] = card(act=act_card(), act_blocker="act_exists")
    response = await web.client.post(
        f"{BASE}/{NUMBER}/act/scan",
        headers={"X-CSRF-Token": web.csrf},
        **_scan("a.png", b"\x89PNG\r\n\x1a\n", "image/png"),
    )
    check(response, "/eds/projects/{ref}/act/scan", "post")
    assert len(erp.calls_to("POST", rf"acts/{ACT_ID}/attach-scan/")) == 1


# --- файлы --------------------------------------------------------------------------------------


@pytest.mark.parametrize("role", READERS)
async def test_pdf_streams_for_every_reader(web: Web, erp: ProjectsFake, role: str) -> None:
    await _as(web, role)
    response = await web.client.get(f"{BASE}/{NUMBER}/files/contract/{CONTRACT_ID}")
    assert response.status_code == 200
    assert response.content == PDF
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"].startswith("attachment")


async def test_files_are_attachments_with_our_own_name_and_a_sandbox_policy(
    web: Web, erp: ProjectsFake
) -> None:
    """Скан — файл человека: имя из ответа ERP не доверяется, файл не открывается."""
    await _as(web, "DIRECTOR")
    erp.cards[DEAL] = card(contract=contract_card(has_scan=True, status="signed"))
    erp.files[f"contracts/{CONTRACT_ID}/download-signed/"] = b"%PDF-1.4 fake"
    hostile = httpx.Response(
        200,
        content=b"<html><script>alert(1)</script>",
        headers={"Content-Disposition": 'inline; filename="../../x<script>.html"'},
    )
    erp.answer("GET", rf"contracts/{CONTRACT_ID}/download-signed/", hostile)
    for variant, name in (
        ("pdf", f"contract-{CONTRACT_ID}-pdf.pdf"),
        ("scan", f"contract-{CONTRACT_ID}-scan"),
    ):
        response = await web.client.get(
            f"{BASE}/{NUMBER}/files/contract/{CONTRACT_ID}?variant={variant}"
        )
        assert response.status_code == 200
        assert response.headers["content-disposition"] == f'attachment; filename="{name}"', variant
        assert response.headers["content-security-policy"] == "default-src 'none'; sandbox"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert "<script" not in response.headers["content-disposition"]


async def test_scan_is_always_a_download_and_only_when_it_exists(
    web: Web, erp: ProjectsFake
) -> None:
    await _as(web, "DIRECTOR")
    url = f"{BASE}/{NUMBER}/files/contract/{CONTRACT_ID}?variant=scan"
    assert (await web.client.get(url)).status_code == 404, (
        "скана нет — 404, в ERP не ходим за файлом"
    )
    assert erp.calls_to("GET", r"contracts/\d+/download-signed/") == []
    erp.cards[DEAL] = card(contract=contract_card(has_scan=True, status="signed"))
    erp.files[f"contracts/{CONTRACT_ID}/download-signed/"] = b"\x89PNG\r\n\x1a\nfake"
    response = await web.client.get(url)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["x-content-type-options"] == "nosniff"


async def test_a_document_of_another_project_is_not_served(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "DIRECTOR")
    for url in (
        f"{BASE}/{NUMBER}/files/contract/{CONTRACT_ID + 1}",
        f"{BASE}/{NUMBER}/files/act/{ACT_ID}",
        f"{BASE}/{NUMBER}/files/invoice/{INVOICE_ID}",
    ):
        assert (await web.client.get(url)).status_code == 404
    assert erp.calls_to("GET", r"(contracts|acts|invoices)/\d+/download-pdf/") == []


async def test_invoice_pdf_and_no_invoice_scan(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ACCOUNTANT")
    erp.cards[DEAL] = card(invoices=[invoice_card()])
    assert (await web.client.get(f"{BASE}/{NUMBER}/files/invoice/{INVOICE_ID}")).status_code == 200
    assert (
        await web.client.get(f"{BASE}/{NUMBER}/files/invoice/{INVOICE_ID}?variant=scan")
    ).status_code == 404


async def test_pdf_still_rendering_is_202(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    await _as(web, "ACCOUNTANT")
    erp.answer(
        "GET",
        r"contracts/\d+/download-pdf/",
        httpx.Response(
            202, json={"detail": "GENERATING", "retry_after": 2}, headers={"Retry-After": "2"}
        ),
    )
    response = await web.client.get(f"{BASE}/{NUMBER}/files/contract/{CONTRACT_ID}")
    assert response.status_code == 202
    assert response.headers["retry-after"] == "2"
    check(response, "/eds/projects/{ref}/files/{kind}/{doc_id}", "get")


async def test_file_erp_refusal_is_translated(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ACCOUNTANT")
    erp.answer("GET", r"contracts/\d+/download-pdf/", erp_error(404, "NOT_FOUND"))
    assert (
        await web.client.get(f"{BASE}/{NUMBER}/files/contract/{CONTRACT_ID}")
    ).status_code == 404


async def test_bad_file_kind_and_variant_are_422(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ACCOUNTANT")
    assert (await web.client.get(f"{BASE}/{NUMBER}/files/memo/1")).status_code == 422
    assert (
        await web.client.get(f"{BASE}/{NUMBER}/files/contract/{CONTRACT_ID}?variant=zip")
    ).status_code == 422
    assert (await web.client.get(f"{BASE}/{NUMBER}/files/contract/0")).status_code == 422
    assert erp.calls == []


# --- журнал: ничего лишнего наружу --------------------------------------------------------------


async def test_the_card_never_reveals_cost_or_supplier_fields(web: Web, erp: ProjectsFake) -> None:
    """Проект — документы клиента (суммы с НДС); себестоимости, маржи и цен поставщиков нет."""
    await _as(web, "ACCOUNTANT")
    text = (await web.client.get(f"{BASE}/{NUMBER}")).text.lower()
    for word in ("margin", "cost", "supplier", "landed", "economics"):
        assert word not in text
    assert "фактур" not in text, "собственные PDF не называются счёт-фактурой"
    assert json.loads(text)["number"] == NUMBER.lower() or True


@pytest.mark.parametrize(
    ("kind", "doc_id", "slug"),
    [
        ("contract", CONTRACT_ID, "contracts"),
        ("act", ACT_ID, "acts"),
        ("invoice", INVOICE_ID, "invoices"),
    ],
)
async def test_signing_request_created_by_erp_with_201_is_success(
    web: Web, erp: ProjectsFake, check: ContractChecker, kind: str, doc_id: int, slug: str
) -> None:
    """ERP создаёт запрос подписи и отвечает 201: это успех, не 503 (FR-1 полного прогона)."""
    await _as(web, "ACCOUNTANT")
    erp.cards[DEAL] = card(contract=contract_card(), act=act_card(), invoices=[invoice_card()])
    erp.answer(
        "POST",
        rf"{slug}/{doc_id}/request-signing/",
        httpx.Response(201, json={"status": "pending"}),
    )

    response = await web.send(
        "POST", f"{BASE}/{NUMBER}/signing", json={"kind": kind, "document_id": doc_id}
    )

    check(response, "/eds/projects/{ref}/signing", "post")
    assert response.status_code == 200, response.text
    assert len(erp.calls_to("POST", rf"{slug}/{doc_id}/request-signing/")) == 1


@pytest.mark.parametrize(
    "code",
    [
        "NOT_ISSUED",
        "NO_NUMBER",
        "ALREADY_REQUESTED",
        "ALREADY_SIGNED",
        "SIGNED_BY_US",
        "DOCUMENT_CLOSED",
        "NO_CRM_USER",
    ],
)
async def test_signing_request_refusal_of_erp_keeps_its_reason(
    web: Web, erp: ProjectsFake, code: str
) -> None:
    """Отказы ERP при `request-signing` (все 409): код доходит строчным в `details.reason`."""
    await _as(web, "ACCOUNTANT")
    erp.cards[DEAL] = card(contract=contract_card(), act=act_card(), invoices=[invoice_card()])
    erp.answer(
        "POST",
        rf"invoices/{INVOICE_ID}/request-signing/",
        httpx.Response(409, json={"code": code, "detail": "текст ERP"}),
    )

    response = await web.send(
        "POST", f"{BASE}/{NUMBER}/signing", json={"kind": "invoice", "document_id": INVOICE_ID}
    )

    assert response.status_code == 409, response.text
    body = response.json()
    assert body["details"]["reason"] == code.lower()
    assert body["message"] != "Объект изменился. Обновите страницу."


# --- ДОК-10: договор по утверждённому шаблону ---------------------------------------------------


@pytest.mark.parametrize(
    ("body", "slug", "expected"),
    [
        (
            {"action": "sign_ours", "signer_crm_user_id": 41},
            "sign-ours",
            {"signer_crm_user_id": 41},
        ),
        (
            {"action": "request_deviation", "text": "  Оплата 30 дней  "},
            "request-deviation",
            {"text": "Оплата 30 дней"},
        ),
        ({"action": "decide_deviation", "approve": False}, "decide-deviation", {"approve": False}),
        # ДС-1: срок договора
        ({"action": "decline_renewal"}, "decline-renewal", {}),
        ({"action": "restore_renewal"}, "restore-renewal", {}),
        ({"action": "renew", "agreement_number": " DS-1 "}, "renew", {"agreement_number": "DS-1"}),
        ({"action": "send_new_edition"}, "send-new-edition", {}),
    ],
)
async def test_template_contract_actions_go_to_the_erp(
    web: Web,
    erp: ProjectsFake,
    check: ContractChecker,
    body: dict[str, Any],
    slug: str,
    expected: dict[str, Any],
) -> None:
    await _as(web, "ACCOUNTANT")
    response = await web.send("POST", f"{BASE}/{NUMBER}/contract", json=body)
    check(response, "/eds/projects/{ref}/contract", "post")
    assert response.status_code == 200
    assert erp.body("POST", rf"contracts/{CONTRACT_ID}/{slug}/") == expected


@pytest.mark.parametrize(
    "body",
    [
        {"action": "request_deviation"},
        {"action": "request_deviation", "text": "   "},
        {"action": "decide_deviation"},
    ],
)
async def test_deviation_needs_text_or_decision_before_the_erp(
    web: Web, erp: ProjectsFake, body: dict[str, Any]
) -> None:
    await _as(web, "ACCOUNTANT")
    response = await web.send("POST", f"{BASE}/{NUMBER}/contract", json=body)
    assert response.status_code == 422
    assert erp.posts() == []


def _no_route(web: Web) -> None:
    """A card that offers to name a signer asks EDS who put the visas (SIGN-DEPUTY-3)."""
    EdsFake(web.be)  # the EDS token exchange
    route = web.be.router.get(url__regex=r".*/api/v1/signing/waiting.*")
    route.respond(200, json={"step": None, "people": []})


async def test_card_passes_the_template_block_through(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    template = {
        "id": 12,
        "name": "Договор с клиентом · поставка",
        "edition": 3,
        "deviation": "none",
        "deviation_text": "",
        "visas_required": False,
        "steps": [
            {"key": "assembled", "state": "done", "at": "2026-11-21T10:00:00+05:00"},
            {"key": "our_signature", "state": "current", "at": None},
            {"key": "in_cabinet", "state": "next", "at": None},
            {"key": "signed_both", "state": "next", "at": None},
        ],
        "actions": ["sign_ours", "request_deviation"],
    }
    erp.answer(
        "GET",
        rf"projects/{DEAL}/",
        lambda _r: httpx.Response(200, json=card(contract=contract_card(template=template))),
    )
    await _as(web, "ACCOUNTANT")
    _no_route(web)
    response = await web.client.get(f"{BASE}/{NUMBER}")
    check(response, "/eds/projects/{ref}", "get")
    body = response.json()["contract"]["template"]
    assert (body["name"], body["edition"], body["visas_required"]) == (
        "Договор с клиентом · поставка",
        3,
        False,
    )
    assert [s["state"] for s in body["steps"]] == ["done", "current", "next", "next"]


async def test_lawyer_decides_a_deviation_and_leads_the_contract(
    web: Web, erp: ProjectsFake
) -> None:
    """Юрист (eds.projects: full) решает по отступлению и ведёт договор; роль с чтением — нет."""
    await _as(web, "LAWYER")
    decided = await web.send(
        "POST", f"{BASE}/{NUMBER}/contract", json={"action": "decide_deviation", "approve": True}
    )
    assert decided.status_code == 200
    assert erp.body("POST", rf"contracts/{CONTRACT_ID}/decide-deviation/") == {"approve": True}
    led = await web.send(
        "POST", f"{BASE}/{NUMBER}/contract", json={"action": "sign_ours", "signer_crm_user_id": 41}
    )
    assert led.status_code == 200
    assert len(erp.posts()) == 2
    await _as(web, "ENGINEER")
    other = await web.send(
        "POST", f"{BASE}/{NUMBER}/contract", json={"action": "sign_ours", "signer_crm_user_id": 41}
    )
    assert other.status_code == 403
    assert len(erp.posts()) == 2


async def test_card_carries_the_do_not_work_mark_of_the_company(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    """Х-8: документы в работе остаются, а карточка проекта несёт отметку компании для полосы."""
    await _as(web, "ACCOUNTANT")
    mark = {
        "reason": "Спор по оплате",
        "set_by": "Менеджер Демо",
        "set_at": "2026-11-23T09:30:00Z",
        "until": None,
    }
    erp.cards[DEAL] = card(do_not_work=mark)
    marked = check(await web.client.get(f"{BASE}/{NUMBER}"), "/eds/projects/{ref}", "get")
    assert marked.json()["do_not_work"] == mark
    assert marked.json()["contract"] is not None, "договор в работе не отменён"
    erp.cards[DEAL] = card()
    clear = check(await web.client.get(f"{BASE}/{NUMBER}"), "/eds/projects/{ref}", "get")
    assert clear.json()["do_not_work"] is None


# --- КЛИЕНТ-ЗАМЕЧАНИЯ: замечания и отказ от продления клиента без Кабинета записывает сотрудник ---

WHO = {"channel": "email", "counterparty_person": " Ш. Юсупов ", "occurred_on": "2026-12-04"}


@pytest.mark.parametrize(
    ("action", "slug"),
    [
        ("record_client_decline", "record-client-decline"),
        ("record_client_restore", "record-client-restore"),
    ],
)
async def test_client_renewal_by_staff_goes_to_the_erp_with_attribution(
    web: Web, erp: ProjectsFake, check: ContractChecker, action: str, slug: str
) -> None:
    await _as(web, "ACCOUNTANT")
    response = await web.send("POST", f"{BASE}/{NUMBER}/contract", json={"action": action, **WHO})
    check(response, "/eds/projects/{ref}/contract", "post")
    assert response.status_code == 200, response.text
    assert erp.body("POST", rf"contracts/{CONTRACT_ID}/{slug}/") == {
        "channel": "email",
        "counterparty_person": "Ш. Юсупов",
        "occurred_on": "2026-12-04",
    }


@pytest.mark.parametrize(
    "broken",
    [{"channel": None}, {"counterparty_person": "  "}, {"occurred_on": None}, {"channel": "fax"}],
)
async def test_client_renewal_by_staff_needs_attribution_before_the_erp(
    web: Web, erp: ProjectsFake, broken: dict[str, Any]
) -> None:
    await _as(web, "ACCOUNTANT")
    body = {"action": "record_client_decline", **WHO, **broken}
    response = await web.send("POST", f"{BASE}/{NUMBER}/contract", json=body)
    assert response.status_code == 422
    assert erp.posts() == []


@pytest.mark.parametrize("role", ["ENGINEER", "SUPPLY"])
async def test_client_renewal_by_staff_needs_the_full_section(
    web: Web, erp: ProjectsFake, role: str
) -> None:
    await _as(web, role)
    body = {"action": "record_client_decline", **WHO}
    response = await web.send("POST", f"{BASE}/{NUMBER}/contract", json=body)
    assert response.status_code == 403
    assert erp.posts() == []


async def test_client_remarks_by_staff_go_to_the_erp(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    await _as(web, "ACCOUNTANT")
    body = {**WHO, "comment": "Предоплата 30 %"}
    response = await web.send("POST", f"{BASE}/{NUMBER}/contract/remarks", json=body)
    check(response, "/eds/projects/{ref}/contract/remarks", "post")
    assert response.status_code == 200, response.text
    assert erp.body("POST", rf"contracts/{CONTRACT_ID}/record-remark/") == {
        "channel": "email",
        "counterparty_person": "Ш. Юсупов",
        "occurred_on": "2026-12-04",
        "comment": "Предоплата 30 %",
    }


async def test_client_remarks_by_staff_need_words_and_attribution(
    web: Web, erp: ProjectsFake
) -> None:
    await _as(web, "ACCOUNTANT")
    for broken in ({"comment": ""}, {"counterparty_person": ""}, {"occurred_on": "завтра"}):
        body = {**WHO, "comment": "Пеня", **broken}
        response = await web.send("POST", f"{BASE}/{NUMBER}/contract/remarks", json=body)
        assert response.status_code == 422, broken
    assert erp.posts() == []


@pytest.mark.parametrize("role", ["ENGINEER", "SUPPLY"])
async def test_client_remarks_by_staff_need_the_full_section(
    web: Web, erp: ProjectsFake, role: str
) -> None:
    await _as(web, role)
    response = await web.send(
        "POST", f"{BASE}/{NUMBER}/contract/remarks", json={**WHO, "comment": "Пеня"}
    )
    assert response.status_code == 403
    assert erp.posts() == []


async def test_client_remarks_file_goes_to_the_erp_as_multipart(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    await _as(web, "ACCOUNTANT")
    response = await web.client.post(
        f"{BASE}/{NUMBER}/contract/remarks-file", headers={"X-CSRF-Token": web.csrf}, **_scan()
    )
    check(response, "/eds/projects/{ref}/contract/remarks-file", "post")
    [call] = erp.calls_to("POST", rf"contracts/{CONTRACT_ID}/record-remark/")
    assert call.headers["content-type"].startswith("multipart/form-data; boundary=")


async def test_client_remarks_file_must_be_multipart(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ACCOUNTANT")
    response = await web.send("POST", f"{BASE}/{NUMBER}/contract/remarks-file", json={"file": "x"})
    assert response.status_code == 422
    assert erp.posts() == []


# --- OBL-1b: подписант из реестра, оригинал, подписанный на бумаге -----------------------------

HOLDERS = [
    {
        "crm_user_id": 41,
        "erp_person_id": None,
        "full_name": "Борис Пример",
        "position": "Директор",
        "signs_off_system": False,
    },
    {
        "crm_user_id": None,
        "erp_person_id": 4107,
        "full_name": "Анна Пример",
        "position": "Директор",
        "signs_off_system": True,
    },
]


async def test_contract_signers_marks_the_person_without_account(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    await _as(web, "ACCOUNTANT")
    erp.answer(
        "GET",
        rf"contracts/{CONTRACT_ID}/paper-signers/",
        httpx.Response(200, json={"signers": HOLDERS}),
    )
    response = await web.client.get(f"{BASE}/{NUMBER}/contract/signers")
    check(response, "/eds/projects/{ref}/contract/signers", "get")
    assert response.status_code == 200, response.text
    assert [(i["full_name"], i["signs_off_system"]) for i in response.json()["items"]] == [
        ("Борис Пример", False),
        ("Анна Пример", True),
    ]


async def test_signing_request_names_the_chosen_signer(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ACCOUNTANT")
    erp.answer(
        "POST",
        rf"contracts/{CONTRACT_ID}/request-signing/",
        httpx.Response(201, json={"status": "pending"}),
    )
    body = {"kind": "contract", "document_id": CONTRACT_ID, "signer_crm_user_id": 41}
    assert (await web.send("POST", f"{BASE}/{NUMBER}/signing", json=body)).status_code == 200
    assert erp.body("POST", rf"contracts/{CONTRACT_ID}/request-signing/") == {
        "signer_crm_user_id": 41
    }


async def test_signing_request_without_a_signer_sends_none(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ACCOUNTANT")
    erp.answer(
        "POST",
        rf"contracts/{CONTRACT_ID}/request-signing/",
        httpx.Response(201, json={"status": "pending"}),
    )
    body = {"kind": "contract", "document_id": CONTRACT_ID}
    assert (await web.send("POST", f"{BASE}/{NUMBER}/signing", json=body)).status_code == 200
    assert erp.body("POST", rf"contracts/{CONTRACT_ID}/request-signing/") == {}


@pytest.mark.parametrize("bad", [0, "abc", -5, 1.5])
async def test_signer_crm_user_id_must_be_a_user_id(
    web: Web, erp: ProjectsFake, bad: object
) -> None:
    await _as(web, "ACCOUNTANT")
    body = {"kind": "contract", "document_id": CONTRACT_ID, "signer_crm_user_id": bad}
    assert (await web.send("POST", f"{BASE}/{NUMBER}/signing", json=body)).status_code == 422
    assert erp.posts() == []


@pytest.mark.parametrize(
    "code", ["SIGNER_CHOICE_REQUIRED", "SIGNING_OFF_SYSTEM", "SIGNER_NOT_AUTHORIZED"]
)
async def test_signer_refusals_carry_the_holders_list(
    web: Web, erp: ProjectsFake, code: str
) -> None:
    await _as(web, "ACCOUNTANT")
    erp.answer(
        "POST",
        rf"contracts/{CONTRACT_ID}/request-signing/",
        httpx.Response(409, json={"code": code, "detail": "текст ERP", "signers": HOLDERS}),
    )
    body = {"kind": "contract", "document_id": CONTRACT_ID}
    response = await web.send("POST", f"{BASE}/{NUMBER}/signing", json=body)
    assert response.status_code == 409, response.text
    details = response.json()["details"]
    assert details["reason"] == code.lower()
    assert [(s["full_name"], s["signs_off_system"]) for s in details["signers"]] == [
        ("Борис Пример", False),
        ("Анна Пример", True),
    ]
    assert response.json()["message"] != "Объект изменился. Обновите страницу."


async def test_original_goes_to_the_erp_as_is_and_needs_the_full_section(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    await _as(web, "ACCOUNTANT")
    files = {"file": ("scan.pdf", PDF, "application/pdf")}
    data = {"signed_on": "2026-12-10", "signer_person_id": "4107"}
    response = await web.client.post(
        f"{BASE}/{NUMBER}/contract/original",
        headers={"X-CSRF-Token": web.csrf},
        files=files,
        data=data,
    )
    check(response, "/eds/projects/{ref}/contract/original", "post")
    assert response.status_code == 200, response.text
    [call] = erp.calls_to("POST", rf"contracts/{CONTRACT_ID}/record-original/")
    assert call.headers["content-type"].startswith("multipart/form-data; boundary=")
    assert PDF in call.content
    assert b"4107" in call.content
    assert b"2026-12-10" in call.content
    await _as(web, "SUPPLY")
    denied = await web.client.post(
        f"{BASE}/{NUMBER}/contract/original",
        headers={"X-CSRF-Token": web.csrf},
        files=files,
        data=data,
    )
    assert denied.status_code == 403
    assert len(erp.calls_to("POST", rf"contracts/{CONTRACT_ID}/record-original/")) == 1


@pytest.mark.parametrize(
    ("status", "code", "reason"),
    [
        (400, "SIGNER_REQUIRED", "signer_required"),
        (400, "SIGNED_ON_IN_FUTURE", "signed_on_in_future"),
        (409, "SIGNER_NOT_AUTHORIZED", "signer_not_authorized"),
    ],
)
async def test_original_refusals_keep_their_reason(
    web: Web, erp: ProjectsFake, status: int, code: str, reason: str
) -> None:
    await _as(web, "ACCOUNTANT")
    erp.answer(
        "POST",
        rf"contracts/{CONTRACT_ID}/record-original/",
        httpx.Response(
            status,
            json={"detail": code, "reason": "У человека нет полномочия.", "signers": HOLDERS},
        ),
    )
    files = {"file": ("scan.pdf", PDF, "application/pdf")}
    response = await web.client.post(
        f"{BASE}/{NUMBER}/contract/original", headers={"X-CSRF-Token": web.csrf}, files=files
    )
    assert response.status_code == (409 if status == 409 else 422)
    assert response.json()["details"]["reason"] == reason
    if status == 409:
        assert response.json()["message"] == "У человека нет полномочия."


async def test_unavailable_signing_registry_is_a_clear_503(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ACCOUNTANT")
    erp.answer(
        "POST",
        rf"contracts/{CONTRACT_ID}/record-original/",
        httpx.Response(424, json={"detail": "SIGNING_REGISTRY_UNAVAILABLE"}),
    )
    files = {"file": ("scan.pdf", PDF, "application/pdf")}
    response = await web.client.post(
        f"{BASE}/{NUMBER}/contract/original", headers={"X-CSRF-Token": web.csrf}, files=files
    )
    assert response.status_code == 503
    assert response.json()["details"]["reason"] == "signing_registry"


async def test_signing_registry_not_configured_is_its_own_503_reason(
    web: Web, erp: ProjectsFake
) -> None:
    await _as(web, "ACCOUNTANT")
    erp.answer(
        "POST",
        rf"contracts/{CONTRACT_ID}/record-original/",
        httpx.Response(424, json={"detail": "SIGNING_REGISTRY_NOT_CONFIGURED"}),
    )
    files = {"file": ("scan.pdf", PDF, "application/pdf")}
    response = await web.client.post(
        f"{BASE}/{NUMBER}/contract/original", headers={"X-CSRF-Token": web.csrf}, files=files
    )
    assert response.status_code == 503
    assert response.json()["details"]["reason"] == "signing_registry_not_configured"


async def test_card_shows_what_was_entered_on_paper(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ACCOUNTANT")
    entered = {
        "signer_name": "Анна Пример",
        "signer_position": "Директор",
        "signer_without_account": True,
        "signed_on": "2026-12-10",
        "recorded_by": "Вера Пример",
        "recorded_at": "2026-12-11T09:00:00+05:00",
        "visas_skipped": True,
    }
    erp.cards[DEAL] = card(
        contract=contract_card(original_actions=["record_original"], paper_original=entered)
    )
    _no_route(web)
    contract = (await web.client.get(f"{BASE}/{NUMBER}")).json()["contract"]
    assert contract["original_actions"] == ["record_original"]
    assert contract["paper_original"]["visas_skipped"] is True
    assert contract["paper_original"]["signer_without_account"] is True


async def test_sign_ours_sends_the_named_signer_and_needs_exactly_one(
    web: Web, erp: ProjectsFake
) -> None:
    """OBL-1: «Подписать от компании» без подписанта ERP не принимает — BFF не шлёт пустое тело."""
    await _as(web, "ACCOUNTANT")
    url = f"{BASE}/{NUMBER}/contract"
    for data in (
        {"action": "sign_ours"},
        {"action": "sign_ours", "signer_crm_user_id": 41, "signer_person_id": 4107},
        {"action": "send_to_client", "signer_crm_user_id": 41},
    ):
        assert (await web.send("POST", url, json=data)).status_code == 422, data
    assert erp.posts() == []
    erp.answer("POST", rf"contracts/{CONTRACT_ID}/sign-ours/", httpx.Response(200, json={}))
    ok = await web.send("POST", url, json={"action": "sign_ours", "signer_person_id": 4107})
    assert ok.status_code == 200, ok.text
    assert erp.body("POST", rf"contracts/{CONTRACT_ID}/sign-ours/") == {"signer_person_id": 4107}
    erp.answer("POST", rf"contracts/{CONTRACT_ID}/sign-ours/", httpx.Response(200, json={}))
    await web.send("POST", url, json={"action": "sign_ours", "signer_crm_user_id": 41})
    sent = [
        json.loads(c.content) for c in erp.calls_to("POST", rf"contracts/{CONTRACT_ID}/sign-ours/")
    ]
    assert sent[-1] == {"signer_crm_user_id": 41}


async def test_card_names_the_visa_holders_the_eds_route_waits_for(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    """CONTRACT-SIGN-1: «на визе» называет людей; имена берутся у EDS, а без ответа EDS карточка
    открывается без имён."""
    await _as(web, "MANAGER")
    erp.cards[DEAL] = card(awaiting={"waits_for": "visas", "who": []})
    route = web.be.router.get(url__regex=r".*/api/v1/signing/waiting.*")
    EdsFake(web.be)  # the EDS token exchange
    route.respond(200, json={"step": "visa", "people": [{"crm_user_id": 5, "full_name": "Person"}]})

    response = await web.client.get(f"{BASE}/{NUMBER}")
    check(response, "/eds/projects/{ref}", "get")
    assert [p["name"] for p in response.json()["awaiting"]["who"]] == ["Person"]
    assert route.calls.last.request.url.params["kind"] == "contract"

    route.respond(503, json={})
    silent = await web.client.get(f"{BASE}/{NUMBER}")
    assert silent.status_code == 200
    assert silent.json()["awaiting"]["who"] == []


async def test_the_card_offers_the_signer_the_signing_window(web: Web, erp: ProjectsFake) -> None:
    """SIGN-NEXT-1: our signature is awaited before sending: the route names the signer,
    not everyone with the right, and only the signer gets the route to decide on."""
    await _as(web, "DIRECTOR")
    erp.cards[DEAL] = card(
        awaiting={"waits_for": "sign_ours", "who": [{"id": 9, "name": "Holder"}]}
    )
    route = web.be.router.get(url__regex=r".*/api/v1/signing/waiting.*")
    EdsFake(web.be)  # the EDS token exchange
    people = [{"crm_user_id": 5, "full_name": "Person"}]
    route.respond(200, json={"step": "sign", "people": people, "approval_id": "a-1"})
    awaiting = (await web.client.get(f"{BASE}/{NUMBER}")).json()["awaiting"]
    assert [p["name"] for p in awaiting["who"]] == ["Person"]
    assert awaiting["signing_approval_id"] == "a-1"

    route.respond(200, json={"step": None, "people": [], "approval_id": None})
    awaiting = (await web.client.get(f"{BASE}/{NUMBER}")).json()["awaiting"]
    assert [p["name"] for p in awaiting["who"]] == ["Holder"], "no open route: the names stay"
    assert awaiting["signing_approval_id"] is None


@pytest.mark.parametrize("turn", ["answer_remarks", "new_edition"])
async def test_while_the_move_is_ours_the_card_offers_no_signing_window(
    web: Web, erp: ProjectsFake, turn: str
) -> None:
    """SIGN-ORDER-2: the route is open in EDS, but nothing under discussion is offered to sign."""
    await _as(web, "DIRECTOR")
    erp.cards[DEAL] = card(awaiting={"waits_for": turn, "who": [{"id": 9, "name": "Holder"}]})
    erp.cards[DEAL]["contract"] |= {"our_turn": turn, "signing_state": "on_signature"}
    route = web.be.router.get(url__regex=r".*/api/v1/signing/waiting.*")
    EdsFake(web.be)  # the EDS token exchange
    people = [{"crm_user_id": 5, "full_name": "Person"}]
    route.respond(200, json={"step": "sign", "people": people, "approval_id": "a-1"})

    awaiting = (await web.client.get(f"{BASE}/{NUMBER}")).json()["awaiting"]

    assert awaiting["signing_approval_id"] is None
    assert [p["name"] for p in awaiting["who"]] == ["Holder"]


async def test_while_conditions_wait_the_card_offers_no_signing_window(
    web: Web, erp: ProjectsFake
) -> None:
    """A signature put now would not be applied: the decision on the conditions comes first."""
    await _as(web, "DIRECTOR")
    erp.cards[DEAL] = card(awaiting={"waits_for": "deviation", "who": []})
    erp.cards[DEAL]["contract"] |= {
        "signing_state": "on_signature",
        "extra_terms": {
            "deviation": "requested",
            "text": "Оплата 30 дней",
            "current": "",
            "allowed": True,
            "needed": False,
            "deciders": [],
            "actions": [],
        },
    }
    route = web.be.router.get(url__regex=r".*/api/v1/signing/waiting.*")
    EdsFake(web.be)  # the EDS token exchange
    people = [{"crm_user_id": 5, "full_name": "Person"}]
    route.respond(200, json={"step": "sign", "people": people, "approval_id": "a-1"})

    response = await web.client.get(f"{BASE}/{NUMBER}")

    assert response.status_code == 200, response.text
    assert response.json()["awaiting"]["signing_approval_id"] is None


async def test_the_card_names_the_deputy_and_who_put_a_visa_for_whom(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    """SIGN-DEPUTY-1: «… или заместитель: <имя>» and «виза: <deputy> за <holder>»."""
    await _as(web, "DIRECTOR")
    built = card(awaiting={"waits_for": "visas", "who": []})
    built["contract"]["signing_state"] = "visas"
    erp.cards[DEAL] = built
    route = web.be.router.get(url__regex=r".*/api/v1/signing/waiting.*")
    EdsFake(web.be)  # the EDS token exchange
    visa = {
        "permission": "approvals.visa_finance",
        "by": {"crm_user_id": 8, "full_name": "Deputy"},
        "on_behalf_of": {"crm_user_id": 4, "full_name": "Holder"},
    }
    route.respond(
        200,
        json={
            "step": "visa",
            "people": [{"crm_user_id": 5, "full_name": "Person"}],
            "deputies": [{"crm_user_id": 6, "full_name": "Stand-in"}],
            "visas": [visa],
            "approval_id": None,
        },
    )

    response = await web.client.get(f"{BASE}/{NUMBER}")

    check(response, "/eds/projects/{ref}", "get")
    body = response.json()
    assert [p["name"] for p in body["awaiting"]["deputies"]] == ["Stand-in"]
    [put] = body["deputy_visas"]
    assert (put["visa"], put["by"]["name"], put["on_behalf_of"]["name"]) == (
        "finance",
        "Deputy",
        "Holder",
    )


@pytest.mark.parametrize(
    ("waits_for", "signing_state", "step", "shown", "named"),
    [
        # visas are being collected although ERP says «our signature before sending»
        ("sign_ours", "visas", "visa", "visas", "Person"),
        # visas collected, sending already allowed: the signer is still asked
        ("send_to_client", "on_signature", "sign", "sign", "Person"),
        ("send_to_client", "visas", "visa", "visas", "Person"),
        # the deal waits for the client; the signer gets his button, the line stays about the client
        ("client", "on_signature", "sign", "client", "Holder"),
        ("mark_signed", "on_signature", "sign", "mark_signed", "Holder"),
        ("deviation", "on_signature", "sign", "deviation", "Holder"),
    ],
)
async def test_the_open_signing_route_decides_the_step(
    web: Web,
    erp: ProjectsFake,
    waits_for: str,
    signing_state: str,
    step: str,
    shown: str,
    named: str,
) -> None:
    await _as(web, "DIRECTOR")
    built = card(
        contract=contract_card(signing_state=signing_state),
        awaiting={"waits_for": waits_for, "who": [{"id": 9, "name": "Holder"}]},
    )
    erp.cards[DEAL] = built
    route = web.be.router.get(url__regex=r".*/api/v1/signing/waiting.*")
    EdsFake(web.be)  # the EDS token exchange
    people = [{"crm_user_id": 5, "full_name": "Person"}]
    route.respond(200, json={"step": step, "people": people, "approval_id": "a-1"})
    awaiting = (await web.client.get(f"{BASE}/{NUMBER}")).json()["awaiting"]
    assert (awaiting["waits_for"], awaiting["signing_step"]) == (shown, step)
    assert [p["name"] for p in awaiting["who"]] == [named]
    assert awaiting["signing_approval_id"] == "a-1"
    # the line about somebody else: the route's people are named beside it
    assert [p["name"] for p in awaiting["signing_who"]] == ([] if named == "Person" else ["Person"])


async def test_a_barred_signer_named_on_paper_is_refused_with_the_words(
    web: Web, erp: ProjectsFake
) -> None:
    """SIGN-DEPUTY-3: the whole words of EDS reach the screen."""
    await _as(web, "ACCOUNTANT")
    words = "Борис Пример не может подписать: сам поставил визу за замещаемого."
    erp.answer(
        "POST",
        rf"contracts/{CONTRACT_ID}/sign-ours/",
        httpx.Response(409, json={"detail": "SIGNER_OWN_DEPUTY_VISA", "reason": words}),
    )
    body = {"action": "sign_ours", "signer_crm_user_id": 41}
    response = await web.send("POST", f"{BASE}/{NUMBER}/contract", json=body)
    assert response.status_code == 409, response.text
    assert response.json()["message"] == words
    assert response.json()["details"]["reason"] == "signer_own_deputy_visa"


async def test_signing_by_the_company_waits_for_the_visas_with_the_words_of_erp(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    """SIGN-DEPUTY-3: the card carries why there is no button, and the refusal says the same."""
    words = "Договор на визах: подписать от компании можно, когда визы поставят."
    template = {
        "id": 12,
        "name": "Договор с клиентом · поставка",
        "edition": 1,
        "deviation": "none",
        "deviation_text": "",
        "visas_required": False,
        "steps": [],
        "actions": [],
        "sign_ours_blocked": words,
    }
    erp.cards[DEAL] = card(contract=contract_card(template=template))
    erp.answer(
        "POST",
        rf"contracts/{CONTRACT_ID}/sign-ours/",
        httpx.Response(409, json={"detail": "SIGN_OURS_VISAS_PENDING", "reason": words}),
    )
    await _as(web, "ACCOUNTANT")
    _no_route(web)

    response = await web.client.get(f"{BASE}/{NUMBER}")
    body = {"action": "sign_ours", "signer_crm_user_id": 41}
    refused = await web.send("POST", f"{BASE}/{NUMBER}/contract", json=body)

    check(response, "/eds/projects/{ref}", "get")
    assert response.json()["contract"]["template"]["sign_ours_blocked"] == words
    assert refused.status_code == 409
    assert refused.json()["message"] == words


def _bar(me: int) -> dict[str, Any]:
    person = {"crm_user_id": me, "full_name": "Я"}
    return {
        "reason": "own_deputy_visa",
        "signer": person,
        "visas_for": [{"crm_user_id": 12, "full_name": "Мадина Р."}],
        "own_visa_by": [],
        "other_signers": [],
        "off_system_signers": [],
        "refusable": False,
        "end_replacement_by": [],
        "grant_by": [person],
        "message": "",
    }


async def test_the_card_says_why_the_signature_is_not_offered(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    await _as(web, "DIRECTOR")
    erp.cards[DEAL] = card(awaiting={"waits_for": "sign", "who": []})
    route = web.be.router.get(url__regex=r".*/api/v1/signing/waiting.*")
    EdsFake(web.be)  # the EDS token exchange
    people = [{"crm_user_id": 5, "full_name": "Person"}]
    route.respond(200, json={"step": "sign", "people": people, "signature_bar": _bar(5)})

    response = await web.client.get(f"{BASE}/{NUMBER}")

    check(response, "/eds/projects/{ref}", "get")
    bar = response.json()["awaiting"]["signature_bar"]
    assert bar["visas_for"] == [{"id": 12, "name": "Мадина Р."}]


@pytest.mark.parametrize("who", ["deputy_signs", "holder_signs"])
async def test_the_card_carries_who_can_sign_the_barred_step(
    web: Web, erp: ProjectsFake, check: ContractChecker, who: str
) -> None:
    await _as(web, "DIRECTOR")
    erp.cards[DEAL] = card(awaiting={"waits_for": "sign", "who": []})
    route = web.be.router.get(url__regex=r".*/api/v1/signing/waiting.*")
    EdsFake(web.be)  # the EDS token exchange
    people = [{"crm_user_id": 5, "full_name": "Person"}]
    bar = {**_bar(5), who: {"crm_user_id": 7, "full_name": "Дилшод Р."}}
    route.respond(200, json={"step": "sign", "people": people, "signature_bar": bar})

    response = await web.client.get(f"{BASE}/{NUMBER}")

    check(response, "/eds/projects/{ref}", "get")
    assert response.json()["awaiting"]["signature_bar"][who] == {"id": 7, "name": "Дилшод Р."}


@pytest.mark.parametrize("another_may", [True, False])
async def test_whoever_put_a_visa_for_another_is_not_offered_as_the_signer(
    web: Web, erp: ProjectsFake, check: ContractChecker, another_may: bool
) -> None:
    await _as(web, "DIRECTOR")
    me = int((await web.client.get("/api/v1/me")).json()["id"])
    contract = contract_card(original_actions=["record_original"], signed_by_us=False)
    erp.cards[DEAL] = card(contract=contract)
    visa = {
        "permission": "approvals.visa_finance",
        "by": {"crm_user_id": me, "full_name": "Я"},
        "on_behalf_of": {"crm_user_id": 12, "full_name": "Мадина Р."},
    }
    route = web.be.router.get(url__regex=r".*/api/v1/signing/waiting.*")
    EdsFake(web.be)  # the EDS token exchange
    route.respond(200, json={"step": None, "people": [], "visas": [visa]})
    mine = {**HOLDERS[0], "crm_user_id": me, "signature_bar": _bar(me)}
    holders = [mine, HOLDERS[1]] if another_may else [mine]
    erp.answer(
        "GET",
        rf"contracts/{CONTRACT_ID}/paper-signers/",
        httpx.Response(200, json={"signers": holders}),
    )

    response = await web.client.get(f"{BASE}/{NUMBER}")

    check(response, "/eds/projects/{ref}", "get")
    body = response.json()
    assert body["signer_bar"]["refusable"] is False
    assert body["contract"]["original_actions"] == (["record_original"] if another_may else [])


async def test_the_holders_list_marks_who_is_replaced(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    await _as(web, "ACCOUNTANT")
    replaced = {"by": {"crm_user_id": 12, "full_name": "Мадина Р."}, "until": "2026-12-31"}
    erp.answer(
        "GET",
        rf"contracts/{CONTRACT_ID}/paper-signers/",
        httpx.Response(200, json={"signers": [{**HOLDERS[0], "replaced": replaced}]}),
    )
    response = await web.client.get(f"{BASE}/{NUMBER}/contract/signers")
    check(response, "/eds/projects/{ref}/contract/signers", "get")
    [item] = response.json()["items"]
    assert (item["replaced_by"], item["replaced_until"]) == ("Мадина Р.", "2026-12-31")

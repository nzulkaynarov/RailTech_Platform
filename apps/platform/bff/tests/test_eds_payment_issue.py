"""«Выставить счёт» из Платформы (B-D24-4, D2-8): BFF `POST /eds/payments/{id}/issue` → ERP
`POST /crm/invoices/{id}/issue/`; ответ — карточка счёта после выставления. Право — раздел
`eds.payments` полный (каталог: ERP `finance.invoice`), права ERP проверяет сам ERP.
"""

import json
import re
from typing import Any

import httpx
import pytest

from tests.backends import Backends
from tests.conftest import ContractChecker, Web
from tests.consts import ERP_URL
from tests.eds_payments_support import PaymentsFake

BASE = "/api/v1/eds"
ISSUE = re.compile(rf"^{re.escape(ERP_URL)}/api/v1/crm/invoices/(\d+)/issue/$")
WINDOW = re.compile(rf"^{re.escape(ERP_URL)}/api/v1/crm/invoices/(\d+)/send-window/$")
SEND = re.compile(rf"^{re.escape(ERP_URL)}/api/v1/crm/invoices/(\d+)/send/$")
ERP_WINDOW: dict[str, Any] = {
    "kind": "invoice",
    "number": "СЧ-2026/143",
    "title": "Счёт № СЧ-2026/143 на оплату",
    "recipients": [{"name": "Азамат Тестов", "address": "a@client.example", "channels": ["email"]}],
    "channels": ["email"],
    "reaches_nobody": False,
    "from_name": "Менеджер",
    "reply_to": ["manager@own.example"],
    "reply_to_company_mailbox": True,
    "language": "ru",
    "attachment_pdf": True,
    "token": "window-token-test",
}


class IssueFake(PaymentsFake):
    """ERP счетов и выставление черновика: `DRAFT` → `ISSUED` или отказ с кодом ERP."""

    def __init__(self, be: Backends) -> None:
        super().__init__(be)
        self.issue_reply: tuple[int, dict[str, Any]] | None = None
        self.issue_calls: list[int] = []
        self.issue_bodies: list[dict[str, Any]] = []
        self.send_bodies: list[dict[str, Any]] = []
        self.send_reply: tuple[int, dict[str, Any]] | None = None
        be.router.post(url__regex=ISSUE).mock(side_effect=self._issue)
        be.router.get(url__regex=WINDOW).mock(return_value=httpx.Response(200, json=ERP_WINDOW))
        be.router.post(url__regex=SEND).mock(side_effect=self._send)

    def _send(self, request: httpx.Request) -> httpx.Response:
        self.send_bodies.append(json.loads(request.content))
        if self.send_reply is not None:
            return httpx.Response(self.send_reply[0], json=self.send_reply[1])
        return httpx.Response(200, json={"id": 143, "status": "ISSUED"})

    def _issue(self, request: httpx.Request) -> httpx.Response:
        match = ISSUE.match(str(request.url))
        assert match is not None
        invoice_id = int(match[1])
        self.issue_calls.append(invoice_id)
        self.issue_bodies.append(json.loads(request.content or b"{}"))
        if self.issue_reply is not None:
            status, body = self.issue_reply
            return httpx.Response(status, json=body)
        inv = self.invoices[invoice_id]
        if inv["status"] != "DRAFT":
            return httpx.Response(400, json={"detail": "INVOICE_ALREADY_ISSUED"})
        inv.update(status="ISSUED", issued_at="2026-10-28", due_date="2026-11-07")
        return httpx.Response(200, json={"id": invoice_id, "status": "ISSUED"})


@pytest.fixture
def fake(be: Backends) -> IssueFake:
    return IssueFake(be)


@pytest.mark.parametrize("role", ["ACCOUNTANT", "MANAGER_ALL"])
async def test_draft_is_issued_and_the_card_comes_back_issued(
    web: Web, fake: IssueFake, check: ContractChecker, role: str
) -> None:
    await web.login([role])

    response = await web.send("POST", f"{BASE}/payments/143/issue")

    assert response.status_code == 200, response.json()
    check(response, "/eds/payments/{id}/issue", "post")
    body = response.json()
    assert body["id"] == 143
    assert body["status"] == "issued"
    assert body["issued_at"] == "2026-10-28"
    assert fake.issue_calls == [143]


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        ("INVOICE_ALREADY_ISSUED", "already_issued"),
        ("SELLER_BANK_DETAILS_REQUIRED", "bank_details_required"),
    ],
)
async def test_erp_refusal_is_a_conflict_with_a_reason(
    web: Web, fake: IssueFake, check: ContractChecker, code: str, reason: str
) -> None:
    fake.issue_reply = (400, {"detail": code})
    await web.login(["ACCOUNTANT"])

    response = await web.send("POST", f"{BASE}/payments/143/issue")

    assert response.status_code == 409
    check(response, "/eds/payments/{id}/issue", "post")
    assert response.json()["source"] == "erp"
    assert response.json()["details"]["reason"] == reason


async def test_not_a_seller_member_is_forbidden_by_erp(web: Web, fake: IssueFake) -> None:
    fake.issue_reply = (400, {"detail": "MEMBER_REQUIRED_FOR_ACTION"})
    fake.be.crm_holders.mock(
        return_value=httpx.Response(
            200, json=[{"full_name": "Бухгалтер Тестовый", "position": "Бухгалтер"}]
        )
    )
    await web.login(["ACCOUNTANT"])
    response = await web.send("POST", f"{BASE}/payments/143/issue")
    assert response.status_code == 403
    assert response.json()["source"] == "erp"
    # отказ называет, кто может (держатели раздела), а не только «не положено»
    assert response.json()["details"]["resource"] == "eds.payments"
    assert [p["name"] for p in response.json()["who_can"]] == ["Бухгалтер Тестовый"]


async def test_send_to_nobody_is_refused_with_its_reason(web: Web, fake: IssueFake) -> None:
    fake.send_reply = (409, {"detail": "SEND_NO_RECIPIENTS"})
    await web.login(["ACCOUNTANT"])
    response = await web.send(
        "POST", f"{BASE}/payments/143/send", json={"send_token": "window-token-test"}
    )
    assert response.status_code == 409
    assert response.json()["details"]["reason"] == "send_no_recipients"


@pytest.mark.parametrize("role", ["DIRECTOR", "MANAGER"])
async def test_read_only_roles_cannot_issue_and_erp_is_not_called(
    web: Web, fake: IssueFake, role: str
) -> None:
    await web.login([role])
    response = await web.send("POST", f"{BASE}/payments/143/issue")
    assert response.status_code == 403
    assert response.json()["details"] == {"resource": "eds.payments", "need": "full"}
    assert fake.issue_calls == []


async def test_csrf_is_required(web: Web, fake: IssueFake) -> None:
    await web.login(["ACCOUNTANT"])
    response = await web.send("POST", f"{BASE}/payments/143/issue", csrf="x")
    assert response.status_code == 403
    assert fake.issue_calls == []


@pytest.mark.parametrize("role", ["ACCOUNTANT", "MANAGER_ALL"])
async def test_missing_bank_details_are_known_before_the_click(
    web: Web, fake: IssueFake, check: ContractChecker, role: str
) -> None:
    """D26G-6: ERP говорит заранее, что реквизитов своей компании нет, — доска «К выставлению» и
    карточка черновика несут `bank_details_ready: false`; у выставленного счёта — `true`."""
    fake.bank_ready = False
    await web.login([role])

    board = await web.client.get(f"{BASE}/payments", params={"tab": "to_issue"})
    draft = await web.client.get(f"{BASE}/payments/143")
    issued = await web.client.get(f"{BASE}/payments/142")

    check(board, "/eds/payments", "get")
    check(draft, "/eds/payments/{id}", "get")
    assert board.json()["bank_details_ready"] is False
    assert draft.json()["bank_details_ready"] is False
    assert issued.json()["bank_details_ready"] is True
    assert fake.issue_calls == []  # предупреждение — без попытки выставить

    fake.bank_ready = True
    assert (await web.client.get(f"{BASE}/payments/143")).json()["bank_details_ready"] is True


@pytest.mark.parametrize("role", ["ACCOUNTANT", "MANAGER_ALL"])
async def test_what_the_client_will_receive_is_the_erp_decision_before_the_click(
    web: Web, fake: IssueFake, check: ContractChecker, role: str
) -> None:
    """OUT-A2: «Клиент получит» в карточке черновика приходит как есть; у выставленного — `null`."""
    await web.login([role])

    draft = await web.client.get(f"{BASE}/payments/143")
    issued = await web.client.get(f"{BASE}/payments/142")

    check(draft, "/eds/payments/{id}", "get")
    receives = draft.json()["client_receives"]
    assert receives["code"] == "invoice_issued"
    assert receives["attachment_pdf"] is True
    assert receives["recipients"][0]["channels"] == ["email", "cabinet"]
    assert issued.json()["client_receives"] is None
    assert fake.issue_calls == []


async def test_missing_requisites_are_passed_to_the_client(web: Web, fake: IssueFake) -> None:
    """LIST 8: список недостающих реквизитов доходит до экрана; неизвестные коды отбрасываются."""
    fake.issue_reply = (
        400,
        {
            "detail": "SELLER_BANK_DETAILS_REQUIRED",
            "missing": ["legal_address", "bank_account", "?"],
        },
    )
    await web.login(["ACCOUNTANT"])

    response = await web.send("POST", f"{BASE}/payments/143/issue")

    assert response.status_code == 409
    assert response.json()["details"]["missing"] == ["legal_address", "bank_account"]


async def test_issue_without_the_window_token_sends_nothing(web: Web, fake: IssueFake) -> None:
    """OUTBOX: выставление — состояние документа; без подписи окна клиенту ничего не уходит."""
    await web.login(["ACCOUNTANT"])
    response = await web.send("POST", f"{BASE}/payments/143/issue")
    assert response.status_code == 200
    assert fake.issue_bodies == [{}]
    assert fake.send_bodies == []


async def test_issue_with_the_window_token_hands_it_to_erp(web: Web, fake: IssueFake) -> None:
    await web.login(["ACCOUNTANT"])
    response = await web.send(
        "POST", f"{BASE}/payments/143/issue", json={"send_token": "window-token-test"}
    )
    assert response.status_code == 200, response.json()
    assert fake.issue_bodies == [{"send_token": "window-token-test"}]


async def test_send_window_is_what_erp_decides(
    web: Web, fake: IssueFake, check: ContractChecker
) -> None:
    await web.login(["ACCOUNTANT"])
    response = await web.client.get(f"{BASE}/payments/143/send-window")
    assert response.status_code == 200, response.json()
    check(response, "/eds/payments/{id}/send-window", "get")
    assert response.json()["token"] == "window-token-test"
    assert response.json()["recipients"][0]["address"] == "a@client.example"


async def test_send_hands_the_token_to_erp_and_needs_the_full_section(
    web: Web, fake: IssueFake, check: ContractChecker
) -> None:
    await web.login(["DIRECTOR"])
    denied = await web.send(
        "POST", f"{BASE}/payments/143/send", json={"send_token": "window-token-test"}
    )
    assert denied.status_code == 403
    assert fake.send_bodies == []
    await web.login(["ACCOUNTANT"])
    response = await web.send(
        "POST", f"{BASE}/payments/143/send", json={"send_token": "window-token-test"}
    )
    assert response.status_code == 200, response.json()
    check(response, "/eds/payments/{id}/send", "post")
    assert fake.send_bodies == [{"send_token": "window-token-test"}]


async def test_send_without_a_token_is_refused_before_erp(web: Web, fake: IssueFake) -> None:
    await web.login(["ACCOUNTANT"])
    response = await web.send("POST", f"{BASE}/payments/143/send", json={})
    assert response.status_code == 422
    assert fake.send_bodies == []


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        ("SEND_WINDOW_STALE", "send_window_stale"),
        ("SEND_NOT_AVAILABLE", "send_not_available"),
        ("SEND_LINK_FAILED", "send_link_failed"),
    ],
)
async def test_erp_send_refusal_is_a_conflict_with_a_reason(
    web: Web, fake: IssueFake, code: str, reason: str
) -> None:
    fake.send_reply = (409, {"detail": code})
    await web.login(["ACCOUNTANT"])
    response = await web.send(
        "POST", f"{BASE}/payments/143/send", json={"send_token": "window-token-test"}
    )
    assert response.status_code == 409
    assert response.json()["details"]["reason"] == reason


@pytest.mark.parametrize(("sent", "on"), [(False, None), (True, "2026-12-22"), (True, None)])
async def test_card_says_whether_and_when_the_invoice_was_sent(
    web: Web, fake: IssueFake, sent: bool, on: str | None
) -> None:
    await web.login(["ACCOUNTANT"])
    fake.invoices[142].update(sent_to_client=sent, sent_to_client_on=on)
    body = (await web.client.get("/api/v1/eds/payments/142")).json()
    assert body["sent_to_client"] is sent
    assert body["sent_to_client_on"] == on


async def test_card_passes_the_state_of_the_letter(web: Web, fake: IssueFake) -> None:
    """SEND-TRUE-2: the ERP state of the invoice letter reaches the screen unchanged."""
    await web.login(["ACCOUNTANT"])
    letter = {"state": "failed", "reason": "mailbox_not_found", "queued_on": "2026-12-22"}
    fake.invoices[142].update(sent_to_client=True, sent_to_client_on="2026-12-22", mail=letter)
    body = (await web.client.get("/api/v1/eds/payments/142")).json()
    assert body["mail"] == letter

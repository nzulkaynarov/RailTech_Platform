"""A read put off after a successful write never turns the write into «wait and repeat»
(SRV-LIMITS-2)."""

from typing import Any

import httpx
import pytest

from app.auth import AuthService
from tests.backends import Backends
from tests.conftest import Web
from tests.eds_approvals_support import MEMO_ROUTE, QUOTE_ROUTE, ApprovalsFake
from tests.eds_documents_support import FILE_ID, EdsFake, document
from tests.eds_payments_support import PAY_DOC, RECEIPT_FILE, TODAY, PaymentsFake
from tests.test_eds_approvals import _approved

BASE = "/api/v1/eds"
PUT_OFF = {"Retry-After": "20"}


@pytest.fixture
def put_off(monkeypatch: pytest.MonkeyPatch) -> Any:
    """After the first write of the test every read of the named backends answers 429; returns the
    list of the reads that were put off."""

    def arm(*backends: str) -> list[str]:
        original = AuthService._send
        wrote: list[str] = []
        refused: list[str] = []

        async def send(
            self: AuthService,
            backend: Any,
            tokens: Any,
            method: str,
            path: str,
            *args: Any,
            **kwargs: Any,
        ) -> httpx.Response:
            if method != "GET":
                wrote.append(path)
            elif wrote and backend in backends:
                refused.append(path)
                return httpx.Response(429, headers=PUT_OFF, json={"detail": "throttled"})
            return await original(self, backend, tokens, method, path, *args, **kwargs)

        monkeypatch.setattr(AuthService, "_send", send)
        return refused

    return arm


async def test_an_approved_quote_stays_approved(web: Web, be: Backends, put_off: Any) -> None:
    ApprovalsFake(be)
    await web.login(["MANAGER"])
    refused = put_off("erp", "crm")

    response = await web.send(
        "POST", f"{BASE}/quotes/{QUOTE_ROUTE}/decision", json={"decision": "approve"}
    )

    assert refused, "the card reads ERP after the decision"
    assert response.status_code == 200, response.text


async def test_a_sent_quote_stays_sent(web: Web, be: Backends, put_off: Any) -> None:
    fake = ApprovalsFake(be)
    _approved(
        fake,
        "SENT",
        {"requested": ["email"], "sent_via": [], "skipped": [], "error": None},
    )
    await web.login(["MANAGER"])
    refused = put_off("erp", "crm")

    response = await web.send(
        "POST", f"{BASE}/quotes/{QUOTE_ROUTE}/send", json={"channel": "email"}
    )

    assert refused
    assert response.status_code == 200, response.text
    assert len(fake.delivered) == 1


async def test_a_created_document_stays_created(web: Web, be: Backends, put_off: Any) -> None:
    fake = EdsFake(be)
    fake.overrides[("POST", "/api/v1/documents")] = httpx.Response(
        201, json=document(erp_deal_id=905)
    )
    await web.login(["MANAGER"])
    refused = put_off("erp", "crm")

    response = await web.send(
        "POST",
        f"{BASE}/documents",
        json={
            "kind": "memo",
            "subject": "Закупка канцтоваров",
            "text": "Прошу согласовать закупку канцтоваров на квартал.",
            "amount": {"amount": "1500000.00", "currency": "UZS"},
            "due_date": "2999-11-05",
            "file_ids": [FILE_ID],
            "erp_deal_id": 905,
        },
    )

    assert refused
    assert response.status_code == 201, response.text


async def test_a_paid_memo_stays_paid(web: Web, be: Backends, put_off: Any) -> None:
    PaymentsFake(be).documents[PAY_DOC]["erp_deal_id"] = 905  # the number is read live
    await web.login(["ACCOUNTANT"])
    refused = put_off("erp", "crm")

    response = await web.send(
        "POST",
        f"{BASE}/payment-memos/{PAY_DOC}/pay",
        json={
            "paid_on": TODAY,
            "amount": "8500000.00",
            "currency": "UZS",
            "receipt_file_id": RECEIPT_FILE,
            "note": "",
        },
    )

    assert refused
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "paid"


async def test_a_read_the_card_cannot_do_without_says_done_not_repeat(
    web: Web, be: Backends, put_off: Any
) -> None:
    ApprovalsFake(be)
    await web.login(["DIRECTOR"])
    refused = put_off("eds")  # the decided memo cannot be shown without its document

    response = await web.send(
        "POST", f"{BASE}/memo-approvals/{MEMO_ROUTE}/decision", json={"decision": "approve"}
    )

    assert refused
    assert response.status_code == 503, response.text
    assert response.json()["details"]["reason"] == "done_not_reread"
    assert "retry-after" not in response.headers


async def test_the_next_request_is_told_to_wait_again(web: Web, be: Backends, put_off: Any) -> None:
    ApprovalsFake(be)
    await web.login(["DIRECTOR"])
    put_off("eds")
    await web.send(
        "POST", f"{BASE}/memo-approvals/{MEMO_ROUTE}/decision", json={"decision": "approve"}
    )

    response = await web.client.get(f"{BASE}/memo-approvals/{MEMO_ROUTE}")

    assert response.status_code == 429, response.text
    assert response.json()["details"]["reason"] == "user_throttled"

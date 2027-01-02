"""A read put off after a successful write never turns the write into «wait and repeat»
(SRV-LIMITS-2)."""

from typing import Any

import httpx
import pytest
import respx

from app import write_state
from app.auth import AuthService
from app.errors import PlatformError
from tests.backends import Backends
from tests.conftest import Web
from tests.consts import CRM_URL, ERP_URL
from tests.eds_approvals_support import MEMO_ROUTE, QUOTE_ROUTE, ApprovalsFake
from tests.eds_documents_support import FILE_ID, EdsFake, document
from tests.eds_letters_support import EdsFake as ImportsFake
from tests.eds_payments_support import PAY_DOC, RECEIPT_FILE, TODAY, PaymentsFake
from tests.test_eds_approvals import _approved
from tests.test_eds_bank_changes import API as BANK_API
from tests.test_eds_bank_changes import BASE as BANK_BASE
from tests.test_eds_bank_changes import call, fresh_code
from tests.test_eds_imports import EDS_IMPORT, IMPORT_ID
from tests.test_erp_calc import CALC, ENCODED, erp, stored_file  # noqa: F401 — фикстура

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


async def test_a_code_check_is_not_the_approval(web: Web, be: Backends) -> None:
    """The second factor was checked, then the ERP session could not be renewed: nothing is
    approved, so the answer must not say it is."""
    await web.login(["ACCOUNTANT"])
    fresh_code(be)
    approve = be.router.post(f"{BANK_API}/7/approve/").mock(return_value=httpx.Response(200))
    web.clock.advance(301)  # both accesses are due for renewal
    be.erp_refresh_status = 429

    response = await call(web, "POST", f"{BANK_BASE}/7/approve")

    assert approve.call_count == 0
    assert response.status_code == 429, response.text
    assert response.json()["details"]["reason"] == "user_throttled"


async def test_a_cancelled_old_import_is_not_the_parsing(
    web: Web,
    be: Backends,
    erp: respx.MockRouter,  # noqa: F811 — фикстура
) -> None:
    """The lost job's import is cleaned up, then the stored file cannot be read: nothing is parsed,
    so the answer must not say the action is done."""
    fake = ImportsFake(be)
    own = {
        **EDS_IMPORT,
        "author": {"kind": "employee", "ref": 7},
        "source_ref": "legacy:request:SP-1",
        "state": "processing",
    }
    fake.answer("GET", f"imports/{IMPORT_ID}", httpx.Response(200, json=own))
    fake.answer("PATCH", f"imports/{IMPORT_ID}", httpx.Response(200, json=own))
    await web.login(["SUPPLY", "REGISTRAR"])
    erp.get(f"{CALC}/104/parse-request-file/7/").mock(
        return_value=httpx.Response(
            200,
            json={"state": "lost", "running": False, "task_id": "job-1", "import_id": IMPORT_ID},
        )
    )
    stored_file(erp, status=429)
    parse = erp.post(f"{CALC}/104/parse-request-file/7/").mock(return_value=httpx.Response(202))

    response = await web.send("POST", f"/api/v1/erp/calc/{ENCODED}/parse-request-file/7")

    assert fake.made("PATCH", f"imports/{IMPORT_ID}"), "the old import is cancelled"
    assert parse.call_count == 0
    assert response.status_code == 429, response.text
    assert response.json()["details"]["reason"] == "user_throttled"


def _service(web: Web) -> AuthService:
    state = web.app.state
    eds = getattr(state, "eds", None)
    return AuthService(web.redis, state.crm, state.erp, state.settings, eds)  # type: ignore[arg-type]


@pytest.fixture
def request_scope() -> Any:
    """The record `TrackWrites` keeps for one request."""
    token = write_state._writes.set(write_state.Writes())
    yield
    write_state._writes.reset(token)


async def test_a_refresh_for_the_next_write_keeps_the_wait(
    web: Web, be: Backends, request_scope: Any
) -> None:
    """One write went through; the session cannot be renewed for the second one. The second one did
    not happen, so this is the ordinary wait."""
    await web.login(["MANAGER"])
    be.router.post(f"{CRM_URL}/api/v1/thing").mock(return_value=httpx.Response(204))
    second = be.router.post(f"{ERP_URL}/api/v1/thing/").mock(return_value=httpx.Response(204))
    await _service(web).call(web.sid, "crm", "POST", "/api/v1/thing")
    web.clock.advance(301)
    be.erp_refresh_status = 429

    with pytest.raises(PlatformError) as refused:
        await _service(web).call(web.sid, "erp", "POST", "/api/v1/thing/")

    assert second.call_count == 0
    assert refused.value.status_code == 429
    assert not write_state.read_put_off()


async def test_a_dropped_second_write_does_not_inherit_the_put_off_read(
    web: Web, be: Backends, request_scope: Any
) -> None:
    """A write went through and a read was put off; the next write loses its connection. Its
    failure is its own, not «done, do not repeat»."""
    await web.login(["MANAGER"])
    be.router.post(f"{CRM_URL}/api/v1/thing").mock(return_value=httpx.Response(204))
    be.router.get(f"{CRM_URL}/api/v1/card").mock(return_value=httpx.Response(429))
    be.router.post(f"{CRM_URL}/api/v1/next").mock(side_effect=httpx.ConnectError("dropped"))
    await _service(web).call(web.sid, "crm", "POST", "/api/v1/thing")
    await _service(web).call(web.sid, "crm", "GET", "/api/v1/card")
    assert write_state.read_put_off()

    with pytest.raises(PlatformError) as failed:
        await _service(web).call(web.sid, "crm", "POST", "/api/v1/next")

    assert failed.value.status_code == 503
    assert not write_state.read_put_off()

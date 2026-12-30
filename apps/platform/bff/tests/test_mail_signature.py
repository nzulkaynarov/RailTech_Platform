"""SIG-3: the «Подпись» line - BFF passes CRM's answer through and never picks the set itself."""

import json
from typing import Any

import httpx

from app.cookies import CSRF_HEADER
from tests.backends import Backends
from tests.conftest import ContractChecker, Web
from tests.consts import CRM_URL

CRM = f"{CRM_URL}/api/v1"

PREVIEW: dict[str, Any] = {
    "selected": "direct",
    "by_rule": "company",
    "by_address": [{"address": "buyer@example.com", "selected": "direct"}],
    "options": [
        {"signature_set": "company", "name": "Demo Person", "lines": ["Manager"], "hidden": False},
        {"signature_set": "direct", "name": "Demo Person", "lines": [], "hidden": True},
    ],
}


async def test_lead_and_mail_signature_are_read_from_crm(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    lead = be.router.get(f"{CRM}/leads/2041/signature").mock(
        return_value=httpx.Response(200, json=PREVIEW)
    )
    mail = be.router.get(f"{CRM}/inbound-mail/17/signature").mock(
        return_value=httpx.Response(200, json=PREVIEW)
    )
    await web.login(["MANAGER"])

    for_lead = check(
        await web.client.get("/api/v1/crm/messages/L-2041/signature"),
        "/crm/messages/{lead}/signature",
        "get",
    )
    for_mail = check(
        await web.client.get("/api/v1/inbound-mail/17/signature?to=buyer%40example.com"),
        "/inbound-mail/{id}/signature",
        "get",
    )

    assert for_lead.json() == PREVIEW
    assert for_mail.json() == PREVIEW
    assert lead.called
    assert mail.calls[0].request.url.params["to"] == "buyer@example.com"


async def test_document_signature_names_the_recipients_and_the_executor(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    found = be.router.get(f"{CRM}/mail-signature").mock(
        return_value=httpx.Response(200, json=PREVIEW)
    )
    await web.login(["ACCOUNTANT"])

    response = check(
        await web.client.get(
            "/api/v1/mail-signature?to=a%40example.com&to=b%40example.com"
            "&language=uz&executor_id=41"
        ),
        "/mail-signature",
        "get",
    )

    assert response.json()["selected"] == "direct"
    params = found.calls[0].request.url.params
    assert params.get_list("to") == ["a@example.com", "b@example.com"]
    assert (params["language"], params["executor_id"]) == ("uz", "41")


async def test_the_switch_is_handed_to_crm_and_needs_the_csrf_header(
    web: Web, be: Backends
) -> None:
    saved = be.router.put(f"{CRM}/mail-signature").mock(return_value=httpx.Response(204))
    await web.login(["MANAGER"])
    body = {
        "to": ["buyer@example.com"],
        "signature_set": "company",
        "about": {"kind": "lead", "id": "L-2041"},
    }

    refused = await web.client.put("/api/v1/mail-signature", json=body)
    response = await web.client.put(
        "/api/v1/mail-signature", json=body, headers={CSRF_HEADER: web.csrf}
    )

    assert refused.status_code == 403
    assert response.status_code == 204, response.text
    assert saved.call_count == 1
    assert json.loads(saved.calls[0].request.content) == {
        **body,
        "about": {"kind": "lead", "id": "2041"},
    }


async def test_the_opened_chooser_is_passed_to_crm_which_journals_it(
    web: Web, be: Backends, check: ContractChecker
) -> None:
    opened = be.router.post(f"{CRM}/mail-signature/reveal").mock(
        return_value=httpx.Response(200, json=PREVIEW)
    )
    await web.login(["ACCOUNTANT"])
    body = {"to": ["buyer@example.com"], "language": "en", "executor_id": 41}

    refused = await web.client.post("/api/v1/mail-signature/reveal", json=body)
    response = check(
        await web.client.post(
            "/api/v1/mail-signature/reveal", json=body, headers={CSRF_HEADER: web.csrf}
        ),
        "/mail-signature/reveal",
        "post",
    )

    assert refused.status_code == 403
    assert response.json() == PREVIEW
    assert json.loads(opened.calls[0].request.content) == body

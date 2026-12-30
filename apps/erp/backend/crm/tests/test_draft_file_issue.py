"""CONTRACT-SHEET-2: the file of a draft is rebuilt when it is old, and is never what goes out once the document is issued.

The record «this file was built as a draft» is the guard: it must outlive the short time the draft file is served."""

import time
from unittest.mock import patch

import pytest
from django.core import mail
from django.core.cache import cache
from django.core.files.base import ContentFile

from crm.constants import ContractStatusCode as S
from crm.services.documents import contract_is_draft, pdf_is_stale, remember_pdf_state
from crm.tasks import render_document_pdf
from crm.tests.projects_world import api, collect_visas, contract_in, pw, send_token  # noqa: F401

pytestmark = pytest.mark.django_db
DRAFT = b"%PDF-1.4 DRAFT WITH THE PROJECT MARK"
RENDER_DELAY = "crm.tasks.render_document_pdf.delay"


@pytest.fixture(autouse=True)
def _clean_cache():
    cache.clear()
    yield
    cache.clear()


def _body(response) -> bytes:
    return b"".join(response.streaming_content) if getattr(response, "streaming", False) else response.content


@pytest.mark.parametrize("draft_built", ["just now", "an hour ago"])
def test_a_contract_sent_to_the_client_never_carries_its_draft_file(pw, monkeypatch, draft_built):  # noqa: F811
    from crm.services.document_letters import deliver_document_letter
    from crm.services.documents import draft

    contract = contract_in(pw, S.DRAFT)
    contract.pdf_file.save("draft.pdf", ContentFile(DRAFT), save=True)
    remember_pdf_state("contract", contract.pk, True)
    if draft_built == "an hour ago":
        monkeypatch.setattr(draft, "_now", lambda: time.time() + 3600)
    collect_visas(contract)
    sent = api(pw.accountant).post(
        f"/api/v1/crm/contracts/{contract.pk}/send-to-client/", {"send_token": send_token(contract)}, format="json"
    )
    assert sent.status_code == 200, sent.content
    contract.refresh_from_db()
    assert contract.status.code == S.PENDING_CLIENT and not contract_is_draft(contract)
    assert pdf_is_stale("contract", contract.pk, contract.pdf_file, False)

    with patch(RENDER_DELAY) as render:
        opened = api(pw.accountant).get(f"/api/v1/crm/contracts/{contract.pk}/download-pdf/")
    assert opened.status_code == 202, "the card does not serve the draft file as the issued contract"
    render.assert_called_once_with("contract", contract.pk)

    mail.outbox.clear()
    result = deliver_document_letter("contract", contract.pk, "client@example.uz", "Client")
    assert result["status"] == "sent", result
    attached = mail.outbox[-1].attachments[0]
    content = attached[1] if isinstance(attached, tuple) else attached.content
    assert content != DRAFT, "the client's letter does not carry the draft file"


def test_a_waiting_caller_asks_for_one_render(pw):  # noqa: F811
    """The card repeats the request every couple of seconds: the render is queued once, and again after it failed."""
    contract = contract_in(pw, S.DRAFT)
    contract.pdf_file.save("old.pdf", ContentFile(b"%PDF-1.4 no record"), save=True)
    url = f"/api/v1/crm/contracts/{contract.pk}/download-pdf/"
    with patch(RENDER_DELAY) as render:
        assert [api(pw.accountant).get(url).status_code for _ in range(3)] == [202, 202, 202]
    render.assert_called_once_with("contract", contract.pk)

    with patch("crm.tasks._render_pdf_for", side_effect=RuntimeError("renderer is down")), pytest.raises(RuntimeError):
        render_document_pdf.run("contract", contract.pk)
    with patch(RENDER_DELAY) as render:
        assert api(pw.accountant).get(url).status_code == 202
    render.assert_called_once_with("contract", contract.pk)


def test_a_render_that_never_reached_the_queue_is_asked_for_again(pw):  # noqa: F811
    from crm.views._pdf import pdf_generating_response

    with patch(RENDER_DELAY, side_effect=OSError("queue is down")), pytest.raises(OSError):
        pdf_generating_response("contract", 1)
    with patch(RENDER_DELAY) as render:
        assert pdf_generating_response("contract", 1).status_code == 202
    render.assert_called_once_with("contract", 1)


def test_the_cabinet_does_not_hand_out_the_draft_file_of_an_issued_contract(pw):  # noqa: F811
    from portal.services import documents as portal_documents

    contract = contract_in(pw, S.PENDING_CLIENT)
    contract.pdf_file.save("draft.pdf", ContentFile(DRAFT), save=True)
    document = portal_documents._contract_document(contract)
    remember_pdf_state("contract", contract.pk, True)
    assert portal_documents.ready_file_response(document) is None
    remember_pdf_state("contract", contract.pk, False)
    assert portal_documents.ready_file_response(document) is not None

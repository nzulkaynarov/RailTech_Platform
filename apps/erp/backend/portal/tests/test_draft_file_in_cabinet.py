"""CONTRACT-SHEET-2: what the Cabinet does with a stored file that still carries the «ПРОЕКТ» mark."""

import pytest
from django.core.cache import cache
from django.core.files.base import ContentFile
from portal.services import documents as portal_documents

from crm.models import Act, Contract, GeneratedDocument
from crm.services.documents import remember_pdf_state
from crm.tasks import render_document_pdf

pytestmark = pytest.mark.django_db
MODELS = {"contract": Contract, "act": Act, "generated": GeneratedDocument}


@pytest.fixture
def queued(monkeypatch):
    calls = []
    monkeypatch.setattr("crm.tasks.render_document_pdf.delay", lambda doc_type, pk: calls.append((doc_type, pk)))
    cache.clear()
    yield calls
    cache.clear()


def _with_draft_file(contract_world, key):
    document_id = contract_world["documents"][key]
    source, pk = portal_documents.decode_document_id(document_id)
    obj = MODELS[source].objects.get(pk=pk)
    obj.pdf_file.save("draft.pdf", ContentFile(b"%PDF draft"), save=True)
    remember_pdf_state(portal_documents.RENDER_TYPE[source], pk, True)
    return f"/api/portal/v1/documents/{document_id}/file"


@pytest.mark.parametrize("key", ["contract_sent", "act_issued", "generated_no_deal"])
def test_an_issued_document_is_rebuilt_once_and_then_served(contract_world, portal_client, queued, key):
    url = _with_draft_file(contract_world, key)
    assert portal_client.get(url).status_code == 202
    assert len(queued) == 1
    render_document_pdf.run(*queued[0])
    ready = portal_client.get(url)
    assert ready.status_code == 200
    assert b"".join(ready.streaming_content) != b"%PDF draft"


def test_an_act_the_client_returned_is_still_served(contract_world, portal_client, queued):
    """It is a draft again on our side: asking for a rebuild would answer «not ready» for ever."""
    url = _with_draft_file(contract_world, "act_returned")
    assert portal_client.get(url).status_code == 200
    assert queued == []

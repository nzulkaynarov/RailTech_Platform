"""TEMPLATE-SAMPLE-1: whoever decides on a contract template reads its text as a sample PDF.

The sample of a STORED contract template of the own company is open to the holder of `contract.approve_template` as well
as to whoever edits the settings; anything else of the sample screen (own text, unsaved blank, other kinds) stays with
the settings. Mutation check: without the approver in the rule the first test is red, without the narrowing of what the
approver may ask for the second one is.
"""

import pytest
from documents.models.documents import DocumentTemplate, DocumentTemplateKind, TemplateApproval

from accounts.models import Company
from crm.tests.projects_world import api, pw  # noqa: F401
from crm.tests.test_contract_templates import make_template
from crm.tests.test_document_sample import api_cache, engine  # noqa: F401

pytestmark = pytest.mark.django_db

SAMPLES = "/api/v1/crm/document-samples/"
TEXT = "<p>1. Text that waits for the decision.</p>"
TEXT_UZ = "<p>1. Qaror kutayotgan matn.</p>"


def _ask(user, body):
    return api(user).post(SAMPLES, body, format="json")


def _pending(pw):  # noqa: F811
    template = make_template(pw, status=TemplateApproval.ON_APPROVAL, body=TEXT, name="On approval")
    DocumentTemplate.objects.filter(pk=template.pk).update(body_html_uz=TEXT_UZ)
    return template


@pytest.mark.parametrize(("language", "text"), [("ru", "waits for the decision"), ("uz", "Qaror kutayotgan")])
def test_approver_reads_the_sample_of_the_stored_template(pw, grant, api_cache, engine, language, text):  # noqa: F811
    grant(pw.supply, "deal.read", "contract.approve_template")
    template = _pending(pw)

    created = _ask(pw.supply, {"template_id": template.pk, "language": language})
    assert created.status_code == 202, created.content
    sample_id = created.json()["id"]

    assert api(pw.supply).get(f"{SAMPLES}{sample_id}/").json()["status"] == "ready"
    pdf = api(pw.supply).get(f"{SAMPLES}{sample_id}/pdf/")
    assert pdf.status_code == 200 and pdf.content == b"%PDF-recorded"
    assert text in str(engine[-1].body)


def test_approver_asks_for_nothing_but_the_stored_contract_template(pw, grant, api_cache, engine):  # noqa: F811
    grant(pw.supply, "deal.read", "contract.approve_template")
    template = _pending(pw)
    invoice = DocumentTemplate.objects.create(
        company=pw.own,
        name="Invoice",
        kind=DocumentTemplateKind.objects.get_or_create(code="INVOICE", defaults={"name": "Invoice"})[0],
        body_html=TEXT,
    )
    foreign = _pending(pw)
    DocumentTemplate.objects.filter(pk=foreign.pk).update(
        company=Company.objects.create(name="Other", inn="3000000099")
    )
    refused = [
        {"kind": "CT"},
        {"template_id": template.pk, "body_html": "<p>own text</p>"},
        {"template_id": template.pk, "kind": "INV"},
        {"template_id": template.pk, "template_kind": "INVOICE"},
        {"template_id": template.pk, "draft": {"footer_text": "x"}},
        {"template_id": invoice.pk},
        {"template_id": foreign.pk},
        {"template_id": 10**9},
        {},
    ]
    assert [_ask(pw.supply, body).status_code for body in refused] == [403] * len(refused)
    assert engine == []


def test_without_either_right_there_is_no_sample(pw, grant, api_cache, engine):  # noqa: F811
    grant(pw.supply, "deal.read", "contract.manage")
    template = _pending(pw)

    assert _ask(pw.supply, {"template_id": template.pk}).status_code == 403
    assert api(pw.supply).get(f"{SAMPLES}{'a' * 32}/").status_code == 403
    assert api(pw.supply).get(f"{SAMPLES}{'a' * 32}/pdf/").status_code == 403
    assert engine == []


def test_settings_editor_asks_by_the_template_alone(pw, grant, api_cache, engine):  # noqa: F811
    grant(pw.supply, "deal.read", "settings.edit")
    template = _pending(pw)

    assert _ask(pw.supply, {"template_id": template.pk}).status_code == 202
    assert "waits for the decision" in str(engine[-1].body)
    assert _ask(pw.supply, {"template_id": 10**9}).status_code == 404

# flake8: noqa: F811  (fixtures are imported from test_doc_links_kinds)
"""DOC-MAIL-STD: PDF КП скачивается под именем по стандарту §13 на языке получателя, с запасным ASCII-именем."""

from urllib.parse import quote as urlquote

import pytest
from django.utils import timezone
from portal.tests.test_doc_links import post
from portal.tests.test_doc_links_kinds import _pdf, deal, mint, quote  # noqa: F401,F811  (fixtures)
from rest_framework import status

pytestmark = pytest.mark.django_db


def _download(quote_row):
    quote_row.public_access_token = "tok-name-test"
    quote_row.frozen_at = timezone.now()
    quote_row.save(update_fields=["public_access_token", "frozen_at"])
    _pdf(quote_row)
    _, raw = mint("quote", quote_row)
    from crm.services import documents as pdf_documents

    pdf_documents.remember_pdf_state("quote", quote_row.pk, False)
    return post("pdf", {"token": raw})


def test_guest_gets_the_quote_pdf_by_the_standard_name_with_an_ascii_fallback(quote):
    response = _download(quote)
    assert response.status_code == status.HTTP_200_OK
    disposition = response["Content-Disposition"]
    assert f"filename*=UTF-8''{urlquote('Коммерческое предложение КП-1 v1.pdf', safe='')}" in disposition
    fallback = disposition.split('filename="', 1)[1].split('"', 1)[0]
    assert fallback.isascii() and fallback.endswith(".pdf") and "-1" in fallback
    assert not response.get("Content-Disposition", "").split("filename=")[-1].startswith("uuid")


def test_the_file_is_named_in_the_recipient_language(quote, client_contact):
    client_contact.language = "uz"
    client_contact.save(update_fields=["language"])
    response = _download(quote)
    assert urlquote("Tijorat taklifi КП-1 v1.pdf", safe="") in response["Content-Disposition"]

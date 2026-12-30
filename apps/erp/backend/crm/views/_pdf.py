"""Shared 202-pattern helper for authenticated document-PDF endpoints (ARCH-03).

PublicQuoteView set the contract: a PDF that is not persisted yet is never rendered
inline in the request thread — the idempotent off-thread render task is enqueued and
the caller polls with a Retry-After hint. This module gives the authenticated
download/generate endpoints (КП, contract, invoice, act, deal export) the same
behavior; the SPA polls via lib/download.ts.
"""

from rest_framework import status
from rest_framework.response import Response

# Same polling hint as the public endpoint (PUBLIC_PDF_RETRY_AFTER_SECONDS).
PDF_RETRY_AFTER_SECONDS = 2


def pdf_generating_response(doc_type: str, doc_id: int) -> Response:
    """Enqueue the idempotent off-thread render and tell the caller to poll."""
    from crm.services.documents.draft import render_ended, render_not_asked_yet
    from crm.tasks import render_document_pdf

    if render_not_asked_yet(doc_type, doc_id):  # the caller polls: one render per wait, not one per poll
        try:
            render_document_pdf.delay(doc_type, doc_id)
        except Exception:
            render_ended(doc_type, doc_id)
            raise
    response = Response(
        {"detail": "GENERATING", "retry_after": PDF_RETRY_AFTER_SECONDS},
        status=status.HTTP_202_ACCEPTED,
    )
    response["Retry-After"] = str(PDF_RETRY_AFTER_SECONDS)
    return response

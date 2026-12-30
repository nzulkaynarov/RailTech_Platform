"""Unauthenticated public portal surfaces for quotes and documents.

M2-ERP-03: Consolidated public acceptance surface and 202-PDF handling in the portal app.
Content-negotiated by token:
  * a browser (Accept: text/html, no ?export=pdf) -> the quote's page in the Cabinet (redirect) or the document page;
  * ?export=pdf OR Accept: application/pdf OR bare/JSON -> PDF (202 + Retry-After if rendering off-thread).
A client's decision on a quote is taken only through the Cabinet rules (ADR-0030): the former request-code, accept and
reject endpoints answer 410 with the address of the quote's Cabinet page. The viewed beacon (POST) records nothing.
"""

from documents.models import GeneratedDocument
from drf_spectacular.utils import OpenApiResponse, extend_schema, inline_serializer
from portal.client_ip import client_ip
from portal.services.link_pages import link_response
from rest_framework import serializers as drf_serializers
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from sales.models import Quote

from core.file_streaming import stream_file_field

# ARCH-03: race-window polling hints for public PDF downloads.
PUBLIC_PDF_RETRY_AFTER_SECONDS = 2
PUBLIC_PDF_MAX_AUTO_RETRIES = 5

#: Недоступная публичная ссылка на КП: токена нет или КП ещё не отправлено — 404; ссылка отозвана или срок истёк — 410 (B-071).
_LINK_ERRORS = {
    404: OpenApiResponse(description="Unknown or not-yet-sent token"),
    410: OpenApiResponse(description="Public link revoked or expired (QUOTE_LINK_REVOKED / QUOTE_LINK_EXPIRED)"),
}


#: The former decision endpoints: reachability errors as above, and a live link answers 410 with the Cabinet address.
_DECIDE_ELSEWHERE = {
    404: _LINK_ERRORS[404],
    410: OpenApiResponse(
        description="QUOTE_DECISION_IN_CABINET with `cabinet_url`: the decision is taken in the Cabinet; "
        "or the link is revoked or expired (QUOTE_LINK_REVOKED / QUOTE_LINK_EXPIRED)"
    ),
}


def _resolve_quote(token: str):
    """Fetch quote by public token or None."""
    return Quote.objects.select_related("deal", "deal__company", "status").filter(public_access_token=token).first()


def _resolve_document(token: str):
    """Fetch generated document by public access token or None."""
    return (
        GeneratedDocument.objects.select_related("status", "company", "deal").filter(public_access_token=token).first()
    )


def _gate_error(quote):
    """Return reachability error code or None if live."""
    from crm.services.quotes import public_quote_gate

    return public_quote_gate(quote)


_client_ip = client_ip  # имя, под которым функцию импортируют публичные страницы КП


def _newer_sent_version(quote):
    """Number of newer sent version of quote on the same deal, if any."""
    from portal.services.quote_versions import newer_issued_version

    return newer_issued_version(quote)


class _PublicQuoteBase(APIView):
    """Shared config for public anonymous quote views (AllowAny, no auth/CSRF, throttled)."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]

    def _gate_or_response(self, request, token):
        quote = _resolve_quote(token)
        code = _gate_error(quote)
        if code == "NOT_FOUND":
            return None, link_response(request, code, status.HTTP_404_NOT_FOUND)
        if code is not None:
            return None, link_response(request, code, status.HTTP_410_GONE)
        return quote, None


class PublicQuoteView(_PublicQuoteBase):
    """Content-negotiated public quote view: a browser goes to the Cabinet, downloads get the PDF."""

    throttle_scope = "public_quote"

    @extend_schema(
        summary="Public КП link: redirect to the Cabinet page, or PDF by token",
        responses={
            200: OpenApiResponse(description="Client-projection PDF (?export=pdf)"),
            302: OpenApiResponse(description="Browser (Accept: text/html): the quote's page in the Cabinet"),
            202: OpenApiResponse(description="PDF still rendering off-thread — retry after Retry-After seconds"),
            404: OpenApiResponse(description="Unknown or not-yet-sent token"),
            410: OpenApiResponse(description="Public link revoked or expired"),
        },
        tags=["Portal"],
    )
    def get(self, request, token):
        quote, gate_response = self._gate_or_response(request, token)
        if gate_response is not None:
            return gate_response

        wants_pdf = request.GET.get("export") == "pdf" or "application/pdf" in request.META.get("HTTP_ACCEPT", "")
        wants_html = "text/html" in request.META.get("HTTP_ACCEPT", "")
        if wants_html and not wants_pdf:
            # ДК-1: ссылка из прежних писем ведёт в Кабинет. Срок и отзыв ссылки уже проверены выше.
            from django.http import HttpResponseRedirect
            from portal.services.doc_links import legacy_redirect_url

            return HttpResponseRedirect(legacy_redirect_url(quote))
        return self._stream_pdf(request, quote)

    def _stream_pdf(self, request, quote):
        if not quote.pdf_file:
            from crm.tasks import render_document_pdf

            render_document_pdf.delay("quote", quote.pk)
            return self._pdf_generating_response(request)
        return stream_file_field(quote.pdf_file)

    @staticmethod
    def _pdf_generating_response(request):
        from django.shortcuts import render

        retry_after = PUBLIC_PDF_RETRY_AFTER_SECONDS
        wants_html = "text/html" in request.META.get("HTTP_ACCEPT", "")
        if wants_html:
            try:
                attempt = max(0, int(request.GET.get("r", 0)))
            except (TypeError, ValueError):
                attempt = 0
            response = render(
                request,
                "public/quote_generating.html",
                {
                    "retry_after": retry_after,
                    "auto_retry": attempt < PUBLIC_PDF_MAX_AUTO_RETRIES,
                    "next_query": f"?export=pdf&r={attempt + 1}",
                },
                status=status.HTTP_202_ACCEPTED,
            )
        else:
            response = Response({"detail": "GENERATING", "retry_after": retry_after}, status=status.HTTP_202_ACCEPTED)
        response["Retry-After"] = str(retry_after)
        return response


class PublicQuoteViewedView(_PublicQuoteBase):
    """Browser beacon marking genuine open of the quote."""

    throttle_scope = "public_quote_view"

    @extend_schema(
        summary="Mark public КП as viewed (beacon)",
        tags=["Portal"],
        request=None,
        responses={204: None, **_LINK_ERRORS},
    )
    def post(self, request, token):
        # The page that sent this beacon is gone: answered as before, nothing is recorded. «Просмотрено» is set only by
        # opening the Cabinet document (`/d/`).
        _quote, gate_response = self._gate_or_response(request, token)
        if gate_response is not None:
            return gate_response
        return Response(status=status.HTTP_204_NO_CONTENT)


class _DecisionInCabinetBase(_PublicQuoteBase):
    """A former decision endpoint: changes nothing and names the Cabinet page of the quote (ADR-0030)."""

    def _decide_in_cabinet(self, request, token):
        quote, gate_response = self._gate_or_response(request, token)
        if gate_response is not None:
            return gate_response
        from portal.services.doc_links import legacy_redirect_url

        return Response(
            {"detail": "QUOTE_DECISION_IN_CABINET", "cabinet_url": legacy_redirect_url(quote)},
            status=status.HTTP_410_GONE,
        )


class PublicQuoteRequestCodeView(_DecisionInCabinetBase):
    """Former e-mail code request of the public quote page."""

    throttle_scope = "public_quote_code"

    @extend_schema(
        summary="Request КП acceptance code (moved to the Cabinet)",
        tags=["Portal"],
        request=None,
        responses={
            200: inline_serializer("PublicCodeSent", fields={"detail": drf_serializers.CharField()}),
            **_DECIDE_ELSEWHERE,
        },
    )
    def post(self, request, token):
        return self._decide_in_cabinet(request, token)


class PublicQuoteAcceptView(_DecisionInCabinetBase):
    """Former acceptance from the public quote page."""

    throttle_scope = "public_quote_accept"

    @extend_schema(
        summary="Accept КП with email code (moved to the Cabinet)",
        tags=["Portal"],
        request=inline_serializer("PublicQuoteAcceptRequest", fields={"code": drf_serializers.CharField()}),
        responses={
            200: inline_serializer(
                "PublicQuoteAccepted",
                fields={"detail": drf_serializers.CharField(), "contract_number": drf_serializers.CharField()},
            ),
            400: OpenApiResponse(description="Wrong or expired code (error code from verify_code_and_accept)"),
            **_DECIDE_ELSEWHERE,
        },
    )
    def post(self, request, token):
        return self._decide_in_cabinet(request, token)


class PublicQuoteRejectView(_DecisionInCabinetBase):
    """Former rejection from the public quote page."""

    throttle_scope = "public_quote_accept"

    @extend_schema(
        summary="Reject КП with reason (moved to the Cabinet)",
        tags=["Portal"],
        request=inline_serializer("PublicQuoteRejectRequest", fields={"reason": drf_serializers.CharField()}),
        responses={
            200: inline_serializer("PublicQuoteRejected", fields={"detail": drf_serializers.CharField()}),
            400: OpenApiResponse(description="Reason missing or quote not rejectable (error code)"),
            **_DECIDE_ELSEWHERE,
        },
    )
    def post(self, request, token):
        return self._decide_in_cabinet(request, token)


class PublicDocumentView(APIView):
    """Public content-negotiated view for an ISSUED generated document: HTML page or PDF."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "public_document"

    @extend_schema(
        summary="Public generated-document page (HTML) or PDF by token",
        responses={
            200: OpenApiResponse(description="Document page (browser HTML) or PDF (?export=pdf)"),
            202: OpenApiResponse(description="PDF still rendering off-thread — retry after Retry-After seconds"),
            404: OpenApiResponse(description="Unknown token or not an issued document"),
            410: OpenApiResponse(description="Public link revoked or expired"),
        },
        tags=["Portal"],
    )
    def get(self, request, token):
        from crm.services.generated_documents import public_document_gate

        document = _resolve_document(token)
        code = public_document_gate(document)
        if code == "NOT_FOUND":
            return link_response(request, code, status.HTTP_404_NOT_FOUND)
        if code is not None:
            return link_response(request, code, status.HTTP_410_GONE)

        wants_pdf = request.GET.get("export") == "pdf" or "application/pdf" in request.META.get("HTTP_ACCEPT", "")
        wants_html = "text/html" in request.META.get("HTTP_ACCEPT", "")
        if wants_html and not wants_pdf:
            return self._render_page(request, document)
        return self._stream_pdf(request, document)

    def _render_page(self, request, document):
        from django.shortcuts import render

        from crm.services.documents import document_brand_context
        from crm.services.generated_documents import _brand_context_from_snapshot

        brand = (
            _brand_context_from_snapshot(document.brand_snapshot)
            if document.brand_snapshot
            else document_brand_context(document.company)
        )
        context = {
            "document": document,
            "company": document.company,
            "download_url": "?export=pdf",
            **brand,
        }
        return render(request, "public/document_view.html", context)

    def _stream_pdf(self, request, document):
        from crm.services.documents import generated_is_draft, pdf_is_stale

        file = document.pdf_file
        if not file or pdf_is_stale("generated", document.pk, file, generated_is_draft(document)):
            from crm.tasks import render_document_pdf

            render_document_pdf.delay("generated", document.id)
            return self._pdf_generating_response(request)
        return stream_file_field(document.pdf_file)

    @staticmethod
    def _pdf_generating_response(request):
        from django.shortcuts import render

        retry_after = PUBLIC_PDF_RETRY_AFTER_SECONDS
        wants_html = "text/html" in request.META.get("HTTP_ACCEPT", "")
        if wants_html:
            try:
                attempt = max(0, int(request.GET.get("r", 0)))
            except (TypeError, ValueError):
                attempt = 0
            response = render(
                request,
                "public/quote_generating.html",
                {
                    "retry_after": retry_after,
                    "auto_retry": attempt < PUBLIC_PDF_MAX_AUTO_RETRIES,
                    "next_query": f"?export=pdf&r={attempt + 1}",
                },
                status=status.HTTP_202_ACCEPTED,
            )
        else:
            response = Response({"detail": "GENERATING", "retry_after": retry_after}, status=status.HTTP_202_ACCEPTED)
        response["Retry-After"] = str(retry_after)
        return response

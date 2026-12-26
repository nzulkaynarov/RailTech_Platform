"""Публичный маршрут скачивания по подписанной ссылке CRM (FIX-32, `GET /api/v1/public/doc-links/{token}/`).

Без входа: право даёт сам токен, выданный `GET /api/integration/v1/documents/{id}/link` (`services/documents_link.py`).
Токен несёт вид и id документа, вьюха голый id не принимает — перебирать нечего. Подпись, срок (10 минут) и видимость
документа проверяются на каждом открытии. Неверная подпись, чужой, скрытый и несуществующий документ — одинаковый 404;
верный токен с вышедшим сроком — 410. Файл — поток; PDF ещё не отрисован — 202 + `Retry-After`, как в портале.
Каждая выдача файла — запись журнала ERP (`document.link_downloaded`). Лимит частоты — общий с публичными ссылками.
"""

from math import ceil

from drf_spectacular.utils import OpenApiResponse, extend_schema
from portal.client_ip import client_ip
from portal.public_views import PUBLIC_PDF_MAX_AUTO_RETRIES
from portal.services import documents as portal_documents
from portal.services.link_pages import link_response, wants_page
from rest_framework import status
from rest_framework.exceptions import Throttled
from rest_framework.permissions import AllowAny
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from .services import documents_link


def _pending_page(request, retry_after: int):
    """202: the page reloads itself a few times (`?r=N`), then leaves it to the person, as the public quote page does."""
    try:
        attempt = max(0, int(request.GET.get("r", 0)))
    except (TypeError, ValueError):
        attempt = 0
    if attempt < PUBLIC_PDF_MAX_AUTO_RETRIES:
        return link_response(
            request,
            "DOCUMENT_PENDING",
            status.HTTP_202_ACCEPTED,
            refresh=retry_after,
            refresh_url=f"?r={attempt + 1}",
        )
    return link_response(request, "DOCUMENT_STILL_PENDING", status.HTTP_202_ACCEPTED, reload_url="?")


class PublicDocumentLinkView(APIView):
    """GET по подписанному токену: файл документа потоком."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "public_document"

    def handle_exception(self, exc):
        """A browser over the rate limit gets a page too: the pending page reloads itself against the same limit."""
        if not (isinstance(exc, Throttled) and wants_page(self.request)):
            return super().handle_exception(exc)
        page = link_response(self.request, "RATE_LIMITED", status.HTTP_429_TOO_MANY_REQUESTS, reload_url="?")
        if exc.wait:
            page["Retry-After"] = str(ceil(exc.wait))
        return page

    @extend_schema(
        summary="Файл документа по подписанной ссылке CRM (FIX-32)",
        responses={
            200: OpenApiResponse(description="Файл документа"),
            202: OpenApiResponse(description="PDF ещё рисуется — повторить через Retry-After секунд"),
            404: OpenApiResponse(description="Подпись не сошлась или документ недоступен"),
            410: OpenApiResponse(description="Срок ссылки (10 минут) вышел"),
        },
        tags=["Portal"],
    )
    def get(self, request, token):
        try:
            link = documents_link.resolve_link_token(token)
        except documents_link.LinkExpired:
            return link_response(request, "DOCUMENT_LINK_EXPIRED", status.HTTP_410_GONE)
        except documents_link.LinkNotFound:
            return link_response(request, "NOT_FOUND")

        document = link.document
        response = portal_documents.ready_file_response(document)
        if response is None and not portal_documents.renders_on_demand(document):
            return link_response(request, "NOT_FOUND")
        if response is None:
            portal_documents.enqueue_render(document)
            retry_after = portal_documents.RETRY_AFTER_SECONDS
            pending = _pending_page(request, retry_after)
            pending["Retry-After"] = str(retry_after)
            return pending

        documents_link.record_download(link, ip=client_ip(request))
        response["Cache-Control"] = "private, no-store"  # ссылка с секретом: прокси и браузер файл не хранят
        return response

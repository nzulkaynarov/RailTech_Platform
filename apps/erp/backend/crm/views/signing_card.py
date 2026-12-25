"""CONTRACT-SIGN-1: what a visa holder or a signer is deciding on: the document and the client, not just a number."""

from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers as drf_serializers
from rest_framework.decorators import action
from rest_framework.response import Response

SIGNING_CARD = inline_serializer(
    name="SigningCard",
    fields={
        "number": drf_serializers.CharField(),
        "client_name": drf_serializers.CharField(),
        "deal_number": drf_serializers.CharField(allow_null=True),
    },
)


class SigningCardMixin:
    """`GET …/{id}/signing-card/` of a commercial document; visibility is the viewset's own (`get_object`)."""

    @extend_schema(
        summary="Client and number of a document for the visa and signature window",
        responses=SIGNING_CARD,
        tags=["CRM"],
    )
    @action(detail=True, methods=["get"], url_path="signing-card")
    def signing_card(self, request, pk=None):
        document = self.get_object()
        deal = document.deal
        company = deal.company
        return Response(
            {
                "number": document.number or str(document.pk),
                "client_name": company.name if company else "",
                "deal_number": deal.number or None,
            }
        )

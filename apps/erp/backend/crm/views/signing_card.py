"""CONTRACT-SIGN-1: what a visa holder or a signer is deciding on: the document and the client, not just a number."""

from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers as drf_serializers
from rest_framework.decorators import action
from rest_framework.response import Response

from crm.serializers.client_receives import ClientReceivesSerializer

SIGNING_CARD = inline_serializer(
    name="SigningCard",
    fields={
        "number": drf_serializers.CharField(),
        "client_name": drf_serializers.CharField(),
        "deal_number": drf_serializers.CharField(allow_null=True),
        "client_receives": ClientReceivesSerializer(
            allow_null=True, help_text="OUT-A2: что уйдёт клиенту с нашей подписью; `null` — ничего"
        ),
    },
)


class SigningCardMixin:
    """`GET …/{id}/signing-card/` of a commercial document; visibility is the viewset's own (`get_object`)."""

    def signing_receives(self, document):
        """What the client gets the moment our signature lands; only the contract has such a mark."""
        return None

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
                "client_receives": self.signing_receives(document),
            }
        )

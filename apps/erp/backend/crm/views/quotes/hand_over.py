"""«Передано клиенту вне системы» (КЛИЕНТ-ЗА-1) — действие `QuoteViewSet`; поля, гейты и запись — `crm.services.quotes.hand_over`."""

from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import serializers as drf_serializers
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from crm.models import Quote
from crm.serializers import QuoteSerializer
from crm.services.quotes.hand_over import HOW, NOTE_MAX, TO_MAX


class HandOverInSerializer(drf_serializers.Serializer):
    how = drf_serializers.ChoiceField(
        choices=list(HOW),
        help_text="Как передали: лично, на бумаге, мессенджер, другое",
    )
    to_name = drf_serializers.CharField(max_length=TO_MAX, help_text="Кому: контакт клиента или имя")
    occurred_on = drf_serializers.DateField(required=False, help_text="Когда; по умолчанию сегодня, не позже сегодня")
    note = drf_serializers.CharField(max_length=NOTE_MAX, required=False, allow_blank=True)
    file = drf_serializers.FileField(required=False, help_text="Скан или фото (до 20 МБ)")


class QuoteHandOverMixin:
    """`POST /crm/quotes/{id}/hand-over/` для `QuoteViewSet`."""

    @extend_schema(
        summary="Передано клиенту вне системы (лично, на бумаге, в мессенджере)",
        description=(
            "Менеджер сам передал одобренное КП клиенту. Канал не нужен: КП отправляется как обычно (гейты цены и "
            "курса, заморозка, номер, срок, публичная ссылка, стадия заявки), но письмо и сообщение бота не "
            "создаются. Записываются способ, кому, дата и необязательный файл; в журнале «Передано клиенту». "
            "Только КП «Готово к отправке»; право — как у «Отправить клиенту» (`quote.send`)."
        ),
        request={"multipart/form-data": HandOverInSerializer},
        responses={
            200: QuoteSerializer,
            400: OpenApiResponse(
                description=(
                    "HOW_INVALID / RECIPIENT_NAME_REQUIRED / OCCURRED_ON_INVALID / OCCURRED_ON_IN_FUTURE / "
                    "NOTE_TOO_LONG / FILE_INVALID / INVALID_STATUS / гейты отправки (QUOTE_BELOW_COST, "
                    "FX_RATE_MISSING, QUOTE_HAS_UNPRICED_LINES, BELOW_FLOOR_JUSTIFICATION_REQUIRED…)"
                )
            ),
            403: OpenApiResponse(description="ROLE_NOT_PERMITTED"),
            404: OpenApiResponse(description="QUOTE_NOT_FOUND"),
        },
        tags=["CRM"],
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="hand-over",
        permission_classes=[IsAuthenticated],
        parser_classes=[MultiPartParser, FormParser, JSONParser],
    )
    def hand_over(self, request, pk=None):
        from crm.services.quotes import can_send_quote_to_client
        from crm.services.quotes.access import quote_senders
        from crm.services.quotes.hand_over import HandOverInput, hand_over_to_client
        from crm.views.quotes.approval import refuse_quote_action

        quote = Quote.objects.select_related("status", "prepared_by", "deal").filter(pk=pk).first()
        if quote is None:
            return Response({"detail": "QUOTE_NOT_FOUND"}, status=status.HTTP_404_NOT_FOUND)
        if not can_send_quote_to_client(request.user, quote):
            return refuse_quote_action(request.user, lambda: quote_senders(quote))

        def text(name: str) -> str:
            value = request.data.get(name)
            return value if isinstance(value, str) else ""

        done, error = hand_over_to_client(
            quote.pk,
            request.user,
            HandOverInput(
                how=text("how"),
                to_name=text("to_name"),
                occurred_on=text("occurred_on"),
                note=text("note"),
                file=request.FILES.get("file"),
            ),
        )
        if error:
            return Response(
                {"detail": error},
                status=status.HTTP_404_NOT_FOUND if error == "QUOTE_NOT_FOUND" else 400,
            )
        return Response(self.get_serializer(self.get_queryset().get(pk=done.pk)).data)

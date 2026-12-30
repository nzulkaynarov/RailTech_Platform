"""«Клиент получит: …» — описание действия для экрана (OUT-A2, `portal.services.auto_messages`)."""

from drf_spectacular.utils import extend_schema_serializer
from rest_framework import serializers


class ClientReceivesPersonSerializer(serializers.Serializer):
    name = serializers.CharField(help_text="Имя получателя (нет — адрес).")
    address = serializers.CharField(allow_blank=True, help_text="Адрес письма; пусто — только Кабинет или бот.")
    channels = serializers.ListField(
        child=serializers.CharField(),
        help_text="Каналы, которыми получатель узнает: `email` — письмо, `telegram` — бот, `cabinet` — колокольчик Кабинета.",
    )


class ClientReceivesSerializer(serializers.Serializer):
    code = serializers.CharField(
        help_text="Код вида сообщения в реестре автосообщений (`portal.services.auto_messages`)."
    )
    title = serializers.CharField(help_text="Заголовок письма или уведомления — ровно тот, что увидит клиент.")
    attachment_pdf = serializers.BooleanField(help_text="К письму приложен PDF документа.")
    recipients = ClientReceivesPersonSerializer(many=True)
    reaches_nobody = serializers.BooleanField(help_text="Получателей нет: после действия клиенту ничего не уйдёт.")


@extend_schema_serializer(deprecate_fields=["remark_sign"])
class ProjectClientReceivesSerializer(serializers.Serializer):
    """Ключ — действие экрана; `null` — у действия сообщения контрагенту нет или самого действия сейчас нет."""

    send_contract = ClientReceivesSerializer(allow_null=True)
    sign_contract = ClientReceivesSerializer(allow_null=True)
    decline_renewal = ClientReceivesSerializer(allow_null=True)
    renew_by_agreement = ClientReceivesSerializer(allow_null=True)
    remark_accept = ClientReceivesSerializer(allow_null=True)
    remark_vote = ClientReceivesSerializer(allow_null=True)
    remark_answer = ClientReceivesSerializer(allow_null=True)
    issue_act = ClientReceivesSerializer(allow_null=True)
    mark_in_transit = ClientReceivesSerializer(allow_null=True, help_text="Отметка «В пути».")
    mark_delivery = ClientReceivesSerializer(allow_null=True, help_text="Отметка «Доставлено».")
    change_delivery_term = ClientReceivesSerializer(allow_null=True)
    client_agreed = ClientReceivesSerializer(
        allow_null=True, help_text="«Клиент согласен», когда наша подпись уже стоит: отметка «ждёт вашей подписи»."
    )
    remark_sign = ClientReceivesSerializer(
        allow_null=True,
        help_text="Устарело (SIGN-ORDER-2): принятие редакции клиента снимает нашу подпись, всегда `null`.",
    )
    request_signing = ClientReceivesSerializer(
        allow_null=True, help_text="«На подпись»: отметка «ждёт вашей подписи» появится после нашей подписи."
    )
    record_original = ClientReceivesSerializer(
        allow_null=True, help_text="«Внести подписанный оригинал»: отметка «договор подписан»."
    )

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from . import done
from .emails import PROTECTED_MAIL_TEMPLATES
from .models import EmailTemplate, Notification


class NotificationHandlerSerializer(serializers.Serializer):
    name = serializers.CharField()
    assign = serializers.BooleanField(help_text="Права не держит никто: этот человек может его назначить")


class NotificationSerializer(serializers.ModelSerializer):
    type_code = serializers.CharField(source="type.code", read_only=True)
    type_name = serializers.CharField(source="type.name", read_only=True)
    is_test = serializers.SerializerMethodField(help_text="ТЕСТ-2: уведомление по сделке тестовой компании")
    open_work = serializers.SerializerMethodField(
        help_text="CLAIM-LATE-2: `true` — ждёт получателя, пока причина не снята, на любом шаге проекта; `false` — ему "
        "к сведению, сделать это он не может; `null` — своего правила «сделано» у события нет или строка уже прочитана"
    )
    handled_by = serializers.SerializerMethodField(help_text="CLAIM-LATE-2: кто сделает, когда получатель не может")

    class Meta:
        model = Notification
        fields = [
            "id",
            "user",
            "type",
            "type_code",
            "type_name",
            "title",
            "message",
            # L1: машинная пара для локализации на клиенте; title/message — RU-fallback.
            "event_code",
            "event_params",
            "link",
            "deal",
            "is_read",
            "created_at",
            "is_test",
            "open_work",
            "handled_by",
        ]
        read_only_fields = ["id", "created_at", "event_code", "event_params"]

    def get_is_test(self, obj) -> bool:
        return bool(obj.deal_id and obj.deal.company_id and obj.deal.company.is_test)

    def _claims(self) -> done.ClaimAnswer:
        if "claims" not in self.context:
            self.context["claims"] = done.ClaimAnswer()
        return self.context["claims"]

    def get_open_work(self, obj) -> bool | None:
        return done.open_work(obj, self._claims())

    @extend_schema_field(NotificationHandlerSerializer(many=True))
    def get_handled_by(self, obj) -> list:
        return done.handled_by(obj, self._claims())


class EmailTemplateSerializer(serializers.ModelSerializer):
    """DB-editable email template — Platform-Operator admin CRUD."""

    updated_by_email = serializers.CharField(source="updated_by.email", read_only=True)
    protected = serializers.SerializerMethodField(
        help_text="A letter with a sign-in link or code: the stored text is not used and cannot be activated"
    )

    class Meta:
        model = EmailTemplate
        fields = [
            "id",
            "key",
            # L2: язык оверрайда; пусто = применяется ко всем языкам.
            "language",
            "subject",
            "html_body",
            "text_body",
            "available_variables",
            "is_active",
            "updated_by",
            "updated_by_email",
            "updated_at",
            "protected",
        ]
        read_only_fields = ["id", "updated_by", "updated_by_email", "updated_at"]

    def get_protected(self, obj) -> bool:
        return obj.key in PROTECTED_MAIL_TEMPLATES


class EmailTemplatePreviewSerializer(serializers.Serializer):
    """Optional override context for preview/test-send. Empty = use SAMPLE context."""

    context = serializers.DictField(required=False)


class EmailTemplateTestSendSerializer(EmailTemplatePreviewSerializer):
    """Input for the test-send action: a single recipient email."""

    to_email = serializers.EmailField()


class EmailTemplatePreviewResultSerializer(serializers.Serializer):
    """Ответ предпросмотра: тема и тела письма, как их соберёт настоящий конвейер, и контекст, на котором собрано."""

    key = serializers.CharField()
    subject = serializers.CharField()
    text_body = serializers.CharField()
    html_body = serializers.CharField()
    context_used = serializers.DictField(help_text="Контекст рендера: образцовый или присланный `context`")


class EmailTemplateTestSendResultSerializer(serializers.Serializer):
    status = serializers.CharField(help_text="Статус записи EmailLog или UNKNOWN")
    email_log_id = serializers.IntegerField(allow_null=True)
    to_email = serializers.EmailField()


class _RenderFailureDetailsSerializer(serializers.Serializer):
    reason = serializers.ChoiceField(choices=["template_does_not_exist", "template_syntax_error"])
    message = serializers.CharField(help_text="Текст ошибки Django (до 300 символов)")


class EmailTemplateRenderErrorSerializer(serializers.Serializer):
    """Отказ предпросмотра: шаблон не собирается (D2-0)."""

    detail = serializers.CharField(help_text="EMAIL_TEMPLATE_RENDER_FAILED")
    details = _RenderFailureDetailsSerializer()

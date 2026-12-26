from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view, inline_serializer
from parties import test_companies
from rest_framework import permissions
from rest_framework import serializers as drf_serializers
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import APIException
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from core.audit import AuditedWriteMixin
from core.permissions import HasRolePermission, RoleGatedViewMixin

from . import done, mail_failure, services, services_email_templates
from .emails import PROTECTED_MAIL_TEMPLATES
from .models import EmailTemplate, Notification
from .serializers import (
    EmailTemplatePreviewResultSerializer,
    EmailTemplatePreviewSerializer,
    EmailTemplateRenderErrorSerializer,
    EmailTemplateSerializer,
    EmailTemplateTestSendResultSerializer,
    EmailTemplateTestSendSerializer,
    NotificationSerializer,
)


class EmailTemplateTestSendThrottle(UserRateThrottle):
    """Лимит тестовых писем на сотрудника (FIX-42, F-10): адрес получателя любой, письмо уходит по настоящему
    каналу — без лимита это ретранслятор спама с домена компании. Ставка — `email_test_send` в настройках."""

    scope = "email_test_send"


@extend_schema_view(
    list=extend_schema(
        summary="List notifications",
        description="Returns all notifications for the current user.",
        tags=["Notifications"],
    ),
    retrieve=extend_schema(
        summary="Get notification",
        description="Returns a single notification by ID.",
        tags=["Notifications"],
    ),
)
class NotificationViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Read-only notifications for the current user.

    Includes actions to mark individual or all notifications as read.
    """

    serializer_class = NotificationSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Notification.objects.none()
        user = self.request.user
        if self.action == "list":
            mail_failure.reconcile(user)  # КОЛОКОЛ-2: «не доставлено» уходит, когда причина снята
            done.reconcile(user)  # КОЛОКОЛ-3: счёт выставлен, расчёт готов, заказ принят, претензия закрыта
        queryset = self._audience(user)
        # ТЕСТ-2: уведомления по сделкам тестовых компаний — только при «Показывать тестовые» (`?test=all` от BFF)
        queryset = queryset.select_related("user", "deal__stage", "deal__company")
        return test_companies.hide(queryset, "deal__company")

    def _audience(self, user):
        from django.db.models import Q

        # Аудитория видимости: PLATFORM_ADMIN-канал — только для Platform Admin; USER-канал — для
        # адресата. Админ НЕ видит чужие клиентские уведомления; USER НЕ видит platform-алёрты.
        # Админ CRM заведён в ERP как суперпользователь и сам получает адресованные ему
        # уведомления (назначение, платёжка, визы): их он тоже видит, а не только системные алёрты.
        if user.is_superuser:
            return Notification.objects.select_related("type").filter(
                (Q(audience=Notification.AUDIENCE_PLATFORM_ADMIN) & (Q(user=user) | Q(user__isnull=True)))
                | (Q(audience=Notification.AUDIENCE_USER) & Q(user=user))
            )
        return Notification.objects.select_related("type").filter(
            Q(audience=Notification.AUDIENCE_USER) & (Q(user=user) | Q(user__isnull=True))
        )

    @extend_schema(
        summary="Mark notification as read",
        description="Mark a single notification as read by its ID.",
        responses={
            200: inline_serializer("NotificationMarkedRead", fields={"status": drf_serializers.CharField()}),
            404: OpenApiResponse(description="Not found (or another user's notification)"),
        },
        tags=["Notifications"],
    )
    @action(detail=True, methods=["patch"])
    def mark_read(self, request, pk=None):
        notification = self.get_object()
        services.mark_notifications_read(Notification.objects.filter(pk=notification.pk))
        return Response({"status": "notification marked as read"})

    @extend_schema(
        summary="Mark all notifications as read",
        description="Mark all of the current user's notifications as read.",
        responses={
            200: inline_serializer(
                "NotificationsMarkedRead",
                fields={"status": drf_serializers.CharField(), "count": drf_serializers.IntegerField()},
            )
        },
        tags=["Notifications"],
    )
    @action(detail=False, methods=["patch"])
    def mark_all_read(self, request):
        count = services.mark_notifications_read(self.get_queryset())
        return Response(
            {
                "status": "all notifications marked as read",
                "count": count,
            }
        )


class HasEmailTemplatePermission(permissions.BasePermission):
    """Доступ к шаблонам писем (чтение и запись): суперпользователь или сотрудник с settings.edit."""

    message = "SETTINGS_EDIT_REQUIRED"

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated):
            return False
        if user.is_superuser:
            return True
        from accounts.services.permissions import is_seller, staff_has_permission

        return is_seller(user) and staff_has_permission(user, "settings.edit")


class ProtectedLetter(APIException):
    status_code = 400
    default_detail = {
        "detail": "EMAIL_TEMPLATE_PROTECTED",
        "message": "Системное письмо со ссылкой входа — текст не меняется",
    }


def _refuse_protected_letter(serializer) -> None:
    """SEC-ERP-1: no stored text for a protected letter; an old row may only stay (or be switched) off."""
    instance, data = serializer.instance, serializer.validated_data
    key = data.get("key", instance.key if instance else "")
    if key not in PROTECTED_MAIL_TEMPLATES:
        return
    stays_off = instance is not None and instance.key == key and not data.get("is_active", instance.is_active)
    if not stays_off:
        raise ProtectedLetter()


@extend_schema_view(
    list=extend_schema(summary="List email templates", tags=["Admin"]),
    retrieve=extend_schema(summary="Get email template", tags=["Admin"]),
    create=extend_schema(summary="Create email template", tags=["Admin"]),
    update=extend_schema(summary="Update email template", tags=["Admin"]),
    partial_update=extend_schema(summary="Patch email template", tags=["Admin"]),
    destroy=extend_schema(summary="Delete email template", tags=["Admin"]),
)
class EmailTemplateViewSet(RoleGatedViewMixin, AuditedWriteMixin, viewsets.ModelViewSet):
    """Platform-Operator CRUD for DB-editable email templates.

    An active row here overrides the file template of the same key when
    `notifications.emails.send_templated_email` renders. Thin wrapper — preview
    and test-send delegate to `services_email_templates`.
    """

    required_permissions = {
        "list": "settings.edit",
        "retrieve": "settings.edit",
        "create": "settings.edit",
        "update": "settings.edit",
        "partial_update": "settings.edit",
        "destroy": "settings.edit",
        "preview": "settings.edit",
        "test_send": "settings.edit",
    }

    queryset = EmailTemplate.objects.all()
    serializer_class = EmailTemplateSerializer
    permission_classes = [permissions.IsAuthenticated, HasRolePermission, HasEmailTemplatePermission]

    #: Активная строка НЕМЕДЛЕННО подменяет файловый шаблон для ВСЕХ получателей платформы:
    #: текст, который увидит каждый арендатор в письме о счёте или об акте. Поле `updated_by`
    #: отвечает «кто последний», но не «что было раньше» и в «Журнал доступа» не попадает.
    audit_event_prefix = "email_template"

    def audit_action(self, instance, event: str) -> str:
        return f"Шаблон письма {event}: {instance.key}"

    def audit_snapshot(self, instance):
        return {
            "key": instance.key,
            "subject": instance.subject,
            "is_active": instance.is_active,
            "language": instance.language,
        }

    def audit_event_params(self, instance) -> dict:
        return {"key": instance.key}

    def perform_create(self, serializer):
        _refuse_protected_letter(serializer)
        serializer.save(updated_by=self.request.user)
        self._write_audit(serializer.instance, "created", after=self.audit_snapshot(serializer.instance))

    def perform_update(self, serializer):
        _refuse_protected_letter(serializer)
        before = self.audit_snapshot(serializer.instance)
        serializer.save(updated_by=self.request.user)
        self._write_audit(serializer.instance, "updated", before=before, after=self.audit_snapshot(serializer.instance))

    @extend_schema(
        summary="Preview email template",
        description="Render the template's subject/html/text against a SAMPLE context (or a "
        "provided override context). Does NOT send. Reflects DB override vs file fallback.",
        request=EmailTemplatePreviewSerializer,
        responses={
            200: EmailTemplatePreviewResultSerializer,
            400: OpenApiResponse(
                response=EmailTemplateRenderErrorSerializer,
                description="EMAIL_TEMPLATE_RENDER_FAILED: `details.reason` is template_does_not_exist "
                "(include/extends of a missing file) or template_syntax_error; or serializer field errors",
            ),
        },
        tags=["Admin"],
    )
    @action(detail=True, methods=["post"])
    def preview(self, request, pk=None):
        template = self.get_object()
        serializer = EmailTemplatePreviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        override_context = serializer.validated_data.get("context")
        try:
            result = services_email_templates.preview_template(
                template.key, context=override_context, template=template
            )
        except services_email_templates.EmailTemplateNotFound:
            # Защита: строка просматриваемого шаблона есть всегда (`get_object`), поэтому через API недостижимо.
            return Response({"detail": "EMAIL_TEMPLATE_NOT_FOUND"}, status=404)
        except services_email_templates.EmailTemplateRenderFailed as exc:
            return Response(
                {"detail": "EMAIL_TEMPLATE_RENDER_FAILED", "details": {"reason": exc.reason, "message": exc.message}},
                status=400,
            )
        return Response(result)

    @extend_schema(
        summary="Send a test email",
        description="Render the template and send it to the provided email via the real pipeline. "
        "Writes an EmailLog. Use to verify copy and transport before going live.",
        request=EmailTemplateTestSendSerializer,
        responses={
            200: EmailTemplateTestSendResultSerializer,
            429: OpenApiResponse(description="Rate limit of test emails per user exceeded"),
        },
        tags=["Admin"],
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="test-send",
        throttle_classes=[UserRateThrottle, EmailTemplateTestSendThrottle],
    )
    def test_send(self, request, pk=None):
        template = self.get_object()
        serializer = EmailTemplateTestSendSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        log = services_email_templates.test_send_template(
            template.key,
            serializer.validated_data["to_email"],
            user=request.user,
            context=serializer.validated_data.get("context"),
        )
        return Response(
            {
                "status": log.status if log else "UNKNOWN",
                "email_log_id": log.id if log else None,
                "to_email": serializer.validated_data["to_email"],
            }
        )

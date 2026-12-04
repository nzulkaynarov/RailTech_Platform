from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "accounts"

    def ready(self):
        # Connect signals so that post-M2M-edit consistency rules fire.
        # Чтение по областям (ACCESS-0): одна точка для всех вьюх DRF, чтобы новая вьюха не осталась без решения.
        from rest_framework.views import APIView

        from core.permissions import enforce_read_gate

        from . import signals  # noqa: F401

        original = APIView.check_permissions
        if not getattr(original, "_read_gate", False):

            def check_permissions(self, request):
                original(self, request)
                enforce_read_gate(self, request)

            check_permissions._read_gate = True
            APIView.check_permissions = check_permissions

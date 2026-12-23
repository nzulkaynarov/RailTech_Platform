from django.apps import AppConfig


class CrmConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "crm"

    def ready(self):
        from django.db.models.signals import post_migrate

        import crm.signals  # noqa: F401

        # Каждая выкладка применяет миграции: заодно отмечаются акты, отправленные прежней версией после отката.
        post_migrate.connect(_mark_delivered_acts, sender=self)


def _mark_delivered_acts(**kwargs) -> None:
    from django.db import connection

    from crm.services.act_sending import mark_delivered_acts

    # При откате миграций таблицы или колонки уже нет: отмечать нечего.
    with connection.cursor() as cursor:
        tables = connection.introspection.table_names(cursor)
        columns = (
            connection.introspection.get_table_description(cursor, "finance_act") if "finance_act" in tables else []
        )
    if any(column.name == "sent_to_client_at" for column in columns):
        mark_delivered_acts()

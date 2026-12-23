import logging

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
    from django.db import DatabaseError

    from crm.services.act_sending import mark_delivered_acts

    try:
        mark_delivered_acts()
    except DatabaseError:  # откат миграций: таблицы или колонки ещё нет
        logging.getLogger(__name__).warning("acts were not marked as sent", exc_info=True)

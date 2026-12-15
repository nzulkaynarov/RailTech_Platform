"""Статус КП «Отозвано нами» (QUOTE-WITHDRAW-REVISE): мы сами отозвали отправленное КП, клиент его не отклонял."""

from django.db import migrations


def add_status(apps, schema_editor):
    apps.get_model("sales", "QuoteStatus").objects.get_or_create(
        code="WITHDRAWN", defaults={"name": "Отозвано нами", "sort_order": 65}
    )


def remove_status(apps, schema_editor):
    """Откат: отозванные КП становятся «Отклонено» (иначе статус удалить нельзя — на него ссылаются КП)."""
    status = apps.get_model("sales", "QuoteStatus")
    withdrawn = status.objects.filter(code="WITHDRAWN").first()
    if withdrawn is None:
        return
    rejected = status.objects.filter(code="REJECTED").first()
    if rejected is not None:
        apps.get_model("sales", "Quote").objects.filter(status=withdrawn).update(status=rejected)
    withdrawn.delete()


class Migration(migrations.Migration):

    dependencies = [
        ("sales", "0036_close_reasons_for_lead_seed"),
    ]

    operations = [migrations.RunPython(add_status, remove_status)]

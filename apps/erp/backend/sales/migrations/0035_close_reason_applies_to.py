"""Причины закрытия: применимость (заявка / лид), колонки (DM-CLOSE-REASONS-1).

Список один, в ERP (REF-08, DIC-close_reason); CRM хранит код значения. Здесь — колонки «Для заявки» и «Для лида»,
значения «для лида» — в 0036.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("sales", "0034_client_remarks_on_behalf"),
    ]

    operations = [
        migrations.AddField(
            model_name="dealclosereason",
            name="applies_to_lead",
            field=models.BooleanField(default=False, verbose_name="Для лида"),
        ),
        migrations.AddField(
            model_name="dealclosereason",
            name="applies_to_request",
            field=models.BooleanField(default=True, verbose_name="Для заявки"),
        ),
    ]

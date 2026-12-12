"""Причины закрытия: применимость (заявка / лид), колонки (DM-CLOSE-REASONS-1).

Список один, в ERP (REF-08, DIC-close_reason); CRM хранит код значения. Здесь — колонки «Для заявки» и «Для лида»,
значения «для лида» — в 0036.
"""

from django.db import migrations, models

#: (code, ru, uz, en, sort_order) — только для лида; подписи ru совпадают с прежними строками настройки CRM
LEAD_REASONS = [
    ("PRICE", "Дорого", "Qimmat", "Too expensive", 110),
    ("COMPETITOR", "Выбрали конкурента", "Raqobatçini tanladi", "Chose a competitor", 120),
    ("NO_BUDGET", "Нет бюджета", "Byudjet yoq", "No budget", 130),
    ("NOT_RELEVANT", "Не актуально", "Dolzarb emas", "Not relevant", 140),
    ("NO_CONTACT", "Не вышли на связь", "Aloqaga çiqmadi", "Could not be reached", 150),
]


def seed(apps, schema_editor):
    model = apps.get_model("sales", "DealCloseReason")
    for code, ru, uz, en, order in LEAD_REASONS:
        model.objects.update_or_create(
            code=code,
            defaults={
                "name": ru,
                "name_uz": uz,
                "name_en": en,
                "sort_order": order,
                "applies_to_request": False,
                "applies_to_lead": True,
            },
        )
    model.objects.filter(code="OTHER").update(applies_to_lead=True)


def unseed(apps, schema_editor):
    """Откат: заявки со значением не затронуты (ссылка PROTECT) — такие причины остаются, но снова только для заявки."""
    model = apps.get_model("sales", "DealCloseReason")
    deal = apps.get_model("sales", "Deal")
    codes = [r[0] for r in LEAD_REASONS]
    used = set(deal.objects.filter(close_reason__code__in=codes).values_list("close_reason__code", flat=True))
    model.objects.filter(code__in=[c for c in codes if c not in used]).delete()
    model.objects.filter(code="OTHER").update(applies_to_lead=False)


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

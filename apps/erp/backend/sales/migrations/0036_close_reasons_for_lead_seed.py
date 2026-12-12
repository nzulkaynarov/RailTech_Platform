"""Причины закрытия: значения «для лида»: причины отказа лида из прежней настройки CRM (DM-CLOSE-REASONS-1).

Список один, в ERP (REF-08, DIC-close_reason); CRM хранит код значения. Пять прежних причин отказа лида добавлены
значениями «для лида» с подписями на трёх языках; «Другое» остаётся значением OTHER, теперь оно и для лида.
"""

from django.db import migrations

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
    # отложенные проверки внешних ключей — сейчас, иначе следующий ALTER (0035 назад) упрётся в «pending trigger events»
    schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")


class Migration(migrations.Migration):
    """Данные отдельно от колонок: в одной транзакции Postgres не даёт ALTER после вставок (отложенные FK)."""

    dependencies = [
        ("sales", "0035_close_reason_applies_to"),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]

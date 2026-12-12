"""Причины закрытия: значения «для лида» из прежней настройки CRM (DM-CLOSE-REASONS-1).

Список один, в ERP (REF-08, DIC-close_reason); CRM хранит код значения. Правила, чтобы не затирать правки:

* код уже есть — запись не трогаем, только `applies_to_lead=True` (подписи, порядок, применимость к заявке
  и активность — как были);
* кода нет, но есть действующее значение с той же русской подписью (без регистра и крайних пробелов) —
  второе не создаём, существующему ставим `applies_to_lead=True`;
* иначе создаём значение «для лида» с подписями ru/uz/en и порядком 51–55 (между «Клиент не отвечает» 50
  и «Другое» 60).

«Другое» (`OTHER`) становится значением и для лида. Откат удаляет только созданное этой миграцией (код из
списка, «для лида», не «для заявки», на значение никто не ссылается); у остальных снимает признак лида.
Повторный прогон ничего не меняет.
"""

from django.db import migrations

#: (code, ru, uz, en, sort_order); ru совпадают с прежними строками настройки CRM `deals.lost_reasons`
LEAD_REASONS = [
    ("PRICE", "Дорого", "Qimmat", "Too expensive", 51),
    ("COMPETITOR", "Выбрали конкурента", "Raqobatçini tanladi", "Chose a competitor", 52),
    ("NO_BUDGET", "Нет бюджета", "Byudjet yöq", "No budget", 53),
    ("NOT_RELEVANT", "Не актуально", "Dolzarb emas", "Not relevant", 54),
    ("NO_CONTACT", "Не вышли на связь", "Aloqaga çiqmadi", "Could not be reached", 55),
]


def _same_label(a: str, b: str) -> bool:
    return a.strip().casefold() == b.strip().casefold()


def _label_match(model, ru: str):
    return next((row for row in model.objects.filter(is_active=True) if _same_label(row.name, ru)), None)


def seed(apps, schema_editor):
    model = apps.get_model("sales", "DealCloseReason")
    for code, ru, uz, en, order in LEAD_REASONS:
        row = model.objects.filter(code=code).first() or _label_match(model, ru)
        if row is None:
            model.objects.create(
                code=code,
                name=ru,
                name_uz=uz,
                name_en=en,
                sort_order=order,
                applies_to_request=False,
                applies_to_lead=True,
            )
        elif not row.applies_to_lead:
            row.applies_to_lead = True
            row.save(update_fields=["applies_to_lead"])
    model.objects.filter(code="OTHER", applies_to_lead=False).update(applies_to_lead=True)


def unseed(apps, schema_editor):
    model = apps.get_model("sales", "DealCloseReason")
    deal = apps.get_model("sales", "Deal")
    for code, ru, uz, en, order in LEAD_REASONS:
        row = model.objects.filter(code=code).first() or _label_match(model, ru)
        if row is None:
            continue
        created_here = (
            row.code == code
            and row.applies_to_lead
            and not row.applies_to_request
            and not deal.objects.filter(close_reason=row).exists()
        )
        if created_here:
            row.delete()
        elif row.applies_to_lead:
            row.applies_to_lead = False
            row.save(update_fields=["applies_to_lead"])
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

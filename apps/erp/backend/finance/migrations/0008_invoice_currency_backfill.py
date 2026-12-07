"""Счёт без валюты (ручной счёт без КП создавался с `currency = NULL`) получает базовую валюту системы.

Доска «Счета и оплаты» требует валюту в каждой строке. Откат — пустой: какие строки были без валюты, после заполнения
не узнать, а валюта счёта с суммами в базовой валюте ничему не мешает.
"""

from django.db import migrations

BASE_CURRENCY = "UZS"  # `core.currency.BASE_CURRENCY` на момент миграции


def forwards(apps, schema_editor):
    Invoice = apps.get_model("finance", "Invoice")
    Currency = apps.get_model("core", "Currency")
    base = Currency.objects.filter(code=BASE_CURRENCY).first()
    if base is not None:
        Invoice.objects.filter(currency__isnull=True).update(currency=base)


class Migration(migrations.Migration):
    dependencies = [
        ("finance", "0007_invoice_item_product"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]

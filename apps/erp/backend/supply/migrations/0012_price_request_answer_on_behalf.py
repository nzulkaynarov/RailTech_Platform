# ПАРТНЁР-ЗА-1: ответ партнёра на запрос цены вносит сотрудник — строка ответа (наличие, аналог, «нет предложения»)
# и откуда пришёл ответ.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("supply", "0011_supplyorderline_name_by_staff"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="pricerequest",
            name="answered_on_behalf_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="pricerequest",
            name="answer_source",
            field=models.CharField(
                blank=True,
                choices=[("email", "Письмо"), ("phone", "Звонок"), ("messenger", "Мессенджер"), ("paper", "Бумага")],
                default="",
                max_length=10,
            ),
        ),
        migrations.AddField(
            model_name="pricerequest",
            name="answer_source_from",
            field=models.CharField(blank=True, default="", max_length=200),
        ),
        migrations.AddField(
            model_name="pricerequest",
            name="answer_source_date",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="pricerequestline",
            name="answer_availability",
            field=models.CharField(
                blank=True,
                choices=[("in_stock", "В наличии"), ("to_order", "Под заказ"), ("out", "Нет в наличии")],
                default="",
                max_length=10,
            ),
        ),
        migrations.AddField(
            model_name="pricerequestline",
            name="answer_analogue",
            field=models.CharField(blank=True, default="", max_length=300),
        ),
        migrations.AddField(
            model_name="pricerequestline",
            name="answer_no_offer",
            field=models.BooleanField(default=False),
        ),
    ]

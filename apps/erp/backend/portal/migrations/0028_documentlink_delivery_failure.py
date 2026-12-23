import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0014_staff_position"),
        ("portal", "0027_portalsession_guest"),
    ]

    operations = [
        migrations.AddField(
            model_name="documentlink",
            name="delivery_failed_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="Не доставлено"),
        ),
        migrations.AddField(
            model_name="documentlink",
            name="delivery_failure",
            field=models.CharField(
                blank=True,
                db_default="",
                default="",
                help_text="Код причины: отказ бота или почты (OUT-D)",
                max_length=40,
                verbose_name="Почему не доставлено",
            ),
        ),
        migrations.AddField(
            model_name="documentlink",
            name="email_log",
            field=models.ForeignKey(
                blank=True,
                help_text="Отказ почты отмечает ссылку своего письма; у прежних записей пусто (OUT-D)",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="core.emaillog",
                verbose_name="Письмо с этой ссылкой",
            ),
        ),
    ]

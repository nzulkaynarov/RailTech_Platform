from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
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
                default="",
                help_text="Код причины: отказ бота или почты (OUT-D)",
                max_length=40,
                verbose_name="Почему не доставлено",
            ),
        ),
    ]

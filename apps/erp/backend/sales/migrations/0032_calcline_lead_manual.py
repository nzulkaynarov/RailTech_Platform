from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("sales", "0031_partner_answer_pick_and_valid_until"),
    ]

    operations = [
        migrations.AddField(
            model_name="calcline",
            name="lead_manual",
            field=models.BooleanField(
                default=False,
                help_text="Срок вписали в строку руками — срок из ответа партнёра или другого предложения его не заменяет; пустой срок флаг снимает",
                verbose_name="Срок строки ввёл человек",
            ),
        ),
    ]

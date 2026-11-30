import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0012_bank_source"),
        ("supply", "0014_merge_partner_on_behalf_and_rfq_answer"),
    ]

    operations = [
        migrations.AddField(
            model_name="pricerequest",
            name="email_log",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="core.emaillog",
                verbose_name="Письмо",
            ),
        ),
    ]

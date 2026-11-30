import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("parties", "0008_contact_archived_at"),
        ("supply", "0014_merge_partner_on_behalf_and_rfq_answer"),
    ]

    operations = [
        migrations.AlterField(
            model_name="supplierorder",
            name="supplier",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="supplier_orders",
                to="parties.company",
                verbose_name="Поставщик",
            ),
        ),
    ]

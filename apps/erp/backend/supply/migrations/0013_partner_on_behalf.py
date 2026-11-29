from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("supply", "0012_order_handed_manually"),
    ]

    operations = [
        migrations.AddField(
            model_name="supplierorder",
            name="confirm_source",
            field=models.CharField(blank=True, default="", max_length=12),
        ),
        migrations.AddField(
            model_name="supplierorder",
            name="confirm_person",
            field=models.CharField(blank=True, default="", max_length=200),
        ),
        migrations.AddField(
            model_name="supplierorder",
            name="confirm_occurred_on",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="supplierorder",
            name="confirm_comment",
            field=models.CharField(blank=True, default="", max_length=2000),
        ),
        migrations.AddField(
            model_name="supplierordershipmentnotice",
            name="source_person",
            field=models.CharField(blank=True, default="", max_length=200),
        ),
        migrations.AddField(
            model_name="supplierordershipmentnotice",
            name="occurred_on",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="supplierordershipmentnotice",
            name="comment",
            field=models.CharField(blank=True, default="", max_length=2000),
        ),
        migrations.AddField(
            model_name="supplierordershipmentnotice",
            name="source",
            field=models.CharField(default="cabinet", max_length=12),
        ),
        migrations.AddField(
            model_name="supplierordershipmentnotice",
            name="recorded_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=models.deletion.SET_NULL,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="supplierordershipmentnotice",
            name="shipped_on",
            field=models.DateField(blank=True, null=True),
        ),
    ]

from django.db import migrations, models
from django.db.models import F

# OUT-C2: the recorded fact «the client has been told about this stage».
_GONE = ["SHIPPED", "IN_TRANSIT", "DELIVERED", "ACCEPTED", "DISPUTED"]
_AFTER_DELIVERY = ["DELIVERED", "ACCEPTED", "DISPUTED"]


def mark_past_stages(apps, schema_editor):
    """Shipments and deliveries that happened before this release were already told by the bot: not news again."""
    rows = apps.get_model("sales", "Fulfillment").objects
    rows.filter(status__code__in=_GONE).update(shipment_announced_at=F("updated_at"))
    rows.filter(shipped_at__isnull=False, shipment_announced_at__isnull=True).update(
        shipment_announced_at=F("shipped_at")
    )
    rows.filter(status__code__in=_AFTER_DELIVERY).update(delivery_announced_at=F("updated_at"))
    rows.filter(delivered_at__isnull=False, delivery_announced_at__isnull=True).update(
        delivery_announced_at=F("delivered_at")
    )


class Migration(migrations.Migration):
    dependencies = [("sales", "0038_quote_cover_text")]

    operations = [
        migrations.AddField(
            model_name="fulfillment",
            name="shipment_announced_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="fulfillment",
            name="delivery_announced_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.RunPython(mark_past_stages, migrations.RunPython.noop),
    ]

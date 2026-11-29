from django.db import migrations


class Migration(migrations.Migration):
    """Merge of the two 0013 leaves that landed on main in parallel (no schema change)."""

    dependencies = [
        ("supply", "0013_partner_on_behalf"),
        ("supply", "0013_price_request_answer_on_behalf"),
    ]

    operations = []

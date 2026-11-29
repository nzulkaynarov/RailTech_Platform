from django.db import migrations


class Migration(migrations.Migration):
    """Merge of the two parallel `0013` leaves (partner confirmation and RFQ answer on behalf)."""

    dependencies = [
        ("supply", "0013_partner_on_behalf"),
        ("supply", "0013_price_request_answer_on_behalf"),
    ]

    operations = []

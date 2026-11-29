# Merge of two independent 0013 migrations that landed in main from parallel PRs (#986, #987):
# they add fields to different models, so no operations are needed.
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("supply", "0013_partner_on_behalf"),
        ("supply", "0013_price_request_answer_on_behalf"),
    ]

    operations = []

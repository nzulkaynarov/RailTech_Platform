# Слияние двух голов 0013 (ПАРТНЁР-ЗА-1 и цена партнёра за контрагента), попавших в main параллельно.

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("supply", "0013_partner_on_behalf"),
        ("supply", "0013_price_request_answer_on_behalf"),
    ]

    operations = []

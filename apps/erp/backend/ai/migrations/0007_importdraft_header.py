from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("ai", "0006_import_drafts_and_ai_policy")]

    operations = [
        migrations.AddField(
            model_name="importdraft",
            name="header",
            field=models.JSONField(blank=True, default=dict, verbose_name="Шапка документа"),
        ),
    ]

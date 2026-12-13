from django.db import migrations, models


class Migration(migrations.Migration):
    """SET-01 (DM-NUMBERING-1, «расширить»): ERP хранит настройку нумерации реестра EDS (обозначения и шаблоны видов)."""

    dependencies = [
        ("documents", "0009_osn1_base_role"),
    ]

    operations = [
        migrations.AddField(
            model_name="documentnumberingscheme",
            name="registry_settings",
            field=models.JSONField(
                blank=True,
                default=dict,
                help_text="SET-01: обозначение и шаблон номера по видам реестра EDS (letter_in, outgoing, …), заданные человеком; хранится в платформенной строке (company=NULL), EDS держит копию. Нет вида — действует умолчание EDS.",
                verbose_name="Нумерация реестра EDS",
            ),
        ),
    ]

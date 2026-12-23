from django.db import migrations, models


class Migration(migrations.Migration):
    """DM-NUMBERING-3: история обозначений реестра за год (только добавление столбца, начальное значение — пусто:
    нынешние обозначения записываются при первой их смене)."""

    dependencies = [("documents", "0011_quote_template_kind")]

    operations = [
        migrations.AddField(
            model_name="documentnumberingscheme",
            name="registry_label_history",
            field=models.JSONField(
                blank=True,
                default=dict,
                help_text="DM-NUMBERING-3: у каких видов побывало обозначение в текущем году — {год: {обозначение: [виды]}}. Другому "
                "виду такое обозначение не даётся: номера повторились бы.",
                verbose_name="Обозначения реестра за год",
            ),
        ),
        migrations.AlterField(
            model_name="documentnumberingscheme",
            name="registry_updated_at",
            field=models.DateTimeField(
                blank=True,
                help_text="SET-01: время записи, которой установлена нынешняя настройка реестра; снимок EDS старше этого времени "
                "её не откатывает.",
                null=True,
                verbose_name="Время записи нумерации реестра",
            ),
        ),
    ]

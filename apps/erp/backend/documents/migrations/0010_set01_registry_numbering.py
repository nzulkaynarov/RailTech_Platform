from django.db import migrations, models


def refuse_duplicate_platform_rows(apps, schema_editor):
    """Платформенная схема нумерации (company=NULL) должна быть одна: индекс ниже на дублях не построится, а склеивать
    настройки молча нельзя — сначала человек решает, какая строка действует."""
    Scheme = apps.get_model("documents", "DocumentNumberingScheme")
    count = Scheme.objects.filter(company__isnull=True).count()
    if count > 1:
        raise RuntimeError(
            f"documents_documentnumberingscheme: {count} платформенных строк (company IS NULL) вместо одной — "
            "оставьте действующую и удалите лишние, затем повторите миграцию 0010"
        )


class Migration(migrations.Migration):
    """SET-01 (DM-NUMBERING-1, «расширить»): ERP хранит настройку нумерации реестра EDS (обозначения и шаблоны видов);
    платформенная строка схемы — одна (частичный уникальный индекс)."""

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
        migrations.AddField(
            model_name="documentnumberingscheme",
            name="registry_updated_at",
            field=models.DateTimeField(
                blank=True,
                help_text="SET-01: время записи в EDS, которой установлена нынешняя настройка реестра; снимок EDS старше этого времени её не откатывает.",
                null=True,
                verbose_name="Время записи нумерации реестра",
            ),
        ),
        migrations.RunPython(refuse_duplicate_platform_rows, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="documentnumberingscheme",
            constraint=models.UniqueConstraint(
                models.Value(1), condition=models.Q(("company__isnull", True)), name="docnumscheme_one_platform_row"
            ),
        ),
    ]

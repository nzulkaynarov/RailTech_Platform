"""ACCESS-0 — права чтения областей `deal.read` и `catalog.read`.

Данные, схема не меняется. Все действующие роли получают оба кода: чтение, открытое сотруднику до этой миграции, не
пропадает; сотрудники Платформы получают точный набор повторным провижинингом CRM по матрице разделов.
"""

from django.db import migrations


def grant(apps, schema_editor):
    from core.seeds.backoffice_roles import grant_area_reads as run

    run(apps, schema_editor)


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0014_contract_template_approval_permission"),
    ]

    operations = [
        migrations.RunPython(grant, migrations.RunPython.noop),
    ]

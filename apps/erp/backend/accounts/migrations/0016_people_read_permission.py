"""ACCESS-0 — право `people.read` (люди клиентов и партнёров).

Системная роль «Руководитель» своей компании получает новый код (данные; схема не меняется), как в 0014.
Сотрудники Платформы получают его провижинингом CRM из матрицы разделов.
"""

from django.db import migrations


def grant(apps, schema_editor):
    from core.seeds.backoffice_roles import grant_people_read as run

    run(apps, schema_editor)


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0015_area_read_permissions"),
    ]

    operations = [
        migrations.RunPython(grant, migrations.RunPython.noop),
    ]

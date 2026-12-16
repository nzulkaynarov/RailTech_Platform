"""TEMPLATES-QUOTE-KIND: сопроводительный текст КП живёт в шаблоне вида «КП» (documents 0011), а не в профиле документов.

Безопасность выкладки: `deploy.sh` применяет миграции ДО запуска новых контейнеров, а откат контейнеров миграции не
отменяет. Поэтому колонки профиля здесь НЕ удаляются: из состояния моделей поля убраны (новый код их не знает), а в базе
у колонок снят `NOT NULL` — новый код создаёт профили без них, старый код после отката продолжает читать и писать те же
колонки. Физическое удаление колонок — отдельным PR после выкладки (строка в docs/QUESTIONS.md)."""

from django.db import migrations

_TABLE = "parties_companydocumentprofile"

FORWARD_SQL = [
    f"ALTER TABLE {_TABLE} ALTER COLUMN cover_letter_text DROP NOT NULL",
    f"ALTER TABLE {_TABLE} ALTER COLUMN show_cover_letter DROP NOT NULL",
]
BACKWARD_SQL = [
    f"UPDATE {_TABLE} SET cover_letter_text = '' WHERE cover_letter_text IS NULL",
    f"UPDATE {_TABLE} SET show_cover_letter = FALSE WHERE show_cover_letter IS NULL",
    f"ALTER TABLE {_TABLE} ALTER COLUMN cover_letter_text SET NOT NULL",
    f"ALTER TABLE {_TABLE} ALTER COLUMN show_cover_letter SET NOT NULL",
]


class Migration(migrations.Migration):
    dependencies = [
        ("parties", "0052_person_pty16"),
        ("documents", "0011_quote_template_kind"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.RemoveField(model_name="companydocumentprofile", name="cover_letter_text"),
                migrations.RemoveField(model_name="companydocumentprofile", name="show_cover_letter"),
            ],
            database_operations=[migrations.RunSQL(sql=FORWARD_SQL, reverse_sql=BACKWARD_SQL)],
        ),
    ]

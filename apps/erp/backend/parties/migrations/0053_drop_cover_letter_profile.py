"""TEMPLATES-QUOTE-KIND: сопроводительный текст КП живёт в шаблоне вида «КП» (documents 0011), а не в профиле документов."""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("parties", "0052_person_pty16"),
        ("documents", "0011_quote_template_kind"),
    ]

    operations = [
        migrations.RemoveField(model_name="companydocumentprofile", name="cover_letter_text"),
        migrations.RemoveField(model_name="companydocumentprofile", name="show_cover_letter"),
    ]

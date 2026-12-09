from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('portal', '0026_bank_change_source_party'),
    ]

    operations = [
        migrations.AddField(
            model_name='portalsession',
            name='guest',
            field=models.BooleanField(default=False, help_text='Сессия открыта кодом на странице документа у контакта, которого в кабинет не звали: действует только на ссылках документов', verbose_name='Гость документа'),
        ),
    ]

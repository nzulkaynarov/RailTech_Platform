from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ai', '0007_import_review'),
    ]

    operations = [
        migrations.AddField(
            model_name='importdraft',
            name='recognized_rows',
            field=models.JSONField(blank=True, default=list, help_text='Итог чтения файла как есть, до правок окна проверки: из него другой импорт того же файла и типа берёт строки без второго платного вызова; правки, принятия, добавленные и удалённые строки сюда не попадают', verbose_name='Прочитанные строки'),
        ),
    ]

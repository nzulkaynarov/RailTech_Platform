from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('parties', '0048_rasch3_price_rounding_step'),
    ]

    operations = [
        migrations.AlterField(
            model_name='companysettings',
            name='catalog_require_mxik',
            field=models.BooleanField(default=True, help_text='Показывать МХИК среди недостающего к продаже. Публикацию не блокирует.', verbose_name='Требовать МХИК к продаже'),
        ),
        migrations.AlterField(
            model_name='companysettings',
            name='catalog_require_hs_imported',
            field=models.BooleanField(default=True, help_text='Ввозимый товар публикуется с кодом от 6 цифр; полный код — к продаже.', verbose_name='Требовать код ТН ВЭД у ввозимого товара'),
        ),
    ]

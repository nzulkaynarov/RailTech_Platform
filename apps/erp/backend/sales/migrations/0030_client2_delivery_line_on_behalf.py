from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('sales', '0029_rasch3_cost_model'),
    ]

    operations = [
        migrations.AddField(
            model_name='deliveryline',
            name='decision_meta',
            field=models.JSONField(blank=True, default=dict, help_text='Приёмка или претензия со слов клиента (КЛИЕНТ-ЗА-2): сотрудник, канал, лицо клиента, дата; пусто — решил сам клиент', verbose_name='Кто записал решение'),
        ),
        migrations.AddField(
            model_name='deliveryline',
            name='resolution',
            field=models.CharField(blank=True, default='', help_text='accepted, replaced, returned, price_reduced; пусто — претензии не было или она открыта', max_length=16, verbose_name='Итог претензии'),
        ),
        migrations.AddField(
            model_name='deliveryline',
            name='resolution_note',
            field=models.TextField(blank=True, default='', verbose_name='Заметка к итогу'),
        ),
    ]

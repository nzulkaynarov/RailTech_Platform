"""IMP-1v (ADR-0034 §5): common provenance part for catalog cards and supplier prices.

Existing rows get `before_provenance` (the column default of the AddField, dropped from the model afterwards: new rows
must name their beginning). The author of an old price is taken from the stored «who created it» (the first history
snapshot context) where it exists; nothing else is invented. Cards have no stored creator, so their author stays empty.
"""

import pgtrigger.compiler
import pgtrigger.migrations
from django.db import migrations, models


AUTHOR_FROM_FIRST_SNAPSHOT = """
WITH first_event AS (
    SELECT DISTINCT ON (pgh_obj_id) pgh_obj_id, pgh_context_id
    FROM catalog_supplierofferevent
    ORDER BY pgh_obj_id, pgh_id
), creator AS (
    SELECT f.pgh_obj_id AS offer_id,
           CASE WHEN c.metadata ->> 'user' ~ '^[0-9]+$' THEN 'employee'
                WHEN c.metadata ->> 'contact' ~ '^[0-9]+$' THEN 'cabinet_user' END AS kind,
           COALESCE(NULLIF(c.metadata ->> 'user', ''), c.metadata ->> 'contact') AS ref
    FROM first_event f JOIN pghistory_context c ON c.id = f.pgh_context_id
)
UPDATE catalog_supplieroffer o SET author_kind = creator.kind, author_ref = creator.ref
FROM creator
WHERE o.id = creator.offer_id AND creator.kind IS NOT NULL AND o.origin_kind = 'before_provenance'
"""


def author_from_history(apps, schema_editor):
    schema_editor.execute(AUTHOR_FROM_FIRST_SNAPSHOT)


class Migration(migrations.Migration):

    dependencies = [
        ('catalog', '0019_product_previous_sku'),
        ('core', '0013_field_origins'),
    ]

    operations = [
        pgtrigger.migrations.RemoveTrigger(
            model_name='supplieroffer',
            name='offer_snapshot_insert_or_update',
        ),
        migrations.AddField(
            model_name='product',
            name='author_kind',
            field=models.CharField(blank=True, choices=[('employee', 'Сотрудник Платформы'), ('cabinet_user', 'Пользователь Кабинета'), ('external_sender', 'Внешний отправитель'), ('system_rule', 'Правило системы')], max_length=16, verbose_name='Вид автора'),
        ),
        migrations.AddField(
            model_name='product',
            name='author_ref',
            field=models.CharField(blank=True, max_length=255, verbose_name='Автор'),
        ),
        migrations.AddField(
            model_name='product',
            name='origin_kind',
            field=models.CharField(choices=[('import', 'Импорт'), ('letter', 'Письмо'), ('channel', 'Обращение'), ('cabinet', 'Кабинет'), ('record', 'Другая запись'), ('manual', 'Введено на экране'), ('bus_event', 'Событие шины'), ('before_provenance', 'Заведено до учёта происхождения')], default='before_provenance', max_length=24, verbose_name='Начало записи'),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='product',
            name='origin_ref',
            field=models.JSONField(blank=True, default=dict, verbose_name='Ссылка на начало'),
        ),
        migrations.AddField(
            model_name='supplieroffer',
            name='author_kind',
            field=models.CharField(blank=True, choices=[('employee', 'Сотрудник Платформы'), ('cabinet_user', 'Пользователь Кабинета'), ('external_sender', 'Внешний отправитель'), ('system_rule', 'Правило системы')], max_length=16, verbose_name='Вид автора'),
        ),
        migrations.AddField(
            model_name='supplieroffer',
            name='author_ref',
            field=models.CharField(blank=True, max_length=255, verbose_name='Автор'),
        ),
        migrations.AddField(
            model_name='supplieroffer',
            name='origin_kind',
            field=models.CharField(choices=[('import', 'Импорт'), ('letter', 'Письмо'), ('channel', 'Обращение'), ('cabinet', 'Кабинет'), ('record', 'Другая запись'), ('manual', 'Введено на экране'), ('bus_event', 'Событие шины'), ('before_provenance', 'Заведено до учёта происхождения')], default='before_provenance', max_length=24, verbose_name='Начало записи'),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='supplieroffer',
            name='origin_ref',
            field=models.JSONField(blank=True, default=dict, verbose_name='Ссылка на начало'),
        ),
        migrations.AddField(
            model_name='supplierofferevent',
            name='author_kind',
            field=models.CharField(blank=True, choices=[('employee', 'Сотрудник Платформы'), ('cabinet_user', 'Пользователь Кабинета'), ('external_sender', 'Внешний отправитель'), ('system_rule', 'Правило системы')], max_length=16, verbose_name='Вид автора'),
        ),
        migrations.AddField(
            model_name='supplierofferevent',
            name='author_ref',
            field=models.CharField(blank=True, max_length=255, verbose_name='Автор'),
        ),
        migrations.AddField(
            model_name='supplierofferevent',
            name='origin_kind',
            field=models.CharField(choices=[('import', 'Импорт'), ('letter', 'Письмо'), ('channel', 'Обращение'), ('cabinet', 'Кабинет'), ('record', 'Другая запись'), ('manual', 'Введено на экране'), ('bus_event', 'Событие шины'), ('before_provenance', 'Заведено до учёта происхождения')], default='before_provenance', max_length=24, verbose_name='Начало записи'),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='supplierofferevent',
            name='origin_ref',
            field=models.JSONField(blank=True, default=dict, verbose_name='Ссылка на начало'),
        ),
        migrations.RunPython(author_from_history, migrations.RunPython.noop),
        pgtrigger.migrations.AddTrigger(
            model_name='supplieroffer',
            trigger=pgtrigger.compiler.Trigger(name='offer_snapshot_insert_or_update', sql=pgtrigger.compiler.UpsertTriggerSql(func='INSERT INTO "catalog_supplierofferevent" ("author_kind", "author_ref", "base_price", "confirmed_at", "confirmed_by_contact_id", "created_at", "currency_id", "delivery_basis_id", "delivery_lead_time", "id", "in_stock_lead_time_days", "is_active", "min_order_qty", "order_lead_time_days", "origin_kind", "origin_ref", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "product_id", "source", "stock_quantity", "stock_status_id", "supplier_brand", "supplier_id", "supplier_item_name", "supplier_mpn", "supplier_sku", "updated_at", "valid_from", "valid_until") VALUES (NEW."author_kind", NEW."author_ref", NEW."base_price", NEW."confirmed_at", NEW."confirmed_by_contact_id", NEW."created_at", NEW."currency_id", NEW."delivery_basis_id", NEW."delivery_lead_time", NEW."id", NEW."in_stock_lead_time_days", NEW."is_active", NEW."min_order_qty", NEW."order_lead_time_days", NEW."origin_kind", NEW."origin_ref", _pgh_attach_context(), NOW(), \'offer.snapshot\', NEW."id", NEW."product_id", NEW."source", NEW."stock_quantity", NEW."stock_status_id", NEW."supplier_brand", NEW."supplier_id", NEW."supplier_item_name", NEW."supplier_mpn", NEW."supplier_sku", NEW."updated_at", NEW."valid_from", NEW."valid_until"); RETURN NULL;', hash='4db6b5561d2426c9cc5f5628b6068134f0182f71', operation='INSERT OR UPDATE', pgid='pgtrigger_offer_snapshot_insert_or_update_fa925', table='catalog_supplieroffer', when='AFTER')),
        ),
        migrations.AddConstraint(
            model_name='product',
            constraint=models.CheckConstraint(condition=models.Q(('origin_kind__in', ['import', 'letter', 'channel', 'cabinet', 'record', 'manual', 'bus_event', 'before_provenance'])), name='catalog_product_origin_kind_valid'),
        ),
        migrations.AddConstraint(
            model_name='product',
            constraint=models.CheckConstraint(condition=models.Q(('origin_kind', 'before_provenance'), models.Q(('author_kind', ''), _negated=True), _connector='OR'), name='catalog_product_author_set'),
        ),
        migrations.AddConstraint(
            model_name='product',
            constraint=models.CheckConstraint(condition=models.Q(('author_kind__in', ['', 'employee', 'cabinet_user', 'external_sender', 'system_rule'])), name='catalog_product_author_kind_valid'),
        ),
        migrations.AddConstraint(
            model_name='supplieroffer',
            constraint=models.CheckConstraint(condition=models.Q(('origin_kind__in', ['import', 'letter', 'channel', 'cabinet', 'record', 'manual', 'bus_event', 'before_provenance'])), name='catalog_supplieroffer_origin_kind_valid'),
        ),
        migrations.AddConstraint(
            model_name='supplieroffer',
            constraint=models.CheckConstraint(condition=models.Q(('origin_kind', 'before_provenance'), models.Q(('author_kind', ''), _negated=True), _connector='OR'), name='catalog_supplieroffer_author_set'),
        ),
        migrations.AddConstraint(
            model_name='supplieroffer',
            constraint=models.CheckConstraint(condition=models.Q(('author_kind__in', ['', 'employee', 'cabinet_user', 'external_sender', 'system_rule'])), name='catalog_supplieroffer_author_kind_valid'),
        ),
    ]

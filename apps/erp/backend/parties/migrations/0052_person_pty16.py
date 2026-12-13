"""PTY-16, срез 1 «расширить»: «человек» отдельной записью и ссылка на него у связи с организацией.

Таблица `parties_person`, колонка `parties_contact.person_id` и перенос данных одной миграцией: каждому существующему человеку
контрагента (`Contact`) подбирается `Person` по ключу — e-mail в нижнем регистре, затем телефон E.164. Одинаковый ключ — один
человек и несколько связей (в том числе в разных организациях); без ключа — отдельный человек без слияния. Поля человека берёт
связь с меньшим номером, пустое дополняют следующие. Строки `Contact` не сливаются и не удаляются: экраны, API и сделки видят
прежнее. Происхождение перенесённых — «заведено до учёта происхождения», автор не придумывается. Событий перенос не
публикует (исторические данные не запускают процессы). Откат снимает колонку и таблицу, `Contact` не затрагивается.
"""

import django.db.models.deletion
import django.db.models.functions.text
from django.db import migrations, models

from parties.person_keys import normalize_email, normalize_phone, person_key


def link_existing_people(apps, schema_editor):
    Contact = apps.get_model("parties", "Contact")
    Person = apps.get_model("parties", "Person")
    by_email: dict[str, int] = {}
    by_phone: dict[str, int] = {}
    fill = ("name", "email", "phone", "phone_e164", "telegram_user_id", "telegram_username", "telegram_name")
    for contact in Contact.objects.order_by("pk").iterator():
        kind, key = person_key(contact.email, contact.phone)
        person_id = by_email.get(key) if kind == "email" else by_phone.get(key) if kind == "phone" else None
        values = {
            "name": (contact.name or "").strip()[:255] or "—",
            "email": normalize_email(contact.email),
            "phone": (contact.phone or "").strip()[:50],
            "phone_e164": normalize_phone(contact.phone),
            "telegram_user_id": contact.telegram_user_id,
            "telegram_username": contact.telegram_username or "",
            "telegram_name": contact.telegram_name or "",
        }
        if person_id is None:
            person = Person.objects.create(
                language=contact.language or "ru",
                origin_kind="before_provenance",
                origin_ref={},
                author_kind="",
                author_ref="",
                **values,
            )
            person_id = person.pk
            if kind == "email":
                by_email[key] = person_id
            elif kind == "phone":
                by_phone[key] = person_id
        else:
            person = Person.objects.get(pk=person_id)
            gaps = {name: values[name] for name in fill if values[name] not in (None, "") and not getattr(person, name)}
            if gaps:
                Person.objects.filter(pk=person_id).update(**gaps)
        Contact.objects.filter(pk=contact.pk).update(person_id=person_id)


class Migration(migrations.Migration):

    dependencies = [
        ('parties', '0051_quote_threshold_hint'),
    ]

    operations = [
        migrations.CreateModel(
            name='Person',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('origin_kind', models.CharField(choices=[('import', 'Импорт'), ('letter', 'Письмо'), ('channel', 'Обращение'), ('cabinet', 'Кабинет'), ('record', 'Другая запись'), ('manual', 'Введено на экране'), ('bus_event', 'Событие шины'), ('before_provenance', 'Заведено до учёта происхождения')], max_length=24, verbose_name='Начало записи')),
                ('origin_ref', models.JSONField(blank=True, default=dict, verbose_name='Ссылка на начало')),
                ('author_kind', models.CharField(blank=True, choices=[('employee', 'Сотрудник Платформы'), ('cabinet_user', 'Пользователь Кабинета'), ('external_sender', 'Внешний отправитель'), ('system_rule', 'Правило системы')], max_length=16, verbose_name='Вид автора')),
                ('author_ref', models.CharField(blank=True, max_length=255, verbose_name='Автор')),
                ('name', models.CharField(max_length=255, verbose_name='ФИО')),
                ('email', models.EmailField(blank=True, help_text='Нижний регистр; первый ключ тождества', max_length=254, verbose_name='Email')),
                ('phone', models.CharField(blank=True, help_text='Как введён', max_length=50, verbose_name='Телефон')),
                ('phone_e164', models.CharField(blank=True, help_text='Второй ключ тождества; пусто — не приводится', max_length=16, verbose_name='Телефон E.164')),
                ('language', models.CharField(choices=[('ru', 'RU'), ('uz', 'UZ'), ('en', 'EN')], default='ru', max_length=10, verbose_name='Язык')),
                ('telegram_user_id', models.BigIntegerField(blank=True, db_index=True, null=True, verbose_name='Telegram User ID')),
                ('telegram_username', models.CharField(blank=True, max_length=255, verbose_name='Telegram Username')),
                ('telegram_name', models.CharField(blank=True, max_length=255, verbose_name='Имя в Telegram')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'verbose_name': 'Человек',
                'verbose_name_plural': 'Люди',
                'ordering': ['name', 'pk'],
                'abstract': False,
                'constraints': [models.CheckConstraint(condition=models.Q(('origin_kind__in', ['import', 'letter', 'channel', 'cabinet', 'record', 'manual', 'bus_event', 'before_provenance'])), name='parties_person_origin_kind_valid'), models.CheckConstraint(condition=models.Q(('origin_kind', 'before_provenance'), models.Q(('author_kind', ''), _negated=True), _connector='OR'), name='parties_person_author_set'), models.CheckConstraint(condition=models.Q(('author_kind__in', ['', 'employee', 'cabinet_user', 'external_sender', 'system_rule'])), name='parties_person_author_kind_valid'), models.UniqueConstraint(django.db.models.functions.text.Lower('email'), condition=models.Q(('email', ''), _negated=True), name='parties_person_email_key'), models.UniqueConstraint(condition=models.Q(('email', ''), models.Q(('phone_e164', ''), _negated=True)), fields=('phone_e164',), name='parties_person_phone_key')],
            },
        ),
        migrations.AddField(
            model_name='contact',
            name='person',
            field=models.ForeignKey(blank=True, help_text='Человек отдельной записью (PTY-16): эта строка — его связь с организацией. Ведёт `parties.persons.sync_contact`', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='links', to='parties.person', verbose_name='Человек'),
        ),
        migrations.RunPython(link_existing_people, migrations.RunPython.noop),
    ]

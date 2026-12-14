"""`manage.py publish_person_snapshots` — разовая (и повторяемая) выдача снимков людей на шину (PTY-16, срез 2).

Миграция `parties.0052` связала существующих людей контрагентов по ключу, но событий не публиковала (прошлые записи не
запускают процессы): подписчик — CRM — о них не знает. Команда публикует `uz.railtech.erp.person.upserted.v1` по каждому
человеку через outbox пачками (одна транзакция на пачку, порядок — по номеру). Повтор безопасен: снимок несёт прежний
`person.updated_at`, подписчик применяет только более новый и повтор того же ничего не меняет. Деплой вызывает команду после
миграций CRM и ERP; прервалась — `--after <id>` продолжает с последнего напечатанного номера.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from parties.models import Person
from parties.persons import publish_person


class Command(BaseCommand):
    help = "Опубликовать снимки всех людей (или одного) событием person.upserted — разовая выдача для CRM."

    def add_arguments(self, parser):
        parser.add_argument("--batch", type=int, default=200, help="Размер пачки (одна транзакция), по умолчанию 200")
        parser.add_argument("--after", type=int, default=0, help="Продолжить после человека с этим номером")
        parser.add_argument("--person", type=int, default=None, help="Только один человек (повтор после ошибки схемы)")

    def handle(self, *args, **options):
        batch = options["batch"]
        if batch < 1:
            raise CommandError("--batch должен быть положительным")
        people = Person.objects.order_by("pk")
        if options["person"]:
            people = people.filter(pk=options["person"])
        last = options["after"]
        published = failed = 0
        while True:
            chunk = list(people.filter(pk__gt=last)[:batch])
            if not chunk:
                break
            with transaction.atomic():
                for person in chunk:
                    if publish_person(person) is None:
                        failed += 1
                        self.stderr.write(
                            f"человек {person.pk}: снимок не опубликован (см. журнал person_event_invalid)"
                        )
                    else:
                        published += 1
            last = chunk[-1].pk
            self.stdout.write(f"опубликовано {published}, до номера {last}")
        self.stdout.write(f"Готово: опубликовано {published}, не опубликовано {failed}.")
        if failed:
            raise CommandError(f"не опубликовано снимков: {failed}")

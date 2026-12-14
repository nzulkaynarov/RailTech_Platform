"""`manage.py publish_person_snapshots` — разовая (и повторяемая) выдача снимков людей на шину (PTY-16, срез 2).

Миграция `parties.0052` связала существующих людей контрагентов по ключу, но событий не публиковала (прошлые записи не
запускают процессы): подписчики (CRM, EDS) о них не знают. Команда публикует `uz.railtech.erp.person.upserted.v1` по каждому
человеку через outbox пачками (одна транзакция на пачку, порядок — по номеру). Повтор безопасен: снимок несёт прежний
`person.updated_at`, подписчик применяет только более новый и повтор того же ничего не меняет. Первую выдачу делает сама задача Celery `parties.issue_person_snapshots` после выкладки (`parties/snapshot_issue.py`), команда
нужна для повторов; прервалась — `--after <id>` продолжает с последнего напечатанного номера.
"""

from django.core.management.base import BaseCommand, CommandError
from parties.persons import publish_all_snapshots


class Command(BaseCommand):
    help = (
        "Опубликовать снимки всех людей (или одного) событием person.upserted — разовая выдача подписчикам (CRM, EDS)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--batch", type=int, default=200, help="Размер пачки (одна транзакция), по умолчанию 200")
        parser.add_argument("--after", type=int, default=0, help="Продолжить после человека с этим номером")
        parser.add_argument("--person", type=int, default=None, help="Только один человек (повтор после ошибки схемы)")

    def handle(self, *args, **options):
        batch = options["batch"]
        if batch < 1:
            raise CommandError("--batch должен быть положительным")
        published, failed = publish_all_snapshots(
            batch=batch,
            after=options["after"],
            person=options["person"],
            progress=lambda done, last: self.stdout.write(f"опубликовано {done}, до номера {last}"),
        )
        self.stdout.write(f"Готово: опубликовано {published}, не опубликовано {failed}.")
        if failed:
            raise CommandError(f"не опубликовано снимков: {failed}")

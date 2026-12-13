"""Ручной запуск синхронизации ТН ВЭД с notarif.customs.uz.

Тонкая обёртка над `master_data.tnved.sync_tnved_codes` — тем же сервисом, который гоняет
еженедельный Celery-beat. Нужна для первичного наполнения и для внеплановой сверки.

Живой обход дерева сайта занимает ~30 минут (~7 тыс. запросов с паузой). Если выгрузка
уже сохранена в файл, `--from-file` накатывает её тем же путём записи мгновенно:

    python manage.py sync_tnved                       # живой обход notarif.customs.uz
    python manage.py sync_tnved --from-file dump.json # сохранённые строки ({"aaData": [...]} или [...])
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from master_data.tnved import TnvedSourceError, sync_tnved_codes


class Command(BaseCommand):
    help = "Синхронизировать справочник ТН ВЭД с notarif.customs.uz (живой обход ~30 минут)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--from-file",
            default="",
            help="Сохранённый JSON со строками [код, наименование, ед., доп.ед.] вместо живого обхода",
        )

    def handle(self, *args, **options):
        rows = None
        if options["from_file"]:
            try:
                with open(options["from_file"], encoding="utf-8") as saved:
                    payload = json.load(saved)
            except (OSError, json.JSONDecodeError) as exc:
                raise CommandError(f"не удалось прочитать {options['from_file']}: {exc}") from exc
            rows = payload.get("aaData") if isinstance(payload, dict) else payload
            if not isinstance(rows, list):
                raise CommandError('ожидался JSON вида {"aaData": [...]} или список строк')
        else:
            self.stdout.write("Живой обход notarif.customs.uz — это займёт ~30 минут…")

        try:
            summary = sync_tnved_codes(rows=rows)
        except (ValueError, TnvedSourceError) as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(
            self.style.SUCCESS(
                "ТН ВЭД: получено {fetched}, добавлено {created}, обновлено {updated}, "
                "закрыто {closed}, пропущено {skipped}, проставлено родителей {linked}".format(**summary)
            )
        )

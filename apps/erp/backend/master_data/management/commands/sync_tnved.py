"""Ручной запуск синхронизации ТН ВЭД с notarif.customs.uz.

Тонкая обёртка над `master_data.tnved_crawl.run_crawl` — тем же обходом, который раз в сутки гоняет
Celery-beat. Сайт держит суточный лимит запросов, поэтому живой запуск — ОДИН кусок обхода в пределах
бюджета запросов; место сохраняется между запусками (и между ручными, и между ночными):

    python manage.py sync_tnved                    # один запуск, бюджет по умолчанию
    python manage.py sync_tnved --budget 150       # один запуск не больше чем на 150 запросов
    python manage.py sync_tnved --from-file dump.json  # накатить сохранённую выгрузку целиком
                                                   # ({"aaData": [...]} или [...] строк [код, наименование, ед., доп.ед.])
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from master_data.tnved import TnvedSourceError, sync_tnved_codes
from master_data.tnved_crawl import TNVED_REQUEST_BUDGET, run_crawl


class Command(BaseCommand):
    help = "Синхронизировать справочник ТН ВЭД с notarif.customs.uz (один запуск обхода по частям)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--budget",
            type=int,
            default=TNVED_REQUEST_BUDGET,
            help="Сколько запросов к сайту можно потратить за этот запуск (суточный лимит сайта ~500)",
        )
        parser.add_argument(
            "--from-file",
            default="",
            help="Сохранённый JSON со строками [код, наименование, ед., доп.ед.] вместо живого обхода",
        )

    def handle(self, *args, **options):
        if not options["from_file"]:
            self._run_crawl(options["budget"])
            return

        try:
            with open(options["from_file"], encoding="utf-8") as saved:
                payload = json.load(saved)
        except (OSError, json.JSONDecodeError) as exc:
            raise CommandError(f"не удалось прочитать {options['from_file']}: {exc}") from exc
        rows = payload.get("aaData") if isinstance(payload, dict) else payload
        if not isinstance(rows, list):
            raise CommandError('ожидался JSON вида {"aaData": [...]} или список строк')
        try:
            summary = sync_tnved_codes(rows)
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            self.style.SUCCESS(
                "ТН ВЭД: получено {fetched}, добавлено {created}, обновлено {updated}, "
                "закрыто {closed}, пропущено {skipped}, проставлено родителей {linked}".format(**summary)
            )
        )

    def _run_crawl(self, budget: int) -> None:
        self.stdout.write(f"Обход notarif.customs.uz: один запуск, бюджет {budget} запросов…")
        try:
            result = run_crawl(budget)
        except (ValueError, TnvedSourceError) as exc:
            raise CommandError(str(exc)) from exc
        if result["status"] == "waiting":
            self.stdout.write(f"Цикл завершён, следующий не раньше {result['next_cycle_at']}")
            return
        self.stdout.write(
            "Итог запуска: {status}; запросов {requests}; групп {groups_done} из {groups_total}; "
            "листьев собрано {leaves}; записано {flushed_leaves} листьев в {flushed_groups} группах".format(**result)
        )
        if result["status"] == "rate_limited":
            self.stdout.write(
                self.style.WARNING("Сайт ответил 429 (суточный лимит): место сохранено, продолжим завтра.")
            )
        if result["status"] == "complete":
            self.stdout.write(self.style.SUCCESS(f"Цикл завершён: {result['summary']}"))

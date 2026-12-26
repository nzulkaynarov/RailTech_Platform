"""`manage.py portal_letters_recheck [--apply] [--remove-unidentified]` — письма кабинета по их стороне (ADR-0026).

Без `--apply` только считает. Выводит одни количества: ни номеров, ни тем, ни названий.

Порядок на сервере:
1. новые ERP и EDS выложены, очередь шины пуста;
2. запуск без `--apply`: «EDS did not answer» = 0; числа — лиду;
3. свежая резервная копия базы ERP, тихое время;
4. `--apply` (`--remove-unidentified` — только по отдельному решению о неопознанных);
5. снова без `--apply`: к переносу, к удалению и «project link detached» — нули; неопознанные, если их оставили, — те же.

Ненулевое «changed meanwhile» — пока шла команда, пришло событие: запустить ещё раз.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError
from portal.services.letters import LetterPartyRouteMissing
from portal.services.letters_recheck import Report, recheck


class Command(BaseCommand):
    help = (
        "Re-evaluate stored Cabinet letters by their sender or addressee. Dry run unless --apply. "
        "--apply moves letters to the right company and removes those whose party has no company here. "
        "A removed row cannot be undone: nothing publishes the event again. Take a fresh database backup first."
    )

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="move and remove rows (default: count only)")
        parser.add_argument(
            "--remove-unidentified",
            action="store_true",
            help="also remove rows whose party has neither a company link nor an INN (default: keep them)",
        )

    def handle(self, *args, **options):
        report = Report()
        try:
            recheck(report, apply=options["apply"], remove_unidentified=options["remove_unidentified"])
        except LetterPartyRouteMissing:
            raise CommandError(
                "EDS has no letter party route (old version or wrong address): stopped; "
                f"rows changed: {report.changed}"
            ) from None
        self.stdout.write("mode: " + ("apply" if options["apply"] else "dry-run"))
        self.stdout.write(f"letters checked: {report.total}")
        self.stdout.write(f"stay with the company: {report.stays}")
        self.stdout.write(f"move to another company: {report.moves}")
        self.stdout.write(f"to remove, the party has no company here: {report.no_company}")
        self.stdout.write(f"party not identified (no company link, no INN): {report.unidentified}")
        self.stdout.write("not identified rows: " + ("removed" if options["remove_unidentified"] else "kept"))
        self.stdout.write(f"project link detached: {report.project_detached}")
        self.stdout.write(f"unknown to EDS, left as is: {report.unknown_to_eds}")
        self.stdout.write(f"changed meanwhile, left as is: {report.changed_meanwhile}")
        self.stdout.write(f"EDS did not answer, left as is: {report.not_checked}")
        self.stdout.write(f"rows changed: {report.changed}")
        if report.not_checked:
            raise CommandError(
                f"not checked: {report.not_checked}; rows changed: {report.changed}; run again when EDS answers"
            )

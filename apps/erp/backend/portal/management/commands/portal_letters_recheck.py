"""`manage.py portal_letters_recheck [--apply]` — перепроверить письма кабинета по отправителю и адресату (ADR-0026).

Без `--apply` только считает. Выводит одни количества: ни номеров, ни тем, ни названий.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError
from portal.services.letters_recheck import recheck


class Command(BaseCommand):
    help = "Re-evaluate stored Cabinet letters by their sender or addressee (dry run unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="move and remove rows (default: count only)")

    def handle(self, *args, **options):
        report = recheck(apply=options["apply"])
        self.stdout.write("mode: " + ("apply" if options["apply"] else "dry-run"))
        self.stdout.write(f"letters checked: {report.total}")
        self.stdout.write(f"stay with the company: {report.stays}")
        self.stdout.write(f"move to another company: {report.moves}")
        self.stdout.write(f"removed from the Cabinet: {report.removed}")
        self.stdout.write(f"project link detached: {report.project_detached}")
        self.stdout.write(f"unknown to EDS, left as is: {report.unknown_to_eds}")
        self.stdout.write(f"EDS did not answer, left as is: {report.not_checked}")
        if report.not_checked:
            raise CommandError(f"not checked: {report.not_checked}; run again when EDS answers")

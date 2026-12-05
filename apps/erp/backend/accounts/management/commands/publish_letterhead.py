"""`manage.py publish_letterhead` — разовая (и повторяемая) публикация бланка своей компании на шину.

Бланк уходит событием `uz.railtech.erp.letterhead.updated.v1` только при сохранении карточки компании или бланка.
После выкладки MAIL-SIG-1 проекция бланка в CRM пуста до первой такой правки, и письма уходят без названия, сайта,
реквизитов и колонтитула. Деплой вызывает команду после миграций: снимок целиком, повтор безопасен (CRM применяет
только более новый снимок, повтор той же правды ничего не меняет).
"""

from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError

from accounts.services.letterhead_event import publish_company_letterhead


class Command(BaseCommand):
    help = "Опубликовать бланк своей компании событием шины (проекция CRM для подписи письма)."

    def handle(self, *args, **options):
        from core.tenant import own_company

        try:
            company = own_company()
        except ImproperlyConfigured as exc:
            raise CommandError(f"своя компания не определена: {exc}") from exc
        if company is None:
            self.stdout.write("Своей компании ещё нет — публиковать нечего.")
            return
        published = publish_company_letterhead(company)
        if published is None:
            raise CommandError("бланк не опубликован: компания не своя")
        self.stdout.write(f"Бланк компании {company.pk} опубликован.")

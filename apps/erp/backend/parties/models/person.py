"""Person — «человек» отдельной записью от связи с организацией (PTY-16, ADR-0036, решение владельца 2026-12-13).

Источник — ERP. Ключ тождества — e-mail в нижнем регистре, затем телефон E.164 (data-standard DS-15). Человек не привязан к
организации: связь «человек — организация» — это `Contact` (PTY-06; роль — `position`, основной — `is_primary`), у него
ссылка `Contact.person`. Один человек — любое число связей, в том числе ни одной. Запись и правка — только через
`core.provenance` (ADR-0034 §5); из `Contact` её ведёт `parties.persons.sync_contact`.
"""

from django.db import models
from django.db.models.functions import Lower
from django.utils.translation import gettext_lazy as _

from core.models.provenance import ProvenanceMixin


class Person(ProvenanceMixin, models.Model):
    name = models.CharField(max_length=255, verbose_name=_("ФИО"))
    email = models.EmailField(blank=True, verbose_name=_("Email"), help_text=_("Нижний регистр; первый ключ тождества"))
    phone = models.CharField(max_length=50, blank=True, verbose_name=_("Телефон"), help_text=_("Как введён"))
    phone_e164 = models.CharField(
        max_length=16, blank=True, verbose_name=_("Телефон E.164"), help_text=_("Второй ключ тождества; пусто — не приводится")
    )
    language = models.CharField(
        max_length=10,
        default="ru",
        choices=[("ru", "RU"), ("uz", "UZ"), ("en", "EN")],
        verbose_name=_("Язык"),
    )
    # Привязка Telegram принадлежит CRM (ADR-0023 п. 2) и живёт в `Contact`; здесь — копия для сведения, без уникальности.
    telegram_user_id = models.BigIntegerField(null=True, blank=True, db_index=True, verbose_name=_("Telegram User ID"))
    telegram_username = models.CharField(max_length=255, blank=True, verbose_name=_("Telegram Username"))
    telegram_name = models.CharField(max_length=255, blank=True, verbose_name=_("Имя в Telegram"))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Копии полей `Contact`, которые CRM пишет сам: в журнал полей не идут (их история — в строке связи)
    provenance_untracked = ("telegram_user_id", "telegram_username", "telegram_name")

    class Meta(ProvenanceMixin.Meta):
        verbose_name = _("Человек")
        verbose_name_plural = _("Люди")
        ordering = ["name", "pk"]
        constraints = [
            *ProvenanceMixin.Meta.constraints,
            # База держит ключ: e-mail один на человека; телефон — ключ только у человека без e-mail
            models.UniqueConstraint(
                Lower("email"), condition=~models.Q(email=""), name="parties_person_email_key"
            ),
            models.UniqueConstraint(
                fields=["phone_e164"],
                condition=models.Q(email="") & ~models.Q(phone_e164=""),
                name="parties_person_phone_key",
            ),
        ]

    def __str__(self) -> str:
        return self.name

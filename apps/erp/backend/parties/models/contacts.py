"""Contact (офлайн-клиенты, Deal.contact)."""

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from core.storage import contact_photo_path, get_private_storage


def active_contact_q(prefix: str = "") -> models.Q:
    """«Контакт не в архиве» — единый предикат входа и списков Cabinet (как `active_company_q` для компании)."""
    field = f"{prefix}__archived_at__isnull" if prefix else "archived_at__isnull"
    return models.Q(**{field: True})


def active_primary_or_first(company):
    """Главный контакт компании, иначе первый — только из не архивных (удалённый в CRM не получает заявку и КП)."""
    active = company.contacts.filter(active_contact_q())
    return active.filter(is_primary=True).first() or active.first()


class Contact(models.Model):
    """A person at a client company who has NO platform login (the CRM "Contact").

    World-standard Account(Company)+Contact model: a seller can record the people they
    deal with at an offline client and reuse them across deals. Distinct from
    CompanyMember (a registered user). One company has many contacts.
    """

    company = models.ForeignKey(
        "parties.Company",
        on_delete=models.CASCADE,
        related_name="contacts",
        verbose_name=_("Компания"),
        help_text=_("Организация, к которой относится контакт"),
    )
    person = models.ForeignKey(
        "parties.Person",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="links",
        verbose_name=_("Человек"),
        help_text=_(
            "Человек отдельной записью (PTY-16): эта строка — его связь с организацией. Ведёт `parties.persons.sync_contact`"
        ),
    )
    name = models.CharField(max_length=255, verbose_name=_("ФИО"))
    email = models.EmailField(blank=True, verbose_name=_("Email"))
    phone = models.CharField(max_length=50, blank=True, verbose_name=_("Телефон"))
    position = models.CharField(max_length=255, blank=True, verbose_name=_("Должность"))
    is_primary = models.BooleanField(
        default=False,
        verbose_name=_("Основной контакт"),
        help_text=_("Контакт по умолчанию для отправки КП"),
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_contacts",
        verbose_name=_("Кем создан"),
    )
    # Поля клиентского портала (M2-ERP-01)
    telegram_user_id = models.BigIntegerField(
        null=True,
        blank=True,
        unique=True,
        db_index=True,
        verbose_name=_("Telegram User ID"),
        help_text=_("Идентификатор пользователя в Telegram"),
    )
    telegram_username = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Telegram Username"),
        help_text=_("Имя пользователя Telegram без @"),
    )
    telegram_name = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Имя в Telegram"),
        help_text=_("Имя профиля Telegram из CRM (NOTIFY-1): какой аккаунт привязан, если нет имени пользователя"),
    )
    language = models.CharField(
        max_length=10,
        default="ru",
        choices=[("ru", "RU"), ("uz", "UZ"), ("en", "EN")],
        verbose_name=_("Язык интерфейса"),
    )
    preferred_channel = models.CharField(
        max_length=20,
        default="both",
        choices=[("email", "Email"), ("telegram", "Telegram"), ("both", "Both")],
        verbose_name=_("Предпочитаемый канал связи"),
    )
    can_act = models.BooleanField(
        # Право подписывать за компанию не выдаётся молча (FIX-54, P-18): каждый путь создания контакта называет его
        # сам — сотрудник в ERP (`accounts.services.clients`), приглашённый коллега (`portal.services.invitation`),
        # передача из CRM (`integration.services.handoff`).
        default=False,
        verbose_name=_("Право действовать"),
        help_text=_("Право принимать КП, подписывать договоры и принимать акты"),
    )
    is_admin = models.BooleanField(
        default=False,
        verbose_name=_("Администратор компании"),
        help_text=_("Управляет командой компании и правами доступа в кабинете (J2, ADR-0022)"),
    )
    notification_settings = models.JSONField(
        default=dict,
        blank=True,
        verbose_name=_("Настройки каналов уведомлений"),
        help_text=_("Матрица группа событий -> каналы {email: bool, telegram: bool} (J3, ADR-0023)"),
    )
    invited_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Дата приглашения"),
    )
    last_login_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Дата последнего входа"),
    )
    archived_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name=_("В архиве с"),
        help_text=_(
            "Контакт удалён в CRM: запись и связи (сделки, коды акцепта, сопоставление) остаются как след, вход в Cabinet "
            "закрыт, права действовать нет"
        ),
    )
    photo = models.ImageField(
        upload_to=contact_photo_path,
        storage=get_private_storage,
        null=True,
        blank=True,
        verbose_name=_("Фото"),
        help_text=_("Фото контакта: квадрат WebP, наружу только через API с версией"),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def is_archived(self) -> bool:
        return self.archived_at is not None

    @property
    def has_telegram(self) -> bool:
        """Привязан ли Telegram к контакту."""
        return bool(self.telegram_user_id or self.telegram_username)

    class Meta:
        verbose_name = _("Контакт")
        verbose_name_plural = _("Контакты")
        ordering = ["-is_primary", "name"]

    def clean(self):
        # World-practice rule: a contact must be reachable by at least one channel.
        from django.core.exceptions import ValidationError

        if not (self.email or self.phone):
            raise ValidationError(_("Укажите email или телефон контакта."))

    def __str__(self):
        return f"{self.name} — {self.company.name}"

"""Company + QuerySet + предикат «кто такой продавец»."""

import pghistory
from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from accounts.constants import SELLER_COMPANY_TYPES
from core.models import Country
from core.storage import company_logo_path, get_private_storage


def seller_company_q(prefix: str = "") -> models.Q:
    """Предикат «это компания-продавец» для фильтра по СВЯЗИ.

    `prefix` — путь до Company от фильтруемой модели: `seller_company_q("company")` для
    CompanyMember, `seller_company_q("owner_company")` для Product. Без префикса — фильтр по
    самой Company (но там обычно уместнее `Company.objects.sellers()`).
    """
    field = f"{prefix}__types__code__in" if prefix else "types__code__in"
    return models.Q(**{field: SELLER_COMPANY_TYPES})


#: Типы, по которым компания работает как поставщик заказа (CAT-1, каталог «Поставщики»): продавец и изготовитель.
SUPPLIER_ROLE_TYPES = ("SUPPLIER", "MANUFACTURER")


def supplier_role_q(prefix: str = "") -> models.Q:
    """Предикат «у компании есть роль поставщика»: тип поставщика или изготовителя либо хотя бы одно предложение цены.

    Один на поле выбора партнёра и на заказ (СНАБ-1): компания, которую поле показывает как «поставщик» или
    «изготовитель», заказ принимает; два места, кодировавшие это отдельно, разошлись (стенд 2026-11-28).
    """
    path = f"{prefix}__" if prefix else ""
    return models.Q(**{f"{path}types__code__in": SUPPLIER_ROLE_TYPES}) | models.Q(
        **{f"{path}supplier_offers__isnull": False}
    )


def active_company_q(prefix: str = "") -> models.Q:
    """«Компания в обороте» — не архивирована.

    Отдельный предикат, потому что архив обязан снимать компанию с ВСЕХ рабочих поверхностей
    сразу. Вкручивать `is_active=True` по местам вызова нельзя: ровно так родился инцидент
    #436, когда два места кодировали одно понятие и разошлись.
    """
    field = f"{prefix}__is_active" if prefix else "is_active"
    return models.Q(**{field: True})


class CompanyQuerySet(models.QuerySet):
    """Публичный словарь выборок по компаниям — импортируется другими приложениями."""

    def sellers(self):
        """Компании, работающие на стороне продавца.

        `.distinct()` обязателен: `types` — M2M, и фильтр по нему размножает строки, если у
        компании несколько подходящих типов.

        Архивные сюда НЕ попадают: подбор продавцов — рабочая поверхность.
        """
        return self.filter(seller_company_q() & active_company_q()).distinct()

    def order_suppliers(self):
        """Кому можно адресовать заказ партнёру: активная компания с ролью поставщика (`supplier_role_q`).

        Свою компанию вызывающий исключает сам (`core.tenant`): здесь её id неизвестен."""
        return self.filter(supplier_role_q() & active_company_q()).distinct()

    def active(self):
        """Компании в обороте (Odoo: список по умолчанию скрывает архив)."""
        return self.filter(active_company_q())

    def archived(self):
        """Архивные — их видно по явному фильтру, как «Archived» в Odoo."""
        return self.filter(is_active=False)


@pghistory.track()  # G6: audit engineer (Unfold superuser) edits — types, requisites
class Company(models.Model):
    """
    Юридическое лицо / Организация.
    Одна компания может быть одновременно и поставщиком, и клиентом (через M2M types).
    """

    name = models.CharField(
        max_length=255,
        db_index=True,
        verbose_name=_("Название"),
        help_text=_("Полное наименование организации"),
    )
    # INN may be unknown when the back office first records a counterparty.
    # null=True keeps the unique index valid for many INN-less companies
    # (Postgres treats NULLs as distinct); the regex validator still runs once
    # an INN is actually provided.
    inn = models.CharField(
        max_length=20,
        unique=True,
        null=True,
        blank=True,
        db_index=True,
        validators=[RegexValidator(settings.INN_VALIDATION_REGEX, _("Некорректный формат ИНН."))],
        verbose_name=_("ИНН"),
        help_text=_("Идентификационный номер налогоплательщика"),
    )
    # Иностранный контрагент (CAT-1, COUNTERPARTY-CABINET «Международный»): ИНН РУз у него нет — рег. номер страны
    # регистрации. Не уникален глобально: номера разных стран пересекаются; дубль ловит создание по паре (страна, номер).
    registration_number = models.CharField(
        max_length=64,
        blank=True,
        default="",
        db_index=True,
        verbose_name=_("Рег. номер (нерезидент)"),
        help_text=_("Регистрационный номер в стране регистрации — для компаний без ИНН РУз"),
    )
    # Валюта, в которой контрагент выставляет цены (CAT-1): подставляется в строки прайса без колонки «Валюта».
    default_currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("Валюта цен"),
        help_text=_("Валюта прайса поставщика по умолчанию"),
    )
    # INN as STATED for an offline client recorded from the client book — NOT unique (the
    # client-book search-before-create dedups by it). The canonical, unique `inn` above is
    # filled on the company card.
    stated_inn = models.CharField(
        max_length=20,
        blank=True,
        db_index=True,
        verbose_name=_("ИНН (со слов, до проверки)"),
        help_text=_("ИНН клиента, указанный при заведении в клиентской базе"),
    )
    # Согласие на обработку данных, как пришло из CRM при передаче клиента (FIX-31, I-13): время и версия текста.
    # ERP их не выдумывает и не подставляет; пусто — компания заведена сотрудником, согласия в ERP нет.
    consent_given_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Согласие дано"),
        help_text=_("Когда клиент дал согласие на обработку данных (из CRM при передаче клиента)"),
    )
    consent_version = models.CharField(
        max_length=64,
        blank=True,
        default="",
        verbose_name=_("Версия согласия"),
        help_text=_("Версия текста согласия, которое дал клиент (из CRM при передаче клиента)"),
    )
    types = models.ManyToManyField(
        "parties.CompanyType",
        related_name="companies",
        blank=True,
        verbose_name=_("Роли на платформе"),
        help_text=_("Роли компании: клиент, поставщик, производитель"),
    )
    has_iso9001 = models.BooleanField(
        default=False,
        verbose_name=_("ISO 9001"),
        help_text=_("Имеется сертификат качества ISO 9001"),
    )
    trust_score = models.PositiveIntegerField(
        default=0,
        verbose_name=_("Индекс доверия"),
        help_text=_("Рейтинг доверия поставщика (0-100)"),
    )
    country = models.ForeignKey(
        Country,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="companies",
        verbose_name=_("Страна"),
        help_text=_("Страна регистрации юридического лица"),
    )

    # Реквизиты
    legal_address = models.TextField(
        blank=True,
        verbose_name=_("Юридический адрес"),
        help_text=_("Полный юридический адрес организации"),
    )
    bank_account = models.CharField(
        max_length=50,
        blank=True,
        verbose_name=_("Расчётный счёт"),
        help_text=_("Номер расчётного счёта в банке"),
    )
    mfo = models.CharField(
        max_length=10,
        blank=True,
        verbose_name=_("МФО"),
        help_text=_("Межфилиальный оборот (код банка)"),
    )
    bank_details = models.TextField(
        blank=True,
        verbose_name=_("Банковские реквизиты"),
        help_text=_("Полные банковские реквизиты клиента (для портала и документов)"),
    )
    language = models.CharField(
        max_length=10,
        default="ru",
        choices=[("ru", "RU"), ("uz", "UZ"), ("en", "EN")],
        verbose_name=_("Язык документов"),
    )
    contact_person = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Контактное лицо"),
        help_text=_("ФИО ответственного представителя компании"),
    )
    phone = models.CharField(
        max_length=50,
        blank=True,
        verbose_name=_("Телефон"),
        help_text=_("Контактный телефон компании"),
    )
    email = models.EmailField(
        blank=True,
        verbose_name=_("Email"),
        help_text=_("Основной email компании для уведомлений"),
    )
    website = models.URLField(
        max_length=255,
        blank=True,
        verbose_name=_("Веб-сайт"),
        help_text=_("Адрес корпоративного сайта"),
    )
    logo = models.ImageField(
        upload_to=company_logo_path,
        storage=get_private_storage,
        null=True,
        blank=True,
        verbose_name=_("Логотип"),
        help_text=_("Логотип компании для отображения на платформе"),
    )
    # False = an "offline" client a seller created in their CRM (no platform login yet).
    # Flips to True when a real user joins the company (signal / invite-accept). Lets the
    # UI and queries distinguish a rep-created account from a self-registered one.
    is_registered = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name=_("Зарегистрирована на платформе"),
        help_text=_("False — клиент заведён продавцом вручную (без входа в систему)"),
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("Дата регистрации"),
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name=_("Дата обновления"),
    )

    # ── Архив (паттерн Odoo Archive) ────────────────────────────────────────────────────
    # Компанию с историей удалить нельзя ни в одном эталоне; из оборота её выводит архив.
    # Флаг живёт РЯДОМ с предикатами выборок выше, а не по местам вызова: иначе повторился
    # бы инцидент #436 — компания не видна покупателю, снять её он не может, а в
    # маршрутизацию она уходит.
    is_active = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name=_("В обороте"),
        help_text=_("False — компания архивирована: скрыта из подбора и справочников, история сохранена"),
    )
    archived_at = models.DateTimeField(null=True, blank=True, verbose_name=_("Архивирована"))
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="archived_companies",
        verbose_name=_("Кто архивировал"),
    )
    archived_reason = models.TextField(blank=True, default="", verbose_name=_("Причина архивации"))

    # ── Не работать (план Х-8) ──────────────────────────────────────────────────────────────────
    # Отметка — факты: когда, кем и почему поставлена. Действует, пока не снята и не вышла `do_not_work_until`;
    # «действует ли» считает `parties.do_not_work.is_marked`, отдельного флага нет (статус из фактов).
    do_not_work_at = models.DateTimeField(null=True, blank=True, verbose_name=_("Не работать с"))
    do_not_work_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("Кто отметил «Не работать»"),
    )
    do_not_work_reason = models.TextField(blank=True, default="", verbose_name=_("Причина «Не работать»"))
    do_not_work_until = models.DateField(null=True, blank=True, verbose_name=_("«Не работать» до"))

    # ── «Тестовая» (ТЕСТ-1, DECISIONS 2026-11-27) ───────────────────────────────────────────────
    # Тестовая компания ничего не теряет: уходит из рабочих списков, счётчиков, панелей и отчётов (`parties.test_companies`),
    # видна по фильтру «Тестовые»; кабинет, письма и уведомления у неё работают как у любой.
    is_test = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name=_("Тестовая"),
        help_text=_("Тестовая компания не попадает в рабочие списки, счётчики и отчёты"),
    )

    # ── «Не клиент» (КОНТР-1б) ──────────────────────────────────────────────────────────────────
    # Роль клиента снята сотрудником, потому что компанию завели клиентом по ошибке. Факты, а не флаг: когда и кто.
    # Сделки, созданные ПОСЛЕ этого момента, снова делают компанию клиентом (`accounts.services.clients.client_book_q`);
    # прежние сделки роль не возвращают. Тип `CLIENT` вернёт любой процесс, который его ставит (принятое КП).
    client_role_removed_at = models.DateTimeField(null=True, blank=True, verbose_name=_("Роль клиента снята"))
    client_role_removed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("Кто снял роль клиента"),
    )

    objects = models.Manager.from_queryset(CompanyQuerySet)()

    class Meta:
        verbose_name = _("Компания")
        verbose_name_plural = _("Компании")
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.inn})"

    @property
    def document_profile(self):
        """Get-or-create the company's branded document profile (КП / договор requisites).

        Lazily materialised so every company has a profile object to render from; the
        seller fills it in once via the OWNER endpoint. Cheap OneToOne reverse lookup.
        """
        from .document_profile import CompanyDocumentProfile

        profile = CompanyDocumentProfile.objects.filter(company=self).first()
        if profile is None:
            profile = CompanyDocumentProfile.objects.create(company=self)
        return profile

    @property
    def settings(self):
        """Get-or-create the company's КП-defaults + numbering settings row.

        Lazily materialised so every company has a settings object to read from; the
        seller fills it in via the OWNER endpoint. Cheap OneToOne reverse lookup.
        """
        from .company_settings import CompanySettings

        row = CompanySettings.objects.filter(company=self).first()
        if row is None:
            row = CompanySettings.objects.create(company=self)
        return row

    @property
    def formatted_bank_details(self) -> str:
        """Реквизиты основного счёта в сумах одной строкой (кабинет); счета — один источник (ADR-0028 п. 3)."""
        from accounts.services.bank_accounts import bank_details_text

        return bank_details_text(self)

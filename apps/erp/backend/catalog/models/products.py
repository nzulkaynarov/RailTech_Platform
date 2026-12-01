from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from catalog.constants import FulfillmentPolicy, PriceVisibility
from core.models.provenance import ProvenanceMixin
from core.storage import get_private_storage, get_public_storage, product_document_path, product_image_path
from master_data.models import Currency, UnitOfMeasure

# ────────────────────────────────────────────
# Справочники модуля Catalog
# ────────────────────────────────────────────


def next_sku(prefix: str) -> str:
    """Next sequential article `GD-00001` from a locked per-prefix counter (no random part).

    The counter lives in DocumentSequence (doc_type `SKU-<prefix>`, never reset). Candidates that are already
    taken (imported or hand-typed articles) are skipped, so the unique constraint is never hit.
    """
    from django.db import transaction
    from documents.models import DocumentSequence

    with transaction.atomic():
        seq = DocumentSequence.objects.select_for_update().get_or_create(
            company=None,
            doc_type=f"SKU-{prefix}"[:16],
            period="ALL",
            defaults={"year": timezone.now().year},
        )[0]
        while True:
            seq.last_value += 1
            candidate = f"{prefix}-{seq.last_value:05d}"
            if not Product.objects.filter(sku=candidate).exists():
                break
        seq.save(update_fields=["last_value"])
    return candidate


# ────────────────────────────────────────────
# Эталонный товар (PIM)
# ────────────────────────────────────────────


class Product(ProvenanceMixin, models.Model):
    """
    Эталонная карточка товара (Product Information Management).

    Содержит ТОЛЬКО справочные данные: что это за товар, какие у него
    характеристики, кто производитель, к какому оборудованию относится.

    Коммерческие условия (цена, наличие, сроки) вынесены в SupplierOffer.
    """

    name = models.CharField(
        max_length=255,
        db_index=True,
        verbose_name=_("Наименование"),
        help_text=_("Полное наименование товара"),
    )
    name_key = models.CharField(
        max_length=255,
        blank=True,
        default="",
        editable=False,
        verbose_name=_("Ключ имени"),
        help_text=_("СЦ-10: имя без регистра, пунктуации и латинских двойников — поиск той же позиции"),
    )
    sku = models.CharField(
        max_length=50,
        unique=True,
        db_index=True,
        blank=True,
        verbose_name=_("Артикул (SKU)"),
        help_text=_("Внутренний артикул (генерируется автоматически: GD-00001)"),
    )
    previous_sku = models.CharField(
        max_length=50,
        blank=True,
        default="",
        db_index=True,
        editable=False,
        verbose_name=_("Прежний артикул"),
        help_text=_("Артикул до перенумерации (СЦ-5): поиск по каталогу находит карточку и по нему"),
    )
    description = models.TextField(
        blank=True,
        verbose_name=_("Описание"),
        help_text=_("Подробное описание товара для каталога"),
    )

    # Справочные связи
    domain_type = models.ForeignKey(
        "catalog.DomainType",
        on_delete=models.PROTECT,
        related_name="products",
        null=True,
        blank=True,
        db_index=True,
        verbose_name=_("Тип домена"),
        help_text=_("Домен каталога: товары или услуги"),
    )
    status = models.ForeignKey(
        "catalog.ProductStatus",
        on_delete=models.PROTECT,
        related_name="products",
        null=True,
        blank=True,
        verbose_name=_("Статус"),
        help_text=_("Статус жизненного цикла: черновик, опубликован, архив"),
    )
    category = models.ForeignKey(
        "catalog.Category",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="products",
        verbose_name=_("Категория"),
        help_text=_("Категория товара в иерархии каталога"),
    )
    uom = models.ForeignKey(
        UnitOfMeasure,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="products",
        verbose_name=_("Единица измерения"),
        help_text=_("Базовая единица измерения (шт, кг, м)"),
    )
    # DEPRECATED (F5.2): conflated two roles — tenancy/ownership AND OEM. Ownership
    # moved to `owner_company`, OEM moved to `brand` (catalog.Manufacturer). No code
    # reads/writes this anymore; kept nullable for one release, dropped in a follow-up
    # migration (roadmap contract-phase). Do NOT use in new code.
    manufacturer = models.ForeignKey(
        "parties.Company",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="manufactured_products",
        verbose_name=_("Производитель (DEPRECATED)"),
        help_text=_("УСТАРЕЛО — заменено на owner_company (владелец) + brand (OEM)."),
    )
    # Tenancy: the platform company that owns/created this catalog card (the seller).
    # Drives the "see my own unpublished products" scoping; NOT the OEM (that's `brand`).
    owner_company = models.ForeignKey(
        "parties.Company",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="owned_products",
        db_index=True,
        verbose_name=_("Компания-владелец"),
        help_text=_("Продавец/поставщик, создавший карточку (мультитенантность PIM)."),
    )
    # CAT-1: по данным какого поставщика заведена карточка (загрузка прайса). Прайс этого поставщика её поля обновляет,
    # прайс другого — только предлагает изменения (`ProductFieldProposal`). Пусто — карточку завёл сотрудник.
    source_supplier = models.ForeignKey(
        "parties.Company",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sourced_products",
        verbose_name=_("Заведена по данным поставщика"),
        help_text=_("Поставщик, из прайса которого создана карточка"),
    )
    brand = models.ForeignKey(
        "catalog.Manufacturer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="products",
        verbose_name=_("Производитель (бренд)"),
        help_text=_("Бренд/производитель из справочника (OEM). Канонический для PIM."),
    )
    manufacturer_part_number = models.CharField(
        max_length=120,
        blank=True,
        db_index=True,
        verbose_name=_("Артикул производителя (MPN)"),
        help_text=_("Заводской артикул. Ключ дедупликации PIM: бренд + артикул."),
    )

    # Технические характеристики
    gost_drawing = models.CharField(
        max_length=100,
        blank=True,
        db_index=True,
        verbose_name=_("ГОСТ / Чертёж"),
        help_text=_("Номер ГОСТ или чертежа"),
    )
    # ТНВЭД / HS-код — постоянный дом кода товара (PIM). Один раз внесли в карточку →
    # больше не ищем заново. КП наследует и замораживает его в QuoteItem.hs_code.
    hs_code = models.CharField(
        max_length=14,
        blank=True,
        default="",
        db_index=True,
        verbose_name=_("Код ТНВЭД"),
        help_text=_("Код товарной номенклатуры ВЭД (ТНВЭД/HS). Хранится в карточке, чтобы не искать заново."),
    )
    # План 1.8: МХИК (ИКПУ) — код товара в классификаторе Налогового комитета для счетов-фактур. Подбирается из
    # классификатора tasnif.soliq.uz или вводится вручную; название, единица и упаковка — оттуда же.
    mxik_code = models.CharField(
        max_length=17,
        blank=True,
        default="",
        db_index=True,
        verbose_name=_("Код МХИК"),
        help_text=_("17 цифр кода МХИК (ИКПУ) из классификатора Налогового комитета."),
    )
    mxik_name = models.CharField(max_length=500, blank=True, default="", verbose_name=_("Название по МХИК"))
    mxik_unit = models.CharField(max_length=100, blank=True, default="", verbose_name=_("Единица по МХИК"))
    mxik_package = models.CharField(max_length=200, blank=True, default="", verbose_name=_("Упаковка по МХИК"))
    # CAT-CARD-1: страна происхождения и гарантия карточки. Пусто — показывается страна бренда / срок компании
    # (`catalog.desk.items.effective_origin`, `effective_warranty`); в КП гарантию по-прежнему берёт настройка компании.
    country_of_origin = models.ForeignKey(
        "core.Country",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="origin_products",
        verbose_name=_("Страна происхождения"),
        help_text=_("Пусто — страна бренда"),
    )
    warranty_months = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        verbose_name=_("Гарантия (мес.)"),
        help_text=_("Пусто — срок по умолчанию компании"),
    )
    warranty_terms = models.TextField(blank=True, default="", verbose_name=_("Условия гарантии"))
    specifications = models.JSONField(
        default=dict,
        blank=True,
        verbose_name=_("Технические параметры"),
        help_text=_("Динамические характеристики в формате ключ: значение"),
    )

    # ── Опубликованный слой (M1-ERP-07, BUSINESS §10.1) ──────────────────────────
    #
    # Одна карточка — два слоя. Внутренний (поставщики, закупочные цены, остатки количеством,
    # себестоимость) живёт в предложениях поставщиков и никогда не покидает бэк-офис.
    # Опубликованный — то, что видят клиент и бот: имя, описание, характеристики, единица,
    # фото, цена-витрина ИЛИ «по запросу», наличие как статус. Его отдаёт ТОЛЬКО
    # `catalog.published.project()` — белым списком полей.
    fulfillment_policy = models.CharField(
        max_length=16,
        choices=FulfillmentPolicy.choices,
        blank=True,
        default="",
        verbose_name=_("Политика исполнения"),
        help_text=_("Только для услуг: фикс, по этапам или по времени. У товара — пусто."),
    )
    price_visibility = models.CharField(
        max_length=16,
        choices=PriceVisibility.choices,
        blank=True,
        default="",
        verbose_name=_("Видимость цены"),
        help_text=_("Пусто — по политике каталога компании (по умолчанию «по запросу»)."),
    )
    list_price = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0"))],
        verbose_name=_("Цена-витрина"),
        help_text=_("Цена для клиента в кабинете. Не себестоимость и не цена поставщика."),
    )
    list_price_currency = models.ForeignKey(
        Currency,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("Валюта цены-витрины"),
    )
    # НДС позиции, % (D2-3, SPEC-v3 §7.4): пусто — ставка компании по умолчанию (`CompanySettings.default_vat_rate`).
    # Во внутренний слой: опубликованный слой (`catalog.published`, белый список) поле не отдаёт.
    vat_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0"))],
        verbose_name=_("НДС, %"),
        help_text=_("Пусто — ставка компании по умолчанию."),
    )

    # ── Провенанс кандидата (волна A номенклатуры) ───────────────────────────────
    #
    # Позиция, которой нет в каталоге, — норма для рынка запчастей по чертежам (SAP зовёт это
    # one-time material). Но она не должна оставаться сиротой: замер 03-08 показал, что 90 из
    # 98 строк КП шли мимо каталога, а введённые продавцом ТН ВЭД и сроки умирали вместе с КП.
    #
    # Эталон — catalog enablement из Ariba/Coupa: free-text позиция уходит в очередь, и из
    # повторяющихся рождаются каталожные карточки. Поэтому карточка помнит, ОТКУДА пришла и
    # СКОЛЬКО раз её спрашивали: очередь сортируется по спросу, и продавец сначала описывает
    # то, что окупится быстрее.
    source_deal = models.ForeignKey(
        "sales.Deal",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="catalog_candidates",
        verbose_name=_("Заявка-источник"),
        help_text=_("Заявка, из строки которой родилась карточка (провенанс кандидата)."),
    )
    demand_count = models.PositiveIntegerField(
        default=0,
        db_index=True,
        verbose_name=_("Сколько раз спрашивали"),
        help_text=_("Число КП, где встретилась эта позиция. Очередь наполнения сортируется по нему."),
    )
    last_requested_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Последний запрос"),
        help_text=_("Когда позицию спрашивали в последний раз."),
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("Дата создания"),
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name=_("Дата обновления"),
    )

    #: Derived or counter fields are not part of the per-field journal (IMP-1v).
    provenance_untracked = ("name_key", "demand_count", "last_requested_at")

    class Meta(ProvenanceMixin.Meta):
        verbose_name = _("Товар (PIM)")
        verbose_name_plural = _("Каталог: Товары (PIM)")
        ordering = ["name"]
        indexes = [models.Index(fields=["owner_company", "name_key"], name="catalog_prod_owner_namekey")]
        # NOTE: GIN trigram indexes for Smart Match (TrigramSimilarity on name and
        # gost_drawing) are created in migration 0006 via raw SQL, NOT declared here.
        # They depend on the pg_trgm extension; keeping them out of model state means
        # the test suite's --nomigrations schema build does not require the extension.

    def __str__(self):
        return f"{self.name} [{self.sku}]" if self.sku else self.name

    def clean(self):
        super().clean()
        # Цена без валюты — не цена (контракт портала: Money = amount + currency).
        if self.list_price is not None and self.list_price_currency_id is None:
            from django.core.exceptions import ValidationError

            raise ValidationError({"list_price_currency": "LIST_PRICE_CURRENCY_REQUIRED"})

    @property
    def is_service(self) -> bool:
        return getattr(self.domain_type, "code", None) == "SERVICES"

    def _normalize_fulfillment_policy(self, update_fields) -> None:
        """Политика исполнения следует за типом карточки, а не за формой.

        Услуга без политики получает «фикс» (самый частый случай, Odoo: fixed price по
        умолчанию), у товара политика всегда пустая — иначе смена «услуга → товар» оставляла бы
        висящие «этапы». Частичное сохранение без `fulfillment_policy` в `update_fields` поле не
        трогает: его значение туда не попало бы.
        """
        if update_fields is not None and "fulfillment_policy" not in update_fields:
            return
        if self.is_service:
            self.fulfillment_policy = self.fulfillment_policy or FulfillmentPolicy.FIXED
        else:
            self.fulfillment_policy = ""

    def save(self, *args, **kwargs):
        self._require_provenance()  # до full_clean: нет начала — ProvenanceRequired, а не «поле обязательно»
        # Статус — часть жизненного цикла, а не необязательный ярлык: у 5 из 8 карточек он был
        # пуст, и «черновик / опубликован / архив» существовал только на бумаге. Новая карточка
        # рождается ЧЕРНОВИКОМ (Akeneo/Pimcore: запись входит в workflow, а не появляется сразу
        # в канале). `get`, а не `get_or_create` — справочник создаётся миграцией (Rule 1), и
        # молчаливое досоздание маскировало бы незапущенную миграцию.
        if self.status_id is None:
            from catalog.models import ProductStatus

            self.status = ProductStatus.objects.get(code="DRAFT")
        if not self.sku:
            prefix = self.domain_type.sku_prefix if self.domain_type else "RT"
            self.sku = next_sku(prefix)
        self._normalize_fulfillment_policy(kwargs.get("update_fields"))
        self._refresh_name_key(kwargs)
        self.full_clean()
        super().save(*args, **kwargs)

    def _refresh_name_key(self, kwargs) -> None:
        """Ключ имени следует за именем (СЦ-10), в том числе при `save(update_fields=["name"])`."""
        from catalog.naming import name_key

        self.name_key = name_key(self.name)
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and "name" in update_fields and "name_key" not in update_fields:
            kwargs["update_fields"] = [*update_fields, "name_key"]


# ────────────────────────────────────────────
# Медиа-файлы товаров
# ────────────────────────────────────────────


class ProductImage(models.Model):
    """Галерея фото товара."""

    product = models.ForeignKey(
        "catalog.Product",
        on_delete=models.CASCADE,
        related_name="images",
        verbose_name=_("Товар"),
    )
    image = models.ImageField(
        upload_to=product_image_path,
        storage=get_public_storage,
        null=True,
        blank=True,
        verbose_name=_("Изображение"),
        help_text=_("Файл фотографии товара"),
    )
    image_url = models.URLField(
        max_length=500,
        null=True,
        blank=True,
        verbose_name=_("URL изображения"),
        help_text=_("Внешняя ссылка на фото (если файл не загружен)"),
    )
    is_main = models.BooleanField(
        default=False,
        verbose_name=_("Главное фото"),
        help_text=_("Отображается первым в карточке товара"),
    )
    alt_text = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Alt-текст"),
        help_text=_("Альтернативный текст для SEO и доступности"),
    )
    sort_order = models.PositiveIntegerField(
        default=0,
        verbose_name=_("Порядок сортировки"),
    )

    class Meta:
        verbose_name = _("Фото товара")
        verbose_name_plural = _("Фото товаров")
        ordering = ["-is_main", "sort_order"]

    def __str__(self):
        return f"Image for {self.product.name}"


class ProductDocument(models.Model):
    """Технические документы (паспорта, сертификаты ГОСТ).

    Файл — в приватном бакете `erp-private` (S0-9): документ товара не публичный, `/media/products/<id>/docs/*`
    не открывается; сотрудник скачивает его через `GET catalog/products/{id}/download-document/{doc_id}/`."""

    product = models.ForeignKey(
        "catalog.Product",
        on_delete=models.CASCADE,
        related_name="documents",
        verbose_name=_("Товар"),
    )
    file = models.FileField(
        upload_to=product_document_path,
        storage=get_private_storage,
        null=True,
        blank=True,
        verbose_name=_("Файл"),
        help_text=_("Загруженный документ (PDF, DOCX)"),
    )
    file_url = models.URLField(
        max_length=500,
        null=True,
        blank=True,
        verbose_name=_("URL документа"),
        help_text=_("Внешняя ссылка на документ (если файл не загружен)"),
    )
    name = models.CharField(
        max_length=255,
        verbose_name=_("Название документа"),
        help_text=_("Напр: Паспорт изделия, Сертификат ГОСТ"),
    )
    uploaded_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("Дата загрузки"),
    )

    class Meta:
        verbose_name = _("Документ товара")
        verbose_name_plural = _("Документы товаров")

    def __str__(self):
        return f"{self.name} — {self.product.name}"

"""Полнота карточки товара: готовность ВЫЧИСЛЯЕТСЯ, а не назначается кнопкой.

Эталон — Akeneo PIM: карточка готова к каналу не тогда, когда кто-то нажал «опубликовать», а
когда заполнены обязательные для этого канала атрибуты; процент полноты виден пользователю и
сам объясняет, что делать дальше. Pimcore выражает то же через workflow с условиями перехода.

У нас это заменяет ручное благословение платформы: до волны A опубликовать карточку мог ТОЛЬКО
платформенный оператор (`bulk_publish` под `IsPlatformAdmin`) — продавец не мог выпустить в
каталог даже собственный товар. Теперь публикует владелец, а роль «проверяющего» играет
детерминированный порог.

Набор обязательного зависит от домена: у ж/д запчасти без ГОСТ/чертежа или артикула нет
идентичности, а у услуги их не бывает вовсе.
"""

from __future__ import annotations

from django.utils.translation import gettext_lazy as _

#: Размер пачки для догрузки m2m в `summarize_completeness`. Держит `IN (...)` в разумных
#: рамках на импорте в десятки тысяч строк, оставляя цену «запросов на карточку» нулевой.
COMPLETENESS_BATCH = 500


def hs_digits(product) -> str:
    """Нормализация кода карточки к ключу справочника — только цифры (как в `validate_hs_code`)."""
    return "".join(ch for ch in (product.hs_code or "") if ch.isdigit())


#: Домен → список обязательных требований. Каждое требование: (код, подпись, проверка).
#: Код нужен интерфейсу, чтобы сказать «не хватает: категория, ТН ВЭД» на языке пользователя.
#: Проверка получает ВТОРЫМ аргументом `CompletenessContext` — справочные факты, общие для всей
#: страницы списка (см. ниже, почему это не деталь реализации, а часть контракта).
_NAME = ("name", _("Наименование"), lambda p, ctx: bool((p.name or "").strip()))
_UOM = ("uom", _("Единица измерения"), lambda p, ctx: p.uom_id is not None)
_CATEGORY = ("category", _("Категория"), lambda p, ctx: p.category_id is not None)


def _hs_is_current(product, ctx) -> bool:
    """Код заполнен И не выведен из редакции классификатора.

    Паттерн SAP-переклассификации: после автосинка закрытый код перестаёт удовлетворять
    требованию полноты, карточка возвращается в очередь наполнения с конкретной подсказкой —
    а не тихо наследует мёртвый код в новые КП. При пустом справочнике любой код считается
    действующим (работа без данных не блокируется).

    Вердикт берётся из ПАКЕТНО загруженного контекста, а не из `validate_hs_code` на строку:
    последний стоил два запроса (`exists()` + `filter(code=...)`) на КАЖДУЮ карточку списка.
    """
    if not hs_digits(product):
        return False
    if not ctx.hs_classifier_populated:
        return True
    return hs_digits(product) in ctx.current_hs_codes


#: Минимальная длина международного кода товара (ТН ВЭД, 6 цифр): его знает и иностранный поставщик.
HS_MIN_DIGITS = 6
#: Полная длина национального кода ТН ВЭД: его выставляет наш сотрудник по классификатору.
HS_FULL_DIGITS = 10


def _hs_has_format(product, ctx) -> bool:
    """Для публикации — только формат: не меньше 6 цифр. Членство в классификаторе не требуется (МХИК-1)."""
    return len(hs_digits(product)) >= HS_MIN_DIGITS


def _hs_full_confirmed(product, ctx) -> bool:
    """К продаже: полный 10-значный код есть и действует в классификаторе."""
    return len(hs_digits(product)) >= HS_FULL_DIGITS and _hs_is_current(product, ctx)


_HS = ("hs_code", _("Код товара (от 6 цифр)"), _hs_has_format)
#: Пункты «к продаже» (МХИК-1): МХИК появляется после растаможки, местный сертификат получаем мы при ввозе, полный
#: национальный код ставит наш сотрудник. Показываются отдельным списком, публикацию и процент не трогают.
_HS_FULL = ("hs_full", _("Полный код ТН ВЭД из классификатора"), _hs_full_confirmed)
_MXIK = ("mxik_code", _("Код МХИК (ИКПУ)"), lambda p, ctx: bool((p.mxik_code or "").strip()))
#: Коды, без которых публикация закрыта при любом пороге полноты: код товара ввозимого позиции (включает политика компании).
_HARD_CODES = frozenset({"hs_code"})
_IDENTITY = (
    "identity",
    _("Артикул производителя или ГОСТ/чертёж"),
    lambda p, ctx: bool((p.manufacturer_part_number or "").strip() or (p.gost_drawing or "").strip()),
)

REQUIREMENTS_BY_DOMAIN: dict[str, tuple] = {
    # Товары: наименование, ед. изм., категория, ТН ВЭД.
    "GENERAL_GOODS": (_NAME, _UOM, _CATEGORY, _HS),
    # Услуги: ни артикула, ни ТН ВЭД не бывает.
    "SERVICES": (_NAME, _UOM, _CATEGORY),
}
#: Домен не указан (карточка-кандидат в самом начале пути) — спрашиваем общий минимум.
DEFAULT_REQUIREMENTS = (_NAME, _UOM, _CATEGORY, _HS)


def _conformity_doc(product, ctx) -> bool:
    """Если категория требует документ соответствия — у товара есть действующий документ с номером (CAT-CARD-1).

    Документ подходит, когда его вид «имеет срок действия» или это сертификат/декларация (`CONFORMITY_KIND_CODES`), номер
    заполнен, срок «действует до» не прошёл (пусто — бессрочно). Какие категории требуют такой документ — данные категории
    (`Category.requires_conformity_doc`), в коде отраслей нет. Для категорий без требования проверка всегда выполнена.
    """
    if getattr(product, "category_id", None) not in ctx.conformity_categories:
        return True
    return product.pk in ctx.products_with_conformity_doc


_CONFORMITY = (
    "conformity_doc",
    _("Действующий документ соответствия с номером"),
    _conformity_doc,
)


#: Цена-витрина обязательна, только когда цену видно клиенту (политика `cabinet`): карточка
#: «по запросу» без цены полна, а «цена в кабинете» без цены — нет (M1-ERP-07, BUSINESS §10.1).
_LIST_PRICE = ("list_price", _("Цена-витрина"), lambda p, ctx: p.list_price is not None)


def requirements_for(product, ctx: "CompletenessContext | None" = None) -> tuple:
    domain_code = getattr(getattr(product, "domain_type", None), "code", None)
    requirements = REQUIREMENTS_BY_DOMAIN.get(domain_code, DEFAULT_REQUIREMENTS)
    from .constants import PriceVisibility
    from .policy import effective_price_visibility

    policy = ctx.policy_for(product) if ctx is not None else None
    partners = ctx.partner_visibility if ctx is not None else None
    # X-16: код товара — у ввозимого (настройка компании). МХИК, документ соответствия и полный код — «к продаже».
    if ctx is not None and (not policy.require_hs_imported or not ctx.is_imported(product)):
        requirements = tuple(req for req in requirements if req[0] != "hs_code")
    if effective_price_visibility(product, policy, partners) == PriceVisibility.CABINET:
        requirements = (*requirements, _LIST_PRICE)
    return requirements


def sale_requirements_for(product, ctx: "CompletenessContext") -> tuple:
    """Пункты «к продаже» (МХИК-1): не блокируют публикацию и не входят в процент полноты."""
    policy = ctx.policy_for(product)
    domain_code = getattr(getattr(product, "domain_type", None), "code", None)
    items: tuple = ()
    if domain_code != "SERVICES" and policy.require_hs_imported and ctx.is_imported(product):
        items = (*items, _HS_FULL)
    if policy.require_mxik:
        items = (*items, _MXIK)
    if getattr(product, "category_id", None) in ctx.conformity_categories:
        items = (*items, _CONFORMITY)
    return items


class CompletenessContext:
    """Справочные факты, ОБЩИЕ для всей пачки карточек, — считаются один раз на пачку.

    Зачем: полнота считается для КАЖДОЙ строки списка, а её требования опираются на
    справочник ТН ВЭД.
    """

    def __init__(self, products):
        self._hs_populated = None
        self.current_hs_codes: frozenset[str] = frozenset()
        # Политика каталога (видимость цен, порог публикации) — один запрос на пачку, по
        # компаниям-владельцам карточек (в ERP это одна своя компания).
        from .policy import load_policies

        self._policies = load_policies(getattr(product, "owner_company_id", None) for product in products)
        # PART-3: договорённости о цене с партнёрами-источниками карточек — тоже один запрос на пачку
        from .policy import load_partner_price_visibility

        self.partner_visibility = load_partner_price_visibility(
            getattr(product, "source_supplier_id", None) for product in products
        )

        self._load_conformity(products)
        self._load_origin(products)

        codes = {digits for digits in (hs_digits(product) for product in products) if digits}
        if not codes:
            return
        from django.utils import timezone

        from master_data.models import HSCode

        today = timezone.localdate()
        rows = list(HSCode.objects.filter(code__in=codes).values_list("code", "valid_until"))
        self.current_hs_codes = frozenset(
            code for code, valid_until in rows if not (valid_until and valid_until < today)
        )
        if rows:
            # Хоть один код страницы нашёлся — значит справочник наполнен, отдельный
            # `exists()` спрашивать не о чем.
            self._hs_populated = True

    def _load_origin(self, products) -> None:
        """Страны карточек пачки: своя страна или страна бренда (двумя запросами на пачку)."""
        from core.models import Country

        from .models import Manufacturer

        self._domestic_id = Country.objects.filter(code="UZ").values_list("pk", flat=True).first()
        brand_ids = {p.brand_id for p in products if getattr(p, "brand_id", None) and not p.country_of_origin_id}
        self._brand_country = (
            dict(Manufacturer.objects.filter(pk__in=brand_ids).values_list("pk", "country_id")) if brand_ids else {}
        )

    def is_imported(self, product) -> bool:
        """Ввозимый: страна происхождения (своя, иначе страна бренда) не Узбекистан или не указана вовсе."""
        country_id = product.country_of_origin_id or self._brand_country.get(getattr(product, "brand_id", None))
        return country_id is None or country_id != self._domestic_id

    def _load_conformity(self, products) -> None:
        """Категории с требованием документа соответствия и товары пачки, у которых такой документ есть (два запроса на пачку)."""
        from django.db.models import Q
        from django.utils import timezone

        from catalog.models import CONFORMITY_KIND_CODES, Category, DocumentKind, TechDocument

        self.conformity_categories: frozenset[int] = frozenset()
        self.products_with_conformity_doc: frozenset[int] = frozenset()
        category_ids = {product.category_id for product in products if getattr(product, "category_id", None)}
        if not category_ids:
            return
        self.conformity_categories = frozenset(
            Category.objects.filter(pk__in=category_ids, requires_conformity_doc=True).values_list("pk", flat=True)
        )
        needing = [p.pk for p in products if getattr(p, "category_id", None) in self.conformity_categories and p.pk]
        if not needing:
            return
        suitable_kinds = set(DocumentKind.objects.filter(has_validity=True).values_list("code", flat=True))
        suitable_kinds |= CONFORMITY_KIND_CODES
        today = timezone.localdate()
        found: set[int] = set()
        for start in range(0, len(needing), COMPLETENESS_BATCH):
            found |= set(
                TechDocument.objects.filter(
                    product_id__in=needing[start : start + COMPLETENESS_BATCH],
                    kind__in=suitable_kinds,
                    review_state="approved",  # документ партнёра «на проверке» или отклонённый требование не закрывает (FX-2)
                )
                .exclude(number="")
                .filter(Q(valid_until__isnull=True) | Q(valid_until__gte=today))
                .values_list("product_id", flat=True)
            )
        self.products_with_conformity_doc = frozenset(found)

    def policy_for(self, product):
        from .policy import DEFAULT_POLICY

        return self._policies.get(getattr(product, "owner_company_id", None), DEFAULT_POLICY)

    @property
    def hs_classifier_populated(self) -> bool:
        if self._hs_populated is None:
            from master_data.models import HSCode

            self._hs_populated = HSCode.objects.exists()
        return self._hs_populated


def completeness(product, ctx: CompletenessContext | None = None) -> dict:
    """`{percent, missing, sale_missing, threshold, is_publishable}` для одной карточки.

    `missing` — главное поле: процент мотивирует, а список говорит, ЧТО именно сделать. `sale_missing` — что нужно
    дальше, к продаже (МХИК, документ соответствия, полный код): публикацию и процент не трогает.

    `ctx` передаёт список: один контекст на страницу вместо справочных запросов на строку.
    Без него (одиночная карточка: детальный сериализатор, публикация) контекст строится сам.
    """
    ctx = ctx if ctx is not None else CompletenessContext([product])
    requirements = requirements_for(product, ctx)
    missing = [{"code": code, "label": str(label)} for code, label, check in requirements if not check(product, ctx)]
    filled = len(requirements) - len(missing)
    percent = round(filled * 100 / len(requirements)) if requirements else 100
    # Порог публикации — политика каталога компании (M1-ERP-07): по умолчанию 100 % («всё
    # обязательное»), ниже — осознанное решение администратора. Без имени не публикуется никогда.
    threshold = ctx.policy_for(product).publish_threshold
    has_name = not any(item["code"] == "name" for item in missing)
    # Код ввозимого товара не «добирается» процентами полноты — без него публикации нет (в списке он лишь когда нужен).
    has_hard = any(item["code"] in _HARD_CODES for item in missing)
    sale_missing = [
        {"code": code, "label": str(label)}
        for code, label, check in sale_requirements_for(product, ctx)
        if not check(product, ctx)
    ]
    return {
        "percent": percent,
        "missing": missing,
        "sale_missing": sale_missing,
        "threshold": threshold,
        "is_publishable": has_name and not has_hard and percent >= threshold,
    }


def summarize_completeness(products, waived: dict | None = None) -> dict:
    """Сводка по ПАЧКЕ карточек: `{unpublishable, missing_breakdown}`.

    Зачем отдельная функция: массовая загрузка прайс-листа создаёт тысячи черновиков, и
    единственный честный ответ продавцу — «столько-то из них опубликовать нельзя, и вот чего
    им не хватает». Считать это надо ТЕМИ ЖЕ правилами, что и порог публикации, иначе отчёт
    начнёт расходиться с кнопкой «Опубликовать» (Akeneo показывает полноту тем же движком,
    которым закрывает канал).

    Цена в запросах не растёт со строками: один `CompletenessContext` на всю пачку +
    пакетная догрузка `equipment_groups` вместо `.exists()` на карточку.

    `waived` — `{pk: коды}`: пункты, которые у этой карточки дополнит не тот, кто читает сводку (категорию, не узнанную
    в прайсе партнёра, ставит сотрудник).
    """
    products = [product for product in products if product is not None]
    if not products:
        return {"unpublishable": 0, "missing_breakdown": []}

    ctx = CompletenessContext(products)
    counts: dict[str, int] = {}
    labels: dict[str, str] = {}
    unpublishable = 0
    for product in products:
        report = completeness(product, ctx)
        skipped = (waived or {}).get(product.pk, ())
        missing = [item for item in report["missing"] if item["code"] not in skipped]
        if report["is_publishable"] or not missing:
            continue
        unpublishable += 1
        for item in missing:
            counts[item["code"]] = counts.get(item["code"], 0) + 1
            labels[item["code"]] = item["label"]

    breakdown = [{"code": code, "label": labels[code], "count": count} for code, count in counts.items()]
    breakdown.sort(key=lambda item: (-item["count"], item["code"]))
    return {"unpublishable": unpublishable, "missing_breakdown": breakdown}

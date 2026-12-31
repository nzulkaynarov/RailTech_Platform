"""Шаблон каталожного импорта: endpoint выгрузки .xlsx на языке того, кто скачивает (ru / uz / en).

Вынесено из views_imports.py в волну R5b — тот перерос предел в 500 строк. Прежние точки
импорта живы: views_imports.py и фасад sourcing/views.py ре-экспортируют всё отсюда.
Заголовки всех трёх языков распознаёт движок (`price_columns.TEMPLATE_HEADERS`).
"""

from django.http import HttpResponse
from django.utils.translation.trans_real import parse_accept_lang_header
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from core.i18n import resolve_user_language

from .price_columns import FIELDS, LANGUAGES, TEMPLATE_HEADERS
from .price_names import (
    DOMAIN_NAMES,
    EXAMPLES,
    KINDS,
    REFERENCE_HEADERS,
    REFERENCE_SHEETS,
    SHEETS,
    STOCK_NAMES,
    UNIT_NAMES,
    directory_name,
)

# Russian headers are the canonical row keys of the import window and of the AI reader (`ai/services/price_list.py`).
# «Категория», «Код ТН ВЭД» и «Направление» — не украшение шапки: без них порог публикации
# (catalog/completeness.py) не пропускает НИ ОДНУ загруженную карточку, и прайс-лист на 3000
# строк превращался в 3000 черновиков, каждый из которых надо было дозаполнять руками.
CATALOG_TEMPLATE_HEADERS = list(TEMPLATE_HEADERS["ru"])


def _template_example(language: str, categories, domains) -> list:
    """Пример строки с ЖИВЫМИ значениями справочников — чтобы его можно было импортировать as-is.

    Категория и направление берутся из справочника (придуманные не импортировались бы), код ТН ВЭД — ПОДСКАЗКОЙ по
    наименованию примера: так в шаблоне оказывается настоящий код из редакции ГТК, а не десять правдоподобных цифр
    (`catalog/hs_suggest.py`: придуманный код хуже отсутствующего). Классификатор не загружен — ячейка пустая.
    """
    from catalog.hs_suggest import suggest_hs_codes

    name, description, unit, lead = EXAMPLES[language]
    goods = next((domain for domain in domains if domain.code in ("GENERAL_GOODS", "GOODS")), None)
    domain = goods or (domains[0] if domains else None)
    suggestions = suggest_hs_codes(EXAMPLES["ru"][0], limit=1)
    values = {
        "name": name,
        "brand": "ACME",
        "mpn": "AC-50",
        "gost": "",
        "supplier_sku": "SUP-55",
        "description": description,
        "category": directory_name(categories[0], language) if categories else "",
        "hs_code": suggestions[0]["code"] if suggestions else "",
        "domain_type": DOMAIN_NAMES.get(language, {}).get(domain.code, domain.name) if domain else "",
        "uom": unit,
        "price": "150.50",
        "currency": "UZS",
        "stock": "IN_STOCK",
        "lead": lead,
        "moq": "5",
        "valid_from": "",
        "valid_until": "",
    }
    return [values[field] for field in FIELDS]


def build_template_response(language: str | None = None):
    """Файл шаблона прайса: заголовки, пример строки и справочники допустимых значений (из базы) на `language`.

    Один шаблон на двух: сотрудник (`CatalogTemplateView`) и партнёр в кабинете (`GET /api/portal/v1/partner/price-template`, PART-2).
    """
    from openpyxl import Workbook

    from catalog.models import Category, DomainType, StockStatus
    from master_data.models import Currency, UnitOfMeasure

    language = language if language in LANGUAGES else "ru"
    categories = list(Category.objects.filter(is_active=True).order_by("sort_order", "name"))
    domains = list(DomainType.objects.all().order_by("sort_order", "code"))

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = SHEETS[language]
    sheet.append(list(TEMPLATE_HEADERS[language]))
    sheet.append(_template_example(language, categories, domains))

    kinds = KINDS[language]
    reference = workbook.create_sheet(REFERENCE_SHEETS[language])
    reference.append(list(REFERENCE_HEADERS[language]))
    for currency in Currency.objects.all().order_by("code"):
        reference.append([kinds["currency"], currency.code, directory_name(currency, language)])
    for stock in StockStatus.objects.all().order_by("code"):
        name = stock.name if language == "ru" else STOCK_NAMES[language].get(stock.code, stock.name)
        reference.append([kinds["stock"], stock.code, name])
    for unit in UnitOfMeasure.objects.all().order_by("code"):
        reference.append([kinds["uom"], unit.code, directory_name(unit, language, UNIT_NAMES)])
    # Категория и направление сверяются со справочником построчно: продавец должен видеть
    # ДОПУСТИМЫЕ значения здесь же.
    for domain in domains:
        reference.append([kinds["domain"], domain.code, DOMAIN_NAMES.get(language, {}).get(domain.code, domain.name)])
    for category in categories:
        reference.append([kinds["category"], "", directory_name(category, language)])

    response = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="catalog_template.xlsx"'
    workbook.save(response)
    return response


def accepted_language(header: str) -> str | None:
    """The first of ru / uz / en in an `Accept-Language` header; None when there is none."""
    for code, _quality in parse_accept_lang_header((header or "").lower()):
        if code.split("-")[0] in LANGUAGES:
            return code.split("-")[0]
    return None


def request_language(request) -> str:
    """The employee's interface language: `Accept-Language` when the client sends it, else the saved preference."""
    return accepted_language(request.META.get("HTTP_ACCEPT_LANGUAGE", "")) or resolve_user_language(request.user)


@extend_schema(
    summary="Download catalog import template",
    description=(
        "Returns an .xlsx in the caller's language with headers the importer recognizes, one "
        "example row, and a reference sheet of allowed currency / stock / unit "
        "codes (read live from the database)."
    ),
    responses={200: OpenApiResponse(description="XLSX template")},
    tags=["Sourcing"],
)
class CatalogTemplateView(APIView):
    """Seller-facing catalog import template (true-PIM headers + allowed codes)."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        return build_template_response(request_language(request))

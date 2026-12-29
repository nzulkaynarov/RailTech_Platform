"""Presentation filters for the seller-issued document PDFs (КП / договор / инвойс / акт).

`django.contrib.humanize` is not in INSTALLED_APPS and `USE_THOUSAND_SEPARATOR` is unset, so
there is no built-in thousands grouping for these templates. These filters give the documents
international B2B money formatting without touching global L10N: a non-breaking thousands
separator, comma decimals, an explicit currency code, and «сумма прописью».

Rule 8: no business logic here — `money_words` delegates to crm.services.money_words. Load in a
template with `{% load document_format %}`.
"""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django import template

from core.currency import BASE_CURRENCY
from crm.services.money_words import money_in_words, money_in_words_en

register = template.Library()

NBSP = " "  # non-breaking space — keeps "20 608 000,00 UZS" from wrapping mid-number
_DASH = "—"


def _to_decimal(value):
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


@register.filter
def money(value, currency=None):
    """`20608000` → `«20 608 000,00»`; `money:"UZS"` → `«20 608 000,00 UZS»`. None/unparseable → «—».

    NBSP thousands separator, comma decimal, 2 fixed places. Negative amounts keep their sign.
    """
    amount = _to_decimal(value)
    if amount is None:
        return _DASH
    amount = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    sign = "-" if amount < 0 else ""
    whole, frac = divmod(abs(amount), 1)
    integer_digits = f"{int(whole):,}".replace(",", NBSP)
    kopecks = f"{int((frac * 100).to_integral_value(rounding=ROUND_HALF_UP)):02d}"
    formatted = f"{sign}{integer_digits},{kopecks}"
    if currency:
        return f"{formatted}{NBSP}{currency}"
    return formatted


@register.filter
def money_words(value, currency_code=BASE_CURRENCY):
    """«Сумма прописью» на языке документа: `{{ total|money_words:"UZS" }}`.

    M1: документ печатается на языке ПОЛУЧАТЕЛЯ, и пропись обязана следовать за ним — иначе
    в английском акте посреди страницы стояла бы русская строка. Для языка без собственного
    конвертера печатаем русскую пропись: это денежный реквизит, машинный перевод здесь
    недопустим.
    """
    from django.utils import translation

    if (translation.get_language() or "").startswith("en"):
        return money_in_words_en(value, currency_code or BASE_CURRENCY)
    return money_in_words(value, currency_code or BASE_CURRENCY)


@register.filter
def qty(value, unit=None):
    """`{{ item.quantity|qty:item.unit }}` → `«10 шт.»` with a non-breaking space; bare number if
    no unit. Integers print without a trailing «.0»; fractional quantities keep their decimals;
    thousands are grouped with a non-breaking space like `money` («20 000 шт.»)."""
    amount = _to_decimal(value)
    if amount is None:
        number = _DASH
    elif amount == amount.to_integral_value():
        number = f"{int(amount):,}".replace(",", NBSP)
    else:
        # Дробное количество (ADR-0027 п. 9) — с запятой, как в документах на русском: «12,5 т»; тысячи — как в money.
        whole, _, frac = format(amount.normalize(), "f").partition(".")
        sign = "-" if whole.startswith("-") else ""
        number = f"{sign}{int(whole.lstrip('-')):,}".replace(",", NBSP) + f",{frac}"
    if unit:
        return f"{number}{NBSP}{unit}"
    return number


@register.filter
def line_unit(item):
    """Единица строки договора: из строки КП, иначе из карточки каталога; не записана — пусто."""
    from crm.services.documents.projection import line_unit as unit_of

    return unit_of(item)


@register.simple_tag
def verification_qr(code):
    """QR публичной проверки документа (`<кабинет>/v/<код>`, ADR-0024 п. 5) как data-URI; без кода — пусто."""
    if not code:
        return ""
    import base64
    import io

    import qrcode
    import qrcode.image.svg as qrsvg
    from django.conf import settings

    url = f"{settings.CABINET_URL.rstrip('/')}/v/{code}"
    buffer = io.BytesIO()
    qrcode.make(url, image_factory=qrsvg.SvgPathImage, box_size=6, border=1).save(buffer)
    return f"data:image/svg+xml;base64,{base64.b64encode(buffer.getvalue()).decode('ascii')}"


@register.filter
def contact_person(company) -> str:
    """Главный контакт компании из списка людей (ADR-0028 п. 2); у образца предпросмотра — его строка «кому»."""
    if isinstance(company, dict):
        return company.get("contact_person") or ""
    from parties.models import Company
    from parties.people import contact_name

    if isinstance(company, Company):
        return contact_name(company)
    return getattr(company, "contact_person", "") or ""  # образец-объект предпросмотра и тестов


@register.simple_tag
def signer_line(person, staff=True) -> str:
    """«Имя, должность» подписавшего — одно правило с генератором rt_docs (`staff_position.signature_line`)."""
    from accounts.services.staff_position import signature_line

    return signature_line(person, staff=staff)

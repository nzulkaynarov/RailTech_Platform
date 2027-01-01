"""Заказы поставщикам и приёмка (D2-2, SPEC-v3 §7.4 «Склад», integration-map ERP-14).

* Номер ЗП-ГГГГ-NNN — счётчик года под блокировкой (`inventory.services.stock.next_number`), без пропусков.
* Статусы: черновик → отправлен → подтверждён → получен (+ «отменён»). Переход — только допустимый (`TRANSITIONS`), под
  `select_for_update` строки заказа; недопустимый — 409 `TRANSITION_NOT_ALLOWED`. Правка состава — только в черновике.
* «Отправить» — письмо поставщику (почта ERP, шаблон `supplier_order`) и запись в журнале заказа; без адреса поставщика —
  409 `SUPPLIER_EMAIL_REQUIRED`, сбой почты — 409 `EMAIL_FAILED` (статус не меняется). «Подтвердить» — нужна ожидаемая дата.
* Приёмка частичная: каждая приёмка увеличивает остаток склада (журнал движений) и `received_quantity` строки; строка с
  привязкой к проекту (`deal`, `quote_item`) после приёмки резервируется под этот проект (в пределах количества строки
  КП). Все строки получены целиком — заказ «получен».
* Цена в строке и сумма заказа — цены поставщика: видит `quote.view_cost_margin` или зона товаров (`quote.visa_goods`),
  задаёт — они же (403 `PRICES_FORBIDDEN`); остальные получают `null`.
* Просроченный заказ: ожидаемая дата прошла, заказ отправлен или подтверждён, но не получен (`overdue_orders`).

Ошибки — `StockError(code, status)`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Optional

from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone
from inventory.access import (
    StockError,
    can_manage_fulfillment,
    can_manage_supply,
    can_see_supplier_prices,
    person_name,
    require_staff,
    require_supply,
)
from inventory.models import MovementKind, Reservation, ReservationStatus
from inventory.services import stock, trace
from inventory.services.overview import present_receipt_line
from parties import test_companies
from portal.models import NoticeChannel, NoticeEmailState
from supply.models import (
    COMMENT_MAX,
    PERSON_MAX,
    SOURCE_WORDS,
    STAFF_SOURCES,
    TRANSITIONS,
    GoodsReceipt,
    GoodsReceiptLine,
    OrderLogKind,
    OrderStatus,
    SupplierOrder,
    SupplierOrderLine,
    SupplierOrderLog,
)
from supply.services import shortage
from supply.services.shipment_state import shipped_awaiting_receipt

from catalog.candidates import clean_partner_name, is_unconfirmed_card
from catalog.item_ref import item_ref, main_photos
from catalog.models import Product
from catalog.scope import scope_products
from core.person_ref import person_ref
from crm.templatetags.document_format import money
from notifications.text_format import text_date, text_qty

logger = logging.getLogger(__name__)

MAX_LINES = 200
MAX_ROWS = 300
_CENT = Decimal("0.01")
OVERDUE_STATUSES = (OrderStatus.SENT, OrderStatus.CONFIRMED)


# ── помощники ──────────────────────────────────────────────────────────────────────────────────────────────────────


def _money(value: Any) -> Optional[str]:
    if value is None:
        return None
    return f"{Decimal(str(value)).quantize(_CENT, rounding=ROUND_HALF_UP):.2f}"


def _log(order: SupplierOrder, kind: str, user, detail: str = "") -> None:
    SupplierOrderLog.objects.create(
        order=order, kind=kind, user=user if getattr(user, "pk", None) else None, detail=detail[:500]
    )


def _own_company_id() -> Optional[int]:
    from core.tenant import own_company_id

    return own_company_id()


def today() -> date:
    return timezone.localdate()


def is_overdue(order: SupplierOrder, *, on: Optional[date] = None) -> bool:
    return bool(order.expected_date) and order.status in OVERDUE_STATUSES and order.expected_date < (on or today())


def supplier_email(company) -> str:
    """Адрес поставщика: почта компании, иначе почта основного (или первого) контакта."""
    if company.email:
        return company.email
    contact = company.contacts.exclude(email="").order_by("-is_primary", "id").first()
    return contact.email if contact is not None else ""


def unconfirmed_lines(lines) -> list:
    """Строки заказа, чьё название — слова клиента: карточка заведена расчётом и не подтверждена (`is_unconfirmed_card`),
    а название строки не задавал сотрудник. Такой заказ партнёру не уходит, пока карточку не опубликуют или строку не
    назовут (В-2): переименование карточки в каталоге без публикации ничего не подтверждает."""
    return [
        line
        for line in lines
        if line.product_id and is_unconfirmed_card(line.product) and not getattr(line, "name_by_staff", False)
    ]


def refresh_partner_names(lines) -> None:
    """Перед тем как строки уйдут партнёру: строка без названия от сотрудника берёт ТЕКУЩИЕ название и артикул своей
    подтверждённой карточки, а не сохранённую копию — копия могла быть словами клиента, пока карточка была черновиком
    (она потом переименована и опубликована). Обновлённое значение записывается в строку. Неподтверждённые карточки сюда
    не доходят: `unconfirmed_lines` отказывает раньше."""
    for line in lines:
        product = line.product if line.product_id else None
        if product is None or line.name_by_staff or is_unconfirmed_card(product):
            continue
        name = product.name[:500]
        # артикул в строке мог задать сотрудник (отдельного признака нет): подставляем наш, только если он пуст
        article = line.article or (product.manufacturer_part_number or product.sku or "")[:120]
        if (line.name, line.article) != (name, article):
            line.name, line.article = name, article
            type(line).objects.filter(pk=line.pk).update(name=name, article=article)


def apply_partner_names(order: SupplierOrder, user, lines, partner_names: Optional[dict[int, dict]]) -> None:
    """СНАБ-2: названия «как назвать партнёру» из окна отправки — по строкам заказа, в той же транзакции.

    Берутся только строки, чьё название — слова клиента (`unconfirmed_lines`); опубликованные карточки и уже названные
    строки не трогаем. Правило названия — то же, что у запроса цены (`clean_partner_name`); переименование — в журнал.
    """
    if not partner_names:
        return
    renamed = []
    for line in unconfirmed_lines(lines):
        given = partner_names.get(line.pk) or {}
        name = clean_partner_name(given.get("name"))[:500]
        if not name:
            continue
        article = clean_partner_name(given.get("article"))[:120] or line.article
        renamed.append(f"{line.position}: {line.name} → {name}")
        line.name, line.article, line.name_by_staff = name, article, True
        type(line).objects.filter(pk=line.pk).update(name=name, article=article, name_by_staff=True)
    if renamed:
        _log(order, OrderLogKind.EDITED, user, "; ".join(renamed))


def get_supplier(supplier_id: int):
    """Внешний поставщик (`Company.objects.order_suppliers()`: роль поставщика, не своя компания, не в архиве) или 404.

    Отказ называет одну причину: своя компания (`SUPPLIER_IS_OWN`), компания в архиве (`SUPPLIER_ARCHIVED`), иначе
    `SUPPLIER_NOT_FOUND` (нет такой компании или у неё нет роли поставщика)."""
    from parties.models import Company
    from parties.models.core import supplier_role_q

    own_id = _own_company_id() or 0
    if own_id and supplier_id == own_id:
        raise StockError("SUPPLIER_IS_OWN", 404)
    company = Company.objects.order_suppliers().filter(pk=supplier_id).first()
    if company is None:
        archived = Company.objects.archived().filter(supplier_role_q(), pk=supplier_id).exists()
        raise StockError("SUPPLIER_ARCHIVED" if archived else "SUPPLIER_NOT_FOUND", 404)
    return company


def _order_or_404(order_id: int, *, lock: bool = False) -> SupplierOrder:
    qs = SupplierOrder.objects.select_related("supplier", "currency", "created_by__crm_user_mapping", "sent_mail")
    if lock:
        qs = qs.select_for_update(of=("self",))
    order = qs.filter(pk=order_id).first()
    if order is None:
        raise StockError("ORDER_NOT_FOUND", 404)
    return order


# ── ввод ───────────────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass
class LineInput:
    quantity: int
    id: Optional[int] = None
    product_id: Optional[int] = None
    name: str = ""
    article: str = ""
    unit: str = ""
    unit_price: Optional[Decimal] = None
    price_given: bool = False  # ключ цены был в теле (None — «очистить»)
    deal_id: Optional[int] = None
    quote_item_id: Optional[int] = None
    link_given: bool = False  # ключи проекта были в теле (None — «отвязать»)


@dataclass
class OrderInput:
    supplier_id: Optional[int] = None
    expected_date: Optional[date] = None
    expected_given: bool = False
    note: Optional[str] = None
    partner_note: Optional[str] = None
    currency: Optional[str] = None
    lines: Optional[list[LineInput]] = field(default=None)


def _currency(code: Optional[str]):
    from master_data.models import Currency

    if not code:
        return None
    currency = Currency.objects.filter(code=code.upper()).first()
    if currency is None:
        raise StockError("BAD_CURRENCY", 400)
    return currency


def _check_price_rights(user, lines: list[LineInput]) -> None:
    if any(line.price_given and line.unit_price is not None for line in lines) and not can_see_supplier_prices(user):
        raise StockError("PRICES_FORBIDDEN", 403)


def _resolve_lines(lines: list[LineInput], user=None, keep: frozenset = frozenset()) -> list[dict]:
    """Строки заказа: карточка каталога обязательна (на склад заводится только каталожный товар), проект и строка
    расчёта — согласованы между собой. Карточка в архиве в новую ручную строку не берётся; уже стоящая в заказе (`keep`)
    и взятая из строки КП с той же карточкой проходят.

    Область каталога (`catalog.own_only`) ограничивает только выбор руками: карточка, уже стоящая в заказе, и карточка
    строки расчёта, которую берёт «Заказ на дефицит» (`_shortage_lines`), проходят — их выбрал не этот человек.
    """
    if len(lines) > MAX_LINES:
        raise StockError("TOO_MANY_LINES", 400)
    wanted = [row.product_id for row in lines if row.product_id]
    products = {p.pk: p for p in Product.objects.select_related("uom", "domain_type", "status").filter(pk__in=wanted)}
    visible = set(scope_products(Product.objects.filter(pk__in=wanted), user).values_list("pk", flat=True))
    from sales.models import QuoteItem

    items = {
        i.pk: i
        for i in QuoteItem.objects.select_related("quote", "offer").filter(
            pk__in=[row.quote_item_id for row in lines if row.quote_item_id]
        )
    }
    # Строки расчёта, ради которых область не действует: считаем, только когда есть карточка вне её.
    outside = [
        items[row.quote_item_id]
        for row in lines
        if row.quote_item_id in items and row.product_id not in visible and row.product_id not in keep
    ]
    orderable = _orderable_item_ids({item.quote.deal_id for item in outside})
    rows = []
    for line in lines:
        if not line.product_id:
            raise StockError("PRODUCT_REQUIRED", 400)
        product = products.get(line.product_id)
        if product is None or not (
            product.pk in visible
            or product.pk in keep
            or (line.quote_item_id in orderable and items[line.quote_item_id].product_id == product.pk)
        ):
            raise StockError("PRODUCT_NOT_FOUND", 400)
        # Архивная карточка — только для новой ручной строки; строка, взятая из документа (строка КП с той же карточкой),
        # и уже стоящая в заказе проходят: иначе «Заказ по дефициту» проекта упирается в архив.
        from_document = (
            bool(line.quote_item_id) and getattr(items.get(line.quote_item_id), "product_id", None) == product.pk
        )
        if product.status.code == "ARCHIVED" and product.pk not in keep and not from_document:
            raise StockError("PRODUCT_ARCHIVED", 400)
        if product.is_service:
            raise StockError("SERVICE_NOT_STOCKED", 400)
        if line.quantity <= 0:
            raise StockError("QUANTITY_OUT_OF_RANGE", 400)
        deal_id, item_id = line.deal_id, line.quote_item_id
        if item_id:
            item = items.get(item_id)
            if item is None:
                raise StockError("LINE_NOT_FOUND", 400)
            if deal_id and item.quote.deal_id != deal_id:
                raise StockError("LINE_NOT_IN_DEAL", 400)
            if item.product_id != product.pk:
                # строка расчёта другого товара: резерв ушёл бы не туда
                raise StockError("LINE_PRODUCT_MISMATCH", 400)
            deal_id = item.quote.deal_id
        rows.append(
            {
                "id": line.id,
                "product": product,
                "name": (line.name or product.name)[:500],
                "name_by_staff": bool((line.name or "").strip()),
                # артикул изготовителя карточки-черновика — из заявки клиента: партнёру он не уходит, пока карточку не подтвердили
                "article": (
                    line.article
                    or ("" if is_unconfirmed_card(product) else product.manufacturer_part_number)
                    or product.sku
                    or ""
                )[:120],
                # Plan 0.6 (FR-15): the unit the calculation line carries («компл.»), not the card default («шт.»).
                "unit": (
                    line.unit
                    or (items[item_id].unit if item_id and items[item_id].unit else "")
                    or (product.uom.name if product.uom_id else "")
                )[:32],
                "quantity": line.quantity,
                "unit_price": line.unit_price,
                "price_given": line.price_given,
                "link_given": line.link_given,
                "unit_given": bool((line.unit or "").strip()),
                "deal_id": deal_id,
                "quote_item_id": item_id,
                "quote_item": items.get(item_id) if item_id else None,
            }
        )
    return rows


def _shortage_quote(deal):
    """КП, на дефицит которого заказывают: расчётное, иначе последняя версия."""
    from crm.services.calculation import calc_quote

    return calc_quote(deal) or deal.quotes.order_by("-version").first()


def _shortage_lines(quote) -> list:
    """Строки-товары КП, которые может взять «Заказ на дефицит»: оплачиваемые, с карточкой, зона «товары»."""
    from crm.services.calculation import zone_of

    return [
        item
        for item in quote.items.billable().select_related("product__domain_type", "product__uom", "calc")
        if item.product_id and zone_of(item) == "goods"
    ]


def _orderable_item_ids(deal_ids: set) -> set[int]:
    """Строки расчёта, заказ по которым доступен держателю `supply.manage` и без выбора карточки: те же, что берёт
    «Заказ на дефицит» этой заявки, пока она не закрыта для склада. Старая версия КП, услуга и закрытая заявка — нет."""
    from sales.models import Deal

    result: set[int] = set()
    for deal in Deal.objects.select_related("stage").filter(pk__in=deal_ids):
        quote = None if stock.deal_closed_for_stock(deal) else _shortage_quote(deal)
        if quote is not None:
            result.update(item.pk for item in _shortage_lines(quote))
    return result


def _require_open_deals(deal_ids: set) -> None:
    """A closed request (`stock.deal_closed_for_stock`: lost, or the project is done) takes no new partner order."""
    from sales.models import Deal

    for deal in Deal.objects.select_related("stage").filter(pk__in=deal_ids - {None}):
        if stock.deal_closed_for_stock(deal):
            raise StockError("DEAL_CLOSED", 409)


def _source_offer(supplier_id: int, product_id: int, quote_item) -> Optional[Any]:
    """Цена поставщика для новой строки ЗП (ADR-0021 п. 6): та, из которой взята цена строки КП, если это цена этого
    поставщика; иначе — действующая цена этого поставщика на этот товар (самая свежая). Нет — без ссылки."""
    from catalog.models import SupplierOffer

    if supplier_id is None:
        return None
    offer = getattr(quote_item, "offer", None)
    if offer is not None and offer.supplier_id == supplier_id and offer.product_id == product_id:
        return offer
    return (
        SupplierOffer.objects.filter(supplier_id=supplier_id, product_id=product_id, is_active=True)
        .filter(Q(valid_until__isnull=True) | Q(valid_until__gte=today()))
        .order_by(F("valid_from").desc(nulls_last=True), "-id")
        .first()
    )


def _write_lines(order: SupplierOrder, rows: list[dict], user) -> None:
    """Заменить состав черновика: строки с `id` обновляются (цена не трогается, если её нет в теле), без `id` —
    создаются, отсутствующие в теле — удаляются."""
    existing = {line.pk: line for line in order.lines.all()}
    keep: set[int] = set()
    for position, row in enumerate(rows, start=1):
        line = existing.get(row["id"]) if row["id"] else None
        if row["id"] and line is None:
            raise StockError("LINE_NOT_FOUND", 404)  # объектная проверка: строка чужого заказа не правится
        values = dict(
            position=position,
            product=row["product"],
            name=row["name"],
            name_by_staff=row["name_by_staff"],
            article=row["article"],
            unit=row["unit"],
            quantity=row["quantity"],
        )
        if (
            line is not None
            and not row.get("unit_given")
            and not row["link_given"]
            and line.product_id == row["product"].pk
        ):
            values.pop("unit")  # правка без единицы оставляет единицу строки (набранную или из строки расчёта)
        if line is None or row["link_given"]:
            values.update(
                deal_id=row["deal_id"], quote_item_id=row["quote_item_id"]
            )  # привязка к проекту не слетает при правке
        if line is None:
            offer = _source_offer(order.supplier_id, row["product"].pk, row["quote_item"])
            SupplierOrderLine.objects.create(order=order, unit_price=row["unit_price"], supplier_offer=offer, **values)
            continue
        keep.add(line.pk)
        for key, value in values.items():
            setattr(line, key, value)
        if row["price_given"]:
            line.unit_price = row["unit_price"]
        line.save()
    stale = [pk for pk in existing if pk not in keep]
    if stale:
        order.lines.filter(pk__in=stale).delete()


# ── создание и правка ──────────────────────────────────────────────────────────────────────────────────────────────


@transaction.atomic
def create_order(user, data: OrderInput) -> SupplierOrder:
    require_supply(user)
    if data.supplier_id is None:
        raise StockError("SUPPLIER_REQUIRED", 400)
    supplier = get_supplier(data.supplier_id)
    lines = data.lines or []
    if not lines:
        raise StockError("LINES_REQUIRED", 400)
    _check_price_rights(user, lines)
    rows = _resolve_lines(lines, user)
    _require_open_deals({row["deal_id"] for row in rows})
    number, year, seq = stock.next_number("PO")
    order = SupplierOrder.objects.create(
        number=number,
        number_year=year,
        number_seq=seq,
        supplier=supplier,
        expected_date=data.expected_date,
        currency=_currency(data.currency),
        note=(data.note or "")[:5000],
        partner_note=(data.partner_note or "")[:5000],
        created_by=user if getattr(user, "pk", None) else None,
    )
    _write_lines(order, rows, user)
    if order.expected_date is None:
        _expect_by_lead_time(order)
    _log(order, OrderLogKind.CREATED, user, supplier.name)
    return order


def _calc_price(item) -> Optional[tuple[int, Decimal]]:
    """Закупка строки из расчёта — цена, введённая сотрудником («вручную», поставщика у неё нет): id валюты и цена за единицу
    (в расчёте валюта не задана — валюта компании). Нет цены — None. Заказ по такой строке берёт эту цену,
    а не остаётся «без цены» (ЗАКАЗ-3)."""
    if item is None or not item.frozen_base_price or item.frozen_base_price <= 0:
        return None
    if item.frozen_currency_id:
        return item.frozen_currency_id, item.frozen_base_price
    from core.currency import BASE_CURRENCY
    from master_data.models import Currency

    base = Currency.objects.filter(code=BASE_CURRENCY).values_list("pk", flat=True).first()
    return (base, item.frozen_base_price) if base else None


def line_cost(item, offer=None) -> Optional[tuple[Optional[int], Decimal]]:
    """Закупка строки заказа: валюта и цена за единицу. Первым берётся расчёт (`frozen_base_price` строки КП) — как бы
    цена в нём ни появилась (из цены партнёра, вручную при известном поставщике или без него): это та закупка, на которой
    посчитано КП. Расчёта нет — цена предложения `offer` (его валюта). Ни того, ни другого — None. Единое правило для
    авточерновика при принятии КП и ручного заказа «На дефицит»."""
    calc = _calc_price(item)
    if calc is not None:
        return calc
    if offer is not None and offer.base_price:
        return offer.currency_id, offer.base_price
    return None


def _price_from_offers(order: SupplierOrder) -> None:
    """Черновик на дефицит берёт цену строк из расчёта (`line_cost`: закупка расчёта, иначе цена партнёра). Цену ставим,
    только если у всех строк одна валюта (как `provision._create_draft`, СЦ-10): заказ без цены партнёру не уходит."""
    lines = list(order.lines.select_related("supplier_offer", "quote_item__frozen_currency"))
    costs: dict[int, tuple[Optional[int], Decimal]] = {}
    for line in lines:
        if line.unit_price is not None:
            continue
        cost = line_cost(line.quote_item, line.supplier_offer)
        if cost is not None:
            costs[line.pk] = cost
    currencies = {currency for currency, _price in costs.values()}
    if not costs or len(currencies) != 1 or None in currencies:
        return
    currency_id = next(iter(currencies))
    if order.currency_id not in (None, currency_id):
        return
    for line in lines:
        cost = costs.get(line.pk)
        if cost is not None and cost[1]:
            line.unit_price = cost[1]
            line.save(update_fields=["unit_price"])
    if order.currency_id is None:
        order.currency_id = currency_id
        order.save(update_fields=["currency", "updated_at"])


def _expect_by_lead_time(order: SupplierOrder) -> None:
    """Plan 0.6 (FR-15): a new order without a date expects goods after the longest partner lead time of its lines.

    The supply officer confirms or changes the date when the partner answers; no lead time — no date.
    """
    from crm.services.calculation import supplier_lead_days

    days = [
        supplier_lead_days(line.supplier_offer, line.quantity)
        for line in order.lines.select_related("supplier_offer")
        if line.supplier_offer_id
    ]
    longest = max((d for d in days if d), default=None)
    if longest:
        order.expected_date = today() + timedelta(days=longest)
        order.save(update_fields=["expected_date", "updated_at"])


@transaction.atomic
def create_from_deal(user, deal_id: int, supplier_id: int) -> SupplierOrder:
    """Черновик ЗП на дефицит проекта: по каждой строке-товару последнего КП заявки — недостающее количество (количество
    строки − отгруженное − удерживаемое резервом − уже заказанное в живых ЗП, формула `supply.services.shortage`). Нечего заказывать — 409 `NO_SHORTAGE`.
    """
    from sales.models import Deal

    require_supply(user)
    deal = Deal.objects.filter(pk=deal_id).first()
    if deal is None:
        raise StockError("DEAL_NOT_FOUND", 404)
    _require_open_deals({deal.pk})
    supplier = get_supplier(supplier_id)
    quote = _shortage_quote(deal)
    if quote is None:
        raise StockError("NO_SHORTAGE", 409)
    items = _shortage_lines(quote)
    missing = shortage.shortage_by_item(items)
    lines = [
        LineInput(quantity=missing[item.pk], product_id=item.product_id, deal_id=deal.pk, quote_item_id=item.pk)
        for item in items
        if item.pk in missing
    ]
    if not lines:
        covering = _covering_orders(items)
        raise StockError("NO_SHORTAGE", 409, **({"orders": covering} if covering else {}))
    order = create_order(
        user, OrderInput(supplier_id=supplier.pk, lines=lines, note=f"Дефицит проекта {deal.number}".strip())
    )
    # СЦ-10: цену ставит система из цены партнёра, а не сотрудник — поэтому после create_order (без проверки права цен).
    _price_from_offers(order)
    return order


def _covering_orders(items: list) -> list[dict]:
    """Живые заказы, по которым ещё идёт товар этих строк расчёта (та же выборка, что `shortage.ordered_by_item`): отказ
    «Дефицита нет» называет их. Заказы — из того же набора, что в списке заказов (без тестовых компаний)."""
    ids = SupplierOrderLine.objects.filter(
        quote_item_id__in=[item.pk for item in items],
        order__status__in=shortage.LIVE_STATUSES,
        received_quantity__lt=F("quantity"),
    ).values("order_id")
    return [
        {"number": order.number, "status": order.status}
        for order in _list_queryset(working=True).filter(pk__in=ids).order_by("pk")
    ]


def _relink_offers(order: SupplierOrder) -> None:
    """Поставщика сменили: строки черновика ссылаются на цену нового поставщика (ADR-0021 п. 6), чужая ссылка снимается.
    Цену строки не трогаем — она уже стоит (из расчёта или введена сотрудником)."""
    for line in order.lines.select_related("quote_item"):
        offer = _source_offer(order.supplier_id, line.product_id, line.quote_item) if line.product_id else None
        if (offer.pk if offer else None) != line.supplier_offer_id:
            line.supplier_offer = offer
            line.save(update_fields=["supplier_offer"])


_EXPECTED_DATE_FIELDS = (
    "expected_date",
    "overdue_notified_at",
    "partner_requested_date",
    "partner_requested_at",
    "partner_requested_reason",
)


def _apply_expected_date(order: SupplierOrder, value: Optional[date]) -> None:
    order.expected_date = value
    order.overdue_notified_at = None  # новая дата — о просрочке можно сообщить заново
    order.partner_requested_date = None  # сотрудник решил: запрос партнёра на перенос закрыт (FX-7)
    order.partner_requested_at = None
    order.partner_requested_reason = ""


@transaction.atomic
def update_order(user, order_id: int, data: OrderInput) -> SupplierOrder:
    require_supply(user)
    order = _order_or_404(order_id, lock=True)
    # What the partner receives is fixed once the order is sent: lines, supplier and the partner comment.
    editable_fields = (
        data.lines is not None
        or data.supplier_id is not None
        or (data.partner_note is not None and data.partner_note != order.partner_note)
    )
    if order.status != OrderStatus.DRAFT and editable_fields:
        raise StockError("ORDER_NOT_DRAFT", 409)
    if order.status in (OrderStatus.RECEIVED, OrderStatus.CANCELLED):
        raise StockError("ORDER_CLOSED", 409)
    # ORDER-DATE-1: after the order goes out the date has one door, with a reason and a history line.
    if order.status != OrderStatus.DRAFT and data.expected_given and data.expected_date != order.expected_date:
        raise StockError("EXPECTED_DATE_BY_ACTION", 409)
    changed = []
    if data.supplier_id is not None and data.supplier_id != order.supplier_id:
        order.supplier = get_supplier(data.supplier_id)
        changed.append("поставщик")
        _relink_offers(order)
    if data.expected_given and data.expected_date != order.expected_date:
        _apply_expected_date(order, data.expected_date)
        changed.append("ожидаемая дата")
    if data.note is not None and data.note != order.note:
        order.note = data.note[:5000]
        changed.append("примечание")
    if data.partner_note is not None and data.partner_note != order.partner_note:
        order.partner_note = data.partner_note[:5000]
        changed.append("комментарий партнёру")
    if data.currency is not None:
        order.currency = _currency(data.currency)
        changed.append("валюта")
    if data.lines is not None:
        if not data.lines:
            raise StockError("LINES_REQUIRED", 400)
        _check_price_rights(user, data.lines)
        rows = _resolve_lines(data.lines, user, frozenset(order.lines.values_list("product_id", flat=True)))
        # A link the draft already has stays; only a request added now has to be open.
        _require_open_deals({row["deal_id"] for row in rows} - set(order.lines.values_list("deal_id", flat=True)))
        _write_lines(order, rows, user)
        changed.append("состав")
    if changed:
        order.save()
        _log(order, OrderLogKind.EDITED, user, ", ".join(changed))
    return order


def _mail_state(order: SupplierOrder) -> Optional[dict]:
    """Итог письма партнёру (0.10, FR-12): `queued` — в очереди почтового сервиса CRM, `sent`, `failed` с кодом причины
    (`smtp_not_configured`, `rejected`, …) — из журнала писем, куда CRM возвращает итог событием."""
    from core.models import EmailLog

    log = order.sent_mail
    if log is None:
        # ДК-5: партнёру с Кабинетом ушло только уведомление со ссылкой — итог письма берём из него.
        return _notice_mail_state(order)
    state = {EmailLog.STATUS_SENT: "sent", EmailLog.STATUS_FAILED: "failed"}.get(log.status, "queued")
    reason = (log.error or "").split(":", 1)[0].strip() if state == "failed" else ""
    return {"state": state, "reason": reason or None}


def mail_failed(order: SupplierOrder) -> bool:
    """Письмо партнёру отправленного заказа не ушло (Б-5)."""
    state = _mail_state(order)
    return state is not None and state["state"] == "failed"


def partner_link_dead(order: SupplierOrder) -> bool:
    """WAY-OUT-3: the order went out with a partner link, none of its links opens any more, and nothing was sent since."""
    from portal.models import DocumentLink
    from portal.services.doc_links import link_gone_reason, select_related_all

    links = list(
        DocumentLink.objects.filter(kind="supplier_order", supplier_order=order).select_related(*select_related_all())
    )
    if not links or any(link_gone_reason(link) is None for link in links):
        return False
    gone_at = max(link.revoked_at or link.expires_at for link in links)
    return order.sent_at is None or order.sent_at < gone_at


def can_send_again(order: SupplierOrder, mail: Optional[dict]) -> bool:
    """«Отправить повторно» for a sent order: the letter did not leave, or the partner link is dead."""
    return (mail is not None and mail["state"] == "failed") or partner_link_dead(order)


_NOTICE_MAIL_STATES = (NoticeEmailState.SENT, NoticeEmailState.PENDING, NoticeEmailState.FAILED)


def _delivered_state(notice) -> tuple[str, str]:
    """Итог письма, которое ERP передала почте по уведомлению: `SENT` у строки уведомления — только «передано», не
    «доставлено» (ФРОНТ-1.6, §14.1). Факт — в журнале писем: тот же получатель, письмо по заказу, в минуту передачи."""
    from notifications.mail_fact import delivery_fact

    handed = notice.email_sent_at
    return delivery_fact("partner_document_sent", notice.contact.email, handed, until=handed)


def _notice_mail_state(order: SupplierOrder) -> Optional[dict]:
    """Итог письма-уведомления о заказе (ДК-5): `sent` — хоть одно доставлено почтой, `queued` — ждёт или передано без
    подтверждения, `failed` — ни одно не дошло. Уведомления без письма (контакт отключил письма или зашёл в кабинет)
    состояния не дают."""
    from portal.models import PortalNotice

    rows = list(
        PortalNotice.objects.filter(
            kind="partner_order_sent", object_id=order.pk, email_state__in=_NOTICE_MAIL_STATES
        ).select_related("contact")
    )
    if not rows:
        return None
    results = []
    for notice in rows:
        if notice.email_state == NoticeEmailState.SENT:
            results.append(_delivered_state(notice))
        elif notice.email_state == NoticeEmailState.PENDING:
            results.append(("queued", ""))
        else:
            results.append(("failed", (notice.email_reason or "").split(":", 1)[0].strip()))
    states = {state for state, _ in results}
    if "sent" in states:
        return {"state": "sent", "reason": None}
    if "queued" in states:
        return {"state": "queued", "reason": None}
    reason = next((r for _, r in results if r), "")
    return {"state": "failed", "reason": reason or None}


# ── статусы ────────────────────────────────────────────────────────────────────────────────────────────────────────


def _transition(order: SupplierOrder, target: str) -> None:
    if target not in TRANSITIONS.get(order.status, ()):
        raise StockError("TRANSITION_NOT_ALLOWED", 409, current=order.status, target=target)


def partner_confirms_in_cabinet(company) -> bool:
    """Партнёр сам подтверждает заказы в Кабинете (ДК-5): у компании открыт раздел заказов на поставку и есть приглашённый
    действующий контакт с правом подтверждать. Тогда «подтверждён» — факт его действия, сотрудник за него не отвечает;
    без Кабинета (подтвердил ответом на письмо) сотрудник записывает подтверждение сам."""
    from parties.models import Contact, active_contact_q
    from portal.services.access import company_access

    _roles, modules = company_access(getattr(company, "pk", None))
    if "my_products" not in modules:
        return False
    return (
        Contact.objects.filter(active_contact_q(), company=company, can_act=True)
        .filter(Q(invited_at__isnull=False) | Q(last_login_at__isnull=False))
        .exists()
    )


def partner_cabinet_link(order: SupplierOrder, email: str, *, created_by=None) -> str:
    """Ссылка на заказ в Кабинете партнёра для письма на `email`; пусто — у адресата Кабинета нет (CLIENT-TRUTH F7).

    Кабинет есть, если у поставщика открыт раздел заказов, а адрес — действующий контакт, который приглашён или входил.
    Ссылка — тот же личный вход, что в письме по уведомлению (`partner_letters`): выпускается этому контакту и отзывается
    в карточке заказа; Кабинет ведёт по адресу из `CABINET_URL`."""
    from parties.models import Contact, active_contact_q
    from portal.services import doc_links
    from portal.services.access import company_access

    address = (email or "").strip()
    if not address or order.supplier_id is None:
        return ""
    _roles, modules = company_access(order.supplier_id)
    if "my_products" not in modules:
        return ""
    contact = (
        Contact.objects.filter(active_contact_q(), company_id=order.supplier_id, email__iexact=address)
        .filter(Q(invited_at__isnull=False) | Q(last_login_at__isnull=False))
        .order_by("pk")
        .first()
    )
    if contact is None:
        return ""
    link, raw = doc_links.mint_document_link("supplier_order", order, address, contact.name, created_by=created_by)
    if link.contact_id != contact.pk:
        link.contact = contact
        link.save(update_fields=["contact"])
    return doc_links.build_url(raw)


def picked_contact(company, email: str):
    """Действующий контакт партнёра с этим адресом — тот, кого выбрал сотрудник; `None` — адрес вписан вручную или
    общая почта (OUT-A2: заказ и запрос цены уходят только выбранному, не всем контактам с правом отвечать)."""
    from parties.models import Contact, active_contact_q

    address = (email or "").strip()
    if not address or company is None:
        return None
    return (
        Contact.objects.filter(active_contact_q(), company=company, email__iexact=address)
        .order_by("-can_act", "pk")
        .first()
    )


def _notify_partner(order: SupplierOrder, contact) -> list:
    """Колокольчик и письмо со ссылкой выбранному контакту партнёра, если он может подтвердить заказ; остальным — ничего."""
    try:
        from portal.services import notice_sources

        if contact is None or not contact.can_act:
            return []
        return notice_sources.partner_order_sent(order, contact_ids=[contact.pk])
    except Exception:
        logger.exception("Не удалось отправить уведомление о заказе %s", order.pk)
        return []


def send_gaps(order: SupplierOrder, lines) -> tuple[int, bool]:
    """Чего заказу не хватает, чтобы уйти партнёру (СЦ-10): строк без цены и ожидаемой даты."""
    return sum(1 for line in lines if line.unit_price is None), order.expected_date is None


@transaction.atomic
def send_order(
    user, order_id: int, *, to_email: str = "", partner_names: Optional[dict[int, dict]] = None
) -> SupplierOrder:
    from portal.services.notices import REASON_DISABLED_BY_CONTACT

    from crm.services.request_executor import signature_by
    from notifications.emails import EmailDeliveryError, send_templated_email

    require_supply(user)
    order = _order_or_404(order_id, lock=True)
    # Б-5, WAY-OUT-3: повтор — у отправленного заказа, письмо которого не ушло или ссылка которого погашена; статус
    # остаётся «Отправлен».
    resend = order.status == OrderStatus.SENT and can_send_again(order, _mail_state(order))
    if order.supplier_id is None:
        raise StockError("SUPPLIER_REQUIRED", 409)  # автозаказ «Поставщик не выбран»: сначала выбрать поставщика
    if not resend:
        _transition(order, OrderStatus.SENT)
    lines = list(order.lines.select_related("product__status"))
    if not lines:
        raise StockError("LINES_REQUIRED", 409)
    apply_partner_names(order, user, lines, partner_names)
    if unconfirmed_lines(lines):
        raise StockError("PARTNER_NAME_REQUIRED", 409)
    refresh_partner_names(lines)
    # СЦ-10: без цены и даты это запрос цены, а не заказ — партнёру не уходит.
    missing_prices, missing_date = send_gaps(order, lines)
    if missing_prices or missing_date:
        raise StockError("ORDER_INCOMPLETE", 409, missing_prices=missing_prices, missing_date=missing_date)
    explicit = (to_email or "").strip()
    recipient = explicit or supplier_email(order.supplier)
    # ДК-5: одно условие на письмо и на право подтверждать. Партнёр подтверждает в Кабинете — ему уходит уведомление со
    # ссылкой (контактам с правом подтверждать), письма «ответьте на это письмо» нет никогда; иначе — прежнее письмо, и
    # подтверждение записывает сотрудник.
    if not recipient:
        raise StockError("SUPPLIER_EMAIL_REQUIRED", 409)
    in_cabinet = partner_confirms_in_cabinet(order.supplier)
    # OUT-A2: уходит только выбранному человеку (адрес из окна или адрес поставщика), а не всем контактам с правом отвечать
    notices = _notify_partner(order, picked_contact(order.supplier, recipient)) if in_cabinet else []
    by_cabinet = [n for n in notices if n.channel == NoticeChannel.EMAIL]
    emailed_addresses = {n.contact.email.strip().lower() for n in by_cabinet}
    # Письмо без ссылки нужно адресу, которому письмо со ссылкой из Кабинета не ушло (вписан вручную, общая почта).
    # Контакт сам отключил письма — у него остаётся колокольчик, письма «ответьте» ему нет (ДК-5). Любая другая причина,
    # по которой письма со ссылкой нет (не приглашён, неверный адрес), — прежнее письмо на выбранный адрес, как раньше.
    mail_off = any(n.email_reason == REASON_DISABLED_BY_CONTACT for n in notices)
    send_legacy = (not in_cabinet) or (recipient.strip().lower() not in emailed_addresses and not mail_off)
    context = {
        "supplier_name": order.supplier.name,
        "number": order.number,
        "expected_date": text_date(order.expected_date),
        # The order note is internal (СЦ-10): the supplier gets only the partner comment.
        "note": order.partner_note,
        "sender_name": person_name(user),
        "lines": [
            {
                "name": line.name,
                "article": line.article,
                "quantity": text_qty(line.quantity),
                "unit": line.unit,
                # Same money format as screens; the currency code is added by the template next to the price.
                "unit_price": money(line.unit_price) if line.unit_price is not None else "",
            }
            for line in lines
        ],
        "with_prices": any(line.unit_price is not None for line in lines),
        "currency": order.currency.code if order.currency_id else "",
        "confirm_in_cabinet": in_cabinet,
    }
    mail = None
    if send_legacy:
        # F7: письмо без ссылки в Кабинет не оставляем тому, у кого Кабинет есть; у остальных ссылки нет.
        context["cabinet_link"] = partner_cabinet_link(
            order, recipient, created_by=user if getattr(user, "pk", None) else None
        )
        try:
            mail = send_templated_email(
                "supplier_order",
                context,
                to=[recipient],
                channel="transactional",
                user=None,
                language=order.supplier.language or None,
                reply_to=[user.email] if getattr(user, "email", "") else None,
                # Подпись по стандарту §9 — сотрудник, отправивший заказ (не исполнитель чужой заявки); строит её CRM
                signature=signature_by(user),
                ref=("supplier_order", order.pk),  # отказ почты — тому, кто отправил заказ
            )
        except EmailDeliveryError as exc:
            logger.warning("Заказ %s не отправлен: %s", order.number, exc)
            raise StockError("EMAIL_FAILED", 409) from exc
    order.status = OrderStatus.SENT
    order.sent_at = timezone.now()
    order.sent_by = user if getattr(user, "pk", None) else None
    order.sent_to = recipient
    order.sent_mail = mail
    order.save(update_fields=["status", "sent_at", "sent_by", "sent_to", "sent_mail", "updated_at"])
    _log(order, OrderLogKind.SENT, user, recipient)
    return order


def _clean_attribution(source: str, person: str, occurred_on: Optional[date], comment: str):
    """Атрибуция записи «за партнёра» — как у «Отметить за контрагента» КП: канал из `OnBehalfChannel`, кто у партнёра
    сообщил и дата события (не позже сегодня) обязательны; комментарий внутренний, партнёру не уходит."""
    person = (person or "").strip()
    if (
        source not in STAFF_SOURCES
        or not person
        or len(person) > PERSON_MAX
        or occurred_on is None
        or occurred_on > timezone.localdate()
        or len(comment or "") > COMMENT_MAX
    ):
        raise StockError("VALIDATION_ERROR", 422)
    return person, occurred_on, (comment or "").strip()


def _attribution_words(source: str, person: str, occurred_on: date, comment: str) -> str:
    """«телефон, Иванов И., 27.11.2026: обещал к пятнице» — хвост записи журнала заказа."""
    words = f"{SOURCE_WORDS[source]}, {person}, {text_date(occurred_on)}"
    return f"{words}: {comment}" if comment else words


@transaction.atomic
def confirm_order(
    user,
    order_id: int,
    *,
    expected_date: Optional[date] = None,
    delivery: str = "",
    delivery_note: str = "",
    source: str = "",
    person: str = "",
    occurred_on: Optional[date] = None,
    comment: str = "",
) -> SupplierOrder:
    """Сотрудник записывает подтверждение партнёра (ПАРТНЁР-ЗА-2): и при открытом Кабинете, `source` — как партнёр
    ответил, `person` и `occurred_on` — кто у партнёра и когда (прошлое подтверждение пишется с его датой, а
    `confirmed_at` остаётся временем записи). Заказ, который партнёр уже подтвердил (сам или через сотрудника),
    повторно не пишется — вернётся как есть.
    """
    require_supply(user)
    if source:
        person, occurred_on, comment = _clean_attribution(source, person, occurred_on, comment)
    order = _order_or_404(order_id, lock=True)
    if order.status == OrderStatus.CONFIRMED and expected_date in (None, order.expected_date):
        return order
    _transition(order, OrderStatus.CONFIRMED)
    if expected_date is not None:
        order.expected_date = expected_date
    if order.expected_date is None:
        raise StockError("EXPECTED_DATE_REQUIRED", 409)
    # ЗАКАЗ-2: письмо не ушло — «подтверждён» не должен молча стирать это; ответ партнёра (`source`) говорит, как он
    # получил заказ, иначе нужен явный выбор «передан вручную».
    manual = mail_failed(order)
    if manual and delivery != "manual" and not source:
        raise StockError("DELIVERY_REQUIRED", 409)
    order.handed_manually = manual
    order.handed_note = delivery_note.strip()[:300] if manual else ""
    order.confirm_source = source
    order.confirm_person = person if source else ""
    order.confirm_occurred_on = occurred_on if source else None
    order.confirm_comment = comment if source else ""
    order.status = OrderStatus.CONFIRMED
    order.confirmed_at = timezone.now()
    order.confirmed_by = user if getattr(user, "pk", None) else None
    order.overdue_notified_at = None
    order.save(
        update_fields=[
            "status",
            "confirmed_at",
            "confirmed_by",
            "expected_date",
            "handed_manually",
            "handed_note",
            "confirm_source",
            "confirm_person",
            "confirm_occurred_on",
            "confirm_comment",
            "overdue_notified_at",
            "updated_at",
        ]
    )
    detail = text_date(order.expected_date)
    if manual:
        note = delivery_note.strip()
        detail = f"{detail} · передан вручную" + (f": {note}" if note else "")
    if source:
        detail += f" · {_attribution_words(source, person, occurred_on, comment)}"
    _log(order, OrderLogKind.CONFIRMED, user, detail)
    return order


@transaction.atomic
def record_partner_shipment(
    user,
    order_id: int,
    *,
    supplier_doc: str,
    source: str,
    carrier: str = "",
    tracking_number: str = "",
    person: str = "",
    occurred_on: Optional[date] = None,
    comment: str = "",
    shipped_on: Optional[date] = None,
    note: str = "",
):
    """«Партнёр отгрузил» записывает сотрудник: тот же сервис, что и уведомление из Кабинета, автор — сотрудник
    (ПАРТНЁР-ЗА-2). Заказ должен быть подтверждён; накладная записывается один раз. `note` уходит партнёру в
    уведомлении, `comment` — внутренний."""
    from portal.exceptions import PortalConflict
    from portal.services.partner_orders import ship_partner_order

    require_supply(user)
    if not (supplier_doc or "").strip():
        raise StockError("VALIDATION_ERROR", 422)
    person, occurred_on, comment = _clean_attribution(source, person, occurred_on, comment)
    order = _order_or_404(order_id, lock=True)
    try:
        ship_partner_order(
            order.supplier,
            user,
            order.pk,
            supplier_doc,
            carrier=carrier,
            tracking_number=tracking_number,
            note=note,
            source=source,
            source_person=person,
            occurred_on=occurred_on,
            comment=comment,
            shipped_on=shipped_on,
        )
    except PortalConflict as exc:
        raise StockError(str(exc.detail), 409) from exc
    return SupplierOrder.objects.get(pk=order.pk)


@transaction.atomic
def cancel_order(user, order_id: int, *, reason: str = "") -> SupplierOrder:
    require_supply(user)
    reason = (reason or "").strip()
    if not reason:
        raise StockError("CANCEL_REASON_REQUIRED", 409)  # причину требует сервер, а не только экран
    order = _order_or_404(order_id, lock=True)
    _transition(order, OrderStatus.CANCELLED)
    if order.receipts.exists():
        raise StockError("ORDER_HAS_RECEIPTS", 409)  # часть уже принята: остаток закрывается приёмкой, а не отменой
    order.status = OrderStatus.CANCELLED
    order.cancelled_at = timezone.now()
    order.cancelled_by = user if getattr(user, "pk", None) else None
    order.cancel_reason = reason[:500]
    order.save(update_fields=["status", "cancelled_at", "cancelled_by", "cancel_reason", "updated_at"])
    _log(order, OrderLogKind.CANCELLED, user, order.cancel_reason)
    return order


# ── приёмка ────────────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass
class ReceiptInput:
    order_line_id: int
    quantity: int
    cell: str = ""
    #: Серийные, партия, документ соответствия — по классу категории (ADR-0021); для N не нужно.
    tracking: Optional[trace.ReceiptTracking] = None


def _reserve_for_project(line: SupplierOrderLine, quantity: int, user) -> None:
    """Принятое по строке с проектом закрепляется за ним: резерв строки КП растёт на принятое, но не выше количества
    строки КП (лишнее остаётся свободным на складе). Проигранная или выполненная заявка резерв не получает; выигранная
    (`CLOSED_WON`, договор подписан) — получает: исполнение по ней идёт (`stock.deal_closed_for_stock`, D26G-1)."""
    item = line.quote_item
    if item is None or line.deal_id is None or item.product_id != line.product_id:
        return
    if stock.deal_closed_for_stock(line.deal):
        return
    current = Reservation.objects.select_for_update().filter(quote_item=item, status=ReservationStatus.ACTIVE).first()
    held = current.quantity if current else 0
    add = min(quantity, max(item.quantity - held, 0))
    if add <= 0:
        return
    if current is None:
        Reservation.objects.create(
            product_id=line.product_id,
            deal_id=line.deal_id,
            quote_item=item,
            quantity=add,
            created_by=user if getattr(user, "pk", None) else None,
        )
    else:
        current.quantity += add
        current.save(update_fields=["quantity"])


@transaction.atomic
def receive(user, order_id: int, lines: list[ReceiptInput], *, supplier_doc: str = "", note: str = "") -> SupplierOrder:
    require_supply(user)
    if not lines:
        raise StockError("LINES_REQUIRED", 400)
    if len({line.order_line_id for line in lines}) != len(lines):
        raise StockError("DUPLICATE_LINE", 400)
    order = _order_or_404(order_id, lock=True)
    if order.status != OrderStatus.CONFIRMED:
        raise StockError("ORDER_NOT_CONFIRMED", 409, current=order.status)
    order_lines = {
        line.pk: line
        for line in order.lines.select_for_update(of=("self",)).select_related(
            "product__category", "deal__stage", "quote_item"
        )
    }
    for item in lines:
        # Объектная проверка: строка приёмки должна принадлежать этому заказу.
        if item.order_line_id not in order_lines:
            raise StockError("LINE_NOT_FOUND", 404)
        if order_lines[item.order_line_id].product_id is None:
            raise StockError("PRODUCT_REQUIRED", 409)  # карточку товара удалили — оприходовать некуда
    stock.lock_products(order_lines[i.order_line_id].product_id for i in lines)
    # Серийные, партия и документ соответствия — по классу категории, до любой записи (ADR-0021). Под блокировкой товаров:
    # параллельная приёмка того же товара ждёт, и её проверка «серийный уже принят» видит записанное соседом.
    checked = {
        item.order_line_id: trace.validate_receipt(
            order_lines[item.order_line_id].product, item.quantity, item.tracking
        )
        for item in lines
    }
    warehouse = stock.default_warehouse()
    receipt = GoodsReceipt.objects.create(
        order=order,
        supplier_doc=supplier_doc.strip()[:100],
        note=note.strip()[:500],
        received_by=user if getattr(user, "pk", None) else None,
    )
    from crm.templatetags.document_format import qty as format_qty  # «40 т», «2,5 шт.»; без единицы — число

    received: dict[str, Decimal] = {}  # единица строки заказа → принято (СЦ-10: единица не подменяется на «шт.»)
    for item in lines:
        line = order_lines[item.order_line_id]
        if item.quantity <= 0 or item.quantity > line.left:
            raise StockError("QUANTITY_OUT_OF_RANGE", 400, max=line.left)
        cell = (item.cell or "").strip()
        stock.add_stock(
            line.product_id,
            item.quantity,
            kind=MovementKind.RECEIPT,
            user=user,
            cell=cell,
            warehouse=warehouse,
            source_id=receipt.pk,
            note=order.number,
        )
        line.received_quantity += item.quantity
        line.save(update_fields=["received_quantity"])
        tracked = checked[item.order_line_id]
        receipt_line = GoodsReceiptLine.objects.create(
            receipt=receipt,
            order_line=line,
            quantity=item.quantity,
            warehouse=warehouse,
            cell=cell[:32],
            conformity_doc_number=tracked.doc_number,
            conformity_doc_valid_until=tracked.doc_valid_until,
        )
        trace.record_receipt(receipt_line, line.product, tracked)
        _reserve_for_project(line, item.quantity, user)
        received[line.unit] = received.get(line.unit, Decimal("0")) + item.quantity
    amounts = ", ".join(format_qty(quantity, unit) for unit, quantity in received.items())
    note_text = amounts + (f" · накладная {receipt.supplier_doc}" if receipt.supplier_doc else "")
    # До записи журнала: в строке приёмки видно, кому из партнёра ушла отметка в Кабинете (OUT-A2).
    told = _tell_partner_of_receipt(receipt)
    _log(order, OrderLogKind.RECEIPT, user, note_text + (f" · в Кабинет партнёра: {told}" if told else ""))
    if all(line.received_quantity >= line.quantity for line in order_lines.values()):
        order.status = OrderStatus.RECEIVED
        order.received_at = timezone.now()
        order.save(update_fields=["status", "received_at", "updated_at"])
        _log(order, OrderLogKind.RECEIVED, user)
    return order


def _tell_partner_of_receipt(receipt) -> str:
    """Колокольчик партнёру о приёмке; имена тех, кто его получил, — для журнала заказа."""
    try:
        from portal.services import notice_sources

        with transaction.atomic():  # сбой уведомления не отменяет приёмку
            rows = notice_sources.partner_goods_received(receipt)
        from portal.services.auto_messages import sees_bell

        return ", ".join(row.contact.name or row.contact.email for row in rows if sees_bell(row.contact))
    except Exception:
        logger.exception("Не удалось отправить уведомление о приёмке %s", receipt.pk)
        return ""


# ── чтение ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def _receipt_state(order: SupplierOrder, lines) -> str:
    received = sum(line.received_quantity for line in lines)
    wanted = sum(line.quantity for line in lines)
    if received == 0:
        return "none"
    return "full" if received >= wanted else "partial"


def _deal_ref(deal) -> Optional[dict]:
    if deal is None:
        return None
    return {
        "id": deal.pk,
        "number": deal.number or None,
        "client_name": deal.company.name if deal.company_id else None,
        "stage_code": deal.stage.code if deal.stage_id else None,
    }


def _price_request_state(order: SupplierOrder) -> Optional[dict]:
    """Последний запрос цены из этого черновика (СЦ-10): отправлен, не ушёл или партнёр ответил."""
    latest = order.price_requests.order_by("-requested_at", "-id").first()
    if latest is None:
        return None
    from supply.services.price_requests import delivery_outcome

    # итог — из журнала писем: CRM возвращает его событием позже передачи (ФРОНТ-1.6)
    status, reason = delivery_outcome(latest)
    return {
        "id": latest.pk,
        "requested_at": latest.requested_at.isoformat(),
        "status": status,
        # код причины, если письмо не ушло (`smtp_not_configured`, `rejected`…): экран говорит её словами
        "reason": (reason or None) if status == "failed" else None,
        "answered_at": latest.answered_at.isoformat() if latest.answered_at else None,
    }


def _price_from_calc(line) -> bool:
    """Цена строки — закупка из расчёта (`line_cost`): карточка черновика говорит, откуда цена, а не оставляет гадать."""
    calc = _calc_price(line.quote_item) if line.quote_item_id else None
    return calc is not None and line.unit_price is not None and calc[1] == line.unit_price


def _shipping_hints(deals: list, user) -> dict[str, list[dict]]:
    """Ключи карточки заказа: `ready_to_ship` — отгружать или выставить счёт; `awaiting_contract` — ждёт подписи."""
    hints = _ready_to_ship(deals, user)
    unsigned = [hint for hint in hints if hint["wait"] == "contract"]
    return {
        "ready_to_ship": [
            {key: hint[key] for key in ("number", "wait", "can_ship", "who", "part") if key in hint}
            for hint in hints
            if hint["wait"] != "contract"
        ],
        "awaiting_contract": [
            {key: hint[key] for key in ("number", "is_project", "can_ship", "who", "part") if key in hint}
            for hint in unsigned
        ],
    }


def _reserved_part(deal) -> Optional[dict]:
    """WAY-ACCEPT-2: `{reserved, total, unit}`, когда резерв держит не весь ещё не отгруженный товар проекта (последнее
    принятое КП, пока не принято — последнее); весь или считать нечего — `None`. Одна единица у всех строк — числа в
    ней, разные — позиции, удержанные целиком (`unit` пуст): метры со штуками не складываются."""
    from sales.models import Quote
    from supply.services.shortage import goods_items, shipped_by_item

    from crm.constants import QuoteStatusCode

    quotes = Quote.objects.filter(deal=deal).order_by("-version")
    quote = quotes.filter(status__code=QuoteStatusCode.APPROVED).first() or quotes.first()
    if quote is None:
        return None
    items = goods_items([quote.pk]).get(quote.pk, [])
    ids = [item.pk for item in items]
    shipped, reserved = shipped_by_item(ids), stock.reserved_by_item(ids)
    rows = []  # (ещё не отгружено, из них в резерве, единица)
    for item in items:
        need = item.quantity - shipped.get(item.pk, 0)
        if need > 0:
            unit = item.unit or (item.product.uom.name if item.product.uom_id else "")
            rows.append((need, min(reserved.get(item.pk, 0), need), unit))
    if all(held >= need for need, held, _unit in rows):
        return None
    units = {unit for _need, _held, unit in rows}
    if len(units) == 1 and "" not in units:
        total, held_total = sum(need for need, _h, _u in rows), sum(held for _n, held, _u in rows)
        return {"reserved": _plain(held_total), "total": _plain(total), "unit": units.pop()}
    return {"reserved": str(sum(held >= need for need, held, _u in rows)), "total": str(len(rows)), "unit": ""}


def _plain(value) -> str:
    """Количество без лишних нулей: `4.000` → `4`, `2.50` → `2.5`."""
    text = f"{Decimal(value):f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _ready_to_ship(deals: list, user) -> list[dict]:
    """WAY-3: проекты принятого заказа, товар которых лежит в резерве: пора отгружать или чего отгрузка ждёт (договор,
    затем счёт — `shipping_refusal`, то же правило и те же люди, что в отказе). Заявка, чьё КП клиент не принял, проектом
    ещё не стала (`is_project` = нет): ждёт договора, подписывать пока нечего и некому."""
    from inventory.access import can_manage_fulfillment
    from sales.services import delivery_progress, delivery_wait
    from supply.services.tasks import project_people

    from accounts.services.staff_position import position_of

    held = {row.deal_id for row in stock.active_reservations().filter(deal__in=deals) if row.remaining > 0}
    waits, parts = {}, {}
    for deal in deals:
        if deal.pk in held:
            word, _number = delivery_wait.delivery_wait(deal)
            if word in (delivery_wait.SHIPMENT, delivery_wait.INVOICE):
                waits[deal.pk] = (deal.number, delivery_progress.shipping_refusal(deal))
                if part := _reserved_part(deal):
                    parts[deal.pk] = part
    people = project_people(
        [pk for pk, (_number, refusal) in waits.items() if refusal is None],
        can_manage_fulfillment,
        "fulfillment.manage",
    )
    can_ship = can_manage_fulfillment(user)
    hints = []
    for deal_id, (number, refusal) in waits.items():
        if refusal is None:
            word, is_project = delivery_wait.SHIPMENT, True
            who = [
                {"name": person_name(account), "position": position_of(account) or None} for account in people[deal_id]
            ]
        else:
            is_project = refusal["project"] is not None
            word = refusal["reason"] if is_project else delivery_progress.NO_CONTRACT
            # пока договор не подписан или счёт не выставлен, выход — у тех, кто это делает
            doers = refusal["who_can"] if is_project else []
            who = [{key: p[key] for key in ("name", "position", "assign") if key in p} for p in doers]
        hint = {"number": number, "wait": word, "is_project": is_project, "can_ship": can_ship, "who": who}
        if deal_id in parts:
            hint["part"] = parts[deal_id]
        hints.append(hint)
    return hints


def present_order(order: SupplierOrder, user, *, detail: bool = False) -> dict:
    prices = can_see_supplier_prices(user)
    manage = can_manage_supply(user)
    lines = list(order.lines.select_related("quote_item") if detail else order.lines.all())
    overdue = is_overdue(order)
    total = sum((line.unit_price * line.quantity for line in lines if line.unit_price is not None), Decimal("0"))
    deals: dict[int, Any] = {}
    for line in lines:
        if line.deal_id and line.deal_id not in deals:
            deals[line.deal_id] = line.deal
    status = order.status
    shipped = shipped_awaiting_receipt(order)
    missing_prices, missing_date = send_gaps(order, lines)
    complete = not missing_prices and not missing_date
    # СНАБ-1: «Отправлен» говорит о письме правду — итог письма нужен и строке списка (только у отправленного заказа)
    mail = _mail_state(order) if detail or status == OrderStatus.SENT else None
    row = {
        "id": order.pk,
        "number": order.number,
        "status": status,
        "mail_state": mail["state"] if mail and status == OrderStatus.SENT else None,
        "supplier": {"id": order.supplier_id, "name": order.supplier.name} if order.supplier_id else None,
        "expected_date": order.expected_date.isoformat() if order.expected_date else None,
        "overdue": overdue,
        "days_overdue": (today() - order.expected_date).days if overdue else None,
        "currency": order.currency.code if order.currency_id else None,
        "lines_count": len(lines),
        "quantity": sum(line.quantity for line in lines),
        "received_quantity": sum(line.received_quantity for line in lines),
        "receipt_state": _receipt_state(order, lines),
        "total": _money(total) if prices and any(line.unit_price is not None for line in lines) else None,
        "projects": [_deal_ref(deal) for deal in deals.values()],
        "created_at": order.created_at.isoformat(),
        "created_by_name": person_name(order.created_by) if order.created_by_id else None,
        "created_by": person_ref(order.created_by) if order.created_by_id else None,
        "actions": {
            "edit": manage and status == OrderStatus.DRAFT,
            "send": manage and status == OrderStatus.DRAFT and complete and order.supplier_id is not None,
            "request_price": manage
            and status == OrderStatus.DRAFT
            and missing_prices > 0
            and order.supplier_id is not None,
            "resend": bool(detail and manage and status == OrderStatus.SENT and can_send_again(order, mail)),
            "confirm": manage and status == OrderStatus.SENT,
            "reschedule": manage and status in OVERDUE_STATUSES,
            "ship": manage and status == OrderStatus.CONFIRMED and not shipped,
            "receive": manage and status == OrderStatus.CONFIRMED,
            "cancel": manage
            and status in (OrderStatus.DRAFT, OrderStatus.SENT, OrderStatus.CONFIRMED)
            and not any(line.received_quantity for line in lines),
        },
    }
    if not detail:
        return row
    photos = main_photos(line.product_id for line in lines)
    needing = unconfirmed_lines(lines)
    row.update(
        {
            "supplier": (
                {"id": order.supplier_id, "name": order.supplier.name, "email": supplier_email(order.supplier) or None}
                if order.supplier_id
                else None
            ),
            "note": order.note,
            "partner_note": order.partner_note,
            # СЦ-10: чего не хватает черновику для отправки — число строк без цены (не суммы) и нет ли даты.
            "send_missing": (
                None if status != OrderStatus.DRAFT or complete else {"prices": missing_prices, "date": missing_date}
            ),
            "price_request": _price_request_state(order),
            "sent_at": order.sent_at.isoformat() if order.sent_at else None,
            "sent_to": order.sent_to or None,
            "mail": mail,
            "handed_manually": order.handed_manually,
            "handed_note": order.handed_note or None,
            "confirmed_at": order.confirmed_at.isoformat() if order.confirmed_at else None,
            "confirm_source": order.confirm_source or None,
            "confirm_person": order.confirm_person or None,
            "confirm_occurred_on": order.confirm_occurred_on.isoformat() if order.confirm_occurred_on else None,
            "confirm_comment": order.confirm_comment or None,
            "confirmed_by": person_ref(order.confirmed_by) if order.confirmed_by_id else None,
            "shipments": [
                {
                    "id": notice.pk,
                    "supplier_doc": notice.supplier_doc,
                    "carrier": notice.carrier or None,
                    "tracking_number": notice.tracking_number or None,
                    "shipped_on": notice.shipped_on.isoformat() if notice.shipped_on else None,
                    "source": notice.source,
                    "source_person": notice.source_person or None,
                    "occurred_on": notice.occurred_on.isoformat() if notice.occurred_on else None,
                    "comment": notice.comment or None,
                    "recorded_by": person_ref(notice.recorded_by) if notice.recorded_by_id else None,
                    "at": notice.created_at.isoformat(),
                }
                for notice in order.shipment_notices.select_related("recorded_by__crm_user_mapping")
            ],
            "received_at": order.received_at.isoformat() if order.received_at else None,
            **_shipping_hints(list(deals.values()) if any(line.received_quantity for line in lines) else [], user),
            "cancelled_at": order.cancelled_at.isoformat() if order.cancelled_at else None,
            "cancel_reason": order.cancel_reason or None,
            "lines": [
                {
                    "id": line.pk,
                    "position": line.position,
                    "product_id": line.product_id,
                    "item": item_ref(line.product, photos) if line.product_id else None,
                    "name": line.name,
                    "article": line.article,
                    # СНАБ-2: строка просит название для партнёра в окне отправки (карточка не подтверждена, сотрудник не назвал)
                    "needs_partner_name": status == OrderStatus.DRAFT and line in needing,
                    "unit": line.unit,
                    "quantity": line.quantity,
                    "received_quantity": line.received_quantity,
                    "unit_price": _money(line.unit_price) if prices and line.unit_price is not None else None,
                    "line_total": (
                        _money(line.unit_price * line.quantity) if prices and line.unit_price is not None else None
                    ),
                    "deal": _deal_ref(line.deal),
                    "quote_item_id": line.quote_item_id,
                    "offer": _offer_ref(line.supplier_offer),
                    "price_from_calc": _price_from_calc(line),
                    "tracking": trace.tracking_of(line.product),
                    "requires_doc": trace.requires_doc(line.product),
                }
                for line in lines
            ],
            "receipts": [
                {
                    "id": receipt.pk,
                    "received_at": receipt.received_at.isoformat(),
                    "received_by_name": person_name(receipt.received_by) if receipt.received_by_id else None,
                    "received_by": person_ref(receipt.received_by) if receipt.received_by_id else None,
                    "supplier_doc": receipt.supplier_doc or None,
                    "note": receipt.note or None,
                    "lines": [
                        {"order_line_id": rl.order_line_id, **present_receipt_line(rl, photos)}
                        for rl in receipt.lines.all()
                    ],
                }
                for receipt in order.receipts.select_related("received_by__crm_user_mapping").prefetch_related(
                    "lines__order_line__product", "lines__trace_units"
                )
            ],
            "log": [
                {
                    "kind": entry.kind,
                    "at": entry.created_at.isoformat(),
                    "by_name": person_name(entry.user) if entry.user_id else None,
                    "by": person_ref(entry.user) if entry.user_id else None,
                    "detail": entry.detail or None,
                }
                for entry in order.log.select_related("user__crm_user_mapping")
            ],
        }
    )
    return row


def _list_queryset(*, working: bool = False):
    base = test_companies.hide(SupplierOrder.objects.all(), "supplier") if working else SupplierOrder.objects
    return base.select_related("supplier", "currency", "created_by__crm_user_mapping", "sent_mail").prefetch_related(
        "lines__deal__company",
        "lines__deal__stage",
        "lines__product__category",
        "lines__product__domain_type",
        "lines__supplier_offer__delivery_basis",
        "shipment_notices",
        "receipts",
    )


def _offer_ref(offer) -> Optional[dict]:
    """Цена поставщика, из которой создана строка (ADR-0021 п. 6): Incoterms и срок цены; сама цена — в строке под правом."""
    if offer is None:
        return None
    valid_until = offer.valid_until
    return {
        "id": offer.pk,
        "incoterms": offer.delivery_basis.code if offer.delivery_basis_id else None,
        "valid_until": valid_until.isoformat() if valid_until else None,
        "expired": bool(valid_until and valid_until < today()),
    }


def list_orders(
    user, *, status: str = "", supplier_id: Optional[int] = None, q: str = "", number: str = "", overdue: bool = False
) -> dict:
    require_staff(user)
    qs = _list_queryset(working=True)
    if number:
        qs = qs.filter(number=number)
    if status:
        qs = qs.filter(status=status)
    if supplier_id:
        qs = qs.filter(supplier_id=supplier_id)
    if overdue:
        qs = qs.filter(status__in=OVERDUE_STATUSES, expected_date__lt=today())
    if q:
        qs = qs.filter(Q(number__icontains=q) | Q(supplier__name__icontains=q) | Q(lines__name__icontains=q)).distinct()
    rows = list(qs.order_by("-created_at", "-id")[:MAX_ROWS])
    return {"results": [present_order(order, user) for order in rows], "rights": order_rights(user)}


def order_rights(user) -> dict:
    return {
        "manage": can_manage_supply(user),
        "ship": can_manage_fulfillment(user),
        "prices": can_see_supplier_prices(user),
    }


def _detail(user, order: SupplierOrder) -> dict:
    from portal.services import auto_messages

    rights = order_rights(user)
    can_receive = rights["manage"] and order.status == OrderStatus.CONFIRMED
    return {
        **present_order(order, user, detail=True),
        "rights": rights,
        # OUT-A2: что увидит партнёр после «Принять товар» — тем же выбором получателей, что отправка.
        "client_receives": auto_messages.describe_partner_goods_received(order) if can_receive else None,
    }


def get_order(user, order_id: int) -> dict:
    require_staff(user)
    order = _list_queryset().filter(pk=order_id).first()
    if order is None:
        raise StockError("ORDER_NOT_FOUND", 404)
    return _detail(user, order)


def present_detail(user, order: SupplierOrder) -> dict:
    """Карточка заказа после действия (перечитана с предзагрузкой строк)."""
    return _detail(user, _list_queryset().get(pk=order.pk))


@transaction.atomic
def change_expected_date(user, order_id: int, *, expected_date: date, reason: str) -> SupplierOrder:
    """ORDER-DATE-1: a new expected date for a sent or confirmed order that is not fully received.

    The date is part of the draft only until the order goes out; afterwards it changes as a fact, with a reason kept in the
    order history. Nothing goes to the partner from here; the partner's request to move is answered by this date.
    """
    require_supply(user)
    order = _order_or_404(order_id, lock=True)
    if order.status in (OrderStatus.RECEIVED, OrderStatus.CANCELLED):
        raise StockError("ORDER_CLOSED", 409)
    if order.status not in OVERDUE_STATUSES:
        raise StockError("TRANSITION_NOT_ALLOWED", 409, current=order.status)
    reason = (reason or "").strip()
    if not reason:
        raise StockError("REASON_REQUIRED", 409)
    if expected_date == order.expected_date:
        raise StockError("EXPECTED_DATE_UNCHANGED", 409)
    if expected_date < today():
        raise StockError("EXPECTED_DATE_PAST", 409)
    old = text_date(order.expected_date) or "не задана"
    _apply_expected_date(order, expected_date)
    order.save(update_fields=[*_EXPECTED_DATE_FIELDS, "updated_at"])
    _log(order, OrderLogKind.EDITED, user, f"Ожидаемая дата: {old} → {text_date(expected_date)}. {reason}")
    return order


# ── просрочка ──────────────────────────────────────────────────────────────────────────────────────────────────────


def overdue_orders(user) -> list[dict]:
    """Источник вида очереди `supplier_overdue`: просроченные заказы (ожидаемая дата прошла, не получены). Видит держатель
    права снабжения: очередь — рабочий список действий, а не справка."""
    require_supply(user)
    qs = (
        _list_queryset(working=True)
        .filter(status__in=OVERDUE_STATUSES, expected_date__lt=today())
        .order_by("expected_date", "id")
    )
    return [
        {
            "id": order.pk,
            "number": order.number,
            "status": order.status,
            "supplier_name": order.supplier.name,
            "expected_date": order.expected_date.isoformat(),
            "days_overdue": (today() - order.expected_date).days,
        }
        for order in qs[:MAX_ROWS]
    ]


def notify_overdue() -> int:
    """Уведомить о просроченных заказах (раз на заказ): создатель заказа и держатели права снабжения. Вызывает задача
    Celery раз в сутки; повторный вызов того же дня ничего не шлёт."""
    from accounts.services.permissions import staff_has_permission
    from crm.services.zone_access import platform_employees
    from notifications.services import notify_platform_admins, notify_user

    sent = 0
    qs = _list_queryset().filter(
        status__in=OVERDUE_STATUSES, expected_date__lt=today(), overdue_notified_at__isnull=True
    )
    company_id = _own_company_id()
    holders = []
    if company_id:
        holders = [u for u in platform_employees(company_id) if staff_has_permission(u, "supply.manage")]
    for order in qs:
        with transaction.atomic():
            fresh = SupplierOrder.objects.select_for_update().get(pk=order.pk)
            # the date may have moved since the list was read: judge the order as it is now, under the lock
            if fresh.overdue_notified_at is not None or not is_overdue(fresh):
                continue
            recipients = {u.pk: u for u in holders}
            if company_id and order.created_by_id:
                creator = platform_employees(company_id).filter(pk=order.created_by_id).first()
                if creator is not None:
                    recipients[creator.pk] = creator
            days = (today() - fresh.expected_date).days
            notice = dict(
                title=f"Заказ {order.number} просрочен",
                message=f"Поставщик {order.supplier.name} не поставил товар к {fresh.expected_date.strftime('%d.%m.%Y')} (просрочка {days} дн.)",
                link=f"/erp/stock/{order.number}",
                type_code="WARNING",
                event_code="supplier_order.overdue",
                event_params={
                    "number": order.number,
                    "supplier": order.supplier.name,
                    "expected_date": fresh.expected_date.isoformat(),
                    "days": days,
                },
            )
            for recipient in recipients.values():
                notify_user(user=recipient, **notice)
                sent += 1
            if not recipients:  # RESP-2: nobody to tell by name — the administrators, never a silent mark
                notify_platform_admins(**notice)
                sent += 1
            fresh.overdue_notified_at = timezone.now()
            fresh.save(update_fields=["overdue_notified_at"])
            _log(fresh, OrderLogKind.OVERDUE, None, f"{days} дн.")
    return sent

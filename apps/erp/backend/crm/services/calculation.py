"""Расчёт по заявке (D2-1, SPEC-v3 §7.4, путь заявки шаги 3–4).

Расчёт — черновик КП заявки (последняя версия, собранная сотрудником) и его позиции; задание расчёта — проекция
резолюции EDS (`CalcTask`). Здесь — правила экрана «Расчёт» Платформы:

* **Зона строки** — по типу позиции (ADR-0012 п. 6): услуга (карточка каталога `SERVICES` или строка без карточки
  типа «услуга») — зона `services`, право `quote.visa_services`; всё остальное — `goods`, право `quote.visa_goods`.
  Правит, добавляет, удаляет и визирует строку только держатель права её зоны (снабженец не правит услугу,
  гл. инженер — товар); суперпользователь — как все, по своим правам (RESP-3). Кто визирует — факт визы (`CalcLine.visa_by`):
  список «сотрудников зоны» в CRM ещё не появился (B-007), поэтому визирует любой держатель права зоны.
* **Закупка** товара — цена за единицу в валюте строки (`frozen_base_price`); услуги — ставка бригады × дни (их
  вводит гл. инженер, `CalcLine.crew_rate` / `crew_days`), закупка услуги напрямую не правится.
  **Клиенту** — цена без НДС за единицу; из неё считается наценка строки (`margin_percent`), как в движке КП:
  клиенту = себестоимость × (1 + наценка) × (1 − скидка).
* **Виза** снимается любой правкой строки (она подтверждает именно эти цифры). Визировать можно строку с закупкой
  и ценой клиенту.
* **«Расчёт готов»** — только когда завизированы все строки КП, иначе 409 `VISAS_MISSING`: КП уходит на одобрение
  директору в EDS тем же путём, что и после виз КП (`eds_quote_approval.request_director_approval`, событие
  `quote.ready_for_approval` с визами строк).
* Видимость себестоимости (решения архитектора по Q-D2-1-2 и Q-D2-1-4, режет сам ERP): закупку и себестоимость
  строки (у услуги — ставку и дни бригады) видит держатель `quote.view_cost_margin` или права визы зоны этой строки,
  цены поставщика — `quote.view_cost_margin` или зона товаров; наценку, итоги себестоимости и наценки и порог маржи
  резолюции — только `quote.view_cost_margin`. Бухгалтер — цены клиенту и итоги без себестоимости.

Ошибки — `CalcError(code, status)`; вьюхи отдают `{"detail": code}`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Iterable, Optional

from ai.services.import_applied import REQUEST_TYPE, AppliedRecords, crm_user_id_of
from django.db import DataError, transaction
from django.db.models import Max, Q
from django.utils import timezone
from parties import test_companies
from sales.services import deal_numbers

from accounts.constants import Permission
from accounts.models import CustomUser
from accounts.services.permissions import holds_by_role, is_seller, member_has_permission
from catalog.item_ref import item_ref, main_photos
from catalog.match_check import mismatches
from core.currency import BASE_CURRENCY, line_amount
from core.quantity import as_qty, to_qty
from crm.services._plural import pluralize_ru

from ..constants import DealStageCode, QuoteStatusCode
from ..models import ActivityLog, CalcLine, CalcLineKind, CalcPriceBasis, CalcTask, CalcTaskAssignee
from ..models import CalcZone as Zone
from ..models import Deal, Quote, QuoteItem
from . import calc_partner_price, zone_access
from .assignment import leader_can_act

logger = logging.getLogger(__name__)

ZONE_PERMISSION = {
    Zone.GOODS: Permission.QUOTE_VISA_GOODS.value,
    Zone.SERVICES: Permission.QUOTE_VISA_SERVICES.value,
}
#: Стадии сделки, в которых заявка «в расчёте» (список «Заявки в расчёте»); `all` добавляет ушедшие дальше.
OPEN_STAGES = (DealStageCode.SOURCING, DealStageCode.CALCULATING)
#: Индикаторы виз заявки (SPEC-v3 §7.4): товары со склада, товары под заказ, услуги.
VISA_GROUPS = ("stock", "supply", "engineer")
MAX_LINES_PER_CALL = 50
MAX_ROWS = 300
_CENT = Decimal("0.01")
_MARKUP_MAX = Decimal("500")


class CalcError(Exception):
    def __init__(self, code: str, status: int = 409, **extra: Any) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.extra = extra


# ── права ──────────────────────────────────────────────────────────────────────────────────────────────────────────


def _own_company_id() -> Optional[int]:
    from core.tenant import own_company_id

    return own_company_id()


def has_perm(user, perm: str) -> bool:
    company_id = _own_company_id()
    return bool(company_id) and member_has_permission(user, company_id, perm)


def zone_rights(user) -> dict[str, bool]:
    return {zone: has_perm(user, perm) for zone, perm in ZONE_PERMISSION.items()}


def _require_staff(user) -> None:
    # Not a bypass of an object rule: every action behind this gate asks its own right (and names who can); reading is his.
    if not (getattr(user, "is_superuser", False) or is_seller(user)):
        raise CalcError("BACKOFFICE_ONLY", 403)


def _require_zone(user, zone: str) -> None:
    if not has_perm(user, ZONE_PERMISSION[zone]):
        raise CalcError(
            "ZONE_NOT_PERMITTED",
            403,
            zone=zone,
            reason="zone_not_permitted",
            who_can=zone_access.who_can(ZONE_PERMISSION[zone]),
        )


def _require(user, perm: str) -> None:
    if not has_perm(user, perm):
        raise CalcError("ROLE_NOT_PERMITTED", 403, reason="role_not_permitted", who_can=zone_access.who_can(perm))


def person_name(user) -> str:
    if user is None:
        return ""
    return (user.get_full_name() or user.email or "").strip() or f"Сотрудник #{user.pk}"


# ── строки ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def calc_of(item: QuoteItem) -> Optional[CalcLine]:
    try:
        return item.calc
    except CalcLine.DoesNotExist:
        return None


def zone_of(item: QuoteItem) -> str:
    """Зона строки: услуга по карточке каталога или по типу строки без карточки — `services`, иначе `goods`."""
    if item.product_id:
        return Zone.SERVICES if item.product.is_service else Zone.GOODS
    calc = calc_of(item)
    return Zone.SERVICES if calc is not None and calc.kind == CalcLineKind.SERVICE else Zone.GOODS


def _own_offers(product_ids: Iterable[int]) -> dict[int, Any]:
    """Своё предложение (склад компании): `SupplierOffer` своей компании — остаток и срок со склада."""
    from catalog.models import SupplierOffer

    ids = [pid for pid in set(product_ids) if pid]
    company_id = _own_company_id()
    if not ids or not company_id:
        return {}
    found: dict[int, Any] = {}
    for offer in SupplierOffer.objects.filter(product_id__in=ids, supplier_id=company_id, is_active=True).order_by(
        "product_id", "-stock_quantity"
    ):
        found.setdefault(offer.product_id, offer)
    return found


def _supplier_offers(product_ids: Iterable[int]) -> dict[int, Any]:
    """Лучшее предложение внешнего поставщика по карточке без привязки к строке (поиск позиций каталога): действующее
    и уже начавшее действовать, самое дешёвое в сумах — то же правило `calc_partner_price` без условий строки."""
    found = calc_partner_price.candidates(product_ids, own_company_id=_own_company_id(), target=None)
    return {
        pid: option.offer
        for pid, (options, _expired) in found.items()
        if (option := calc_partner_price.best(options)) is not None
    }


def line_supplier_offer(
    item: QuoteItem,
    partners: Optional[dict[tuple[int, Optional[str]], tuple[list, Any]]] = None,
):
    """Предложение поставщика строки-товара: выбранное в расчёте (`item.offer`, внешний поставщик), иначе лучшая цена,
    подходящая строке (`calc_partner_price.best` — то же правило `fit_reason`, что и автовыбор закупки: срок начала,
    минимальная партия, остаток, базис). Подходящей нет — None: поставщика у строки нет, срок «уточняется», черновик заказа
    уйдёт «без поставщика». Услуга или строка без карточки — None. `partners` — уже подгруженные цены партнёров
    (`_Context.partners`, экран расчёта), иначе запрос по одной строке."""
    if item.offer_id and item.offer.supplier_id != _own_company_id():
        return item.offer
    if not item.product_id or zone_of(item) != Zone.GOODS:
        return None
    key = (item.product_id, _target_currency(item))
    if partners is None or key not in partners:
        found = calc_partner_price.candidates([item.product_id], own_company_id=_own_company_id(), target=key[1])
        partners = {(pid, key[1]): value for pid, value in found.items()}
    options, _expired = partners.get(key, ([], None))
    option = calc_partner_price.best(options, _line_need(item))
    return option.offer if option is not None else None


def supplier_lead_days(offer, quantity: int) -> Optional[int]:
    """Срок поставщика на `quantity` единиц: его наличие покрывает — срок со склада поставщика, иначе — под заказ (поля
    `SupplierOffer`: «stock_quantity за in_stock_lead_time_days, остальное за order_lead_time_days»). Нет данных — None.
    """
    if offer is None:
        return None
    if offer.stock_quantity and offer.stock_quantity >= quantity and offer.in_stock_lead_time_days:
        return offer.in_stock_lead_time_days
    return offer.order_lead_time_days or offer.in_stock_lead_time_days or None


def _money(value: Any) -> Optional[str]:
    if value is None:
        return None
    return f"{Decimal(str(value)).quantize(_CENT, rounding=ROUND_HALF_UP):.2f}"


def _margin(cost: Decimal, price: Decimal) -> Optional[Decimal]:
    """Маржа на цену, % — (цена − себестоимость) / цена: так порог считает и проверка КП (`compute_quote_economics`)."""
    if cost is None or price is None or cost <= 0 or price <= 0:
        return None
    return ((price - cost) / price * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def _threshold(task: CalcTask, quote: Optional[Quote]) -> Optional[Decimal]:
    """Порог маржи: из задания резолюции, иначе из настроек компании (как в проверке КП)."""
    if task.min_margin_pct is not None:
        return Decimal(str(task.min_margin_pct))
    if quote is None:
        return None
    from .quotes.pricing import compute_quote_economics

    return Decimal(str(compute_quote_economics(quote)["min_margin_percent"]))


def _fmt1(value: Optional[Decimal]) -> Optional[str]:
    return None if value is None else f"{value:.1f}"


def _fmt_deal(value: Optional[Decimal], threshold: Optional[Decimal]) -> Optional[str]:
    """Маржа сделки для показа (правило `deal_margin_display`: ниже порога не выглядит равной порогу)."""
    if value is None:
        return None
    from .quotes.pricing import deal_margin_display

    shown = deal_margin_display(value, threshold)
    return f"{shown:.2f}" if shown != shown.quantize(Decimal("0.1")) else f"{shown:.1f}"


def _below(margin: Optional[Decimal], threshold: Optional[Decimal]) -> bool:
    return margin is not None and threshold is not None and margin < threshold


def _markup(cost: Decimal, price: Decimal) -> Optional[str]:
    if cost is None or cost <= 0:
        return None
    return f"{((price - cost) / cost * Decimal('100')).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP):.1f}"


@dataclass
class _Context:
    own: dict[int, Any] = field(default_factory=dict)
    #: Склад (D2-2): остаток, резервы проектов и ячейки по товарам; резерв по строкам расчёта.
    stock: dict[int, Any] = field(default_factory=dict)
    reserved: dict[int, int] = field(default_factory=dict)
    #: Главное фото карточек строк (ЕД-4): одна выборка на расчёт.
    photos: dict[int, int] = field(default_factory=dict)
    #: РАСЧ-1: цены партнёров по (карточка, валюта строки) — действующие от дешёвой и последняя истёкшая.
    partners: dict[tuple[int, Optional[str]], tuple[list, Any]] = field(default_factory=dict)
    #: РАСЧ-1: порог маржи, % (None — не задан); строки ниже него получают предупреждение.
    threshold: Optional[Decimal] = None
    #: РАСЧ-3: целевая маржа и шаг округления компании — для «вернуть N %» и подписи правил цены.
    policy: Optional[Any] = None


def _context(items: list[QuoteItem], *, with_partners: bool = True) -> _Context:
    from inventory.services import stock

    ids = [it.product_id for it in items if it.product_id]
    partners: dict[tuple[int, Optional[str]], tuple[list, Any]] = {}
    by_target: dict[Optional[str], set[int]] = {}
    for it in items if with_partners else ():
        if it.product_id and not it.product.is_service:
            by_target.setdefault(_target_currency(it), set()).add(it.product_id)
    for target, pids in by_target.items():
        found = calc_partner_price.candidates(pids, own_company_id=_own_company_id(), target=target)
        partners.update({(pid, target): value for pid, value in found.items()})
    return _Context(
        partners=partners,
        own=_own_offers(ids),
        stock=stock.availability(ids),
        reserved=stock.reserved_by_item(it.pk for it in items),
        photos=main_photos(ids),
    )


def _stock_of(item: QuoteItem, ctx: _Context) -> Optional[dict]:
    """Склад по строке-товару: на складе всего, свободно (после резервов), зарезервировано за этой строкой, ячейка и сколько
    строка может взять (`available`). Учёт движений есть (D2-2) — остаток оттуда; нет — прежнее поведение D2-1: наличие из
    своего предложения (`SupplierOffer.stock_quantity`). Строка без карточки каталога — None (склада у неё нет)."""
    if not item.product_id:
        return None
    reserved = ctx.reserved.get(item.pk, 0)
    state = ctx.stock.get(item.product_id)
    if state is not None and state.tracked:
        return {
            "on_hand": state.on_hand,
            "free": state.free,
            "reserved": reserved,
            "cell": state.main_cell,
            "available": state.free + reserved,
        }
    own = ctx.own.get(item.product_id)
    on_hand = own.stock_quantity if own is not None else 0
    return {
        "on_hand": on_hand,
        "free": on_hand,
        "reserved": 0,
        "cell": None,
        "available": on_hand,
    }


def _line_kind(item: QuoteItem, zone: str, ctx: _Context) -> tuple[str, Optional[int]]:
    """Тип для экрана: услуга; товар со склада (свободный остаток покрывает количество); товар под заказ."""
    if zone == Zone.SERVICES:
        return "service", None
    info = _stock_of(item, ctx)
    on_hand = info["on_hand"] if info is not None else None
    if info is not None and info["available"] >= item.quantity and info["available"] > 0:
        return "goods", on_hand
    return "goods_to_order", on_hand


#: Пометка КП, когда срок дефицитной части неизвестен (нет предложения поставщика со сроком): в «Условиях поставки» КП —
#: «Сроки поставки: …уточняется», в договоре — «в сроки, согласованные Сторонами» (`Quote.delivery_lead_time_days` = 0).
LEAD_PENDING_NOTE = "Срок поставки позиций под заказ уточняется"


def delivery_lead(item: QuoteItem, ctx: _Context) -> Optional[int]:
    """Срок строки для КП и договора (D26G-8): максимум из срока «со склада» и срока поставщика на дефицитную часть.

    Срок, который вписал человек (`calc.lead_manual`), выигрывает всегда: и у срока «со склада» своего предложения,
    и у более длинного срока поставщика (QUOTE-TERMS-DEFAULT) — это решение снабженца, расчёт его не переписывает.
    Иначе: свободный остаток (с резервом этой строки) покрывает количество — срок строки как есть (со склада или введённый
    снабженцем). Дефицит — срок поставщика на недостающее (`supplier_lead_days`), но не меньше срока строки. Срока
    поставщика нет: срок, введённый снабженцем (отличный от срока «со склада» своего предложения), считается данными;
    иначе — None («срок уточняется»). Логистика в данных отдельно не хранится — входит в срок поставщика."""
    current = item.lead_time_days or 0
    if zone_of(item) != Zone.GOODS or not item.product_id:
        return current
    if current and getattr(item, "calc", None) is not None and item.calc.lead_manual:
        return current  # срок вписал человек: это данные, даже если он совпал со сроком «со склада» своего предложения
    info = _stock_of(item, ctx)
    available = max(info["available"], 0) if info is not None else 0
    if available >= item.quantity:
        return current
    supplier = supplier_lead_days(line_supplier_offer(item, ctx.partners), item.quantity - available)
    if supplier:
        return max(current, supplier)
    own = ctx.own.get(item.product_id)
    stock_lead = own.in_stock_lead_time_days if own is not None else 0
    if current and current != stock_lead:
        return current
    return None


def apply_delivery_leads(quote: Quote, items: list[QuoteItem]) -> list[int]:
    """«Расчёт готов»: срок строк-товаров пересчитывается по складу и поставщику (`delivery_lead`). Пишется прямо в базу
    (`update`), без новой версии строки — визы остаются. Строки с неизвестным сроком получают 0, а КП — пометку
    `LEAD_PENDING_NOTE` и общий срок 0 (если срок КП и пометку не задали руками); данные появились при повторном
    «Расчёт готов» — пометка снимается. Вернуть id строк с неизвестным сроком."""
    ctx = _context(items)
    pending: list[int] = []
    for item in items:
        lead = delivery_lead(item, ctx)
        if lead is None:
            pending.append(item.pk)
            lead = 0
        if lead != (item.lead_time_days or 0):
            QuoteItem.objects.filter(pk=item.pk).update(lead_time_days=lead)
            item.lead_time_days = lead
    ours = quote.delivery_note == LEAD_PENDING_NOTE and quote.delivery_lead_time_days == 0
    if pending and quote.delivery_lead_time_days is None and not quote.delivery_note:
        quote.delivery_lead_time_days, quote.delivery_note = 0, LEAD_PENDING_NOTE
        quote.save(update_fields=["delivery_lead_time_days", "delivery_note", "updated_at"])
    elif not pending and ours:
        quote.delivery_lead_time_days, quote.delivery_note = None, ""
        quote.save(update_fields=["delivery_lead_time_days", "delivery_note", "updated_at"])
    return pending


def _visa_group(kind: str) -> str:
    return {"goods": "stock", "goods_to_order": "supply", "service": "engineer"}[kind]


def is_signed(item: QuoteItem, calc: Optional[CalcLine] = None) -> bool:
    """Виза действует, если поставлена в зоне строки и строка с тех пор не менялась (версия `QuoteItem` та же —
    правку через любой путь, в том числе старый `crm/quote-items`, виза не переживает)."""
    calc = calc if calc is not None else calc_of(item)
    return (
        calc is not None
        and calc.visa_at is not None
        and calc.visa_zone == zone_of(item)
        and calc.visa_item_version == item.version
    )


def _stock_payload(item: QuoteItem, zone: str, ctx: _Context, on_hand: Optional[int]) -> dict:
    """Колонка «Склад»: на складе, свободно, ячейка, зарезервировано за строкой (D2-2, B-D21-1)."""
    info = _stock_of(item, ctx) if zone == Zone.GOODS else None
    if info is None:
        return {"on_hand": on_hand, "free": None, "cell": None, "reserved": None}
    return {
        "on_hand": info["on_hand"],
        "free": info["free"],
        "cell": info["cell"],
        "reserved": info["reserved"],
    }


def _line_need(item: QuoteItem) -> calc_partner_price.LineNeed:
    """ЦЕНА-П: что строка требует от цены партнёра — количество, базис и срок КП."""
    quote = item.quote if item.quote_id else None
    return calc_partner_price.LineNeed(
        quantity=item.quantity,
        basis_id=quote.delivery_basis_id if quote is not None else None,
        quote_valid_until=quote.valid_until if quote is not None else None,
    )


def _option_payload(option, *, chosen: bool, need: Optional[calc_partner_price.LineNeed] = None) -> dict:
    offer = option.offer
    return {
        "fit_reason": calc_partner_price.fit_reason(offer, need),
        "offer_id": offer.pk,
        "supplier": offer.supplier.name,
        "price": _money(option.price),
        "currency": option.currency,
        "price_date": option.price_date.isoformat(),
        "valid_until": offer.valid_until.isoformat() if offer.valid_until else None,
        "freshness": option.freshness,
        "chosen": chosen,
    }


def _partner_payload(item: QuoteItem, ctx: _Context) -> Optional[dict]:
    """РАСЧ-1: откуда закупка строки и из каких цен партнёров можно выбрать. `source` — цена партнёра, которая сейчас
    стоит в строке (закупку после этого не правили руками); `options` — короткий список действующих цен; `expired` —
    последняя истёкшая цена, когда действующих нет («запросить цену»)."""
    if not item.product_id:
        return None
    options, expired = ctx.partners.get((item.product_id, _target_currency(item)), ([], None))
    need = _line_need(item)
    fitting = calc_partner_price.best(options, need) is not None
    # Источник — по сохранённой связи строки с ценой партнёра (`offer_id`), а не по равенству цены: цена в списке
    # пересчитывается по курсу на сегодня, в строке лежит цена по курсу на день выбора. Ручная правка закупки снимает флаг `partner_priced`, связь с поставщиком (`offer_id`) остаётся.
    calc = getattr(item, "calc", None)
    current = next(
        (o for o in options if calc is not None and calc.partner_priced and item.offer_id == o.offer.pk),
        None,
    )
    return {
        "source": _option_payload(current, chosen=True, need=need) if current is not None else None,
        "options": [
            _option_payload(o, chosen=o is current, need=need) for o in options[: calc_partner_price.MAX_OPTIONS]
        ],
        "expired": (
            {
                "supplier": expired.supplier.name,
                "valid_until": expired.valid_until.isoformat(),
            }
            if expired is not None and not options
            else None
        ),
        "can_request": not fitting,
    }


def _price_mode(item: QuoteItem, calc: Optional[CalcLine]) -> str:
    """Как поставлена цена строки (РАСЧ-3): `margin` — считается сама от маржи; `manual` — человек ввёл цену, она не
    пересчитывается; `legacy` — строка до РАСЧ-3 (наценка или цена как была), цена не меняется сама."""
    if calc is not None and calc.price_basis == CalcPriceBasis.MARGIN:
        return "manual" if item.client_price_fixed is not None else "margin"
    if calc is not None and calc.price_basis == CalcPriceBasis.CLIENT and item.client_price_fixed is not None:
        return "manual"
    return "legacy"


def _margin_target(item: QuoteItem, calc: Optional[CalcLine], ctx: _Context) -> Optional[str]:
    """Маржа, к которой строка «от маржи» стремится и к которой возвращает «вернуть N %»: своя у строки или целевая
    компании. У строки до РАСЧ-3 — null."""
    if _price_mode(item, calc) == "legacy" or ctx.policy is None:
        return None
    value = calc.margin_percent if calc is not None and calc.margin_percent is not None else ctx.policy.target_margin
    return f"{Decimal(value):.1f}"


def line_payload(
    item: QuoteItem,
    ctx: _Context,
    *,
    show_cost: bool,
    rights: dict[str, bool],
    editable: bool,
) -> dict:
    """Строка расчёта. Видимость себестоимости (решение архитектора по Q-D2-1-2): закупку и себестоимость строки
    видит держатель `quote.view_cost_margin` или права визы зоны этой строки (гл. инженер — ставку и дни бригады своих
    услуг, снабженец — закупку и цены поставщика своих товаров); наценку — только `quote.view_cost_margin`."""
    zone = zone_of(item)
    kind, on_hand = _line_kind(item, zone, ctx)
    calc = calc_of(item)
    zone_cost = show_cost or rights.get(zone, False)
    offer_visible = show_cost or rights.get(Zone.GOODS, False)
    supplier = None
    offer = line_supplier_offer(item, ctx.partners)
    if offer is not None:
        supplier = {
            "name": offer.supplier.name,
            "lead_days": offer.order_lead_time_days or offer.in_stock_lead_time_days or None,
            "min_order_qty": offer.min_order_qty,
            "price_valid_until": offer.valid_until.isoformat() if offer.valid_until else None,
            "offer_price": _money(offer.base_price) if offer_visible else None,
            "offer_currency": (offer.currency.code if offer.currency_id else None) if offer_visible else None,
        }
    product = item.product if item.product_id else None
    services = zone == Zone.SERVICES
    partner_price = _partner_payload(item, ctx) if offer_visible and not services else None
    return {
        "id": item.id,
        "position": item.position,
        "name": item.imported_raw_name or (product.name if product else "") or f"Позиция #{item.id}",
        "article": item.mpn
        or (product.manufacturer_part_number if product else "")
        or (product.sku if product else ""),
        "product_id": item.product_id,
        "product_name": product.name if product else None,
        # Черновик карточки (ADR-0027): строку ещё можно сопоставить с опубликованной позицией каталога.
        "product_draft": bool(product is not None and getattr(product.status, "code", None) == "DRAFT"),
        # СЦ-10: строка без карточки похожа на карточку каталога — «Выбрать» или «Новая позиция».
        "catalog_hint": (
            {
                "id": calc.catalog_hint_id,
                "name": calc.catalog_hint.name,
                "mismatch": mismatches(item.imported_raw_name, calc.catalog_hint.name),
            }
            if calc is not None and calc.catalog_hint_id and not item.product_id
            else None
        ),
        # СОПОСТ-1: слова клиента и карточка расходятся в числах с единицами — предупреждение, не запрет.
        "match_mismatch": (
            mismatches(item.imported_raw_name, product.name) if product and item.imported_raw_name else []
        ),
        "item": item_ref(product, ctx.photos),
        "kind": kind,
        "zone": zone,
        "quantity": item.quantity,
        "unit": item.unit,
        "unit_code": item.unit_code or None,
        "stock": _stock_payload(item, zone, ctx, on_hand),
        "supplier": supplier,
        "partner_price": partner_price,
        "lead_days": item.lead_time_days or None,
        "purchase_price": _money(item.frozen_base_price) if zone_cost and not services else None,
        "purchase_currency": (
            (
                (item.frozen_currency.code if item.frozen_currency_id else BASE_CURRENCY)
                if not services
                else BASE_CURRENCY
            )
            if zone_cost
            else None
        ),
        "crew_rate": (
            _money(calc.crew_rate)
            if zone_cost and services and calc is not None and calc.crew_rate is not None
            else None
        ),
        "crew_days": (
            str(calc.crew_days) if zone_cost and services and calc is not None and calc.crew_days is not None else None
        ),
        "cost": _money(item.landed_cost) if zone_cost else None,
        "allocated_cost": _money(item.allocated_cost) if zone_cost else None,
        "full_cost": _money(item.full_cost) if zone_cost else None,
        "client_price": _money(item.final_price_excl_vat),
        "price_mode": _price_mode(item, calc),
        "margin_target_pct": _margin_target(item, calc, ctx) if show_cost else None,
        "markup_pct": _markup(item.full_cost, item.final_price_excl_vat) if show_cost else None,
        "margin_pct": _fmt1(_margin(item.full_cost, item.final_price_excl_vat)) if show_cost else None,
        "margin_below": (
            _below(_margin(item.full_cost, item.final_price_excl_vat), ctx.threshold) if show_cost else False
        ),
        "visa": (
            {
                "by": calc.visa_by_name or person_name(calc.visa_by),
                "at": calc.visa_at.isoformat(),
            }
            if is_signed(item, calc)
            else None
        ),
        "group": _visa_group(kind),
        "can_edit": editable and rights.get(zone, False),
    }


# ── заявка, КП, задание ────────────────────────────────────────────────────────────────────────────────────────────


def _deal_or_404(deal_id: int) -> Deal:
    deal = Deal.objects.select_related("company", "stage", "manager", "assigned_to").filter(pk=deal_id).first()
    if deal is None:
        raise CalcError("DEAL_NOT_FOUND", 404)
    return deal


def _locked_deal_or_404(deal_id: int) -> Deal:
    """Заявка под блокировкой строки — только внутри транзакции («Расчёт готов»)."""
    # Без select_related: пока запрос ждал блокировку, другая транзакция могла сменить стадию (или менеджера) заявки;
    # Postgres перечитывает строку заявки, а присоединённые строки оставляет по старому ключу — `deal.stage` приходил
    # `None` при `stage_id` в новой стадии (500 в «Исправить» сразу после «Отправить»). Связи читаются по свежему ключу.
    deal = Deal.objects.select_for_update(of=("self",), no_key=True).filter(pk=deal_id).first()
    if deal is None:
        raise CalcError("DEAL_NOT_FOUND", 404)
    return deal


def latest_task(deal_id: int) -> Optional[CalcTask]:
    return CalcTask.objects.filter(deal_id=deal_id).order_by("-decided_at", "-id").first()


def _task_or_404(deal: Deal) -> CalcTask:
    task = latest_task(deal.id)
    if task is None:
        raise CalcTaskMissing()
    return task


class CalcTaskMissing(CalcError):
    def __init__(self) -> None:
        super().__init__("CALC_TASK_NOT_FOUND", 404)


def calc_quote(deal: Deal) -> Optional[Quote]:
    """КП расчёта: последняя версия, собранная сотрудником (у «КП заявки» прежних сделок исполнителя нет)."""
    return (
        Quote.objects.filter(deal=deal, prepared_by__isnull=False)
        .select_related("status", "quote_currency")
        .order_by("-version")
        .first()
    )


def _draft_or_409(deal: Deal, *, lock: bool = True) -> Quote:
    from .quotes.editable import quote_edit_lock_code

    quote = calc_quote(deal)
    if quote is None:
        raise CalcError("CALC_NOT_STARTED", 409)
    if deal.stage_id and deal.stage.code in EDIT_LOCKED_STAGES:
        # закрытая заявка и заявка, ушедшая дальше расчёта, — только просмотр (ЗАЯВ-1)
        raise CalcError("DEAL_NOT_IN_CALCULATION", 409, stage=deal.stage.code)
    if lock:
        quote = Quote.objects.select_for_update(of=("self",)).select_related("status", "deal").get(pk=quote.pk)
    code = quote_edit_lock_code(quote)
    if code:
        raise CalcError(code, 409)
    return quote


def _calc_state(quote: Optional[Quote]) -> str:
    """Где расчёт: не начат; в работе; у директора; возвращён директором; отправлен клиенту и дальше."""
    if quote is None:
        return "not_started"
    code = quote.status.code if quote.status_id else QuoteStatusCode.DRAFT
    if code == QuoteStatusCode.DRAFT:
        return "returned" if quote.director_decision == "return" else "in_progress"
    if code in (QuoteStatusCode.PENDING_APPROVAL, QuoteStatusCode.PENDING_TRADE_REVIEW):
        return "at_director"
    if code == QuoteStatusCode.REJECTED:
        return "rejected"
    return "approved"


_QUOTE_LIFECYCLE = {
    QuoteStatusCode.SENT: "sent",
    QuoteStatusCode.APPROVED: "accepted",
    "EXPIRED": "expired",  # ставит beat `crm.expire_stale_quotes`; в `QuoteStatusCode` кода нет
    QuoteStatusCode.CLOSED: "closed",
    QuoteStatusCode.WITHDRAWN: "withdrawn",
}


def _quote_lifecycle(quote: Optional[Quote]) -> Optional[str]:
    """Состояние одобренного КП после отправки клиенту: отправлено, принято, срок истёк, закрыто вместе с заявкой.
    Одно слово с реестром и карточкой КП в EDS; пока КП клиенту не ушло (и вне `approved`) — None."""
    if quote is None or _calc_state(quote) != "approved" or not quote.status_id:
        return None
    return _QUOTE_LIFECYCLE.get(quote.status.code)


def _rejection(quote: Optional[Quote]) -> tuple[Optional[str], Optional[str]]:
    """Кто отклонил КП и почему (D26G-3): директор в EDS (решение `reject`, комментарий) или клиент (кабинет, бот,
    офлайн — `client_reject_reason`). Не отклонено — (None, None)."""
    if quote is None or _calc_state(quote) != "rejected":
        return None, None
    if quote.director_decision == "reject":
        return "director", quote.director_comment or None
    return "client", quote.client_reject_reason or None


def _can_revise(deal: Deal, quote: Optional[Quote], user) -> bool:
    """«Новая версия КП» и «Отказ по заявке» после отказа клиента: заявка вернулась в расчёт, право `quote.build`."""
    stage = deal.stage.code if deal.stage_id else DealStageCode.DRAFT
    return _rejection(quote)[0] == "client" and stage in OPEN_STAGES and has_perm(user, Permission.QUOTE_BUILD.value)


def _who_can_revise(deal: Deal, quote: Optional[Quote], user) -> dict:
    """RESP-CALC: отказ клиента, а права «Новая версия КП» у сотрудника нет — кто может (имя и должность)."""
    if _rejection(quote)[0] != "client" or _can_revise(deal, quote, user):
        return {}
    return {"who_can_revise": zone_access.who_can(Permission.QUOTE_BUILD.value)}


def _billable(quote: Optional[Quote]) -> list[QuoteItem]:
    if quote is None:
        return []
    return list(
        quote.items.billable()
        .select_related(
            "product__domain_type",
            "product__status",
            "frozen_currency",
            "offer__supplier",
            "offer__currency",
            "calc",
        )
        .select_related("calc__visa_by", "calc__catalog_hint")
        .order_by("position", "id")
    )


def _groups(items: list[QuoteItem], ctx: _Context) -> dict[str, dict]:
    """Индикаторы виз: по каждой группе — нужна ли, сколько строк подписано, кто подписывал (по факту визы)."""
    out = {name: {"state": "none", "total": 0, "signed": 0, "by": []} for name in VISA_GROUPS}
    for item in items:
        zone = zone_of(item)
        kind, _ = _line_kind(item, zone, ctx)
        group = out[_visa_group(kind)]
        group["total"] += 1
        calc = calc_of(item)
        if is_signed(item, calc):
            group["signed"] += 1
            name = calc.visa_by_name or person_name(calc.visa_by)
            if name and name not in group["by"]:
                group["by"].append(name)
    for group in out.values():
        if group["total"]:
            group["state"] = "done" if group["signed"] == group["total"] else "waiting"
    return out


def _assignees_many(tasks: list[CalcTask]) -> dict[int, list[dict]]:
    """Исполнители зон, которые могут действовать, по каждому заданию; назначенный без права, отключённый или не из ERP в
    списке не называется: его зона свободна (RESP-CALC, `zone_access`). Один набор запросов на любое число заданий."""
    from .calc_tasks import acting_assignees_many

    by_task = acting_assignees_many(tasks)
    user_ids = {r[2] for rows in by_task.values() for r in rows if r[2]}
    users = {u.pk: u for u in CustomUser.objects.filter(pk__in=user_ids)}
    return {
        pk: [
            {"crm_user_id": crm_id, "zone": zone, "name": person_name(users.get(user_id))}
            for crm_id, zone, user_id in rows
        ]
        for pk, rows in by_task.items()
    }


def _assignees(task: CalcTask) -> list[dict]:
    return _assignees_many([task])[task.pk]


def _deal_brief(deal: Deal) -> dict:
    return {
        "id": deal.id,
        "number": deal.number or None,
        "request_number": deal_numbers.request_number_of(deal) or None,
        "title": deal.title,
        "created_at": deal.created_at.isoformat(),
        "stage_code": deal.stage.code if deal.stage_id else DealStageCode.DRAFT,
        "client_name": deal.company.name if deal.company_id else None,
        "manager_name": person_name(deal.manager) if deal.manager_id else None,
        **test_companies.flag(deal.company if deal.company_id else None),
    }


def _task_brief(task: CalcTask, *, show_cost: bool = False) -> dict:
    """Задание из резолюции; порог маржи — только держателю `quote.view_cost_margin` (Q-D2-1-2)."""
    return {
        "letter_number": task.letter_number,
        "letter_subject": task.letter_subject,
        "resolution_text": task.resolution_text,
        "decided_at": task.decided_at.isoformat(),
        "decided_by_name": task.decided_by_name or None,
        "due": task.due.isoformat(),
        "min_margin_pct": (None if task.min_margin_pct is None or not show_cost else f"{task.min_margin_pct:.2f}"),
    }


# ── список «Заявки в расчёте» ──────────────────────────────────────────────────────────────────────────────────────


def _mapped_crm_ids(user) -> set[int]:
    from integration.models import CrmUserMapping

    return set(CrmUserMapping.objects.filter(user=user).values_list("crm_user_id", flat=True))


#: «Закрытые» в реестре заявок: КП ушло клиенту, стала проектом (договор, исполнено) или закрыта с причиной.
CLOSED_STAGES = (
    DealStageCode.QUOTE_SENT,
    DealStageCode.CONTRACT_SIGNED,
    DealStageCode.CLOSED_WON,
    DealStageCode.CLOSED_LOST,
)
#: Правка строк и условий закрыта: проект, закрытая заявка. QUOTE_SENT сюда не входит — после замечаний клиента менеджер пересчитывает
#: цену (отправленное КП защищает `quote_edit_lock_code`).
EDIT_LOCKED_STAGES = (
    DealStageCode.CONTRACT_SIGNED,
    DealStageCode.CLOSED_WON,
    DealStageCode.CLOSED_LOST,
)
STATE_FILTERS = ("open", "closed", "all")
PAGE_MAX = 200


def _crm_client_id(deal: Deal) -> Optional[int]:
    """Клиент CRM компании заявки (сопоставление ERP↔CRM) — «Создать по образцу» открывает форму на нём."""
    from integration.models import CrmClientMapping

    if not deal.company_id:
        return None
    return CrmClientMapping.objects.filter(company_id=deal.company_id).values_list("crm_client_id", flat=True).first()


def _task_row(
    task: CalcTask,
    assignees: Optional[list[dict]] = None,
    my_zones: Optional[dict[str, str]] = None,
    can_be_named: bool = False,
) -> dict:
    deal = task.deal
    quote = calc_quote(deal)
    items = _billable(quote)
    ctx = _context(items)
    groups = _groups(items, ctx)
    rejected_by, reject_reason = _rejection(quote)
    row = {
        "deal": _deal_brief(deal),
        "letter_number": task.letter_number,
        "due": task.due.isoformat(),
        "state": _calc_state(quote),
        "rejected_by": rejected_by,
        "reject_reason": reject_reason,
        "lines": len(items),
        "visas": {name: groups[name]["state"] for name in VISA_GROUPS},
        "assignees": _assignees(task) if assignees is None else assignees,
    }
    if my_zones is not None:
        # RESP-CALC-HOME: зоны сотрудника — то же правило, что отбирает «Мои»; «Главная» берёт их отсюда, а не по роли
        from .calc_zone_executor import signed_zones

        signed = signed_zones(items)
        row["my_zones"] = [
            {
                "zone": zone,
                "kind": kind,
                # ZONE-EXEC-1: «Взять расчёт» в очереди — тот же отбор, что у самого действия
                "can_take": kind == "free" and can_be_named and not deal.is_project and zone not in signed,
            }
            for zone, kind in sorted(my_zones.items())
        ]
    return row


def _crm_wait(deal: Deal) -> Optional[str]:
    """Заявка отложена, пока CRM не заведёт клиента (`DeferredRequestEvent`): `requested`, `pending_confirmation`,
    `conflict`, `held`, `unverified`, `no_contact`. Иначе `None` — она ждёт резолюции директора."""
    from integration.services import partner_client

    return partner_client.deferred_crm_states([deal.pk]).get(deal.pk)


def _waiting_row(deal: Deal, crm_wait: Optional[str] = None) -> dict:
    """Строка заявки без задания расчёта: ждёт резолюции директора (письмо в EDS) или, если клиента ещё нет в CRM, ответа CRM
    (`crm_wait`); расчёта ещё нет — срока и виз нет, строки — те, что написал клиент или сотрудник при вводе."""
    from .draft_quote import deal_request_lines_count

    return {
        "deal": _deal_brief(deal),
        "letter_number": "",
        # срока нет: поле — день поступления, признак — `waiting`
        "due": timezone.localdate(deal.created_at).isoformat(),
        "waiting": True,
        "crm_wait": crm_wait,
        "state": "not_started",
        "rejected_by": None,
        "reject_reason": None,
        "lines": deal_request_lines_count(deal),
        "visas": {name: "none" for name in VISA_GROUPS},
        "assignees": [],
    }


def _is_record(deal: Deal) -> bool:
    """Заявка прошлых дат из импорта: внесена как запись, процесс по ней прошёл вне Платформы (расчёта и письма не будет)."""
    return deal.origin_kind == "import" and (deal.origin_ref or {}).get("historical") is True


def _waiting_deals(*, mine: bool, state: str, needle: str, user=None):
    """Заявки без задания расчёта, которые видны в реестре: клиентские заявки со строками (Кабинет, бот, «Создать заявку» из
    импорта). Черновик передачи лида без строк в реестр не входит — у него своя карточка «Закрыть заявку». Заявка прошлых дат
    из импорта и закрытая — вкладка «Закрытые»; остальные — «В работе»."""
    deals = test_companies.hide(
        Deal.objects.filter(
            calc_tasks__isnull=True,
            portal_lines__isnull=False,
            is_project=False,
            hidden_in_lists=False,
        ),
        "company",
    )
    closed = Q(stage__code__in=CLOSED_STAGES) | Q(origin_kind="import", origin_ref__historical=True)
    if state == "open":
        # не `exclude(closed)`: у заявки без ключа `historical` условие по JSON даёт NULL, и такая строка выпала бы
        deals = deals.exclude(pk__in=deals.filter(closed).values("pk"))
    elif state == "closed":
        deals = deals.filter(closed)
    if mine:
        # исполнитель заявки без расчёта: после «Передать коллеге» заявка у него (REQ-WAITING)
        deals = deals.filter(Q(manager=user) | Q(manager__isnull=True, assigned_to=user))
    if needle:
        cond = (
            Q(number__icontains=needle)
            | Q(title__icontains=needle)
            | Q(company__name__icontains=needle)
            | Q(notes__icontains=needle)
            | Q(portal_summary__text__icontains=needle)
        )
        parsed = deal_numbers.parse_query(needle)
        if parsed is not None:
            cond |= Q(number_year=parsed[0], number_seq=parsed[1])
        deals = deals.filter(cond)
    return deals.distinct()


def _free_zone_cond(user) -> Q:
    """Условие «у задания свободна зона, право которой `user` держит по роли»: открытая заявка, а в зоне нет исполнителя,
    который может в ней действовать. Подзапросы без выгрузки id в Python — запросов столько же, сколько зон."""
    from integration.models import CrmUserMapping

    cond = Q(pk__in=[])
    for zone, perm in ZONE_PERMISSION.items():
        holders = zone_access.holder_ids(perm)
        if user.pk not in holders:
            continue
        crm_of_holders = CrmUserMapping.objects.filter(user_id__in=holders).values("crm_user_id")
        acting = CalcTaskAssignee.objects.filter(zone=zone).filter(
            Q(user_id__in=holders) | Q(crm_user_id__in=crm_of_holders)
        )
        cond |= ~Q(pk__in=acting.values("task_id"))
    return cond & Q(deal__stage__code__in=OPEN_STAGES)


def list_tasks_page(
    user,
    *,
    mine: bool = False,
    state: str = "open",
    q: str = "",
    limit: int = MAX_ROWS,
    offset: int = 0,
) -> tuple[list[dict], int]:
    """Реестр заявок (ЗАЯВ-1): `state` — open (в расчёте), closed (КП ушло, проект, закрыта), all; `q` — номер, клиент,
    тема, письмо, текст заявки; страница `limit`/`offset`, второй элемент — всего подходящих. Права те же, что у списка
    «Заявки в расчёте»: любой сотрудник; чужих закрытых заявок прав не прибавляет ни `state`, ни `q`. Скрытые «Ошибка»
    и «Тест» не показываются (открываются по номеру)."""
    _require_staff(user)
    if state not in STATE_FILTERS:
        state = "open"
    limit = max(1, min(int(limit), PAGE_MAX))
    offset = max(0, int(offset))
    latest_ids = CalcTask.objects.values("deal_id").annotate(last=Max("id")).values("last")
    tasks = CalcTask.objects.filter(pk__in=latest_ids).select_related("deal__company", "deal__stage", "deal__manager")
    tasks = test_companies.hide(tasks, "deal__company")  # ТЕСТ-1: заявки тестовых компаний не в реестре и очереди
    if state == "open":
        tasks = tasks.filter(deal__stage__code__in=OPEN_STAGES)
    else:
        tasks = tasks.filter(deal__hidden_in_lists=False)
        if state == "closed":
            tasks = tasks.filter(deal__stage__code__in=CLOSED_STAGES)
    zones_cache: dict[int, dict[str, str]] = {}  # зоны сотрудника по заданиям — считаются один раз (отбор и страница)
    if mine:
        crm_ids = _mapped_crm_ids(user)
        # REQ-WAITING: «Мои» — текущий исполнитель заявки (ответственный) и те, кому сейчас ход по шагу (исполнители зон)
        cond = (
            Q(deal__manager=user)
            | Q(deal__manager__isnull=True, deal__assigned_to=user)
            | Q(assignees__user=user)
            | Q(assignees__crm_user_id__in=crm_ids)
        )
        free = _free_zone_cond(user) if state != "closed" else None
        tasks = tasks.filter(cond | free if free is not None else cond).distinct()
        # Ответственный заявки остаётся в «Мои» всегда; остальные — только если `zone_access.my_zones` назвал им зону:
        # исполнитель, который не может действовать, и свободная зона, которая не нужна, «моими» не делают.
        others = list(tasks.exclude(Q(deal__manager=user) | Q(deal__manager__isnull=True, deal__assigned_to=user)))
        zones_cache.update(zone_access.my_zones_many(others, user.pk))
        skip = [pk for pk, zones in zones_cache.items() if not zones]
        if skip:
            tasks = tasks.exclude(pk__in=skip)
    needle = (q or "").strip()
    if needle:
        cond = (
            Q(deal__number__icontains=needle)
            | Q(deal__title__icontains=needle)
            | Q(deal__company__name__icontains=needle)
            | Q(letter_number__icontains=needle)
            | Q(letter_subject__icontains=needle)
            | Q(deal__notes__icontains=needle)
            | Q(deal__portal_summary__text__icontains=needle)
        )
        parsed = deal_numbers.parse_query(needle)
        if parsed is not None:
            cond |= Q(deal__number_year=parsed[0], deal__number_seq=parsed[1])
        tasks = tasks.filter(cond)
    waiting = _waiting_deals(mine=mine, state=state, needle=needle, user=user)
    # Порядок: «В работе» — сначала заявки без расчёта (им нужно действие), затем по сроку; прочие вкладки — свежие сверху.
    # Две выборки разных моделей сводятся по ключу порядка, страница режется по общему порядку.
    keyed: list[tuple[tuple, str, int]] = []
    if state == "open":
        keyed += [((0, -deal_id), "wait", deal_id) for deal_id in waiting.values_list("pk", flat=True)]
        keyed += [((1, due, deal_id), "task", pk) for pk, deal_id, due in tasks.values_list("pk", "deal_id", "due")]
    else:
        keyed += [((-deal_id,), "wait", deal_id) for deal_id in waiting.values_list("pk", flat=True)]
        keyed += [((-deal_id,), "task", pk) for pk, deal_id in tasks.values_list("pk", "deal_id")]
    keyed.sort(key=lambda entry: entry[0])
    total = len(keyed)
    page = keyed[offset : offset + limit]
    task_by_id = {
        t.pk: t
        for t in CalcTask.objects.filter(pk__in=[pk for _, kind, pk in page if kind == "task"]).select_related(
            "deal__company", "deal__stage", "deal__manager"
        )
    }
    deal_by_id = {
        d.pk: d
        for d in Deal.objects.filter(pk__in=[pk for _, kind, pk in page if kind == "wait"]).select_related(
            "company", "stage", "manager"
        )
    }
    from integration.models import CrmClientMapping

    company_ids = {t.deal.company_id for t in task_by_id.values() if t.deal.company_id} | {
        d.company_id for d in deal_by_id.values() if d.company_id
    }
    clients = dict(
        CrmClientMapping.objects.filter(company_id__in=company_ids).values_list("company_id", "crm_client_id")
    )
    from integration.services import partner_client

    crm_waits = partner_client.deferred_crm_states(deal_by_id)
    acting = _assignees_many([task_by_id[pk] for _, kind, pk in page if kind == "task"])
    zones_by_task = dict(zones_cache)
    if mine:
        rest = [t for pk, t in task_by_id.items() if pk not in zones_by_task]
        zones_by_task.update(zone_access.my_zones_many(rest, user.pk))
    can_be_named = mine and bool(_mapped_crm_ids(user))
    rows = []
    for _, kind, pk in page:
        if kind == "task":
            row = _task_row(task_by_id[pk], acting[pk], zones_by_task.get(pk) if mine else None, can_be_named)
            company_id = task_by_id[pk].deal.company_id
        else:
            row = _waiting_row(deal_by_id[pk], crm_waits.get(pk))
            company_id = deal_by_id[pk].company_id
        row["crm_client_id"] = clients.get(company_id)
        rows.append(row)
    return rows, total


def list_tasks(user, *, mine: bool = False, scope: str = "open") -> list[dict]:
    """Заявки с заданием расчёта: последняя резолюция каждой, срок, индикаторы виз, ответственный.

    `scope=open` — заявки на стадиях «Расчёт» (подбор, расчёт); `all` — все с заданием (адресация карточки по
    номеру). `mine` — где сотрудник исполнитель резолюции (по пользователю ERP или его `crm_user_id`)."""
    rows, _ = list_tasks_page(user, mine=mine, state="all" if scope == "all" else "open", limit=MAX_ROWS)
    return rows


MAX_REFS = 5000


def deal_refs(user, number: str = "", *, any_request: bool = False) -> list[dict]:
    """Лёгкий справочник заявок с заданием расчёта (без КП, строк и виз): id, номер ЗВ/ПР (`Deal.number`, ERP-09),
    дата создания, стадия — для поиска заявки по номеру в BFF. `number` — отбор по номеру (`ЗВ-2026-104`, `ПР-2026-104`,
    `zv 2026 104` — один NNN года, префикс не важен: после принятия КП заявка становится проектом с тем же NNN); не номер —
    пусто. С новых заявок."""
    _require_staff(user)
    # `any_request` — и заявка без задания расчёта (черновик из передачи лида): у неё есть карточка «Закрыть заявку»
    rows = Deal.objects.all() if any_request else Deal.objects.filter(calc_tasks__isnull=False)
    if number:
        parsed = deal_numbers.parse_query(number)
        if parsed is None:
            return []
        rows = rows.filter(number_year=parsed[0], number_seq=parsed[1])
    rows = rows.distinct().order_by("-id").values("id", "number", "created_at", "stage__code")[:MAX_REFS]
    return [
        {
            "id": row["id"],
            "number": row["number"] or None,
            "created_at": row["created_at"].isoformat(),
            "stage_code": row["stage__code"] or "DRAFT",
        }
        for row in rows
    ]


# ── экран расчёта ──────────────────────────────────────────────────────────────────────────────────────────────────


def _terms(quote: Quote, items: list[QuoteItem]) -> dict:
    """Условия КП для экрана расчёта (FR-16): то, что клиент увидит в КП, PDF и кабинете."""
    lines = [it.lead_time_days or 0 for it in items if it.display_type == QuoteItem.DisplayType.ITEM]
    return {
        "payment_terms": quote.payment_terms or None,
        "valid_until": quote.valid_until.isoformat() if quote.valid_until else None,
        "delivery_days": quote.delivery_lead_time_days,
        "delivery_days_lines": max(lines, default=0),
        "delivery_note": quote.delivery_note or None,
        **_cover_terms(quote),
    }


def _cover_terms(quote: Quote) -> dict:
    """Сопроводительный текст КП на трёх языках (вид «КП» службы шаблонов) и языки, где его правили в этом КП."""
    from .documents.blank import quote_cover_view

    view = quote_cover_view(quote)
    return {"cover_text": view["texts"], "cover_text_edited": view["edited"]}


def sheet(deal_id: int, user) -> dict:
    """Экран «Расчёт по заявке»: заявка, задание, КП, строки, итоги без НДС, визы, готовность."""
    _require_staff(user)
    deal = _deal_or_404(deal_id)
    task = _task_or_404(deal)
    return _sheet(deal, task, user)


def _sheet(deal: Deal, task: CalcTask, user) -> dict:
    from .calc_zone_executor import zone_states
    from .draft_quote import deal_request_files, deal_request_items, deal_request_lines_count, deal_request_text
    from .quotes.editable import quote_edit_lock_code
    from .quotes.pricing import compute_quote_deal_margin

    quote = calc_quote(deal)
    items = _billable(quote)
    ctx = _context(items)
    ctx.threshold = _threshold(task, quote)
    if quote is not None:
        from .quotes.pricing import resolve_price_policy

        ctx.policy = resolve_price_policy(quote)
    show_cost = has_perm(user, Permission.QUOTE_VIEW_COST_MARGIN.value)
    rights = zone_rights(user)
    editable = quote is not None and quote_edit_lock_code(quote) is None
    stage = deal.stage.code if deal.stage_id else DealStageCode.DRAFT
    # Закрытая заявка и заявка вне расчёта открываются на просмотр: кнопок правки у строк нет (ЗАЯВ-1)
    lines = [
        line_payload(
            it,
            ctx,
            show_cost=show_cost,
            rights=rights,
            editable=editable and stage in OPEN_STAGES,
        )
        for it in items
    ]
    # Одна точка расчёта: итоги маржи и наценки — от полной себестоимости, как строки и экономика КП.
    purchase = sum(((it.full_cost or Decimal("0")) * it.quantity for it in items), Decimal("0"))
    client = sum(
        (line_amount(it.final_price_excl_vat, it.quantity) for it in items),
        Decimal("0"),
    )
    # РАСЧ-3 (3): порог итога — по марже сделки после всех расходов, как в проверке КП; без КП — по строкам.
    deal_margin = compute_quote_deal_margin(quote) if quote is not None and show_cost else None
    groups = _groups(items, ctx)
    missing = sum(1 for line in lines if line["visa"] is None)
    if quote is None:
        blocker = "not_started"
    elif stage not in OPEN_STAGES and editable:
        # Заявка закрыта, проиграна или ушла дальше расчёта: «Расчёт готов» не отправит (409 DEAL_NOT_IN_CALCULATION).
        blocker = "not_in_calculation"
    elif not editable:
        blocker = "not_draft"
    elif not lines:
        blocker = "no_lines"
    elif missing:
        blocker = "visas_missing"
    else:
        blocker = None
    rejected_by, reject_reason = _rejection(quote)
    return {
        "deal": _deal_brief(deal),
        "task": {
            **_task_brief(task, show_cost=show_cost),
            "assignees": _assignees(task),
            "zones": zone_states(deal, task, quote, user),
        },
        "request": {
            "text": deal_request_text(deal),
            "lines": deal_request_lines_count(deal),
            "items": deal_request_items(deal),
            "files": deal_request_files(deal),
            "files_pending": bool(task.request_file_pending),
            "crm_client_id": _crm_client_id(deal),
        },
        "quote": (
            None
            if quote is None
            else {
                "id": quote.id,
                "version": quote.version,
                "number": quote.number or None,
                "state": _calc_state(quote),
                "quote_state": _quote_lifecycle(quote),
                "director_comment": quote.director_comment or None,
                "rejected_by": rejected_by,
                "reject_reason": reject_reason,
                "can_revise": _can_revise(deal, quote, user),
                **_who_can_revise(deal, quote, user),
                "can_revise_before_send": can_revise_before_send(deal, quote, user),
                "vat_rate": f"{quote.vat_rate:.2f}",
                "terms": _terms(quote, items),
            }
        ),
        "lines": lines,
        # Итоги себестоимости и наценки по заявке — только `quote.view_cost_margin` (Q-D2-1-2, Q-D2-1-4).
        "totals": {
            "purchase": _money(purchase) if show_cost else None,
            "client": _money(client),
            "markup_pct": _markup(purchase, client) if show_cost else None,
            "margin_pct": _fmt1(_margin(purchase, client)) if show_cost else None,
            "deal_margin_pct": _fmt_deal(deal_margin, ctx.threshold) if show_cost else None,
            "threshold_pct": (f"{ctx.threshold:.1f}" if ctx.threshold is not None else None) if show_cost else None,
            "target_pct": f"{ctx.policy.target_margin:.1f}" if show_cost and ctx.policy is not None else None,
            "rounding_step": f"{ctx.policy.rounding_step:.0f}" if show_cost and ctx.policy is not None else None,
            "margin_below": _below(deal_margin, ctx.threshold) if show_cost else False,
            "vat_included": False,
        },
        "visas": {name: groups[name] for name in VISA_GROUPS},
        "ready": {"allowed": blocker is None, "blocker": blocker, "missing": missing},
        "close": close_state(deal, user),
        "waiting": _waiting_now(deal, task, user),
        "rights": {
            "goods": rights[Zone.GOODS],
            "services": rights[Zone.SERVICES],
            "build": has_perm(user, Permission.QUOTE_BUILD.value),
            "cost": show_cost,
            "stock": has_perm(user, Permission.SUPPLY_MANAGE.value),
        },
    }


# ── начать расчёт ──────────────────────────────────────────────────────────────────────────────────────────────────


def start(deal_id: int, user) -> dict:
    """Черновик КП расчёта из строк заявки (без ИИ: точные совпадения ГОСТ/артикула, цены своего предложения).
    Уже есть КП расчёта — без изменений."""
    from .draft_quote import prepare_quote_from_request

    _require_staff(user)
    _require(user, Permission.QUOTE_BUILD.value)
    deal = _deal_or_404(deal_id)
    task = _task_or_404(deal)
    if calc_quote(deal) is None:
        with transaction.atomic():
            Deal.objects.select_for_update(of=("self",)).filter(pk=deal.pk).first()
            if calc_quote(deal) is None:
                _quote, err, _prefilled = prepare_quote_from_request(deal.id, user)
                if err == "NO_REQUEST_LINES":
                    _empty_draft(deal, user)
                elif err:
                    raise CalcError(
                        err,
                        403 if err.startswith("ONLY_") or err.endswith("_REQUIRED_FOR_ACTION") else 409,
                    )
                ActivityLog.objects.create(
                    action="Расчёт начат",
                    detail=f"Черновик КП расчёта по {task.label}",
                    user=user,
                    level="INFO",
                    entity_type="deal",
                    entity_id=deal.id,
                    deal=deal,
                    company_id=deal.company_id,
                    event_code="calc.started",
                    event_params={"letter_number": task.label},
                )
                started = calc_quote(deal)
                _link_catalog(started)
                if started is not None:
                    _mark_margin_priced(started)
                    _prefill_linked(started)
                    _recalc(started)
    return _sheet(deal, task, user)


def _mark_margin_priced(quote: Quote) -> None:
    """РАСЧ-3: строки нового расчёта (из заявки) считаются от маржи — у каждой строки есть строка расчёта с этим основанием."""
    items = quote.items.filter(display_type=QuoteItem.DisplayType.ITEM)
    missing = list(items.filter(calc__isnull=True))
    if missing:
        CalcLine.objects.bulk_create([CalcLine(item=it, price_basis=CalcPriceBasis.MARGIN) for it in missing])
    # Строка, у которой строка расчёта уже есть (подсказка похожей карточки, СЦ-10), тоже новая — основание пустое.
    CalcLine.objects.filter(item__in=items, price_basis="").update(price_basis=CalcPriceBasis.MARGIN)


def _empty_draft(deal: Deal, user) -> Quote:
    """Заявка без строк (передача из CRM — только текст): пустой черновик, строки — вручную или ИИ-разбором."""
    from accounts.models import Company
    from accounts.services.permissions import primary_seller_company_id

    from ..models import QuoteStatus
    from .quotes import apply_company_quote_defaults

    company_id = primary_seller_company_id(user) or _own_company_id()
    version = (deal.quotes.aggregate(max_v=Max("version"))["max_v"] or 0) + 1
    quote = Quote.objects.create(
        deal=deal,
        version=version,
        prepared_by=user,
        status=QuoteStatus.objects.get(code=QuoteStatusCode.DRAFT),
        seller_company_id=company_id,
    )
    if company_id:
        apply_company_quote_defaults(quote, Company.objects.filter(pk=company_id).first())
    return quote


# ── правка строк ───────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass
class LineInput:
    name: str
    quantity: Decimal = Decimal("1")
    unit: str = ""
    unit_code: str = ""
    kind: str = CalcLineKind.GOODS
    product_id: Optional[int] = None
    article: str = ""
    note: str = ""
    #: строка взята из существующего документа (прошлый расчёт): карточка в архиве не отказывает, связь сохраняется
    from_document: bool = False


def _quantity(value) -> Decimal:
    """Количество строки (ADR-0027 п. 9): до трёх знаков после запятой, не меньше 0,001; пустое — 1."""
    amount = to_qty(value if value not in (None, "") else 1)
    return amount if amount > 0 else Decimal("1")


def _unit(code: str) -> tuple[str, str]:
    """Единица из справочника (ADR-0027 п. 10): код и русское название; неизвестный код — отказ."""
    from master_data.models import UnitOfMeasure

    unit = UnitOfMeasure.objects.filter(code__iexact=(code or "").strip()).first()
    if unit is None:
        raise CalcError("UNIT_NOT_FOUND", 400)
    return unit.code, unit.name[:32]


def _product(product_id: Optional[int], user=None, current_id: Optional[int] = None, allow_archived: bool = False):
    """Карточка для строки расчёта; вне области сотрудника («свои карточки и назначенные поставщики») — как несуществующая.

    Карточка в архиве к новой строке не прикрепляется (`PRODUCT_ARCHIVED`); та, что уже стоит в строке (`current_id`),
    проходит — и вне области тоже.
    """
    from catalog.models import Product
    from catalog.scope import scope_products

    if not product_id:
        return None
    cards = Product.objects.select_related("domain_type", "uom", "status")
    if product_id != current_id:
        cards = scope_products(cards, user)
    product = cards.filter(pk=product_id).first()
    if product is None:
        raise CalcError("PRODUCT_NOT_FOUND", 400)
    if product.status.code == "ARCHIVED" and product.pk != current_id and not allow_archived:
        raise CalcError("PRODUCT_ARCHIVED", 400)
    return product


def _currency(code: Optional[str]):
    from master_data.models import Currency

    if not code:
        return None
    currency = Currency.objects.filter(code=code.upper()).first()
    if currency is None:
        raise CalcError("BAD_CURRENCY", 400)
    return currency


def _target_currency(item: QuoteItem) -> Optional[str]:
    """Код валюты закупки строки (валюта себестоимости КП); не задана — None (цена остаётся в своей валюте)."""
    return item.frozen_currency.code.upper() if item.frozen_currency_id else None


def _apply_option(item: QuoteItem, option, calc: Optional[CalcLine] = None) -> None:
    """Закупка строки из выбранной цены партнёра: цена в валюте строки, предложение и срок (РАСЧ-1). Флаг
    `partner_priced` у строки расчёта — «закупка взята из цены партнёра»; сохраняет вызывающий (или `calc is None`)."""
    offer = option.offer
    if calc is None:
        calc, _ = CalcLine.objects.get_or_create(item=item)
        calc.partner_priced = True
        calc.partner_chosen = False
        calc.save(update_fields=["partner_priced", "partner_chosen", "updated_at"])
    else:
        calc.partner_priced = True
        calc.partner_chosen = False  # автовыбор; ручной выбор ставит флаг после (`_choose_partner_offer`)
    item.frozen_base_price = option.price
    item.frozen_currency = _currency(option.currency)
    item.offer = offer
    if not calc.lead_manual:  # срок, вписанный человеком, ответ партнёра не затирает
        item.lead_time_days = _offer_term(offer)


def _offer_term(offer) -> int:
    return offer.order_lead_time_days or offer.in_stock_lead_time_days or 0


def _prefill_from_offer(item: QuoteItem, product, calc: Optional[CalcLine] = None) -> None:
    """Закупка и срок по карточке: своё предложение (склад), иначе самая низкая действующая цена партнёра (РАСЧ-1:
    сравнение по курсу, цена в валюте строки; истёкшая цена молча не берётся)."""
    if product is None:
        return
    _attach_answers(item, product)  # ответ партнёра, внесённый до сопоставления, — предложение на эту карточку
    if item.frozen_base_price:
        return
    own = _own_offers([product.id]).get(product.id)
    if own is not None and own.base_price > 0:
        item.frozen_base_price = own.base_price
        if own.currency_id:
            item.frozen_currency_id = own.currency_id
        if not (calc is not None and calc.lead_manual):
            item.lead_time_days = own.in_stock_lead_time_days or own.order_lead_time_days or 0
        return
    found = calc_partner_price.candidates([product.id], own_company_id=_own_company_id(), target=_target_currency(item))
    options, _expired = found.get(product.id, ([], None))
    chosen = calc_partner_price.best(options, _line_need(item))  # ЦЕНА-П: только подходящая строке
    if chosen is not None:
        _apply_option(item, chosen, calc)


def _attach_answers(item: QuoteItem, product) -> None:
    from supply.services.price_requests import attach_answers

    if product is not None and not product.is_service and item.product_id == product.id:
        attach_answers(item)


def apply_partner_answers(item_ids: Iterable[int]) -> int:
    """ЦЕНА-ОТВЕТ: пришёл ответ партнёра с ценой (сотрудник внёс или партнёр из кабинета) — строки расчёта берут её как закупку.

    Строка берёт цену, только если человек закупку не выбирал: закупки нет или она уже взята из цены партнёра. Введённая
    руками закупка и своя цена склада остаются, новая цена видна в «Другая цена». Из нескольких ответов берётся лучший по
    тем же правилам, что и автовыбор (`calc_partner_price.best`: срок действия, минимальная партия, остаток, базис). Ответ,
    внесённый до сопоставления, цепляется здесь же, если у строки уже есть карточка. КП ушло клиенту или не черновик —
    строка не меняется. Маржа и цена клиенту пересчитываются как при любой правке закупки. Возвращает число изменённых строк.
    """
    from .quotes.editable import quote_edit_lock_code

    items = list(
        QuoteItem.objects.filter(
            pk__in=list(item_ids),
            display_type=QuoteItem.DisplayType.ITEM,
            product__isnull=False,
        ).select_related("product", "frozen_currency", "offer", "quote__status", "calc")
    )
    quotes: dict[int, Quote] = {}
    changed = 0
    for item in items:
        if item.product.is_service or quote_edit_lock_code(item.quote):
            continue
        _attach_answers(item, item.product)
        if _take_best_offer(item):
            quotes[item.quote_id] = item.quote
            changed += 1
    for quote in quotes.values():
        _recalc(quote)
    return changed


def _take_best_offer(item: QuoteItem) -> bool:
    calc = getattr(item, "calc", None) or CalcLine.objects.get_or_create(item=item)[0]
    if item.frozen_base_price and (not calc.partner_priced or calc.partner_chosen):
        # закупку выбрал или ввёл человек (или это своя цена склада): остаётся, новая цена — в «Другая цена»
        return False
    found = calc_partner_price.candidates(
        [item.product_id],
        own_company_id=_own_company_id(),
        target=_target_currency(item),
    )
    chosen = calc_partner_price.best(found.get(item.product_id, ([], None))[0], _line_need(item))
    if chosen is None or (
        calc.partner_priced
        and item.offer_id == chosen.offer.pk
        and item.frozen_base_price == chosen.price
        and (calc.lead_manual or item.lead_time_days == _offer_term(chosen.offer))  # новый срок ответа — тоже изменение
    ):
        return False
    _apply_option(item, chosen, calc)
    _reset_visa(calc)
    calc.save()
    item.version = (item.version or 0) + 1
    item.save(skip_recalculate=True)
    return True


def _choose_partner_offer(item: QuoteItem, offer_id, calc: CalcLine) -> None:
    """Человек выбрал другую цену из короткого списка строки (РАСЧ-1): только действующая цена партнёра по карточке строки."""
    if not item.product_id:
        raise CalcError("OFFER_NOT_AVAILABLE", 400)
    found = calc_partner_price.candidates(
        [item.product_id],
        own_company_id=_own_company_id(),
        target=_target_currency(item),
    )
    options, _expired = found.get(item.product_id, ([], None))
    chosen = next((o for o in options if str(o.offer.pk) == str(offer_id)), None)
    if chosen is None:
        raise CalcError("OFFER_NOT_AVAILABLE", 409)
    _apply_option(item, chosen, calc)
    calc.partner_chosen = True  # выбор человека: новый ответ партнёра его молча не заменяет


def _prefill_linked(quote: Quote) -> None:
    """Строки, которым карточку каталога привязали после добавления (точное совпадение), и ещё без закупки, — берут цену
    партнёра так же, как при выборе карточки. Введённую закупку и услуги не трогает."""
    items = list(
        quote.items.filter(display_type=QuoteItem.DisplayType.ITEM, product__isnull=False)
        .filter(Q(frozen_base_price=0) | Q(price_request_lines__answer_price__isnull=False))
        .select_related("product", "frozen_currency", "offer")
        .distinct()
        .order_by("position")
    )
    for item in items:
        if item.product.is_service:
            continue
        _attach_answers(item, item.product)
        if item.offer_id or item.frozen_base_price:
            continue
        _prefill_from_offer(item, item.product)
        if item.frozen_base_price:
            item.save(skip_recalculate=True)


def _reset_visa(calc: Optional[CalcLine]) -> bool:
    if calc is None or calc.visa_at is None:
        return False
    calc.visa_by = None
    calc.visa_by_name = ""
    calc.visa_zone = ""
    calc.visa_item_version = None
    calc.visa_at = None
    return True


def _log(deal: Deal, user, action: str, detail: str, event_code: str, params: dict) -> None:
    ActivityLog.objects.create(
        action=action,
        detail=detail[:2000],
        user=user,
        level="INFO",
        entity_type="deal",
        entity_id=deal.id,
        deal=deal,
        company_id=deal.company_id,
        event_code=event_code,
        event_params=params,
    )


def _recalc(quote: Quote) -> list[int]:
    """Пересчёт КП; возвращает строки, чья сумма после пересчёта по курсу не влезла в поле (их значения не тронуты).

    Итог КП, не влезающий в поле, — понятный отказ 409, а не 500 (прод, ЗВ-2026-002, 2026-11-16: закупка в сумах стояла у
    строки с валютой USD)."""
    from .quotes import QuoteCalculationService

    try:
        result = QuoteCalculationService.recalculate_quote(quote.id)
    except DataError:
        raise CalcError("AMOUNT_TOO_LARGE", 409) from None
    return list(getattr(result, "amount_overflow_ids", []) or [])


def _link_catalog(quote: Optional[Quote]) -> None:
    """Каждая строка расчёта — со своей карточкой каталога: найденной или черновиком (ADR-0027). Строка, похожая на
    карточку каталога, черновика не получает и ждёт решения человека («Похоже: …», СЦ-10)."""
    from catalog.candidates import link_quote_lines

    if quote is None:
        return
    _hint_catalog(quote)
    link_quote_lines(quote, hold_hinted=True)


def _hint_catalog(quote: Quote) -> None:
    """Строкам без карточки и без решения человека — подсказка похожей карточки, если точного совпадения нет."""
    from catalog.candidates import _owner_for, find_existing_card, suggest_card

    items = [
        item
        for item in quote.items.filter(display_type=QuoteItem.DisplayType.ITEM, product__isnull=True).select_related(
            "calc"
        )
        if not (getattr(item, "calc", None) and (item.calc.catalog_hint_id or item.calc.catalog_hint_dismissed))
    ]
    if not items:
        return
    owner = _owner_for(quote)
    for item in items:
        if owner is not None and find_existing_card(item, owner) is not None:
            continue  # точное совпадение привяжет `link_quote_lines`, подсказка не нужна
        card = suggest_card(item, owner)
        if card is not None:
            CalcLine.objects.update_or_create(item=item, defaults={"catalog_hint": card})


@transaction.atomic
def add_lines(deal_id: int, user, rows: list[LineInput], import_id=None) -> dict:
    """Новые строки в черновик расчёта (вручную или подтверждённое предложение ИИ-разбора). Строка услуги — право
    `quote.visa_services`, товара — `quote.visa_goods`. Расчёт не начат — сначала черновик из заявки.

    `import_id` (ИМП-1б-2) — импорт реестра EDS, с которого сотрудник добавил строки из «Разобрать заявку»: в той же
    транзакции публикуется `erp.import.applied` со строками (у строки расчёта своей модели происхождения пока нет)."""
    _require_staff(user)
    _require(user, Permission.QUOTE_BUILD.value)
    if not rows:
        raise CalcError("LINES_REQUIRED", 400)
    if len(rows) > MAX_LINES_PER_CALL:
        raise CalcError("TOO_MANY_LINES", 400)
    deal = _deal_or_404(deal_id)
    task = _task_or_404(deal)
    if calc_quote(deal) is None:
        start(deal_id, user)
    quote = _draft_or_409(deal)
    prepared = []
    for row in rows:
        product = _product(row.product_id, user, allow_archived=row.from_document)
        zone = (
            (Zone.SERVICES if product.is_service else Zone.GOODS)
            if product is not None
            else (Zone.SERVICES if row.kind == CalcLineKind.SERVICE else Zone.GOODS)
        )
        _require_zone(user, zone)
        prepared.append((row, product))
    position = (quote.items.aggregate(top=Max("position"))["top"] or 0) + 1
    max_name = QuoteItem._meta.get_field("imported_raw_name").max_length
    from core.units import unit_resolver

    resolve_unit = unit_resolver()
    created = []
    applied = AppliedRecords() if import_id else None
    for offset, (row, product) in enumerate(prepared):
        name = (row.name or (product.name if product else "")).strip()
        if not name:
            raise CalcError("NAME_REQUIRED", 400)
        item = QuoteItem(
            quote=quote,
            position=position + offset,
            product=product,
            imported_raw_name=name[:max_name],
            quantity=_quantity(row.quantity),
            unit=(row.unit or "").strip()[:32],
            mpn=(row.article or "").strip()[:120],
            note=(row.note or "").strip(),
        )
        # ADR-0027 п. 10: единица — из справочника; текст узнаётся по справочнику (СЦ-10); без единицы — единица
        # карточки каталога.
        if row.unit_code:
            item.unit_code, item.unit = _unit(row.unit_code)
        elif item.unit:
            item.unit_code, item.unit = resolve_unit(item.unit) or ("", item.unit)
        elif product is not None and product.uom_id:
            item.unit_code, item.unit = product.uom.code, product.uom.name[:32]
        if quote.cost_currency_default_id:
            item.frozen_currency_id = quote.cost_currency_default_id
        calc = CalcLine(
            kind=CalcLineKind.SERVICE if row.kind == CalcLineKind.SERVICE else CalcLineKind.GOODS,
            price_basis=CalcPriceBasis.MARGIN,  # РАСЧ-3: новая строка считается от маржи
        )
        _prefill_from_offer(item, product, calc)
        item.save(skip_recalculate=True)
        calc.item = item
        calc.save()
        created.append(item.id)
        if applied is not None:
            applied.add(
                "request_line",
                item.id,
                item.imported_raw_name,
                "created",
                parent_ref=deal.number or None,
            )
    if applied is not None:
        applied.publish(import_id, REQUEST_TYPE, author_ref=crm_user_id_of(user))
    _link_catalog(quote)
    _prefill_linked(quote)
    _recalc(quote)
    _log(
        deal,
        user,
        "Строки добавлены в расчёт",
        f"{len(created)} {pluralize_ru(len(created), 'строка', 'строки', 'строк')} в расчёт по {task.label}",
        "calc.lines_added",
        {"count": len(created), "letter_number": task.label},
    )
    return {"created": created, **_sheet(deal, task, user)}


#: План 1.5: сколько прошлых расчётов клиента показать в «Как в прошлой заявке».
MAX_PREVIOUS = 20


def _previous_items(quote: Quote) -> list[QuoteItem]:
    return list(
        quote.items.filter(display_type=QuoteItem.DisplayType.ITEM, is_optional=False)
        .select_related("product", "calc")
        .order_by("position", "id")
    )


def previous_calcs(deal_id: int, user) -> list[dict]:
    """План 1.5: прошлые расчёты того же клиента (новые сверху) — что можно взять за основу этой заявки."""
    _require_staff(user)
    _require(user, Permission.QUOTE_BUILD.value)
    deal = _deal_or_404(deal_id)
    _task_or_404(deal)
    if not deal.company_id:
        return []
    rows = []
    others = (
        Deal.objects.filter(company_id=deal.company_id)
        .exclude(pk=deal.pk)
        .order_by("-created_at", "-id")
        .only("id", "number", "title", "created_at")
    )
    for other in others[: MAX_PREVIOUS * 3]:
        quote = calc_quote(other)
        if quote is None:
            continue
        items = _previous_items(quote)
        if not items:
            continue
        rows.append(
            {
                "deal_id": other.pk,
                "number": other.number or "",
                "title": other.title or "",
                "created_at": other.created_at,
                "lines": len(items),
                "names": [item.imported_raw_name or (item.product.name if item.product else "") for item in items[:3]],
            }
        )
        if len(rows) >= MAX_PREVIOUS:
            break
    return rows


def copy_lines(deal_id: int, user, from_deal_id: int) -> dict:
    """План 1.5: «Как в прошлой заявке» — состав прошлого расчёта того же клиента новыми строками черновика.

    Копируются позиция, карточка каталога, количество, единица, артикул, примечание и тип строки; цены — сегодняшние:
    строки идут тем же путём, что ручные (`add_lines` подставляет действующие цены партнёров). Чужой клиент — 404.
    """
    deal = _deal_or_404(deal_id)
    source_deal = Deal.objects.filter(pk=from_deal_id).first()
    if source_deal is None or source_deal.pk == deal.pk or source_deal.company_id != deal.company_id:
        raise CalcError("DEAL_NOT_FOUND", 404)
    source = calc_quote(source_deal)
    items = _previous_items(source) if source is not None else []
    if not items:
        raise CalcError("NOTHING_TO_COPY", 409)
    # Строки своей зоны (товары — снабженец, услуги — гл. инженер): чужую зону добавит коллега тем же действием.
    mine = [item for item in items if has_perm(user, ZONE_PERMISSION[zone_of(item)])][:MAX_LINES_PER_CALL]
    if not mine:
        raise CalcError("ZONE_NOT_PERMITTED", 403, zone=zone_of(items[0]))
    rows = [
        LineInput(
            name=item.imported_raw_name or (item.product.name if item.product else ""),
            quantity=item.quantity or Decimal("1"),
            unit=item.unit or "",
            unit_code=item.unit_code or "",
            kind=(calc_of(item).kind if calc_of(item) is not None else CalcLineKind.GOODS),
            product_id=item.product_id,
            article=item.mpn or "",
            note=item.note or "",
            from_document=True,
        )
        for item in mine
    ]
    result = add_lines(deal_id, user, rows)
    result["skipped"] = len(items) - len(mine)
    _log(
        deal,
        user,
        "Состав скопирован из прошлой заявки",
        f"{len(rows)} {pluralize_ru(len(rows), 'строка', 'строки', 'строк')} из {source_deal.number}",
        "calc.lines_copied",
        {"count": len(rows), "from": source_deal.number},
    )
    return result


def _locked_item(quote: Quote, item_id: int) -> QuoteItem:
    item = (
        QuoteItem.objects.select_for_update(of=("self",))
        .select_related("product__domain_type", "frozen_currency")
        .filter(pk=item_id, quote=quote, display_type=QuoteItem.DisplayType.ITEM)
        .first()
    )
    if item is None:
        raise CalcError("LINE_NOT_FOUND", 404)
    return item


_EDITABLE = (
    "name",
    "quantity",
    "unit",
    "unit_code",
    "lead_days",
    "purchase_price",
    "purchase_currency",
    "crew_rate",
    "crew_days",
    "client_price",
    "markup_pct",
    "margin_pct",
    "price_mode",
    "product_id",
    "offer_id",
    "kind",
)


@transaction.atomic
def update_line(deal_id: int, item_id: int, user, data: dict) -> dict:
    """Правка строки держателем права её зоны; любая правка снимает визу строки."""
    _require_staff(user)
    _require(user, Permission.QUOTE_BUILD.value)
    changes = {key: data[key] for key in _EDITABLE if key in data}
    if not changes:
        raise CalcError("NOTHING_TO_CHANGE", 400)
    deal = _deal_or_404(deal_id)
    task = _task_or_404(deal)
    quote = _draft_or_409(deal)
    item = _locked_item(quote, item_id)
    calc, _ = CalcLine.objects.get_or_create(item=item)
    zone = zone_of(item)
    _require_zone(user, zone)

    replaced_draft = None
    if "product_id" in changes:
        from catalog.candidates import is_own_draft

        # Человек решил по подсказке (СЦ-10): выбрал карточку или «Новая позиция» (`product_id: null`).
        calc.catalog_hint = None
        calc.catalog_hint_dismissed = True
        replaced_draft = item.product_id if item.product_id and is_own_draft(item) else None
        if changes["product_id"] is None and replaced_draft is not None:
            # «Новая позиция» у строки, у которой уже свой черновик, — ничего не меняется (без второго спроса).
            changes.pop("product_id")
    if "product_id" in changes:
        product = _product(changes["product_id"], user, current_id=item.product_id)
        new_zone = (Zone.SERVICES if product.is_service else Zone.GOODS) if product is not None else zone
        _require_zone(user, new_zone)
        if item.offer_id and (product is None or item.offer.product_id != product.id):
            if calc.partner_priced and item.offer.source == "rfq_reply":  # `SupplierOffer.Source.RFQ_REPLY`
                item.frozen_base_price = Decimal("0")  # закупка из ответа партнёра на старую карточку — ответ переедет
            item.offer = None
            calc.partner_priced = False
            calc.partner_chosen = False
        if product is None:
            # Снять карточку — строка остаётся в своей зоне: тип строки без карточки берётся из прежней зоны.
            calc.kind = CalcLineKind.SERVICE if zone == Zone.SERVICES else CalcLineKind.GOODS
        item.product = product
        if product is not None:
            _prefill_from_offer(item, product, calc)
        zone = new_zone
    own_draft = False
    if "kind" in changes:
        from catalog.candidates import is_own_draft

        own_draft = bool(item.product_id) and is_own_draft(item)
        if item.product_id and not own_draft:
            raise CalcError("KIND_FROM_CATALOG", 400)
        kind = CalcLineKind.SERVICE if changes["kind"] == CalcLineKind.SERVICE else CalcLineKind.GOODS
        new_zone = Zone.SERVICES if kind == CalcLineKind.SERVICE else Zone.GOODS
        _require_zone(user, new_zone)
        if new_zone != zone:
            # Другой тип — другие вводные закупки: прежняя цена и бригада не переносятся.
            item.frozen_base_price = Decimal("0")
            calc.crew_rate = None
            calc.crew_days = None
        calc.kind = kind
        zone = new_zone
        if own_draft:
            from catalog.candidates import set_draft_kind

            set_draft_kind(item, kind)  # свой черновик меняет тип вместе со строкой
    old_name = item.imported_raw_name
    if "name" in changes:
        name = (changes["name"] or "").strip()
        if not name:
            raise CalcError("NAME_REQUIRED", 400)
        item.imported_raw_name = name[: QuoteItem._meta.get_field("imported_raw_name").max_length]
        if not item.product_id:
            calc.catalog_hint = None  # подсказка пересчитается по новому имени
    if "quantity" in changes:
        item.quantity = _quantity(changes["quantity"])
    if "unit" in changes:
        item.unit = (changes["unit"] or "").strip()[:32]
    if "unit_code" in changes:
        item.unit_code, item.unit = _unit(changes["unit_code"])
    if "lead_days" in changes:
        item.lead_time_days = int(changes["lead_days"] or 0)
        calc.lead_manual = item.lead_time_days > 0  # пустой срок снова берётся из предложения
    if "offer_id" in changes:
        if zone == Zone.SERVICES:
            raise CalcError("SERVICE_COST_FROM_CREW", 400)
        _require(user, Permission.QUOTE_EDIT_PRICING.value)
        _choose_partner_offer(item, changes["offer_id"], calc)
    if "purchase_price" in changes or "purchase_currency" in changes:
        if zone == Zone.SERVICES:
            raise CalcError("SERVICE_COST_FROM_CREW", 400)
        _require(user, Permission.QUOTE_EDIT_PRICING.value)
        if "purchase_price" in changes:
            item.frozen_base_price = Decimal(str(changes["purchase_price"]))
        if changes.get("purchase_currency"):
            item.frozen_currency = _currency(changes["purchase_currency"])
        calc.partner_priced = (
            False  # закупку ввели руками: источник «цена партнёра» больше не действует; поставщик строки остаётся
        )
        calc.partner_chosen = False
    if "crew_rate" in changes or "crew_days" in changes:
        if zone != Zone.SERVICES:
            raise CalcError("GOODS_HAVE_NO_CREW", 400)
        if "crew_rate" in changes:
            calc.crew_rate = None if changes["crew_rate"] is None else Decimal(str(changes["crew_rate"]))
        if "crew_days" in changes:
            calc.crew_days = None if changes["crew_days"] is None else Decimal(str(changes["crew_days"]))
        if calc.crew_rate is not None and calc.crew_days is not None:
            item.frozen_base_price = (calc.crew_rate * calc.crew_days).quantize(_CENT, rounding=ROUND_HALF_UP)
        else:
            item.frozen_base_price = Decimal("0")
        item.frozen_currency = _currency(BASE_CURRENCY) if _has_currency(BASE_CURRENCY) else None
    # Зона строки ПОСЛЕ правки (карточка или тип строки): правит тот, у кого право и прежней, и новой зоны.
    final_zone = (
        (Zone.SERVICES if item.product.is_service else Zone.GOODS)
        if item.product_id
        else (Zone.SERVICES if calc.kind == CalcLineKind.SERVICE else Zone.GOODS)
    )
    _require_zone(user, final_zone)
    _reset_visa(calc)
    calc.save()
    item.version = (item.version or 0) + 1
    item.save()  # пересчёт КП с курсами строк — в QuoteItem.save
    if "name" in changes:
        from catalog.candidates import relink_renamed_line

        relink_renamed_line(item, old_name)
    _link_catalog(quote)
    item.refresh_from_db(fields=["product"])
    if replaced_draft and replaced_draft != item.product_id:
        from catalog.candidates import drop_unused_draft

        drop_unused_draft(replaced_draft)  # строку сопоставили с каталогом — свой черновик больше не нужен
    if "product_id" in changes or "quantity" in changes:
        from inventory.services import stock

        stock.sync_reservation(item)  # другой товар или меньшее количество — резерв подгоняется (D2-2)
    _apply_price(item, calc, changes, user)
    _log(
        deal,
        user,
        "Строка расчёта изменена",
        f"«{item.imported_raw_name}»: {', '.join(sorted(changes))}",
        "calc.line_updated",
        {"item_id": item.id, "fields": sorted(changes)},
    )
    return _sheet(deal, task, user)


def _has_currency(code: str) -> bool:
    from master_data.models import Currency

    return Currency.objects.filter(code=code).exists()


def _apply_price(item: QuoteItem, calc: CalcLine, changes: dict, user) -> None:
    """Цена клиенту строки после правки. РАСЧ-3: новая строка — «от маржи» (цену считает движок
    `QuoteCalculationService`: себестоимость / (1 − маржа), округление вверх, пересчёт при любом изменении до отправки
    КП). Введённая цена — «цена вручную»: хранится как есть (`client_price_fixed`) и не пересчитывается; `price_mode:
    margin` («вернуть N %») снимает её; `margin_pct` — своя маржа строки, строка остаётся «от маржи». Строки до РАСЧ-3
    (D26G-5) ведут себя как раньше: введённая наценка — цена из неё, правка закупки у строки «от наценки» пересчитывает
    цену от той же наценки, у строки «от цены» цена остаётся."""
    from .quotes.pricing import MARGIN_MAX

    pricing = any(key in changes for key in ("client_price", "markup_pct", "margin_pct", "price_mode"))
    if not pricing and item.client_price_fixed is None:
        return
    if pricing:
        _require(user, Permission.QUOTE_EDIT_PRICING.value)
    item.refresh_from_db()
    if "margin_pct" in changes:
        margin = Decimal(str(changes["margin_pct"])).quantize(_CENT, rounding=ROUND_HALF_UP)
        if margin < 0 or margin > MARGIN_MAX:
            raise CalcError("MARGIN_OUT_OF_RANGE", 400)
        calc.margin_percent = margin
        calc.price_basis = CalcPriceBasis.MARGIN
        item.client_price_fixed = None
        item.margin_percent = None
    elif "price_mode" in changes:
        if changes["price_mode"] != "margin":
            raise CalcError("PRICE_MODE_UNKNOWN", 400)
        calc.price_basis = CalcPriceBasis.MARGIN
        item.client_price_fixed = None
        item.margin_percent = None
    elif "markup_pct" in changes:
        markup = Decimal(str(changes["markup_pct"])).quantize(_CENT, rounding=ROUND_HALF_UP)
        item.client_price_fixed = _price_for(item, markup)
        item.margin_percent = markup
        calc.price_basis = CalcPriceBasis.MARKUP
    elif "client_price" in changes:
        price = Decimal(str(changes["client_price"])).quantize(_CENT, rounding=ROUND_HALF_UP)
        item.margin_percent = _markup_for(item, price)
        item.client_price_fixed = price
        calc.price_basis = CalcPriceBasis.CLIENT
    elif calc.price_basis == CalcPriceBasis.MARKUP and item.margin_percent is not None:
        try:
            item.client_price_fixed = _price_for(item, item.margin_percent)
        except CalcError:
            pass  # закупку сняли — прежняя цена остаётся до новой закупки
    else:
        try:
            item.margin_percent = _markup_for(item, item.client_price_fixed)
        except CalcError:
            pass  # закупка выше цены или пуста — наценка справочная, цена клиенту не меняется
    calc.save(update_fields=["price_basis", "margin_percent", "updated_at"])
    item.save()


def _price_quantum(item: QuoteItem) -> Decimal:
    currency = item.quote.quote_currency if item.quote.quote_currency_id else None
    code = (getattr(currency, "code", "") or BASE_CURRENCY).upper()
    return Decimal("1") if code == BASE_CURRENCY else _CENT


def _price_for(item: QuoteItem, markup: Decimal) -> Decimal:
    """Цена клиенту без НДС за единицу из наценки строки (с учётом скидки), округлённая до сума."""
    if markup < 0 or markup > _MARKUP_MAX:
        raise CalcError("MARKUP_OUT_OF_RANGE", 400)
    cost = item.full_cost or Decimal("0")
    if cost <= 0:
        raise CalcError("PURCHASE_REQUIRED", 409)
    discount = Decimal("1") - (item.discount_percent or Decimal("0")) / Decimal("100")
    price = cost * (Decimal("1") + markup / Decimal("100")) * discount
    return price.quantize(_price_quantum(item), rounding=ROUND_HALF_UP)


def _markup_for(item: QuoteItem, client_price: Decimal) -> Decimal:
    """Наценка строки, при которой цена клиенту без НДС равна заданной (с учётом скидки строки)."""
    cost = item.full_cost or Decimal("0")
    if cost <= 0:
        raise CalcError("PURCHASE_REQUIRED", 409)
    discount = Decimal("1") - (item.discount_percent or Decimal("0")) / Decimal("100")
    if discount <= 0:
        raise CalcError("MARKUP_OUT_OF_RANGE", 400)
    markup = ((client_price / (cost * discount)) - Decimal("1")) * Decimal("100")
    markup = markup.quantize(_CENT, rounding=ROUND_HALF_UP)
    if markup < 0:
        raise CalcError("CLIENT_PRICE_BELOW_COST", 400)
    if markup > _MARKUP_MAX:
        raise CalcError("MARKUP_OUT_OF_RANGE", 400)
    return markup


@transaction.atomic
def delete_line(deal_id: int, item_id: int, user) -> dict:
    _require_staff(user)
    _require(user, Permission.QUOTE_BUILD.value)
    deal = _deal_or_404(deal_id)
    task = _task_or_404(deal)
    quote = _draft_or_409(deal)
    item = _locked_item(quote, item_id)
    _require_zone(user, zone_of(item))
    name = item.imported_raw_name
    from inventory.services import stock

    stock.release_for_item(item)  # резерв удаляемой строки снимается (D2-2)
    item.delete()
    _recalc(quote)
    _log(
        deal,
        user,
        "Строка удалена из расчёта",
        f"«{name}»",
        "calc.line_deleted",
        {"item_id": item_id},
    )
    return _sheet(deal, task, user)


# ── условия КП ─────────────────────────────────────────────────────────────────────────────────────────────────────

#: Предел сопроводительного текста одного языка (знаков): абзац-два, не документ.
MAX_COVER_TEXT_CHARS = 2000

#: Поле запроса → поле КП. Пустая строка и null очищают значение: срок поставки — снова максимум по строкам.
_TERMS = {
    "payment_terms": "payment_terms",
    "valid_until": "valid_until",
    "delivery_days": "delivery_lead_time_days",
    "delivery_note": "delivery_note",
    "cover_text": "cover_text",
}


def _merged_cover_text(quote: Quote, given) -> dict:
    """Правка сопроводительного текста этого КП: {язык: текст}; пустой текст возвращает язык к шаблону вида «КП»; чужой
    язык или не строка — `COVER_TEXT_INVALID`. Тексты уходят в КП только этого КП, шаблон не меняется."""
    from .documents.quote_kind import LANGUAGES

    if not isinstance(given, dict) or any(k not in LANGUAGES or not isinstance(v, str) for k, v in given.items()):
        raise CalcError("COVER_TEXT_INVALID", 400)
    merged = dict(quote.cover_text or {})
    for lang, text in given.items():
        text = text.strip()
        if len(text) > MAX_COVER_TEXT_CHARS:
            raise CalcError("COVER_TEXT_INVALID", 400)
        if text:
            merged[lang] = text
        else:
            merged.pop(lang, None)
    return merged


@transaction.atomic
def update_terms(deal_id: int, user, data: dict) -> dict:
    """Условия КП (FR-16): оплата, срок действия и срок поставки задаются в черновике; визы строк не снимаются."""
    _require_staff(user)
    _require(user, Permission.QUOTE_BUILD.value)
    changes = {_TERMS[key]: value for key, value in data.items() if key in _TERMS}
    if not changes:
        raise CalcError("NOTHING_TO_CHANGE", 400)
    deal = _deal_or_404(deal_id)
    task = _task_or_404(deal)
    quote = _draft_or_409(deal)
    if changes.get("valid_until") is not None and changes["valid_until"] < timezone.localdate():
        raise CalcError("VALID_UNTIL_IN_PAST", 400)
    for field_name in ("payment_terms", "delivery_note"):
        if field_name in changes:
            changes[field_name] = (changes[field_name] or "").strip()
    if "cover_text" in changes:
        changes["cover_text"] = _merged_cover_text(quote, changes["cover_text"])
    changed = [name for name, value in changes.items() if getattr(quote, name) != value]
    if changed:
        for name in changed:
            setattr(quote, name, changes[name])
        quote.save(update_fields=[*changed, "updated_at"])
        _log(
            deal,
            user,
            "Условия КП изменены",
            ", ".join(changed),
            "calc.terms_updated",
            {"fields": changed},
        )
    return _sheet(deal, task, user)


# ── виза строки ────────────────────────────────────────────────────────────────────────────────────────────────────


@transaction.atomic
def sign_line(deal_id: int, item_id: int, user) -> dict:
    """«Подтвердить» строку: держатель права зоны строки; у строки есть закупка и цена клиенту. Повтор — без изменений."""
    _require_staff(user)
    deal = _deal_or_404(deal_id)
    task = _task_or_404(deal)
    quote = _draft_or_409(deal)
    item = _locked_item(quote, item_id)
    zone = zone_of(item)
    _require_zone(user, zone)
    calc, _ = CalcLine.objects.get_or_create(item=item)
    if is_signed(item, calc):
        return _sheet(deal, task, user)
    if calc.catalog_hint_id and not item.product_id:
        raise CalcError("CATALOG_MATCH_PENDING", 409)  # СЦ-10: сначала «Выбрать» или «Новая позиция»
    if (item.landed_cost or 0) <= 0 or (item.final_price_excl_vat or 0) <= 0:
        raise CalcError("LINE_INCOMPLETE", 409)
    calc.visa_by = user
    calc.visa_by_name = person_name(user)[:255]
    calc.visa_zone = zone
    calc.visa_item_version = item.version
    calc.visa_at = timezone.now()
    calc.save()
    _log(
        deal,
        user,
        "Строка расчёта подтверждена",
        f"«{item.imported_raw_name}» ({'услуги' if zone == Zone.SERVICES else 'товары'})",
        "calc.line_signed",
        {"item_id": item.id, "zone": zone},
    )
    items = _billable(quote)
    if items and all(_signed(it) for it in items):
        _notify_all_signed(deal, task, user)
    return _sheet(deal, task, user)


def _signed(item: QuoteItem) -> bool:
    return is_signed(item)


def _notify_all_signed(deal: Deal, task: CalcTask, actor) -> None:
    """SPEC-v3 §9 «все визы собраны»: исполнителям задания (кроме подписавшего последним) — колокольчик ERP."""
    from notifications.models import Notification, NotificationType
    from notifications.services import push_notification_ws

    from .calc_tasks import visa_assignees

    ntype = NotificationType.objects.filter(code="INFO").first()
    # RESP-CALC: зона без исполнителя свободна, строк у неё в задании нет — поэтому ответственного за заявку зовём всегда
    recipients = [user_id for _crm_id, _zone, user_id in visa_assignees(task, persist=False)]
    recipients.append(deal.manager_id or deal.assigned_to_id)
    seen: set[int] = set()
    for user_id in recipients:
        if not user_id or user_id == actor.pk or user_id in seen:
            continue
        seen.add(user_id)
        notification = Notification.objects.create(
            user_id=user_id,
            type=ntype,
            title="Все строки расчёта подтверждены",
            message=f"Расчёт по {task.label}: все визы собраны, можно нажать «Расчёт готов».",
            link=f"#deal/{deal.id}",
            deal=deal,
            event_code="calc.all_signed",
            event_params={"deal_id": deal.id, "letter_number": task.label},
        )
        push_notification_ws(notification)


# ── «Расчёт готов → черновик КП директору» ─────────────────────────────────────────────────────────────────────────


@transaction.atomic
def mark_ready(deal_id: int, user) -> dict:
    """Все строки завизированы → КП на одобрение директору в EDS (`quote.ready_for_approval`), КП «На утверждении».

    Проверки — как у отправки КП на согласование (`submit_for_review`): клиент заявки, ненулевая сумма, курсы строк,
    не в убыток. Визы строк заменяют визы КП: цепочка шагов ERP не строится."""
    from sales.services.quote_fx import fix_quote_rates

    from .eds_quote_approval import request_director_approval
    from .quotes._shared import _set_quote_status
    from .quotes.lifecycle_gates import assert_submittable, resolve_submit_company
    from .quotes.pricing import compute_quote_economics

    _require_staff(user)
    _require(user, Permission.QUOTE_BUILD.value)
    deal = _locked_deal_or_404(deal_id)
    task = _task_or_404(deal)
    stage = deal.stage.code if deal.stage_id else DealStageCode.DRAFT
    if stage not in OPEN_STAGES:
        # Заявка закрыта, проиграна или ушла дальше расчёта — КП директору из расчёта не отправляется.
        raise CalcError("DEAL_NOT_IN_CALCULATION", 409, stage=stage)
    quote = _draft_or_409(deal)
    items = _billable(quote)
    if not items:
        raise CalcError("NO_LINES", 409)
    missing = [it.id for it in items if not _signed(it)]
    if missing:
        raise CalcError("VISAS_MISSING", 409, missing=len(missing))
    apply_delivery_leads(quote, items)  # срок КП и договора — с учётом поставщика на дефицит (D26G-8)
    company_id, err = resolve_submit_company(quote, user)
    if err:
        raise CalcError(err, 403 if err == "ROLE_NOT_PERMITTED" else 409)
    # Пересчёт перед отправкой всегда: строка, чья сумма по сегодняшнему курсу не влезает в поле (обычно сумма в сумах у
    # строки в USD), — отказ с числом таких строк, а не КП с неверной ценой и не 500.
    _link_catalog(quote)
    overflow = _recalc(quote)
    quote.refresh_from_db()
    if overflow:
        raise CalcError("AMOUNT_TOO_LARGE", 409, lines=len(overflow))
    err = assert_submittable(quote, compute_quote_economics(quote))
    if err:
        raise CalcError(err, 409)
    if not deal.company_id:
        raise CalcError("QUOTE_CLIENT_REQUIRED", 409)
    claim = []
    if not quote.prepared_by_id:
        quote.prepared_by = user
        claim.append("prepared_by")
    if not quote.seller_company_id:
        quote.seller_company_id = company_id
        claim.append("seller_company")
    if claim:
        quote.save(update_fields=[*claim, "updated_at"])
    _set_quote_status(quote, QuoteStatusCode.PENDING_APPROVAL)
    fix_quote_rates(quote, user)
    request_director_approval(quote, user, line_visas=True)
    _log(
        deal,
        user,
        "Расчёт готов: черновик КП у директора",
        f"{quote.number or 'КП'} по {task.label}: все визы собраны",
        "calc.ready",
        {"letter_number": task.label, "number": quote.number, "lines": len(items)},
    )
    return _sheet(deal, task, user)


# ── «Клиент отклонил КП»: новая версия или отказ по заявке (D26G-3, SPEC-v3 §3.3) ──────────────────────────────────


def _rejected_or_409(deal: Deal, user) -> Quote:
    quote = calc_quote(deal)
    if quote is None:
        raise CalcError("CALC_NOT_STARTED", 409)
    if not _can_revise(deal, quote, user):
        raise CalcError("QUOTE_NOT_REJECTED_BY_CLIENT", 409)
    return quote


@transaction.atomic
def new_version(deal_id: int, user) -> dict:
    """«Новая версия КП»: клиент отклонил КП — расчёт снова открыт черновиком версии +1 с теми же строками и тем же
    номером КП (новая строка КП: прежняя версия остаётся в истории отклонённой клиентом).

    Копия — `duplicate_quote(carry_calc=True)`: позиции, статьи, введённые цены, условия КП (оплата, срок, действие),
    договорный курс, строки расчёта (тип, вводные бригады, базис цены, ручной срок и выбор партнёра); визы не
    переносятся — новая версия собирает их заново. Курс ЦБ перечитывается (M1-ERP-08: новая версия — свежий курс). Резервы заявки сняты ещё при отказе клиента
    (`perform_quote_rejection` → `inventory.services.stock.release_for_deal`, D26G-1): новая версия резервирует заново.
    """
    _require_staff(user)
    _require(user, Permission.QUOTE_BUILD.value)
    deal = _locked_deal_or_404(deal_id)
    task = _task_or_404(deal)
    source = _rejected_or_409(deal, user)
    return _open_new_version(deal, task, source, user)


def _open_new_version(
    deal: Deal, task: CalcTask, source: Quote, user, *, withdrawn: bool = False, before_send: bool = False
) -> dict:
    """Черновик версии +1 из `source` (отклонена клиентом, при `withdrawn` — отозвана нами, при `before_send` — заменена
    до отправки); общее для «Новой версии КП», «Отозвать и исправить» и «Исправить» до отправки."""
    from .quotes._shared import _log_quote
    from .quotes.duplicate import duplicate_quote

    copy = duplicate_quote(source.pk, user, carry_calc=True)
    # Версии одного КП несут один номер (SPEC-v3 §2.1–2.2): «КП-2026/NNN, версия 2»; уникальна пара номер + версия.
    copy.number = source.number
    copy.save(update_fields=["number", "updated_at"])
    how = "заменена до отправки" if before_send else "отозвана нами" if withdrawn else "отклонена клиентом"
    _log_quote(
        source,
        user,
        "КП заменено новой версией",
        f"КП {source.number or '—'}: версия {source.version} {how} → черновик версии {copy.version}",
        event_code="quote.superseded",
        event_params={
            "version": source.version,
            "number": source.number,
            "new_version": copy.version,
        },
    )
    _log(
        deal,
        user,
        (
            "Новая версия КП до отправки"
            if before_send
            else "Новая версия КП после отзыва" if withdrawn else "Новая версия КП после отказа клиента"
        ),
        f"КП v{copy.version} по {task.label}: расчёт снова открыт",
        "calc.new_version",
        {
            "letter_number": task.label,
            "version": copy.version,
            "previous_version": source.version,
        },
    )
    return _sheet(deal, task, user)


# ── «Отозвать и исправить»: мы сами отзываем отправленное КП (QUOTE-WITHDRAW-REVISE) ───────────────────────────────


def _awaiting_client(deal: Deal, quote: Optional[Quote]) -> bool:
    """КП ждёт решения клиента: отправлено, последняя версия заявки, заявка ещё не закрыта и не ушла в проект."""
    if quote is None or not quote.status_id or quote.status.code != QuoteStatusCode.SENT:
        return False
    stage = deal.stage.code if deal.stage_id else DealStageCode.DRAFT
    if stage not in (DealStageCode.QUOTE_SENT, *OPEN_STAGES):
        return False
    return not Quote.objects.filter(deal_id=deal.pk, version__gt=quote.version).exists()


def can_withdraw(deal: Deal, quote: Optional[Quote], user) -> bool:
    """«Отозвать и исправить» доступно: КП ждёт решения клиента (ссылка действует или уже отозвана) и есть `quote.build`."""
    return _awaiting_client(deal, quote) and has_perm(user, Permission.QUOTE_BUILD.value)


@transaction.atomic
def withdraw_and_revise(deal_id: int, user, reason: str, quote_id: int) -> dict:
    """«Отозвать и исправить»: отправленное КП отзываем мы сами — версия остаётся в истории «Отозвано нами» (с причиной,
    автором и временем в журнале КП; клиент его не отклонял, событие `quote.rejected` не публикуется), все ссылки клиента
    перестают открываться, резервы снимаются как при отказе клиента, заявка возвращается в расчёт и открывается черновик
    версии +1 (`_open_new_version` — тот же механизм, что у «Новой версии КП»). Письмо клиенту не уходит: новое — с новой
    версией. Всё в одной транзакции: сбой в середине откатывает отзыв целиком."""
    from inventory.services import stock as stock_service
    from portal.services.doc_links import revoke_quote_links

    from .deals import transition_deal_stage
    from .quotes._shared import _log_quote, _set_quote_status

    _require_staff(user)
    _require(user, Permission.QUOTE_BUILD.value)
    reason = (reason or "").strip()
    if not reason:
        raise CalcError("REASON_REQUIRED", 400)
    # Незаблокированное чтение: чужая версия, «Готово к отправке» (идёт отправка) и решённое КП получают 409 сразу, не
    # дожидаясь чужих блокировок. Порядок блокировок дальше — заявка, потом КП (как у принятия и отправки).
    pre_deal = Deal.objects.select_related("stage").filter(pk=deal_id).first()
    pre_latest = calc_quote(pre_deal) if pre_deal is not None else None
    if pre_latest is not None and (pre_latest.pk != quote_id or not _awaiting_client(pre_deal, pre_latest)):
        raise CalcError("QUOTE_NOT_AWAITING_CLIENT", 409)
    deal = _locked_deal_or_404(deal_id)
    task = _task_or_404(deal)
    latest = calc_quote(deal)
    if latest is None:
        raise CalcError("CALC_NOT_STARTED", 409)
    quote = Quote.objects.select_for_update(of=("self",)).select_related("status", "deal").get(pk=latest.pk)
    if quote.pk != quote_id or not _awaiting_client(deal, quote):
        raise CalcError("QUOTE_NOT_AWAITING_CLIENT", 409)

    _set_quote_status(quote, QuoteStatusCode.WITHDRAWN)
    revoke_quote_links(quote, user)
    quote.public_token_revoked = True
    quote.save(update_fields=["public_token_revoked", "updated_at"])
    if deal.stage.code == DealStageCode.QUOTE_SENT:
        moved, err = transition_deal_stage(
            deal, DealStageCode.CALCULATING, actor=user, reason=f"КП v{quote.version} отозвано нами. {reason}"
        )
        if err:
            raise CalcError(err, 409)
        deal = moved
    stock_service.release_for_deal(deal, reason=f"КП v{quote.version} отозвано нами")
    _log_quote(
        quote,
        user,
        "КП отозвано нами",
        f"КП v{quote.version} ({quote.number or '—'}) — {reason}",
        event_code="quote.withdrawn",
        event_params={"version": quote.version, "number": quote.number, "reason": reason, "by": person_name(user)},
    )
    return _open_new_version(deal, task, quote, user, withdrawn=True)


# ── «Исправить» до отправки: КП одобрено директором, клиенту ещё не уходило (REVISE-BEFORE-SEND) ─────────────────


def _ready_unsent(deal: Deal, quote: Optional[Quote]) -> bool:
    """КП одобрено («Готово к отправке»), клиенту не уходило, последняя версия, заявка ещё в расчёте."""
    if quote is None or not quote.status_id or quote.status.code != QuoteStatusCode.READY_TO_SEND:
        return False
    stage = deal.stage.code if deal.stage_id else DealStageCode.DRAFT
    if stage not in OPEN_STAGES:
        return False
    return not Quote.objects.filter(deal_id=deal.pk, version__gt=quote.version).exists()


def can_revise_before_send(deal: Deal, quote: Optional[Quote], user) -> bool:
    """«Исправить» доступно: КП одобрено и не отправлено, есть `quote.build`."""
    return _ready_unsent(deal, quote) and has_perm(user, Permission.QUOTE_BUILD.value)


def _not_revisable_error(deal: Deal, quote: Optional[Quote]) -> CalcError:
    """Отказ «Исправить»: уже отправленное КП правят через «Отозвать и исправить» (в ответе — `use`)."""
    if _awaiting_client(deal, quote):
        return CalcError("QUOTE_ALREADY_SENT", 409, use="withdraw")
    return CalcError("QUOTE_NOT_READY_TO_SEND", 409)


@transaction.atomic
def revise_before_send(deal_id: int, user, quote_id: int, reason: str = "") -> dict:
    """«Исправить» одобренное, но не отправленное КП: версия остаётся в истории (статус «Закрыто» — отдельного кода
    «заменено до отправки» нет), открывается черновик версии +1 с тем же номером и теми же строками; визы собираются
    заново, резервы снимаются, как при отзыве. Ссылок клиента нет — отзывать нечего, письмо не уходит. Кто, когда и
    (по желанию) почему — в журнале КП (`quote.revised_before_send`). Отправленное КП — только «Отозвать и исправить».
    """
    from inventory.services import stock as stock_service

    from .quotes._shared import _log_quote, _set_quote_status

    _require_staff(user)
    _require(user, Permission.QUOTE_BUILD.value)
    reason = (reason or "").strip()
    pre_deal = Deal.objects.select_related("stage").filter(pk=deal_id).first()
    pre_latest = calc_quote(pre_deal) if pre_deal is not None else None
    if pre_latest is not None and (pre_latest.pk != quote_id or not _ready_unsent(pre_deal, pre_latest)):
        raise _not_revisable_error(pre_deal, pre_latest)
    deal = _locked_deal_or_404(deal_id)
    task = _task_or_404(deal)
    latest = calc_quote(deal)
    if latest is None:
        raise CalcError("CALC_NOT_STARTED", 409)
    quote = Quote.objects.select_for_update(of=("self",)).select_related("status", "deal").get(pk=latest.pk)
    if quote.pk != quote_id or not _ready_unsent(deal, quote):
        raise _not_revisable_error(deal, quote)

    _set_quote_status(quote, QuoteStatusCode.CLOSED)
    stock_service.release_for_deal(deal, reason=f"КП v{quote.version} заменено до отправки")
    _log_quote(
        quote,
        user,
        "КП заменено до отправки",
        f"КП v{quote.version} ({quote.number or '—'})" + (f" — {reason}" if reason else ""),
        event_code="quote.revised_before_send",
        event_params={"version": quote.version, "number": quote.number, "reason": reason, "by": person_name(user)},
    )
    return _open_new_version(deal, task, quote, user, before_send=True)


@transaction.atomic
def lose(deal_id: int, user, reason: str) -> dict:
    """«Отказ по заявке» после отказа клиента: стадия «Отказ» (CLOSED_LOST) с причиной, событие `deal.lost`;
    резервы заявки снимает переход стадии (`inventory.services.stock.release_for_lost_deal` → `release_for_deal`, D26G-1;
    после отказа клиента их уже нет — снятие идемпотентно)."""
    from .deals import transition_deal_stage

    _require_staff(user)
    _require(user, Permission.QUOTE_BUILD.value)
    reason = (reason or "").strip()
    if not reason:
        raise CalcError("REASON_REQUIRED", 400)
    deal = _locked_deal_or_404(deal_id)
    task = _task_or_404(deal)
    quote = _rejected_or_409(deal, user)
    _deal, err = transition_deal_stage(
        deal,
        DealStageCode.CLOSED_LOST,
        actor=user,
        reason=f"Отказ по заявке после отказа клиента от КП v{quote.version}: {reason}",
        lost_reason=reason,
    )
    if err:
        raise CalcError(err, 409)
    _log(
        deal,
        user,
        "Отказ по заявке",
        f"{task.label}: {reason}",
        "calc.lost",
        {"letter_number": task.label, "reason": reason, "version": quote.version},
    )
    deal.refresh_from_db()
    return _sheet(deal, task, user)


# ── «Закрыть заявку» на любом шаге до проекта (ЛХ-2) ──────────────────────────────────────────────────────────────

#: Стадии, из которых заявку можно закрыть: всё до принятия КП (договор и дальше — проект, не заявка).
CLOSABLE_STAGES = (
    DealStageCode.DRAFT,
    DealStageCode.KYC_PENDING,
    DealStageCode.RFQ_OPEN,
    DealStageCode.SOURCING,
    DealStageCode.CALCULATING,
    DealStageCode.QUOTE_SENT,
)


#: КП, не получившие решения: на проверке, у директора, готово к отправке и отправленное клиенту.
UNFINISHED_QUOTE_STATUSES = (
    QuoteStatusCode.PENDING_TRADE_REVIEW,
    QuoteStatusCode.PENDING_APPROVAL,
    QuoteStatusCode.READY_TO_SEND,
    QuoteStatusCode.SENT,
)


def quote_sent_to_client(deal: Deal) -> bool:
    """КП уже было у клиента: заявка в стадии «КП отправлено», либо КП отправлено, принято или отклонено клиентом.
    Отказ директора КП клиенту не отправляет."""
    stage = deal.stage.code if deal.stage_id else DealStageCode.DRAFT
    if stage == DealStageCode.QUOTE_SENT:
        return True
    for quote in Quote.objects.filter(deal=deal).select_related("status"):
        code = quote.status.code if quote.status_id else QuoteStatusCode.DRAFT
        if code in (QuoteStatusCode.SENT, QuoteStatusCode.APPROVED, QuoteStatusCode.WITHDRAWN):
            return True  # отозванное нами КП клиенту уже уходило: письмо с PDF у него осталось
        if code == QuoteStatusCode.REJECTED and quote.director_decision != "reject":
            return True
    return False


def _waiting_now(deal: Deal, task: Optional[CalcTask], user) -> Optional[dict]:
    """«Сейчас ждём» (REQ-WAITING): кто держит шаг заявки; `None`, когда ход за ответственным."""
    from . import calc_waiting

    return calc_waiting.current(deal, task, user)


def _is_request_owner(deal: Deal, user) -> bool:
    """Ответственный заявки — менеджер или взявший в работу. Исполнитель резолюции (визы расчёта) владельцем не считается."""
    return user.pk in (deal.manager_id, deal.assigned_to_id)


def request_is_free(deal: Deal) -> bool:
    """Заявка свободна: нет ведущего (менеджера и взявшего), который может действовать, — служебная, отключённая или
    неактивная запись, вышедший из компании (RESP-3, DECISIONS 2026-12-16)."""
    leaders = [deal.manager if deal.manager_id else None, deal.assigned_to if deal.assigned_to_id else None]
    return not any(leader_can_act(person) for person in leaders if person is not None)


def may_act_on_request(deal: Deal, user) -> bool:
    """Одно правило «кто действует с заявкой» (RESP-3): ведущий; держатель `deal.manage` по роли; пока ведущий не может
    действовать — любой, кто полноценно работает с заявками (отправляет КП по роли). Администратора платформы в правиле нет:
    суперпользователь без роли не проходит, отказ называет тех, кто может."""
    if not user or not getattr(user, "is_authenticated", False) or not user.is_active or not is_seller(user):
        return False
    if _is_request_owner(deal, user):
        return True
    if holds_by_role(user, Permission.DEAL_MANAGE.value):
        return True
    return request_is_free(deal) and holds_by_role(user, Permission.QUOTE_SEND.value)


def request_refusal() -> CalcError:
    """Отказ «с заявкой действует не он»: называет тех, кто может (ведущий и держатели `deal.manage`, без почты и телефона)."""
    return CalcError(
        "ROLE_NOT_PERMITTED",
        403,
        reason="role_not_permitted",
        who_can=zone_access.who_can(Permission.DEAL_MANAGE.value),
    )


def can_close_request(deal: Deal, user) -> bool:
    """Закрыть заявку (и передать её) может тот, кто действует с ней по общему правилу `may_act_on_request`."""
    return may_act_on_request(deal, user)


def close_state(deal: Deal, user) -> dict:
    stage = deal.stage.code if deal.stage_id else DealStageCode.DRAFT
    reason = deal.close_reason if deal.close_reason_id else None
    return {
        "allowed": stage in CLOSABLE_STAGES and not deal.is_project and can_close_request(deal, user),
        "quote_sent": quote_sent_to_client(deal) if stage in CLOSABLE_STAGES else deal.closed_after_quote_sent,
        "reason": reason.code if reason else None,
        "comment": deal.close_comment or None,
    }


def _request_card(deal: Deal, task: Optional[CalcTask], user) -> dict:
    """Карточка заявки для «Закрыть заявку»: заявка, её текст и файлы, что можно и чем закрыта — с заданием расчёта и без."""
    from .draft_quote import deal_request_files, deal_request_items, deal_request_lines_count, deal_request_text

    return {
        "deal": _deal_brief(deal),
        "has_task": task is not None,
        "request": {
            "text": deal_request_text(deal),
            "lines": deal_request_lines_count(deal),
            "items": deal_request_items(deal),
            "files": deal_request_files(deal),
            "files_pending": bool(task.request_file_pending) if task is not None else False,
            "crm_client_id": _crm_client_id(deal),
        },
        "crm_wait": _crm_wait(deal) if task is None else None,
        "close": close_state(deal, user),
        "waiting": _waiting_now(deal, task, user),
        "contact": contact_state(deal, user),
        "executor": _executor_brief(deal),
        "can_hand_over": _can_hand_over_request(deal, user),
    }


def contact_state(deal: Deal, user) -> Optional[dict]:
    """Контакт заявки: кто, в архиве ли, компания (для выбора из её людей) и может ли `user` его менять; нет контакта — `None`
    только когда его нет и у заявки без компании."""
    contact = deal.contact if deal.contact_id else None
    if contact is None and not deal.company_id:
        return None
    return {
        "id": contact.pk if contact else None,
        "name": contact.name if contact else None,
        "is_archived": bool(contact and contact.is_archived),
        "company_id": deal.company_id,
        # Закрытая (проигранная) заявка: смена контакта отказывает 409, выбор не предлагаем
        "can_change": can_close_request(deal, user)
        and not (deal.stage_id and deal.stage.code == DealStageCode.CLOSED_LOST),
    }


@transaction.atomic
def set_request_contact(deal_id: int, user, contact_id: int) -> dict:
    """«Сменить контакт заявки»: только активный человек компании заявки; право — как у «Закрыть заявку» (ответственный
    или `deal.manage`). Смена пишется в журнал заявки: кто, с кого, на кого. Тот же контакт — без записи."""
    from parties.models.contacts import Contact

    _require_staff(user)
    deal = _locked_deal_or_404(deal_id)
    if not can_close_request(deal, user):
        raise request_refusal()
    if deal.stage_id and deal.stage.code == DealStageCode.CLOSED_LOST:
        # Закрытая (проигранная) заявка: адресата менять некому и незачем. Выигранная и проект — можно: договор и счёт идут.
        raise CalcError("REQUEST_CLOSED", 409)
    contact = Contact.objects.filter(pk=contact_id, company_id=deal.company_id).first() if deal.company_id else None
    if contact is None:
        raise CalcError("CONTACT_NOT_OF_COMPANY", 409)
    if contact.is_archived:
        raise CalcError("CONTACT_ARCHIVED", 409)
    if deal.contact_id != contact.pk:
        before = deal.contact if deal.contact_id else None
        deal.contact = contact
        deal.save(update_fields=["contact"])
        # Адресат печатается в КП: готовый PDF неотправленных КП — кэш прежнего адресата, сбрасываем (как пересчёт цены,
        # `quotes/pricing.py`); отправленное (замороженное) КП — снимок у клиента, его файл не трогаем.
        Quote.objects.filter(deal=deal, frozen_at__isnull=True).exclude(pdf_file="").exclude(
            pdf_file__isnull=True
        ).update(pdf_file=None)
        _log(
            deal,
            user,
            "Контакт заявки изменён",
            f"{before.name if before else '—'} → {contact.name}",
            "calc.contact_changed",
            {
                "from_contact_id": before.pk if before else None,
                "from_contact_name": before.name if before else None,
                "to_contact_id": contact.pk,
                "to_contact_name": contact.name,
            },
        )
    deal.refresh_from_db()
    return _request_card(deal, latest_task(deal.id), user)


def _executor_brief(deal: Deal) -> Optional[dict]:
    from .request_executor import executor_of

    person = executor_of(deal)
    return {"id": person.pk, "name": person_name(person)} if person is not None else None


def _can_hand_over_request(deal: Deal, user) -> bool:
    from .request_executor import can_hand_over

    stage = deal.stage.code if deal.stage_id else DealStageCode.DRAFT
    return stage in CLOSABLE_STAGES and not deal.is_project and can_hand_over(deal, user)


def request_card(deal_id: int, user) -> dict:
    _require_staff(user)
    deal = _deal_or_404(deal_id)
    return _request_card(deal, latest_task(deal.id), user)


def close_reasons(user) -> list[dict]:
    """Действующие причины закрытия (справочник `request-close-reasons`) с правилами — для диалога."""
    from ..models import DealCloseReason

    _require_staff(user)
    return [
        {
            "code": row.code,
            "name": {"ru": row.name, "uz": row.name_uz, "en": row.name_en},
            "requires_comment": row.requires_comment,
            "allowed_after_quote_sent": row.allowed_after_quote_sent,
            "preselect_after_client_rejection": row.preselect_after_client_rejection,
        }
        for row in DealCloseReason.objects.filter(is_active=True, applies_to_request=True).order_by(
            "sort_order", "name"
        )
    ]


@transaction.atomic
def close_request(deal_id: int, user, reason_code: str, comment: str = "") -> dict:
    """«Закрыть заявку» на любом шаге до проекта: стадия «Отказ» (CLOSED_LOST) с причиной из справочника, событие
    `deal.lost` в CRM, резервы снимает переход стадии. КП уже у клиента — только причины с `allowed_after_quote_sent`;
    отправленное КП закрывается (клиент не примет его после закрытия). «Ошибка» и «Тест» без отправленных клиенту
    документов скрывают заявку из списков (`hidden_in_lists`); запись и журнал остаются — удаления нет."""
    from ..models import DealCloseReason

    _require_staff(user)
    deal = _locked_deal_or_404(deal_id)
    task = latest_task(deal.id)  # заявка без задания расчёта (черновик из передачи) закрывается так же
    if not can_close_request(deal, user):
        raise request_refusal()
    stage = deal.stage.code if deal.stage_id else DealStageCode.DRAFT
    if stage not in CLOSABLE_STAGES or deal.is_project:
        raise CalcError("REQUEST_NOT_CLOSABLE", 409)
    reason = DealCloseReason.objects.filter(
        code=(reason_code or "").strip(), is_active=True, applies_to_request=True
    ).first()
    if reason is None:
        raise CalcError("REASON_UNKNOWN", 400)
    comment = (comment or "").strip()
    if reason.requires_comment and not comment:
        raise CalcError("COMMENT_REQUIRED", 400)
    sent = quote_sent_to_client(deal)
    if sent and not reason.allowed_after_quote_sent:
        raise CalcError("REASON_NOT_ALLOWED_AFTER_QUOTE", 409)
    _close_checked(deal, user, reason, comment, stage, sent, task)
    deal.refresh_from_db()
    return _request_card(deal, task, user)


def close_deal_as(deal: Deal, user, reason, comment: str = "") -> None:
    """Закрыть заявку причиной из справочника без проверки прав (для служебных действий: «Не клиент», КОНТР-1б).

    Вызывающий отвечает за право и за то, что заявка закрываема (`CLOSABLE_STAGES`, не проект); `user=None` — оболочка.
    """
    task = latest_task(deal.id)
    stage = deal.stage.code if deal.stage_id else DealStageCode.DRAFT
    _close_checked(
        deal,
        user,
        reason,
        (comment or "").strip(),
        stage,
        quote_sent_to_client(deal),
        task,
    )


def _close_checked(deal: Deal, user, reason, comment: str, stage: str, sent: bool, task) -> None:
    from .deals import transition_deal_stage
    from .quotes._shared import _set_quote_status

    lost_reason = f"{reason.name}: {comment}" if comment else reason.name
    _deal, err = transition_deal_stage(
        deal,
        DealStageCode.CLOSED_LOST,
        actor=user,
        reason=f"Заявка закрыта: {lost_reason}",
        lost_reason=lost_reason,
    )
    if err:
        raise CalcError(err, 409)
    # Незавершённые КП закрываются вместе с заявкой (клиент не примет отправленное, директору нечего одобрять): у закрытой
    # заявки нет КП «у директора» и «готово к отправке». Для клиента такое КП — «закрыто», а не «отклонено».
    for quote in Quote.objects.filter(deal=deal, status__code__in=UNFINISHED_QUOTE_STATUSES):
        _set_quote_status(quote, QuoteStatusCode.CLOSED)
    deal.close_reason = reason
    deal.close_comment = comment[:2000]
    deal.closed_from_stage = stage
    deal.closed_after_quote_sent = sent
    deal.hidden_in_lists = bool(reason.hide_when_unsent and not sent)
    deal.save(
        update_fields=[
            "close_reason",
            "close_comment",
            "closed_from_stage",
            "closed_after_quote_sent",
            "hidden_in_lists",
        ]
    )
    _log(
        deal,
        user,
        "Заявка закрыта",
        f"{task.letter_number if task else deal.number}: {lost_reason}",
        "calc.closed",
        {
            "letter_number": task.letter_number if task else None,
            "reason_code": reason.code,
            "reason": reason.name,
            "comment": comment,
        },
    )


def line_visas(quote: Quote) -> list[tuple[str, Any, Any]]:
    """Визы строк КП для события `quote.ready_for_approval`: (зона, пользователь, время) — последняя виза человека в
    зоне. Пусто — КП собиралось без расчёта по строкам (визы — шагами КП)."""
    rows: dict[tuple[str, int], tuple[str, Any, Any]] = {}
    for item in quote.items.billable().select_related("calc__visa_by", "product__domain_type"):
        calc = calc_of(item)
        if calc is None or calc.visa_by_id is None or not is_signed(item, calc):
            continue
        key = (calc.visa_zone, calc.visa_by_id)
        current = rows.get(key)
        if current is None or current[2] < calc.visa_at:
            rows[key] = (calc.visa_zone, calc.visa_by, calc.visa_at)
    return sorted(rows.values(), key=lambda row: (row[0], row[2]))


def line_zones(quote: Quote) -> list[str]:
    return sorted({zone_of(item) for item in quote.items.billable().select_related("product__domain_type", "calc")})


# ── каталог и ИИ-разбор ────────────────────────────────────────────────────────────────────────────────────────────


def catalog_search(user, q: str, *, limit: int = 20, asked: str = "") -> list[dict]:
    """Сопоставление строки с каталогом: карточки, у которых в названии, артикуле, коде производителя или ГОСТ есть
    каждое слово запроса. Ничего не нашлось — название с опечатками и в другой письменности (FR-26, `catalog.fuzzy`).
    Детерминированно, без ИИ; человек выбирает карточку сам."""
    from catalog.fuzzy import fuzzy_products
    from catalog.models import Product

    _require_staff(user)
    words = [w for w in (q or "").split() if w][:6]
    if not words:
        return []
    from catalog.scope import scope_products

    base = scope_products(Product.objects.select_related("domain_type").exclude(status__code="ARCHIVED"), user)
    qs = base
    for word in words:
        qs = qs.filter(
            Q(name__icontains=word)
            | Q(sku__icontains=word)
            | Q(previous_sku__icontains=word)
            | Q(manufacturer_part_number__icontains=word)
            | Q(gost_drawing__icontains=word)
        )
    products = list(qs.order_by("name")[:limit]) or fuzzy_products(base, " ".join(words), limit=limit)
    from inventory.services import stock as warehouse

    own = _own_offers([p.id for p in products])
    suppliers = _supplier_offers([p.id for p in products])
    states = warehouse.availability(p.id for p in products)
    rows = []
    for product in products:
        offer = suppliers.get(product.id)
        stock = own.get(product.id)
        state = states.get(product.id)
        rows.append(
            {
                "id": product.id,
                "name": product.name,
                "article": product.manufacturer_part_number or product.sku,
                "kind": "service" if product.is_service else "goods",
                "on_hand": (
                    state.free
                    if state is not None and state.tracked
                    else (stock.stock_quantity if stock is not None else 0)
                ),
                "supplier_name": offer.supplier.name if offer is not None else None,
                "lead_days": (offer.order_lead_time_days or offer.in_stock_lead_time_days or None) if offer else None,
                "mismatch": mismatches(asked, product.name) if asked else [],
            }
        )
    return rows


#: План 1.1: какие файлы заявки разбирает модель (Word — через docling-serve, остальное — `ai.services.payloads`).
PARSE_FILE_TYPES = frozenset({"docx", "xlsx", "xls", "pdf", "png", "jpg", "jpeg", "webp", "csv", "txt", "tsv"})


def parse_payload(deal_id: int, user, text: Optional[str], *, has_file: bool = False) -> dict:
    """Проверки перед ИИ-разбором (дешёвые, до очереди): заявка с заданием, право строить КП, есть текст или файл."""
    from .draft_quote import deal_request_text

    _require_staff(user)
    _require(user, Permission.QUOTE_BUILD.value)
    deal = _deal_or_404(deal_id)
    _task_or_404(deal)
    if has_file:
        return {"deal_id": deal.id, "user_id": user.pk, "text": ""}
    source = (text or "").strip() or deal_request_text(deal)
    if not source:
        raise CalcError("REQUEST_TEXT_EMPTY", 409)
    return {"deal_id": deal.id, "user_id": user.pk, "text": source[:20000]}


def parse_file_check(filename: str, content: bytes) -> str:
    """Тип и размер файла заявки до очереди (план 1.1): расширение из списка, подпись файла совпадает с ним."""
    from django.conf import settings

    from core.validators import content_matches_extension

    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if extension not in PARSE_FILE_TYPES or not content_matches_extension(content[:16], extension):
        raise CalcError("FILE_TYPE_UNSUPPORTED", 400)
    if len(content) > getattr(settings, "AI_IMPORT_MAX_BYTES", 10 * 1024 * 1024):
        raise CalcError("FILE_TOO_LARGE", 400)
    return extension


def parse_request_file_check_access(deal_id: int, user, file_id: int) -> None:
    """Права и принадлежность файла — как у разбора, без чтения байтов (чужой файл или заявка — 404)."""
    from .draft_quote import deal_request_file

    parse_payload(deal_id, user, None, has_file=True)
    deal_request_file(_deal_or_404(deal_id), file_id)


def parse_request_file_payload(deal_id: int, user, file_id: int) -> dict:
    """Задание разбора для файла, уже приложенного к заявке: права и заявка — как у `parse_payload`, файл — исходник
    ЭТОЙ заявки (чужой или не исходник — 404, как при скачивании); байты читаются из хранилища ERP (в ERP копия не создаётся).
    Размер — по сохранённому файлу до чтения; файла нет в хранилище — 404 `FILE_MISSING`."""
    import base64

    from .draft_quote import deal_request_file

    payload = parse_payload(deal_id, user, None, has_file=True)
    attachment = deal_request_file(_deal_or_404(deal_id), file_id)
    name = attachment.original_filename or ""
    try:
        size = attachment.file.size
    except (FileNotFoundError, OSError, ValueError):
        raise CalcError("FILE_MISSING", 404)
    from django.conf import settings

    if size > getattr(settings, "AI_IMPORT_MAX_BYTES", 10 * 1024 * 1024):
        raise CalcError("FILE_TOO_LARGE", 400)
    try:
        with attachment.file.open("rb") as handle:
            content = handle.read()
    except (FileNotFoundError, OSError):
        raise CalcError("FILE_MISSING", 404)
    parse_file_check(name, content)
    payload.update(file_b64=base64.b64encode(content).decode(), filename=(name or "request")[:200])
    return payload


@dataclass
class ParseClaim:
    """Итог попытки занять «разбор этого файла этим сотрудником»: `running_task` — идёт задание (вернуть его номер и
    импорт реестра, под которым оно идёт), `busy` — соседний запрос ставит задание прямо сейчас; иначе метка занята
    нами."""

    running_task: Optional[str] = None
    running_import: Optional[str] = None
    busy: bool = False


_PARSE_PENDING = {"pending": True}
_PARSE_PENDING_SECONDS = 120
_PARSE_RUNNING_SECONDS = 24 * 3600  # как у результата задания: вернувшееся окно находит готовое
#: Сколько задание может ждать старта в очереди `ai` (её делят разборы архива до 900 с и интерактивные задания,
#: `concurrency` 2): дольше — воркер отбрасывает его (`expires`, состояние REVOKED).
PARSE_QUEUE_WAIT_SECONDS = 1800
#: `run_ai_job` убивается по `time_limit=600`: стартовавшее давнее этого (с запасом) задание уже не идёт.
_PARSE_RUN_LIMIT_SECONDS = 600 + 120
#: Не стартовавшее и ждущее дольше срока очереди (с запасом) — потеряно: брокер его не отдал.
_PARSE_QUEUE_LOST_SECONDS = PARSE_QUEUE_WAIT_SECONDS + 120


def _parse_request_file_key(deal_id: int, file_id: int, user) -> str:
    # `user.pk` в ключе: разбор и импорт одного сотрудника другому не видны
    return f"calc-parse-request-file:{deal_id}:{file_id}:{user.pk}"


def _label_state(label) -> Optional[str]:
    """Итог задания из метки: `running` / `done` / `failed` / `lost`; метки задания нет — `None`.

    Идёт: стартовало не позже предела выполнения назад либо ждёт в очереди не дольше её срока. Потеряно: стартовало
    и не закончилось за предел, либо не стартовало за срок очереди. Отброшенное воркером (REVOKED) — `failed`."""
    import time

    from celery.result import AsyncResult

    from sourcing.ai_parse_marks import started_at

    if not isinstance(label, dict) or not label.get("task"):
        return None
    result = AsyncResult(label["task"])
    if result.ready():
        if result.state == "REVOKED" or result.failed():
            return "failed"
        raw = result.result
        if isinstance(raw, dict) and (raw.get("error") or raw.get("status") in ("failed", "error")):
            return "failed"
        return "done"
    now = time.time()
    started = started_at(label["task"])
    if started is not None:
        return "lost" if now - started > _PARSE_RUN_LIMIT_SECONDS else "running"
    return "lost" if now - float(label.get("at") or 0) > _PARSE_QUEUE_LOST_SECONDS else "running"


def parse_request_file_last(deal_id: int, file_id: int, user) -> Optional[dict]:
    """Последний разбор этого файла этим сотрудником: `{"task", "import", "state"}`, и после завершения задания, пока
    не истёк срок метки. Нет разбора — `None`. Кэш недоступен — `CacheUnavailable` (503): «нет метки» означало бы
    второй платный разбор."""
    from django.core.cache import cache

    from core.cache import fail_closed

    with fail_closed():
        label = cache.get(_parse_request_file_key(deal_id, file_id, user))
    state = _label_state(label)
    if state is None:
        return None
    return {"task": label["task"], "import": label.get("import"), "state": state}


def parse_request_file_claim(deal_id: int, file_id: int, user) -> ParseClaim:
    """Атомарно (`cache.add`) занять метку разбора файла: повторное нажатие, пока задание идёт, не плодит второе.
    Метку закончившегося, упавшего или потерянного задания заменяет только один из конкурентов: замена идёт под
    короткой блокировкой (`cache.add`) и только если метка не изменилась с момента чтения.

    Всё под `fail_closed()`: при недоступном Redis `add` отвечал бы «занято нами» без метки, и каждое нажатие ставило
    бы новый платный разбор — вместо этого `CacheUnavailable` (503)."""
    from django.core.cache import cache

    from core.cache import fail_closed

    key = _parse_request_file_key(deal_id, file_id, user)
    with fail_closed():
        if cache.add(key, _PARSE_PENDING, timeout=_PARSE_PENDING_SECONDS):
            return ParseClaim()
        seen = cache.get(key)
        if seen == _PARSE_PENDING:
            return ParseClaim(busy=True)
        if _label_state(seen) == "running":
            return ParseClaim(running_task=seen["task"], running_import=seen.get("import"))
        lock = f"{key}:replace"
        if not cache.add(lock, 1, timeout=10):
            return ParseClaim(busy=True)
        try:
            if cache.get(key) != seen:  # метку успели сменить: не затираем чужую
                return ParseClaim(busy=True)
            cache.set(key, _PARSE_PENDING, timeout=_PARSE_PENDING_SECONDS)
            return ParseClaim()
        finally:
            cache.delete(lock)


def parse_request_file_remember(deal_id: int, file_id: int, user, task_id: str, import_id: Optional[str]) -> None:
    import time

    from django.core.cache import cache

    cache.set(
        _parse_request_file_key(deal_id, file_id, user),
        {"task": task_id, "import": import_id, "at": time.time()},
        timeout=_PARSE_RUNNING_SECONDS,
    )


def parse_request_file_forget(deal_id: int, file_id: int, user) -> None:
    from django.core.cache import cache

    cache.delete(_parse_request_file_key(deal_id, file_id, user))


def parse_proposal(text: str, *, content: Optional[bytes] = None, filename: str = "request.txt") -> dict:
    """ИИ-разбор текста или файла заявки (план 1.1) в строки — ПРЕДЛОЖЕНИЕ: ничего не записывается, строки добавляет
    человек (`add_lines`). Модель — через шлюз ИИ по алиасу (`ai.services.intake`)."""
    from ai.services.intake import extract_request_items

    try:
        if content is not None:
            rows = extract_request_items(content, filename)
        else:
            rows = extract_request_items(text.encode("utf-8"), "request.txt")
    except (RuntimeError, ValueError) as exc:
        logger.warning("AI calc parse failed: %s", exc)
        reason = str(exc)
        if reason.startswith("AI_IMPORT_DISABLED"):
            return {"error": "AI_DISABLED"}
        if reason.startswith("AI_IMPORT_WORD_UNAVAILABLE"):
            return {"error": "WORD_UNAVAILABLE"}
        return {"error": "AI_EXTRACT_FAILED"}
    from core.units import unit_resolver

    resolve_unit = unit_resolver()
    proposal = []
    for row in rows[:MAX_LINES_PER_CALL]:
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        try:
            quantity = as_qty(_quantity(row.get("quantity") or 1))
        except (ArithmeticError, ValueError):
            quantity = 1
        proposal.append(
            {
                "name": name[:500],
                "quantity": quantity,
                "unit": str(row.get("unit") or "")[:32],
                # СЦ-10: код справочника — из разбора (уже сверен) или узнанный по написанной единице; пусто — не узнан.
                "unit_code": str(row.get("unit_code") or "") or (resolve_unit(row.get("unit")) or ("", ""))[0],
                "article": str(row.get("mpn") or row.get("gost_drawing") or "")[:120],
                "note": str(row.get("note") or "")[:1000],
            }
        )
    return {
        "proposal": proposal,
        "recognized": len(rows),
        "truncated": len(rows) > MAX_LINES_PER_CALL,
    }

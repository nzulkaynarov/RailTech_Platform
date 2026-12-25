"""Операции склада (D2-2, SPEC-v3 §7.4 «Склад»): остатки, резервы, корректировки, отгрузки по проектам.

Правила (одно место, ORCHESTRATOR §3: код решает, не модель):

* Остаток ведётся по ячейкам (`StockBalance`) вместе с журналом движений (`StockMovement`) в одной транзакции. Остаток не
  уходит ниже нуля (`PositiveIntegerField`) и ниже суммы резервов (409 `BELOW_RESERVED`).
* **Свободный остаток** = остаток − остаток резервов действующих проектов. Заявка ушла в CLOSED_LOST — её резервы
  снимаются (`release_for_lost_deal`, хук в `transition_deal_stage`), отгрузка по ней — 409 `DEAL_LOST`; подсчёт для
  верности ещё и не считает резервы проигранных. Резерв строки расчёта один; повторное «Зарезервировать» меняет
  количество (не больше свободного остатка плюс уже удерживаемого этой строкой, 409 `NOT_ENOUGH_STOCK`).
* **Закрыта для склада** (`deal_closed_for_stock`, D26G-1) только проигранная заявка или выполненная (SPEC-v3 §2.3
  ст. 7: `CLOSED_WON` и исполнение закрыто целиком). `CLOSED_WON` ставится при подписании договора — до оплаты и
  поставки, поэтому выигранная заявка открыта для исполнения: резерв, приёмка под проект и отгрузка по ней идут.
* **Принятие КП** (SPEC-v3 §3.1 ш. 6): `reserve_for_quote` резервирует свободный остаток под строки-товары принятого КП
  (системное действие, идемпотентно: резерв строки один и не больше количества строки) и возвращает дефицит — по нему
  `supply.services.provision` заводит черновик заказа поставщику. Отклонение КП и отмена проекта снимают резервы
  заявки — `release_for_deal`.
* Резерв, отгрузка, корректировка и приёмка одного товара идут под блокировкой строки товара (`select_for_update` на
  `catalog.Product`, товары блокируются по возрастанию id): две вкладки не отдадут один остаток двум проектам.
* **Отгрузка** — по резервам одной заявки, по которой заведено исполнение (`Fulfillment`) или договор подписан и счёт
  выставлен: тогда исполнение заводит сама отгрузка (WAY-3); иначе 409 `FULFILLMENT_NOT_READY` с тем, кто подписывает. остаток и резерв уменьшаются, выдаётся внутренняя накладная ОТГ-ГГГГ-NNN. Когда весь товар
  последнего одобренного КП отгружен, исполнение сделки переводится в «Отгружено» существующим
  `crm.services.fulfillment.update_fulfillment_status` (накладная DN, события шины, карточки поставки клиента) — второго
  пути исполнения здесь нет. Частичная отгрузка карточки поставки клиента не меняет (хвост B-D22-1).

Ошибки — `StockError(code, status)`; вьюхи отдают `{"detail": code}`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone
from inventory.access import StockError, person_name, require_fulfillment, require_staff, require_supply
from inventory.models import (
    DocumentCounter,
    MovementKind,
    Reservation,
    ReservationStatus,
    Shipment,
    ShipmentLine,
    StockBalance,
    StockMovement,
    Warehouse,
)

from catalog.models import Product
from core.quantity import jsonable

from . import trace

logger = logging.getLogger(__name__)

MAX_CELL = 32
LOST_STAGE = "CLOSED_LOST"
WON_STAGE = "CLOSED_WON"


# ── справочные вещи ────────────────────────────────────────────────────────────────────────────────────────────────


def default_warehouse() -> Warehouse:
    """Основной склад; заводится при первом обращении (одна строка с `is_default`)."""
    warehouse = Warehouse.objects.filter(is_default=True).first()
    if warehouse is None:
        warehouse, _created = Warehouse.objects.get_or_create(
            code="MAIN", defaults={"name": "Основной склад", "is_default": True}
        )
    return warehouse


@transaction.atomic
def next_number(kind: str) -> tuple[str, int, int]:
    """(номер, год, NNN) из счётчика вида и года под блокировкой: без пропусков, откат транзакции возвращает номер.
    Вызывать внутри транзакции."""
    year = timezone.localdate().year
    DocumentCounter.objects.bulk_create([DocumentCounter(kind=kind, year=year)], ignore_conflicts=True)
    counter = DocumentCounter.objects.select_for_update().get(kind=kind, year=year)
    counter.last_value += 1
    counter.save(update_fields=["last_value"])
    from crm.services.numbering import own_format_number, type_label

    # Метка — вид `kind` схемы нумерации (SHP, PO; задача «Н»), не константа в коде.
    return own_format_number(type_label(kind), year, counter.last_value), year, counter.last_value


@transaction.atomic
def lock_products(product_ids: Iterable[int]) -> None:
    """Блокировка товаров по возрастанию id (один порядок у всех — нет взаимной блокировки). Только в транзакции."""
    ids = sorted({pid for pid in product_ids if pid})
    if ids:
        list(Product.objects.select_for_update().filter(pk__in=ids).order_by("pk").values_list("pk", flat=True))


def deal_closed_for_stock(deal) -> bool:
    """Заявка закрыта для резерва и приёмки под проект: проиграна (`CLOSED_LOST`) или выполнена — `CLOSED_WON` и
    проект выполнен (`project_is_done`: акты приняты в Кабинете или скан, счета оплачены; приёмка строк поставки не нужна).
    `CLOSED_WON` сам по себе — договор подписан, исполнение только начинается (SPEC-v3 §2.3)."""
    stage = deal.stage.code if deal.stage_id else ""
    if stage == LOST_STAGE:
        return True
    if stage == WON_STAGE:
        from crm.services.projects import project_is_done

        return project_is_done(deal)
    return False


def active_reservations():
    """Действующие резервы: не снятые, не отгруженные целиком, по заявкам, которые не проиграны."""
    return Reservation.objects.filter(status=ReservationStatus.ACTIVE).exclude(deal__stage__code=LOST_STAGE)


# ── доступность ────────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass
class Availability:
    on_hand: int = 0
    reserved: int = 0
    tracked: bool = False
    cells: list[tuple[str, int]] = field(default_factory=list)

    @property
    def free(self) -> int:
        return max(self.on_hand - self.reserved, 0)

    @property
    def main_cell(self) -> Optional[str]:
        """Ячейка с наибольшим остатком; без ячейки — None."""
        for cell, quantity in sorted(self.cells, key=lambda row: -row[1]):
            if quantity > 0 and cell:
                return cell
        return None


def availability(product_ids: Iterable[int]) -> dict[int, Availability]:
    """Остаток, резерв и ячейки по товарам одним проходом. `tracked` — по товару ведётся учёт движений (есть строка
    остатка, пусть нулевая); без него расчёт D2-1 берёт наличие из своего предложения (прежнее поведение)."""
    ids = [pid for pid in set(product_ids) if pid]
    found: dict[int, Availability] = {pid: Availability() for pid in ids}
    if not ids:
        return found
    for row in StockBalance.objects.filter(product_id__in=ids).values("product_id", "cell", "on_hand"):
        info = found[row["product_id"]]
        info.tracked = True
        info.on_hand += row["on_hand"]
        info.cells.append((row["cell"], row["on_hand"]))
    reserved = (
        active_reservations()
        .filter(product_id__in=ids)
        .values("product_id")
        .annotate(total=Sum(F("quantity") - F("shipped_quantity")))
    )
    for row in reserved:
        found[row["product_id"]].reserved = row["total"] or 0
    return found


def reserved_by_item(item_ids: Iterable[int]) -> dict[int, int]:
    """Сколько удерживается за строками расчёта (остаток резерва)."""
    ids = [i for i in set(item_ids) if i]
    if not ids:
        return {}
    rows = active_reservations().filter(quote_item_id__in=ids).values("quote_item_id", "quantity", "shipped_quantity")
    return {row["quote_item_id"]: row["quantity"] - row["shipped_quantity"] for row in rows}


# ── движения ───────────────────────────────────────────────────────────────────────────────────────────────────────


def _clean_cell(cell: Optional[str]) -> str:
    value = (cell or "").strip()
    if len(value) > MAX_CELL:
        raise StockError("CELL_TOO_LONG", 400)
    return value


@transaction.atomic
def add_stock(
    product_id: int,
    quantity: int,
    *,
    kind: str,
    user,
    cell: str = "",
    warehouse: Optional[Warehouse] = None,
    source_id: Optional[int] = None,
    note: str = "",
) -> StockBalance:
    """Приход (quantity > 0) или расход (< 0) в ячейке + запись журнала. Товар уже заблокирован вызывающим."""
    warehouse = warehouse or default_warehouse()
    cell = _clean_cell(cell)
    balance, _created = StockBalance.objects.select_for_update().get_or_create(
        product_id=product_id, warehouse=warehouse, cell=cell
    )
    if balance.on_hand + quantity < 0:
        raise StockError("NOT_ENOUGH_STOCK", 409, free=balance.on_hand)
    balance.on_hand += quantity
    balance.save(update_fields=["on_hand", "updated_at"])
    StockMovement.objects.create(
        product_id=product_id,
        warehouse=warehouse,
        cell=cell,
        quantity=quantity,
        kind=kind,
        source_id=source_id,
        note=note[:500],
        created_by=user if getattr(user, "pk", None) else None,
    )
    return balance


def _product_or_404(product_id: int, user=None) -> Product:
    from catalog.scope import scope_products

    product = scope_products(Product.objects.select_related("domain_type"), user).filter(pk=product_id).first()
    if product is None:
        raise StockError("PRODUCT_NOT_FOUND", 404)
    if product.is_service:
        raise StockError("SERVICE_NOT_STOCKED", 409)
    return product


@transaction.atomic
def adjust(user, product_id: int, quantity: int, *, cell: str = "", note: str = "") -> dict:
    """Корректировка остатка вручную: «Оприходовать» (плюс) или «Списать» (минус) в ячейке; начальные остатки, итоги
    инвентаризации. Ниже нуля и ниже суммы резервов остаток не уходит."""
    require_supply(user)
    if not quantity:
        raise StockError("QUANTITY_REQUIRED", 400)
    _product_or_404(product_id, user)
    lock_products([product_id])
    state = availability([product_id])[product_id]
    if quantity < 0 and state.on_hand + quantity < 0:
        raise StockError("NOT_ENOUGH_STOCK", 409, free=state.on_hand)
    if quantity < 0 and state.on_hand + quantity < state.reserved:
        raise StockError("BELOW_RESERVED", 409, reserved=state.reserved, on_hand=state.on_hand)
    add_stock(product_id, quantity, kind=MovementKind.ADJUSTMENT, user=user, cell=cell, note=note)
    return {"product_id": product_id}


# ── резервы ────────────────────────────────────────────────────────────────────────────────────────────────────────


def _item_for_reservation(deal_id: int, item_id: int):
    from sales.models import Quote, QuoteItem

    item = (
        QuoteItem.objects.billable()
        .select_related("product__domain_type", "quote__deal__stage")
        .filter(pk=item_id, quote__deal_id=deal_id)
        .first()
    )
    if item is None:
        raise StockError("LINE_NOT_FOUND", 404)
    latest = Quote.objects.filter(deal_id=deal_id).order_by("-version").values_list("pk", flat=True).first()
    if item.quote_id != latest:
        raise StockError("LINE_NOT_ACTUAL", 409)
    return item


@transaction.atomic
def reserve(user, deal_id: int, item_id: int, quantity: int) -> Reservation:
    """Зарезервировать товар под строку расчёта (или изменить уже удерживаемое количество)."""
    require_supply(user)
    item = _item_for_reservation(deal_id, item_id)
    if deal_closed_for_stock(item.quote.deal):
        raise StockError("DEAL_CLOSED", 409)
    if not item.product_id:
        raise StockError("PRODUCT_REQUIRED", 409)
    product = item.product
    if product.is_service:
        raise StockError("SERVICE_NOT_STOCKED", 409)
    if quantity <= 0 or quantity > item.quantity:
        raise StockError("QUANTITY_OUT_OF_RANGE", 400, max=item.quantity)
    lock_products([product.pk])
    current = Reservation.objects.select_for_update().filter(quote_item=item, status=ReservationStatus.ACTIVE).first()
    state = availability([product.pk])[product.pk]
    held = current.remaining if current else 0
    free_for_line = state.free + held
    if quantity > free_for_line:
        raise StockError("NOT_ENOUGH_STOCK", 409, free=free_for_line)
    if current is None:
        reservation = Reservation.objects.create(
            product=product,
            deal_id=deal_id,
            quote_item=item,
            quantity=quantity,
            created_by=user if getattr(user, "pk", None) else None,
        )
    else:
        if quantity < current.shipped_quantity:
            raise StockError("BELOW_SHIPPED", 409, shipped=current.shipped_quantity)
        current.quantity = quantity
        current.save(update_fields=["quantity"])
        reservation = current
    _log_deal(
        item.quote.deal,
        user,
        "Резерв на складе",
        f"{product.name}: {quantity}",
        "stock.reserved",
        {"product": product.name, "quantity": quantity},
    )
    return reservation


@transaction.atomic
def release(user, reservation_id: int) -> Reservation:
    """Снять резерв: ещё не отгруженное возвращается в свободный остаток; отгруженная часть остаётся фактом."""
    require_supply(user)
    reservation = (
        Reservation.objects.select_for_update().select_related("deal", "product").filter(pk=reservation_id).first()
    )
    if reservation is None:
        raise StockError("RESERVATION_NOT_FOUND", 404)
    if reservation.status != ReservationStatus.ACTIVE:
        raise StockError("RESERVATION_NOT_ACTIVE", 409)
    _close(reservation, user)
    _log_deal(
        reservation.deal,
        user,
        "Резерв снят",
        reservation.product.name,
        "stock.released",
        {"product": reservation.product.name},
    )
    return reservation


def _close(reservation: Reservation, user=None) -> None:
    """Снять активный резерв: неотгруженное возвращается в свободный остаток, отгруженная часть остаётся фактом."""
    reservation.released_at = timezone.now()
    if getattr(user, "pk", None):
        reservation.released_by = user
    if reservation.shipped_quantity:
        reservation.quantity = reservation.shipped_quantity
        reservation.status = ReservationStatus.FULFILLED
    else:
        reservation.status = ReservationStatus.RELEASED
    reservation.save(update_fields=["quantity", "status", "released_at", "released_by"])


@transaction.atomic
def release_for_deal(deal, *, reason: str = "", user=None) -> int:
    """Снять все резервы заявки (D26G-1): клиент отклонил КП, проект отменён или проигран. Единицы возвращаются в
    свободный остаток, отгруженная часть остаётся фактом; черновики заказов поставщику, заведённые только под эту заявку,
    отменяются (`supply.services.provision.cancel_drafts_for_deal`) — отправленные и подтверждённые не трогаются.
    Системное действие, прав не проверяет; повторный вызов ничего не меняет. Возвращает число снятых резервов.

    Точка входа для отклонения КП (`perform_quote_rejection`), отмены проекта и проигрыша (`transition_deal_stage`)."""
    from supply.services.provision import cancel_drafts_for_deal

    active = Reservation.objects.filter(deal=deal, status=ReservationStatus.ACTIVE)
    peek = list(active.values_list("product_id", flat=True))
    released = 0
    if peek:
        lock_products(peek)  # порядок «товар → резерв», как у reserve()
        for reservation in active.select_for_update():
            _close(reservation, user)
            released += 1
    cancelled = cancel_drafts_for_deal(deal, reason=reason)
    if released or cancelled:
        detail = f"резервов: {released}" + (f", черновиков заказа отменено: {cancelled}" if cancelled else "")
        _log_deal(
            deal,
            user,
            "Резервы сняты",
            f"{detail}" + (f" · {reason}" if reason else ""),
            "stock.released_for_deal",
            {"released": released, "cancelled_orders": cancelled, "reason": reason},
        )
    return released


def release_for_lost_deal(deal) -> int:
    """Заявка проиграна (CLOSED_LOST): её резервы снимаются, единицы возвращаются в свободный остаток — другая заявка не
    резервирует те же единицы, а отгрузка по проигранной невозможна. Вызывает `crm.services.deals.transition_deal_stage`
    внутри своей транзакции."""
    return release_for_deal(deal, reason="Заявка закрыта: отказ")


@transaction.atomic
def reserve_for_quote(quote, *, user=None) -> dict[int, int]:
    """КП принято (SPEC-v3 §3.1 ш. 6): свободный остаток резервируется под строки-товары КП с карточкой каталога; вернуть
    дефицит по строкам `{quote_item_id: недостающее количество}`. Системное действие, прав не проверяет.

    Идемпотентно: резерв строки один, растёт только до количества строки, повторный вызов ничего не добавляет. Резерв,
    взятый вручную до принятия, засчитывается. Товар без учёта на складе (нет строки остатка) — весь в дефиците."""
    from crm.services.calculation import zone_of

    deal = quote.deal
    if deal_closed_for_stock(deal):
        return {}
    items = [
        item
        for item in quote.items.billable().select_related("product__domain_type", "calc")
        if item.product_id and not item.product.is_service and zone_of(item) == "goods" and item.quantity > 0
    ]
    if not items:
        return {}
    lock_products(item.product_id for item in items)
    shortage: dict[int, int] = {}
    reserved_now: list[str] = []
    for item in items:
        current = (
            Reservation.objects.select_for_update().filter(quote_item=item, status=ReservationStatus.ACTIVE).first()
        )
        need = max(item.quantity - (current.quantity if current else 0), 0)
        free = availability([item.product_id])[item.product_id].free
        add = min(need, free)
        if add > 0:
            if current is None:
                current = Reservation.objects.create(
                    product_id=item.product_id,
                    deal=deal,
                    quote_item=item,
                    quantity=add,
                    created_by=user if getattr(user, "pk", None) else None,
                )
            else:
                current.quantity += add
                current.save(update_fields=["quantity"])
            reserved_now.append(f"{item.product.name}: {add}")
        missing = item.quantity - (current.quantity if current else 0)
        if missing > 0:
            shortage[item.pk] = missing
    if reserved_now:
        _log_deal(
            deal,
            user,
            "Резерв на складе по принятому КП",
            "; ".join(reserved_now),
            "stock.reserved_on_accept",
            {"lines": len(reserved_now)},
        )
    return shortage


@transaction.atomic
def sync_reservation(item) -> None:
    """Строку расчёта поменяли: резерв другого товара снимается, резерв больше нового количества урезается (отгруженное
    остаётся фактом). Вызывает `crm.services.calculation.update_line` внутри своей транзакции."""
    for reservation in Reservation.objects.select_for_update().filter(quote_item=item, status=ReservationStatus.ACTIVE):
        if reservation.product_id != item.product_id:
            _close(reservation)
        elif reservation.quantity > item.quantity:
            reservation.quantity = max(item.quantity, reservation.shipped_quantity, 1)
            if reservation.shipped_quantity >= reservation.quantity:
                reservation.status = ReservationStatus.FULFILLED
            reservation.save(update_fields=["quantity", "status"])


@transaction.atomic
def release_for_item(item) -> None:
    """Строка расчёта удаляется — её резерв снимается (вызывает `crm.services.calculation.delete_line`)."""
    for reservation in Reservation.objects.select_for_update().filter(quote_item=item, status=ReservationStatus.ACTIVE):
        _close(reservation)


# ── отгрузки ───────────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass
class ShipInput:
    reservation_id: int
    quantity: int
    #: Серийные или партии строки — для товаров класса S/L обязательны (ADR-0021), для N пусто.
    units: list = field(default_factory=list)


def _take_from_cells(product_id: int, quantity: int, user, shipment_id: int) -> list[tuple[Warehouse, str, int]]:
    """Списать `quantity` с ячеек товара (сначала самые полные); вернуть, откуда сколько взято."""
    taken: list[tuple[Warehouse, str, int]] = []
    left = quantity
    balances = (
        StockBalance.objects.select_for_update()
        .select_related("warehouse")
        .filter(product_id=product_id, on_hand__gt=0)
        .order_by("-on_hand", "id")
    )
    for balance in balances:
        if left <= 0:
            break
        part = min(balance.on_hand, left)
        add_stock(
            product_id,
            -part,
            kind=MovementKind.SHIPMENT,
            user=user,
            cell=balance.cell,
            warehouse=balance.warehouse,
            source_id=shipment_id,
        )
        taken.append((balance.warehouse, balance.cell, part))
        left -= part
    if left > 0:
        raise StockError("NOT_ENOUGH_STOCK", 409)
    return taken


def _shipped_amounts(lines, reservations) -> str:
    """«2,5 т, 4 шт.» — количество в единице строки расчёта (иначе — карточки), без выдуманных «шт.» (СЦ-10)."""
    from crm.templatetags.document_format import qty as format_qty

    shipped: dict[str, Any] = {}
    for line in lines:
        held = reservations[line.reservation_id]
        unit = (held.quote_item.unit if held.quote_item_id else "") or (
            held.product.uom.name if held.product.uom_id else ""
        )
        shipped[unit] = shipped.get(unit, 0) + line.quantity
    return ", ".join(format_qty(amount, unit) for unit, amount in shipped.items())


@transaction.atomic
def ship(
    user,
    deal_id: int,
    lines: list[ShipInput],
    *,
    tracking: str = "",
    carrier: str = "",
    note: str = "",
) -> Shipment:
    """Отгрузка со склада по резервам одной заявки. Остаток и резерв уменьшаются, выдаётся накладная ОТГ-ГГГГ-NNN."""
    from sales.models import Deal, Fulfillment

    require_fulfillment(user)
    if not lines:
        raise StockError("LINES_REQUIRED", 400)
    if len({line.reservation_id for line in lines}) != len(lines):
        raise StockError("DUPLICATE_LINE", 400)
    deal = Deal.objects.select_related("stage").filter(pk=deal_id).first()
    if deal is None:
        raise StockError("DEAL_NOT_FOUND", 404)
    if deal.stage_id and deal.stage.code == LOST_STAGE:
        raise StockError("DEAL_LOST", 409)
    if not Fulfillment.objects.filter(deal_id=deal_id).exists():
        # Выставленный счёт начинает поставку так же, как первая отметка доставки (DELIVERY-STEP); без него — нечего.
        from sales.services import delivery_progress

        if not delivery_progress.awaiting_first_mark(deal):
            raise StockError("FULFILLMENT_NOT_READY", 409, **delivery_progress.contract_refusal(deal))
        delivery_progress.start_fulfillment(deal)
    # Порядок блокировок как у reserve()/receive(): «товар → резерв». Сначала резервы читаются без блокировки — только
    # ради product_id; под блокировкой товаров они перечитываются (состояние могло измениться).
    wanted = [line.reservation_id for line in lines]
    peek = {r.pk: r for r in Reservation.objects.filter(pk__in=wanted)}
    for line in lines:
        reservation = peek.get(line.reservation_id)
        # Объектная проверка: резерв чужой заявки не отгружается через эту.
        if reservation is None or reservation.deal_id != deal_id:
            raise StockError("RESERVATION_NOT_FOUND", 404)
    lock_products([r.product_id for r in peek.values()])
    locked = Reservation.objects.select_for_update(of=("self",)).select_related(
        "product__category", "product__uom", "quote_item"
    )
    reservations = {r.pk: r for r in locked.filter(pk__in=wanted)}
    for line in lines:
        if line.reservation_id not in reservations:
            raise StockError("RESERVATION_NOT_FOUND", 404)
    number, year, seq = next_number("SHP")
    shipment = Shipment.objects.create(
        number=number,
        number_year=year,
        number_seq=seq,
        deal=deal,
        tracking=tracking.strip()[:128],
        carrier=carrier.strip()[:128],
        note=note.strip()[:500],
        shipped_by=user if getattr(user, "pk", None) else None,
    )
    for line in lines:
        reservation = Reservation.objects.select_for_update().get(pk=line.reservation_id)  # перечитано под блокировкой
        if reservation.status != ReservationStatus.ACTIVE:
            raise StockError("RESERVATION_NOT_ACTIVE", 409)
        if line.quantity <= 0 or line.quantity > reservation.remaining:
            raise StockError("QUANTITY_OUT_OF_RANGE", 400, max=reservation.remaining)
        # S/L: без серийных или партий строка не отгружается; только свободные единицы этого товара (ADR-0021).
        chosen = trace.validate_picks(reservations[line.reservation_id].product, line.quantity, line.units)
        created = [
            ShipmentLine.objects.create(
                shipment=shipment,
                reservation=reservation,
                product_id=reservation.product_id,
                quote_item_id=reservation.quote_item_id,
                quantity=part,
                warehouse=warehouse,
                cell=cell,
            )
            for warehouse, cell, part in _take_from_cells(reservation.product_id, line.quantity, user, shipment.pk)
        ]
        trace.allocate(created[0], chosen)
        reservation.shipped_quantity += line.quantity
        if reservation.shipped_quantity >= reservation.quantity:
            reservation.status = ReservationStatus.FULFILLED
        reservation.save(update_fields=["shipped_quantity", "status"])
    _log_deal(
        deal,
        user,
        "Отгрузка со склада",
        f"{number}: {_shipped_amounts(lines, reservations)}",
        "stock.shipped",
        {"number": number},
    )
    _complete_fulfillment_if_shipped(deal, shipment, user)
    # Частичная отгрузка статус исполнения не меняет, но отгруженные целиком строки поставки уже «Отгружено».
    from sales.services.delivery_lines import sync_delivery_lines

    sync_delivery_lines(Fulfillment.objects.filter(deal=deal).select_related("status"))
    return shipment


def _approved_goods(deal) -> tuple[list, dict]:
    """Товарные строки последнего одобренного КП и отгруженное по ним количество (`{quote_item_id: сумма}`)."""
    from sales.models import Quote

    from crm.constants import QuoteStatusCode
    from crm.services.calculation import zone_of

    quote = Quote.objects.filter(deal=deal, status__code=QuoteStatusCode.APPROVED).order_by("-version").first()
    if quote is None:
        return [], {}
    items = list(quote.items.billable().select_related("product__domain_type", "calc"))
    goods = [item for item in items if zone_of(item) == "goods"]
    if not goods:
        return [], {}
    shipped = {
        row["quote_item_id"]: row["total"]
        for row in ShipmentLine.objects.filter(quote_item__in=goods)
        .values("quote_item_id")
        .annotate(total=Sum("quantity"))
    }
    return goods, shipped


def has_goods_lines(deal) -> bool:
    """В одобренном КП есть товарные строки: со склада по сделке есть что отгружать."""
    return bool(_approved_goods(deal)[0])


def goods_fully_shipped(deal) -> bool:
    """Весь товар последнего одобренного КП отгружен со склада: каждой строке-товару хватает отгруженного количества.
    Строка товара без карточки каталога (на склад не заводится) отгрузку «полной» не делает."""
    goods, shipped = _approved_goods(deal)
    return bool(goods) and all(item.product_id and shipped.get(item.pk, 0) >= item.quantity for item in goods)


def catalog_goods_awaiting_shipment(deal) -> bool:
    """Есть товар с карточкой каталога, который ещё не ушёл со склада. Такой товар отмечается отгруженным только
    отгрузкой со склада; строки без карточки (на склад не заводятся) ручную отметку доставки не закрывают."""
    goods, shipped = _approved_goods(deal)
    return any(item.product_id and shipped.get(item.pk, 0) < item.quantity for item in goods)


def _complete_fulfillment_if_shipped(deal, shipment: Shipment, user) -> None:
    """Весь товар ушёл — исполнение сделки «Отгружено» тем же путём, что и ручная отметка (накладная DN, шина)."""
    from sales.models import Fulfillment

    from crm.constants import FulfillmentStatusCode
    from crm.services.fulfillment import update_fulfillment_status

    if not goods_fully_shipped(deal):
        return
    fulfillment = Fulfillment.objects.select_related("status").filter(deal=deal).first()
    if (
        fulfillment is None
        or (fulfillment.status.code if fulfillment.status_id else None) != FulfillmentStatusCode.PENDING
    ):
        return
    extra: dict[str, Any] = {}
    if shipment.tracking:
        extra["tracking_number"] = shipment.tracking
    if shipment.carrier:
        extra["carrier"] = shipment.carrier
    _obj, error = update_fulfillment_status(deal.pk, user, FulfillmentStatusCode.SHIPPED, **extra)
    if error:
        logger.warning("Исполнение сделки %s не переведено в «Отгружено» после %s: %s", deal.pk, shipment.number, error)


def _log_deal(deal, user, action: str, detail: str, event_code: str, params: dict) -> None:
    from sales.models import ActivityLog

    ActivityLog.objects.create(
        action=action,
        detail=detail,
        user=user if getattr(user, "pk", None) else None,
        level="INFO",
        entity_type="deal",
        entity_id=deal.pk,
        deal=deal,
        company_id=deal.company_id,
        event_code=event_code,
        event_params=jsonable(params),
    )


__all__ = [
    "Availability",
    "ShipInput",
    "StockError",
    "active_reservations",
    "add_stock",
    "adjust",
    "availability",
    "deal_closed_for_stock",
    "default_warehouse",
    "goods_fully_shipped",
    "lock_products",
    "next_number",
    "person_name",
    "release",
    "release_for_deal",
    "release_for_item",
    "release_for_lost_deal",
    "reserve_for_quote",
    "sync_reservation",
    "require_staff",
    "reserve",
    "reserved_by_item",
    "ship",
]

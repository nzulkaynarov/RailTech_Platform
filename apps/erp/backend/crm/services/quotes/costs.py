"""РАСЧ-3 (2): расходы «в цене» — доля расхода в полной себестоимости строк КП.

Расход `QuoteCharge` с `placement=in_price` не строка КП: он делится между строками и входит в их полную себестоимость
(`QuoteItem.allocated_cost`), цена считается от неё. Этап импорта делится между ввозимыми товарами, этап реализации — между
всеми строками с ценой; на партию — по стоимости, количеству или весу, на единицу — прибавляется к каждой единице.
Доли в сумме дают расход ровно: копейки считаются на 0,01, остаток уходит самой большой доле.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from core.currency import BASE_CURRENCY
from crm.models import QuoteItem

PENNY = Decimal("0.01")
UNIT_QUANTUM = Decimal("0.0001")
ZERO = Decimal("0")


@dataclass
class Allocation:
    """Итог деления: на единицу — всего и из них реализации (по pk строки); как поделён каждый расход (по pk расхода)."""

    unit: dict[int, Decimal] = field(default_factory=dict)
    selling_unit: dict[int, Decimal] = field(default_factory=dict)
    applied: dict[int, str] = field(default_factory=dict)


def charge_cost(charge) -> Decimal:
    """Наш реальный расход: `cost_amount`, если задан, иначе `amount`."""
    return Decimal(charge.cost_amount if charge.cost_amount is not None else charge.amount or 0)


def _is_service(item) -> bool:
    return bool(item.product and item.product.domain_type and item.product.domain_type.code == "SERVICES")


def _is_imported(item, quote_code: str) -> bool:
    """Ввозимый товар: валюта закупки не равна валюте КП или есть пошлина; услуга — никогда."""
    if _is_service(item):
        return False
    code = (item.frozen_currency.code if item.frozen_currency_id else BASE_CURRENCY).upper()
    return code != quote_code or (item.customs_duty or ZERO) > 0


def split_exactly(total: Decimal, bases: list[Decimal]) -> list[Decimal]:
    """Доли `total` по весам `bases`, каждая до 0,01; сумма — ровно `total` (остаток — самой большой доле)."""
    weight = sum(bases, ZERO)
    shares = [(total * b / weight).quantize(PENNY, rounding=ROUND_HALF_UP) for b in bases]
    shares[max(range(len(shares)), key=lambda i: shares[i])] += total.quantize(PENNY) - sum(shares, ZERO)
    return shares


def allocate_in_price_costs(quote, items, rate_map: dict) -> Allocation:
    """Доли расходов «в цене» по строкам; `items` уже с посчитанной себестоимостью (`landed_cost`, пошлина)."""
    result = Allocation()
    charges = [c for c in quote.charges.all() if c.placement == "in_price" and not c.is_deduction]
    code = (quote.quote_currency.code if quote.quote_currency_id else BASE_CURRENCY).upper()
    priced = [i for i in items if i.display_type == QuoteItem.DisplayType.ITEM and not i.is_optional and i.quantity > 0]
    unit = {i.pk: ZERO for i in priced}
    selling = {i.pk: ZERO for i in priced}
    # Сначала весь импорт, потом реализация: база реализации — себестоимость после импорта.
    for stage in ("import", "selling"):
        bases_cost = {i.pk: (i.landed_cost + unit[i.pk]) * i.quantity for i in priced}
        for charge in (c for c in charges if c.stage == stage):
            amount = charge_cost(charge)
            if charge.item_id:
                eligible = [i for i in priced if i.pk == charge.item_id]
            elif stage == "import":
                eligible = [i for i in priced if _is_imported(i, code)]
            else:
                eligible = priced
            if not eligible or amount <= 0:
                result.applied[charge.pk] = ""
                continue
            if charge.per == "unit":
                adds = {i.pk: amount for i in eligible}
                result.applied[charge.pk] = ""
            else:
                kind = charge.allocation
                if kind == "weight" and not all((i.unit_weight_kg or ZERO) > 0 for i in eligible):
                    kind = "value"
                if kind == "weight":
                    bases = [i.unit_weight_kg * i.quantity for i in eligible]
                elif kind == "quantity":
                    bases = [Decimal(i.quantity) for i in eligible]
                elif stage == "import":
                    bases = [
                        i.frozen_base_price * Decimal(str(rate_map.get(_code(i), 1))) * i.quantity for i in eligible
                    ]
                else:
                    bases = [bases_cost[i.pk] for i in eligible]
                if sum(bases, ZERO) <= 0:
                    kind, bases = "quantity", [Decimal(i.quantity) for i in eligible]
                result.applied[charge.pk] = kind
                shares = split_exactly(amount, bases)
                adds = {i.pk: share / i.quantity for i, share in zip(eligible, shares)}
            for pk, add in adds.items():
                unit[pk] += add
                if stage == "selling":
                    selling[pk] += add
    result.unit = {pk: v.quantize(UNIT_QUANTUM, rounding=ROUND_HALF_UP) for pk, v in unit.items()}
    result.selling_unit = {pk: v.quantize(UNIT_QUANTUM, rounding=ROUND_HALF_UP) for pk, v in selling.items()}
    return result


def _code(item) -> str:
    return (item.frozen_currency.code if item.frozen_currency_id else BASE_CURRENCY).upper()

"""КП financial engine: per-line price calculation, FX resolution, full-quote
recalculation and seller-side unit economics.

Split out of the monolithic ``crm/services/quotes.py`` (ARCH refactor) — behaviour
unchanged. Depends only on the leaf ``_shared`` helpers, so no circular import with
the lifecycle / bulk / access submodules.
"""

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import Optional

from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction

from core.currency import BASE_CURRENCY, line_amount
from crm.models import Quote, QuoteItem, QuoteItemHistory

from . import costs
from ._shared import _quote_owner_company_id

#: Предел сумм строки КП: поля `max_digits=14, decimal_places=2` вмещают значения меньше 10¹².
AMOUNT_LIMIT = Decimal(10) ** 12


def _fits(value) -> bool:
    return value is None or abs(value) < AMOUNT_LIMIT


def line_own_lead_time(item, quote) -> int:
    """Собственный срок строки КП, дни, без запасных путей (QUOTE-V2-CLIENT). Первое непустое выигрывает:

      1. срок, вписанный в строку расчёта руками (`calc.lead_manual`) — решение снабженца про эту строку;
      2. срок КП, вписанный в расчёте руками (`Quote.delivery_lead_time_days` > 0) — он важнее срока «по умолчанию»
         из карточки каталога или ответа поставщика: клиент не должен видеть «до 7 дн.» у строки при сроке КП 12;
      3. собственный срок строки (`item.lead_time_days`: каталог, склад, поставщик);
      4. 0 — своего срока нет.

    `delivery_lead_time_days == 0` — метка «срок уточняется» (`LEAD_PENDING_NOTE`), не срок: п. 2 её пропускает."""
    own = item.lead_time_days or 0
    calc = getattr(item, "calc", None)
    if own and calc is not None and calc.lead_manual:
        return own
    if quote.delivery_lead_time_days:
        return quote.delivery_lead_time_days
    return own


def quote_lead_pending(quote) -> bool:
    """У КП стоит пометка «срок уточняется» («Расчёт готов», D26G-8): срок КП 0 и `LEAD_PENDING_NOTE` — ОДИН признак для
    проекции, портала, шапки и договора. Строка без своего срока при такой пометке остаётся «уточняется» и срок КП не
    наследует: срока у КП нет."""
    from crm.services.calculation import LEAD_PENDING_NOTE

    return quote.delivery_lead_time_days == 0 and (quote.delivery_note or "") == LEAD_PENDING_NOTE


def quote_line_lead_time(item, quote, header=None) -> int:
    """Срок поставки строки КП, который видит клиент, — ОДНО правило для PDF, письма, публичной страницы и портала
    (Cabinet). Свой срок строки (`line_own_lead_time`); если его нет — срок всего КП (`effective_quote_lead_time`):
    строка без срока не остаётся пустой, когда срок есть у КП. Исключение — пометка «срок уточняется» у КП
    (`quote_lead_pending`): строка без своего срока остаётся без срока (0, признак `lead_pending` проекции), срок других
    строк она не наследует. `header` — уже посчитанный срок КП (чтобы не считать его на каждой строке)."""
    own = line_own_lead_time(item, quote)
    if own:
        return own
    if quote_lead_pending(quote):
        return 0
    return header if header is not None else effective_quote_lead_time(quote)


def effective_quote_lead_time(quote, items=None) -> int:
    """Срок КП в целом, дни: больший из срока КП, вписанного руками, и собственных сроков строк (`line_own_lead_time`) —
    КП готово целиком, когда готова самая медленная строка. Шапка и строки не расходятся: строка берёт этот срок,
    когда своего нет. `items` — уже загруженные строки (без запроса). 0 — срока нет нигде.

    Пометка «срок уточняется» (`quote_lead_pending`) и хотя бы одна строка без срока — срока у КП нет: 0, как раньше
    (в договоре «в сроки, согласованные Сторонами», в шапке «уточняется»), а не срок остальных строк.
    """
    rows = items if items is not None else quote.items.select_related("calc")  # `calc` — без запроса на каждую строку
    # Срок КП определяют только настоящие включённые строки: разделы и примечания срока не имеют, опциональная строка
    # предлагается отдельно от КП и срок не растягивает.
    terms = [
        line_own_lead_time(row, quote)
        for row in rows
        if row.display_type == QuoteItem.DisplayType.ITEM and not row.is_optional
    ]
    if quote_lead_pending(quote) and not all(terms):
        return 0
    return max([quote.delivery_lead_time_days or 0, *terms])


def resolve_effective_margin(item, quote_margin_percent=None) -> Decimal:
    """DT1 — единая точка истины «какая маржа реально применяется к позиции».

    Семантика Salesforce CPQ / Odoo:
      * ``item.margin_percent`` NOT NULL → явное позиционное переопределение, ПОБЕЖДАЕТ маржу КП
        (в том числе явный ``0`` — «продаём по себестоимости», это осмысленное значение);
      * ``item.margin_percent`` IS NULL → переопределения нет, наследуем маржу КП.

    ``quote_margin_percent`` — КП-уровневый процент, который передаёт вызывающий (recalculate_quote
    резолвит его один раз и отдаёт сюда, чтобы не было N+1). Если он НЕ передан (легаси-путь в
    памяти — ``QuoteItem.save`` без карты КП), маржа читается с связанного КП: обычно объект уже
    закеширован в FK-поле инстанса, так что лишнего запроса не возникает. Возвращается ВСЕГДА
    Decimal — вызывающий может делить на 100 без None-guard.
    """
    if item.margin_percent is not None:
        return item.margin_percent
    if quote_margin_percent is not None:
        return quote_margin_percent
    if item.quote_id:
        return item.quote.margin_percent or Decimal("0")
    # Позиция ещё не привязана к КП и КП-маржа не передана — наследовать нечего.
    return Decimal("0")


#: РАСЧ-3: запасные значения, когда у КП нет компании-продавца или её настроек (как в модели настроек).
DEFAULT_TARGET_MARGIN = Decimal("25")
DEFAULT_ROUNDING_STEP = Decimal("1000")
#: Маржа на цене не может быть 100 % и выше: цена = себестоимость / (1 − маржа).
MARGIN_MAX = Decimal("95")


@dataclass(frozen=True)
class PricePolicy:
    """Правила цены «от маржи» компании-продавца: целевая маржа (на цене, %) и шаг округления вверх (сум; 0 — нет)."""

    target_margin: Decimal = DEFAULT_TARGET_MARGIN
    rounding_step: Decimal = DEFAULT_ROUNDING_STEP
    quantum: Decimal = Decimal("1")  # наименьшая доля валюты КП: 1 сум или 0,01


def resolve_price_policy(quote) -> PricePolicy:
    """Целевая маржа и шаг округления из настроек «Продажи» компании КП; одна выборка на пересчёт."""
    from accounts.models import CompanySettings

    company_id = _quote_owner_company_id(quote)
    row = CompanySettings.objects.filter(company_id=company_id).first() if company_id else None
    code = (quote.quote_currency.code if quote.quote_currency_id else BASE_CURRENCY).upper()
    if code != BASE_CURRENCY:
        # Шаг округления задан в сумах: в другой валюте КП цена округляется вверх только до копейки.
        return PricePolicy(
            target_margin=Decimal(row.target_margin_percent) if row else DEFAULT_TARGET_MARGIN,
            rounding_step=Decimal("0"),
            quantum=Decimal("0.01"),
        )
    if row is None:
        return PricePolicy()
    return PricePolicy(target_margin=Decimal(row.target_margin_percent), rounding_step=Decimal(row.price_rounding_step))


def margin_price(cost, margin, discount_percent, step, quantum) -> Decimal:
    """Цена клиенту за единицу «от маржи» (РАСЧ-3): себестоимость / (1 − маржа), скидка строки, округление вверх.

    `quantum` — наименьшая доля валюты КП (1 сум или 0,01); в сумах цена округляется вверх до `step` (0 — только до
    `quantum`). Округление всегда вверх, поэтому маржа после него не ниже заданной. Нет себестоимости — цены нет (0)."""
    cost = Decimal(cost or 0)
    if cost <= 0:
        return Decimal("0")
    margin = min(max(Decimal(margin), Decimal("0")), MARGIN_MAX)
    raw = (
        cost
        / (Decimal("1") - margin / Decimal("100"))
        * (Decimal("1") - Decimal(discount_percent or 0) / Decimal("100"))
    )
    unit = Decimal(step) if step and Decimal(step) > quantum else quantum
    return ((raw / unit).to_integral_value(rounding=ROUND_CEILING) * unit).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def line_calc(item):
    """Строка расчёта позиции (`CalcLine`) или None; без запроса, если её подгрузили `select_related("calc")`."""
    try:
        return item.calc
    except ObjectDoesNotExist:
        return None


def margin_priced(item) -> bool:
    """Цена строки считается от маржи: строка расчёта «от маржи» и цену не вводили руками."""
    from sales.models.calc_lines import CalcPriceBasis

    calc = line_calc(item)
    return calc is not None and calc.price_basis == CalcPriceBasis.MARGIN and item.client_price_fixed is None


def line_target_margin(item, policy: PricePolicy) -> Decimal:
    """Маржа строки «от маржи»: своя у строки или целевая компании."""
    calc = line_calc(item)
    if calc is not None and calc.margin_percent is not None:
        return Decimal(calc.margin_percent)
    return policy.target_margin


class QuoteCalculationService:
    """
    Centralized engine for financial calculations.
    Ensures consistency between QuoteItems and Quote totals.
    """

    @staticmethod
    def calculate_item_prices(
        item: QuoteItem, commit=True, basis=..., margin_percent=None, rate=None, policy: PricePolicy | None = None
    ):
        """
        Calculates Landed Cost and Final Price for a single item.
        Formula:
          1. landed_cost (UZS) = (base + customs duty) × FX-rate   — F3.8 + multi-currency
          2. final_price = full_cost * (1 + margin%) * (1 − discount%), full_cost = landed_cost + allocated_cost
             (РАСЧ-3 (2): расходы «в цене» делит `costs.allocate_in_price_costs` в `recalculate_quote`)

        Multi-currency: the per-line base price (frozen_base_price) is denominated in the
        line's cost currency (item.frozen_currency, e.g. USD/EUR/RUB). `rate` is that
        currency's UZS rate (resolved ONCE in recalculate_quote — no N+1 lookup here). The
        customs_duty is treated as entered in the SAME line currency and converted together
        (design choice — keeps the per-line cost in one currency; UZS lines use rate=1). All
        downstream amounts (margin, subtotal, charges, VAT, totals) are therefore in UZS =
        quote_currency. When `rate` is None, no conversion is applied (rate 1) — preserves
        the legacy in-memory call path (e.g. unit tests, QuoteItem.save without a quote map).

        `basis` is accepted for call-site compatibility but no longer gates per-line columns:
        freight/insurance/etc. are document-level charges (на всю партию), not per-line. The
        Incoterm basis instead drives which document charges auto-apply (the per-basis global
        ChargeTemplate seed → apply_charge_template_to_quote).
        """
        # SECTION/NOTE are presentation rows (group header / free-text), not priced lines — they
        # carry no cost inputs and never contribute to any total. Zero their price fields and skip
        # the whole pipeline so a stray frozen_base_price on such a row can never leak into a sum.
        if item.display_type != QuoteItem.DisplayType.ITEM:
            item.logistics_cost = Decimal("0")
            item.customs_duty = Decimal("0")
            item.landed_cost = Decimal("0")
            item.allocated_cost = item.allocated_selling_cost = Decimal("0")
            item.final_price_excl_vat = Decimal("0")
            if commit:
                item.save(update_fields=["landed_cost", "final_price_excl_vat", "logistics_cost", "customs_duty"])
            return item

        is_service = item.product and item.product.domain_type and item.product.domain_type.code == "SERVICES"

        # F3.8 (owner directive): the per-line cost is ONLY себестоимость (base) + customs
        # duty (inherently per-line — the rate is set by the line's ТНВЭД/HS code). Freight,
        # insurance, packing and every other shipment cost are document-level charges entered
        # ONCE for the whole batch (см. QuoteCharge / per-basis ChargeTemplate), NOT per line.
        # The table is therefore unified across Incoterms; the chosen basis drives which
        # document charges appear, not which per-line columns show. logistics_cost stays 0.
        item.logistics_cost = Decimal("0")
        if is_service:
            item.customs_duty = Decimal("0")
        # Convert (base + customs), both in the line currency, into UZS via the resolved rate.
        fx_rate = Decimal("1") if rate is None else Decimal(str(rate))
        item.landed_cost = ((item.frozen_base_price + item.customs_duty) * fx_rate).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

        # себестоимость → +наценка → −скидка позиции. DT1: позиционная наценка (NOT NULL) бьёт
        # КП-уровневую, NULL — наследует переданную `margin_percent` (маржу КП). Резолвер общий
        # с аудит-историей, поэтому в историю пишется РЕАЛЬНО применённый процент, а не игнор.
        if item.client_price_fixed is not None:
            # D26G-5: цену клиенту ввёл человек — она источник истины и не пересчитывается от наценки (иначе
            # 500 000 через наценку с точностью 0,01 % возвращалось как 500 004 и расходилось в КП, договоре и счёте).
            item.final_price_excl_vat = Decimal(item.client_price_fixed).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        elif margin_priced(item):
            # РАСЧ-3: цена от маржи пересчитывается сама, пока КП не отправлено (одна точка для любого входа: закупка,
            # курс, цена партнёра, маржа, скидка). С согласования и отправки цена остаётся той, что ушла дальше.
            from sales.services.quote_fx import rates_are_live

            if rates_are_live(item.quote):
                policy = policy or resolve_price_policy(item.quote)
                item.final_price_excl_vat = margin_price(
                    item.full_cost,
                    line_target_margin(item, policy),
                    item.discount_percent,
                    policy.rounding_step,
                    policy.quantum,
                )
        else:
            effective_margin = resolve_effective_margin(item, margin_percent)
            margin_mult = Decimal("1") + (effective_margin / Decimal("100"))
            discount_mult = Decimal("1") - (item.discount_percent / Decimal("100"))
            item.final_price_excl_vat = (item.full_cost * margin_mult * discount_mult).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )

        if commit:
            item.save(update_fields=["landed_cost", "final_price_excl_vat", "logistics_cost", "customs_duty"])

        return item

    @staticmethod
    def _resolve_fx_rate_map(quote, items) -> dict:
        """{код: курс к UZS} для всех валют себестоимости строк — один раз на пересчёт (без N+1).

        Правило «курс на дату КП» (M1-ERP-08) — в `sales.services.quote_fx.resolve_quote_rate_map`:
        договорной курс (`fx_manual`) побеждает; живой черновик берёт курс на сегодня и пересобирает
        снимок; зафиксированное КП (на согласовании и дальше) — только снимок. UZS и «курса нет» — 1
        (заглушка; «курса нет» не попадает в снимок, `fx_missing` блокирует согласование и отправку).
        Меняет `fx_snapshot` / `fx_snapshot_meta` / `fx_fixed_at` в памяти, сохраняет вызывающий.
        """
        from sales.services.quote_fx import line_currency_codes, resolve_quote_rate_map

        return resolve_quote_rate_map(quote, line_currency_codes(items))

    @classmethod
    def reprice_live_margin_quotes(cls, currency_code: str | None = None, company_id: int | None = None) -> int:
        """Пересчитать живые черновики КП со строками «от маржи»: с закупкой в этой валюте (курс обновился) или
        продавца-компании (поменялась целевая маржа или шаг округления).

        Отправленные и зафиксированные КП не трогаются; ручные цены не пересчитываются. Возвращает число КП."""
        from sales.models.calc_lines import CalcPriceBasis

        from crm.constants import QuoteStatusCode

        found = Quote.objects.filter(
            frozen_at__isnull=True,
            status__code=QuoteStatusCode.DRAFT,
            items__calc__price_basis=CalcPriceBasis.MARGIN,
            items__client_price_fixed__isnull=True,
        )
        if currency_code:
            found = found.filter(items__frozen_currency__code__iexact=currency_code)
        if company_id:
            found = found.filter(seller_company_id=company_id)
        ids = list(found.distinct().values_list("pk", flat=True))
        for quote_id in ids:
            cls.recalculate_quote(quote_id)
        return len(ids)

    @classmethod
    @transaction.atomic
    def recalculate_quote(cls, quote_id: int):
        """
        Full recalculation of a Quote and all its items.
        Prevents N+1 updates by using aggregation.
        """
        # of=("self",): lock only the quote row — select_related pulls the NULLABLE
        # delivery_basis via an outer join, and Postgres can't FOR UPDATE that side.
        quote = (
            Quote.objects.select_for_update(of=("self",)).select_related("delivery_basis", "status").get(pk=quote_id)
        )
        items = list(quote.items.select_related("product__domain_type", "frozen_currency", "calc").all())
        policy = resolve_price_policy(quote)

        # 0. Resolve the FX rate map ONCE for all distinct line cost currencies and freeze
        #    newly-resolved rates into quote.fx_snapshot (persisted in step 4 below).
        rate_map = cls._resolve_fx_rate_map(quote, items)

        # 1. Recalculate each item price (without saving each time to DB yet). Pass the basis
        #    and per-currency rate once so the Incoterm flag-gating + FX conversion run
        #    without an N+1 on item.quote / rate lookup (M1/M2).
        overflow: list[int] = []

        def price_line(item):
            line_code = (item.frozen_currency.code if item.frozen_currency_id else BASE_CURRENCY).upper()
            before = (item.landed_cost, item.final_price_excl_vat, item.logistics_cost, item.customs_duty)
            cls.calculate_item_prices(
                item,
                commit=False,
                basis=quote.delivery_basis,
                margin_percent=quote.margin_percent,
                rate=rate_map.get(line_code, Decimal("1")),
                policy=policy,
            )
            if not (_fits(item.landed_cost) and _fits(item.full_cost) and _fits(item.final_price_excl_vat)):
                # Сумма строки после пересчёта по курсу не влезает в поле (≥ 10¹²): строку не пишем — иначе падает
                # пересчёт всего КП и с ним любая правка, даже исправление валюты (прод, ЗВ-2026-002). Кто
                # отправляет КП дальше, видит строку в `amount_overflow_ids` и отказывает понятно.
                item.landed_cost, item.final_price_excl_vat, item.logistics_cost, item.customs_duty = before
                if item.pk not in overflow:
                    overflow.append(item.pk)

        for item in items:
            price_line(item)

        # 1a. РАСЧ-3 (2): расходы «в цене» делятся по строкам от уже посчитанной себестоимости; у изменившихся строк
        #     цена пересчитывается от полной себестоимости (та же точка, тот же заслон по отправке).
        in_price = costs.allocate_in_price_costs(quote, items, rate_map)
        for item in items:
            allocated = in_price.unit.get(item.pk, Decimal("0"))
            selling = in_price.selling_unit.get(item.pk, Decimal("0"))
            if (allocated, selling) != (item.allocated_cost, item.allocated_selling_cost):
                item.allocated_cost, item.allocated_selling_cost = allocated, selling
                price_line(item)
        for charge in quote.charges.all():
            applied = in_price.applied.get(charge.pk, "")
            if applied != charge.allocation_applied:
                charge.allocation_applied = applied
                charge.save(update_fields=["allocation_applied"], skip_recalculate=True)

        # 1b. Effective КП lead time = override or max(line lead times). Computed here off
        #     the already-fetched items (no extra query); the override on the КП is NEVER
        #     overwritten — the derived value is presentation, exposed via the serializer /
        #     Quote.effective_delivery_lead_time_days. (Helper centralises the rule — Rule 8.)
        quote.effective_lead_time_cached = effective_quote_lead_time(quote, items)

        # 2. Bulk update items to minimize DB hits
        QuoteItem.objects.bulk_update(
            items,
            [
                "landed_cost",
                "final_price_excl_vat",
                "logistics_cost",
                "customs_duty",
                "allocated_cost",
                "allocated_selling_cost",
            ],
        )

        # 2b. Record audit trail snapshots for changed items.
        #     DT1: пишем ЭФФЕКТИВНУЮ маржу — тот процент, который движок реально применил к
        #     строке (позиционное переопределение либо унаследованная маржа КП). Раньше сюда
        #     попадал сырой item.margin_percent, который расчёт игнорировал: аудит-след
        #     противоречил цене. История — NOT NULL, резолвер всегда отдаёт Decimal.
        history_records = [
            QuoteItemHistory(
                quote_item=item,
                frozen_base_price=item.frozen_base_price,
                logistics_cost=item.logistics_cost,
                customs_duty=item.customs_duty,
                margin_percent=resolve_effective_margin(item, quote.margin_percent),
                discount_percent=item.discount_percent,
                landed_cost=item.landed_cost,
                final_price_excl_vat=item.final_price_excl_vat,
                quantity=item.quantity,
                change_reason="recalculation",
            )
            for item in items
        ]
        if history_records:
            QuoteItemHistory.objects.bulk_create(history_records)

        # 3. Aggregation for Quote totals (use QuerySet, not list).
        # UBL 2.1: LineExtensionAmount (Σ позиций) + document-level AllowanceCharge
        # (Σ статей расхода со знаком) = TaxExclusiveAmount → +НДС → TaxInclusiveAmount.
        # ONLY real priced lines feed the subtotal: display_type=ITEM AND NOT optional. SECTION/
        # NOTE are presentation rows; optional ITEMs are shown with a price but quoted OUTSIDE the
        # totals (доп. предложение). Same filter drives economics/margin below — optional never
        # distorts the seller's margin governance.
        # Σ строк, каждая округлена до копейки (core.currency.line_amount) — как строки счёта и акта.
        subtotal = sum(
            (line_amount(it.final_price_excl_vat, it.quantity) for it in quote.items.billable()), Decimal("0")
        )

        # Ставка НДС берётся из КП (заморожена из БД), не хардкодится в коде.
        vat_rate = quote.vat_rate / Decimal("100")

        penny = Decimal("0.01")
        quote.subtotal_excl_vat = subtotal.quantize(penny, rounding=ROUND_HALF_UP)

        # CASCADE (sequential pricing, SAP-style): statьи расхода применяются СВЕРХУ ВНИЗ по
        # sort_order. Каждая % статья считается от РАСТУЩЕГО итога (позиции + подписанные статьи
        # выше неё) — так «комиссия 10%» берётся от всего итога над ней, «скидка выше комиссии»
        # уменьшает базу комиссии и т.д. Порядок несущий; менеджер двигает строки. % уже считаем
        # от квантованной базы (no sub-копеечный дрейф). KP-03: пошаговый max(running, 0) держит
        # tax_exclusive ≥ 0 И не даёт нижестоящему % считаться от отрицательной базы.
        running = quote.subtotal_excl_vat
        for charge in quote.charges.filter(placement="line"):  # Meta.ordering = [sort_order, id]
            base_before = running
            signed = charge.resolve_signed(base_before).quantize(penny, rounding=ROUND_HALF_UP)
            running = max(running + signed, Decimal("0"))
            # Transparency snapshot for the UI / UBL (BaseAmount / Amount).
            charge.resolved_base = base_before
            charge.resolved_amount = signed
            # skip_recalculate: we ARE inside recalc — saving a charge must not re-trigger it.
            charge.save(update_fields=["resolved_base", "resolved_amount"], skip_recalculate=True)
        quote.charges_total = (running - quote.subtotal_excl_vat).quantize(penny, rounding=ROUND_HALF_UP)
        tax_exclusive = running.quantize(penny, rounding=ROUND_HALF_UP)
        quote.vat_amount = (tax_exclusive * vat_rate).quantize(penny, rounding=ROUND_HALF_UP)
        quote.total_incl_vat = tax_exclusive + quote.vat_amount

        update_fields = [
            "subtotal_excl_vat",
            "charges_total",
            "vat_amount",
            "total_incl_vat",
            # Курс на дату КП (M1-ERP-08): снимок курсов, их даты и источники, момент фиксации.
            "fx_snapshot",
            "fx_snapshot_meta",
            "fx_fixed_at",
            "updated_at",
        ]
        # PDF freshness (invalidate-on-write, Odoo model): the rendered file is a CACHE of this
        # КП's content. Every content write funnels through this recalc (item save/delete via the
        # model+signal, bulk paths, charges, КП settings), so clearing the stale file HERE is the
        # single choke point — the download endpoint lazily re-renders on next request (ARCH-03).
        # A FROZEN КП is the immutable snapshot the client received (PandaDoc/DocuSign model):
        # its file is never invalidated. The old file is left to storage (same pattern as the
        # explicit regenerate action) — no deletion inside the transaction.
        if quote.frozen_at is None and quote.pdf_file:
            quote.pdf_file = None
            update_fields.append("pdf_file")
        quote.save(update_fields=update_fields)
        quote.amount_overflow_ids = overflow
        return quote


def deal_margin_exact(operating_profit: Decimal, revenue: Decimal) -> Decimal:
    """РАСЧ-3 (3): маржа сделки после всех расходов, % без округления = операционная прибыль / выручка без НДС
    (строки + статьи). Нулевая выручка → 0. Единственная формула: порог КП и итоги листа расчёта сравнивают её."""
    if revenue <= 0:
        return Decimal("0")
    return operating_profit / revenue * Decimal("100")


def deal_margin_display(exact: Decimal, floor: Optional[Decimal]) -> Decimal:
    """Маржа сделки для показа: один знак; но значение ниже порога, которое при округлении сравнялось бы с порогом
    (14,96 → 15,0), показывается с двумя знаками вниз (14,96) — «ниже порога» никогда не выглядит равным порогу."""
    shown = exact.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    if floor is not None and exact < floor <= shown:
        return exact.quantize(Decimal("0.01"), rounding=ROUND_FLOOR)
    return shown


def compute_quote_deal_margin(quote) -> Optional[Decimal]:
    """Точная маржа сделки КП (для сравнения с порогом); None — выручки нет, сравнивать нечего."""
    return _compute_economics(quote)[1]


def compute_quote_economics(quote) -> dict:
    return _compute_economics(quote)[0]


def _compute_economics(quote) -> tuple:
    """Seller-side unit economics for the КП (панель «Экономика сделки»).

    Uses the SAME stored values the engine produced (no re-derivation of price): per-line
    landed_cost × qty for COGS; the КП's subtotal/charges/totals as-is. Margin is reported as
    GROSS MARGIN ON PRICE (profit/price) — the governance metric — plus markup-on-cost for
    reference. operating_profit subtracts the seller's REAL cost of charges (QuoteCharge.
    cost_amount, default = billed), so a КП billed below its true cost shows the loss.
    `below_cost` is the hard-stop flag; `below_floor` drives the warn+approval path and is checked on
    the DEAL margin after all costs (РАСЧ-3 (3)): operating_profit / (subtotal + charges), unrounded.
    `deal_margin_percent` is shown to 0.1 (two decimals when 0.1-rounding would equal the floor), so a value below the floor never displays as the floor.
    Returns (dict of Decimals — the serializer/JSON layer stringifies, exact deal margin)."""
    # Economics mirror the subtotal filter: only the priced, non-optional ITEM lines count toward
    # COGS / margin / the FX-missing guard. SECTION/NOTE carry no cost; an optional line is quoted
    # outside the totals, so its (real) cost must not drag the seller's margin governance.
    items = list(quote.items.select_related("frozen_currency").billable())
    # РАСЧ-3 (2): себестоимость товаров — полная (закупка с пошлиной + расходы «в цене» импорта); расходы «в цене»
    # реализации идут в расходы реализации, каждый расход учтён один раз.
    penny = Decimal("0.01")
    total_landed_cost = sum(
        ((it.full_cost - it.allocated_selling_cost) * it.quantity for it in items), Decimal("0")
    ).quantize(penny, rounding=ROUND_HALF_UP)
    in_price_selling_cost = sum((it.allocated_selling_cost * it.quantity for it in items), Decimal("0")).quantize(
        penny, rounding=ROUND_HALF_UP
    )
    subtotal = quote.subtotal_excl_vat or Decimal("0")
    charges_total = quote.charges_total or Decimal("0")
    tax_exclusive = subtotal + charges_total

    # FX guard (KP-01, M1-ERP-08): валюты строк без курса — ни договорного, ни в снимке, ни в
    # справочнике на дату КП (не старше FX_RATE_MAX_AGE_DAYS). Такая строка посчитана по заглушке 1 →
    # себестоимость занижена; список блокирует согласование, PDF и отправку (FX_RATE_MISSING).
    from sales.services.quote_fx import line_currency_codes, missing_quote_currencies

    fx_missing = missing_quote_currencies(quote, line_currency_codes(items))

    gross_profit = subtotal - total_landed_cost
    gross_margin_pct = (gross_profit / subtotal * Decimal("100")) if subtotal > 0 else Decimal("0")
    markup_pct = (gross_profit / total_landed_cost * Decimal("100")) if total_landed_cost > 0 else Decimal("0")

    # Seller's REAL cost of the charges: explicit cost_amount when set, else the cascade-billed
    # amount (resolved_amount) as pass-through (billed = cost → nets to zero in operating profit).
    # Deductions (discounts) are a revenue reduction, not a cost → skipped.
    charge_cost_total = Decimal("0")
    for charge in quote.charges.filter(placement="line"):
        if charge.is_deduction:
            continue
        if charge.cost_amount is not None:
            charge_cost_total += charge.cost_amount
        elif charge.resolved_amount is not None:
            charge_cost_total += charge.resolved_amount
    charge_cost_total = charge_cost_total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    selling_expenses = charge_cost_total + in_price_selling_cost
    operating_profit = tax_exclusive - total_landed_cost - selling_expenses
    deal_margin_exact_pct = deal_margin_exact(operating_profit, tax_exclusive)

    # Seller company's margin governance thresholds (gross-margin-on-price). Fall back to the
    # model defaults when the КП has no resolvable owner / settings yet.
    from accounts.models import CompanySettings

    company_id = _quote_owner_company_id(quote)
    settings_row = CompanySettings.objects.filter(company_id=company_id).first() if company_id else None
    min_margin = settings_row.min_margin_percent if settings_row else Decimal("15")
    target_margin = settings_row.target_margin_percent if settings_row else Decimal("25")

    economics = {
        "total_landed_cost": total_landed_cost,
        "gross_profit": gross_profit.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        "gross_margin_percent": gross_margin_pct.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP),
        "markup_percent": markup_pct.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP),
        "charge_cost_total": charge_cost_total,
        "in_price_selling_cost": in_price_selling_cost,
        "selling_expenses": selling_expenses.quantize(penny, rounding=ROUND_HALF_UP),
        "operating_profit": operating_profit.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        # KP-02: a real loss is operating_profit < 0 — i.e. the buyer's tax-exclusive price does
        # not cover landed cost PLUS the seller's real cost of the charges. The old lines-only
        # test (tax_exclusive < total_landed_cost) was masked by any buyer-billed +charge (the
        # charge revenue inflated tax_exclusive) → a loss-making КП slipped past the G1 gate.
        "below_cost": tax_exclusive < (total_landed_cost + selling_expenses),
        "deal_margin_percent": deal_margin_display(deal_margin_exact_pct, min_margin),
        "below_floor": tax_exclusive > 0 and deal_margin_exact_pct < min_margin,
        "min_margin_percent": min_margin,
        "target_margin_percent": target_margin,
        "fx_missing": fx_missing,
    }
    return economics, (deal_margin_exact_pct if tax_exclusive > 0 else None)

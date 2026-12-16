"""Duplicate a КП (Odoo Sales «Duplicate» pattern) — deep-copy a quote into a new DRAFT version.

Product benchmark: Odoo's «Duplicate» on a quotation clones every order line + terms into a fresh
draft the salesperson then tweaks; the post-send «create v2» here used to mint an EMPTY draft, so a
seller re-keyed the whole КП. This service does the deep copy: a NEW ``Quote`` on the SAME deal,
status DRAFT, ``version = max(version)+1``, cloning all line items (ITEM/SECTION/NOTE, optional
flag, position, per-line margin NULL/0 semantics), all document charges, and the КП settings.

Deliberately NOT copied (see ``_EXCLUDED`` rationale in the code): the public link token/state,
view/freeze/approve artefacts, the rendered PDF, the human КП number (all minted later on send),
and — critically — ``fx_snapshot``: the copy must re-freeze CURRENT rates on its first recalc, so
inheriting a stale snapshot would silently price the new КП at an old rate. The contract rate
(``fx_manual`` + its meta) is NOT inherited by a plain «Duplicate», but IS carried by the revise path
(``carry_calc=True``): changing it goes through a return to draft and re-approval (M1-ERP-08).
"""

import logging

from django.db import transaction
from django.db.models import Max

from crm.constants import QuoteStatusCode
from crm.models import Quote, QuoteCharge, QuoteItem, QuoteStatus

from ._shared import _log_quote
from .pricing import QuoteCalculationService

logger = logging.getLogger(__name__)

# КП-level settings carried over verbatim (task list + ``notes``, the offer body text a
# «same as last one» duplicate must keep). Everything else on the new Quote is either
# regenerated (version / status / prepared_by), minted on send, a buyer-decision artefact,
# or a re-frozen snapshot — see the create() call below.
_COPIED_QUOTE_FIELDS = (
    "quote_currency_id",
    "cost_currency_default_id",
    "vat_rate",
    "tax_country_id",
    "margin_percent",
    "delivery_basis_id",
    "delivery_lead_time_days",
    "delivery_note",
    "valid_until",
    "payment_terms",
    "notes",
)

#: Договорный курс переходит в новую версию только по пути «исправить» (`carry_calc`): M1-ERP-08 — смена договорного
#: курса идёт через возврат в черновик и новое согласование, а не молча при замене версии. Курс ЦБ перечитывается.
_CARRIED_FX_FIELDS = ("fx_manual", "fx_manual_meta")

# Content fields cloned onto each new QuoteItem. `margin_percent` is copied BY VALUE, so the DT1
# semantics survive intact: NULL («inherit the КП margin») stays NULL, an explicit 0 («sell at
# cost») stays 0. The computed columns (landed_cost / final_price_excl_vat) and the optimistic-lock
# `version` are intentionally omitted — recalculate_quote rebuilds them from scratch.
_COPIED_ITEM_FIELDS = (
    "display_type",
    "is_optional",
    "position",
    "product_id",
    "offer_id",
    "imported_raw_name",
    "name_canonical",
    "quantity",
    "unit",
    "unit_code",
    "mpn",
    "gost_drawing",
    "hs_code",
    "note",
    "assigned_at",
    "frozen_base_price",
    "frozen_currency_id",
    "logistics_cost",
    "customs_duty",
    "margin_percent",
    "discount_percent",
    "lead_time_days",
    # D26G-5: введённая цена клиенту — источник истины строки, новая версия КП её не теряет.
    "client_price_fixed",
    "unit_weight_kg",
)

# Content fields cloned onto each new QuoteCharge. resolved_base / resolved_amount are transparency
# snapshots the cascade recompute writes, so they are left to recalculate_quote.
_COPIED_CHARGE_FIELDS = (
    "charge_type_id",
    "description",
    "amount",
    "rate_percent",
    "cost_amount",
    "is_deduction",
    "from_template",
    "sort_order",
    # РАСЧ-3 (2): модель расхода переходит в новую версию КП как есть; расход одной строки привязывается к её копии.
    "placement",
    "stage",
    "per",
    "allocation",
)


#: Поля строки расчёта, которые переходят в новую версию (визы — нет: новая версия собирает их заново).
_COPIED_CALC_FIELDS = (
    "kind",
    "crew_rate",
    "crew_days",
    "price_basis",
    "margin_percent",
    "partner_priced",
    "partner_chosen",
    "lead_manual",
)


def _copy_calc_lines(source_items: list, new_items: list) -> None:
    from sales.models.calc_lines import CalcLine

    rows = []
    for old, new in zip(source_items, new_items):
        line = CalcLine.objects.filter(item_id=old.pk).first()
        if line is not None:
            rows.append(CalcLine(item=new, **{field: getattr(line, field) for field in _COPIED_CALC_FIELDS}))
    if rows:
        CalcLine.objects.bulk_create(rows)


def _fill_terms_from_company_defaults(quote: Quote) -> None:
    """Новая версия КП: пустые «Условия оплаты» и «Действует до» — из настроек компании-продавца. Заданные вручную условия не
    трогаются; срок в прошлом — не выбор человека, а просроченное значение прежней версии: его заменяет срок по умолчанию (нет
    настройки — остаётся как был). Историю (уже отправленные и импортированные КП) это не меняет: работает только на новой копии.
    """
    from datetime import timedelta

    from django.utils import timezone

    from accounts.models import Company

    from .access import apply_company_quote_defaults

    company = Company.objects.filter(pk=quote.seller_company_id).first() if quote.seller_company_id else None
    apply_company_quote_defaults(quote, company)
    days = company.settings.default_offer_validity_days if company is not None and company.settings else None
    today = timezone.localdate()
    if days is not None and quote.valid_until is not None and quote.valid_until < today:
        quote.valid_until = today + timedelta(days=days)
        quote.save(update_fields=["valid_until", "updated_at"])


@transaction.atomic
def duplicate_quote(quote_id: int, actor, *, carry_calc: bool = False) -> Quote:
    """Deep-copy КП ``quote_id`` into a NEW DRAFT quote on the same deal (version = max+1).

    Authorization is the caller's job (view / ``can_duplicate_quote``) — this is the pure
    copy-and-recalc core (Rule 8). Returns the freshly-recalculated new Quote.
    """
    source = Quote.objects.select_related("deal").prefetch_related("items", "charges").get(pk=quote_id)

    next_version = (source.deal.quotes.aggregate(mx=Max("version"))["mx"] or 0) + 1
    draft_status = QuoteStatus.objects.get(code=QuoteStatusCode.DRAFT)

    new_quote = Quote.objects.create(
        deal=source.deal,
        version=next_version,
        status=draft_status,
        # The seller who clicks «Duplicate» owns the new draft; ownership company is kept
        # stable (the source's owning seller — same deal, same seller lane).
        prepared_by=actor,
        seller_company_id=source.seller_company_id,
        # fx_snapshot / fx_manual are LEFT at the model default ({}) on purpose — the first
        # recalculate_quote below re-freezes today's rates. Inheriting the source snapshot
        # would silently price the copy at a stale FX rate.
        **{field: getattr(source, field) for field in _COPIED_QUOTE_FIELDS},
        **({field: getattr(source, field) for field in _CARRIED_FX_FIELDS} if carry_calc else {}),
    )

    # Условия новой версии: введённые человеком остаются; пустые берутся из настроек компании, а истёкший срок
    # «действует до» не переносится (новая версия идёт клиенту сегодня).
    _fill_terms_from_company_defaults(new_quote)

    # Clone line items + charges in bulk (bypasses per-row save/recalc); recalculate_quote
    # rebuilds landed_cost/final_price + the header totals in one pass afterwards.
    source_items = list(source.items.all())
    new_items = [
        QuoteItem(quote=new_quote, **{field: getattr(item, field) for field in _COPIED_ITEM_FIELDS})
        for item in source_items
    ]
    if new_items:
        QuoteItem.objects.bulk_create(new_items)
    # Расход одной строки (charge.item) перевешивается на её копию: сопоставление по исходной строке.
    copy_of = {src.pk: new.pk for src, new in zip(source_items, new_items)}
    new_charges = [
        QuoteCharge(
            quote=new_quote,
            created_by=actor,
            item_id=copy_of.get(charge.item_id) if charge.item_id else None,
            **{field: getattr(charge, field) for field in _COPIED_CHARGE_FIELDS},
        )
        for charge in source.charges.all()
    ]
    if new_charges:
        QuoteCharge.objects.bulk_create(new_charges)
    if carry_calc:
        # Строки расчёта создаются ДО пересчёта: без них цена «от маржи» пересчитывалась по умолчанию (наценка 20 %),
        # а не по марже строки, и версия 2 открывалась с ценой ниже отправленной (QUOTE-REVISE-PRICE).
        _copy_calc_lines(source_items, new_items)

    # Recalculate: freezes a FRESH fx_snapshot and computes subtotal/charges/VAT/total so the
    # copy's totals are correct from the start (not inherited from the source).
    QuoteCalculationService.recalculate_quote(new_quote.pk)
    new_quote.refresh_from_db()

    _log_quote(
        new_quote,
        actor,
        "КП дублировано",
        f"КП v{new_quote.version} создано копированием КП v{source.version} ({source.number or '—'})",
        event_code="quote.duplicated",
        event_params={"version": new_quote.version, "source_version": source.version, "source_quote_id": source.id},
    )
    return new_quote

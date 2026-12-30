"""Client-facing КП line projection — the confidentiality boundary of the quote document.

The seller's cost/charge structure must never be decomposable from what the buyer receives:
document-level charges are spread INTO each priced line's delivered price, never listed as a
separate «Доп. расходы» row. Both the PDF and its public HTML twin render from here, so the
two surfaces cannot drift apart on this invariant.
"""

from decimal import ROUND_HALF_UP, Decimal

from crm.services.quotes.pricing import effective_quote_lead_time, quote_lead_pending, quote_line_lead_time

_PENNY = Decimal("0.01")


def _distribute_charges(priced_items, subtotal, charges) -> tuple[dict, dict]:
    """Spread document-level `charges` across the priced lines proportionally to their share of
    `subtotal`. The LAST line absorbs the rounding remainder so the ITEM rows sum EXACTLY to
    quote.total_excl_vat (= subtotal + charges), the pre-VAT base the document taxes.

    Returns ({item_id: line_total}, {item_id: unit_price}).
    """
    projected_line_total: dict = {}
    projected_unit: dict = {}
    allocated = Decimal("0")
    last = len(priced_items) - 1
    for idx, item in enumerate(priced_items):
        base = item.line_total or Decimal("0")
        if charges and subtotal:
            if idx < last:
                share = (charges * base / subtotal).quantize(_PENNY, rounding=ROUND_HALF_UP)
                allocated += share
            else:
                share = charges - allocated  # last line absorbs the remainder → penny-exact Σ
        else:
            share = Decimal("0")
        line_total = base + share
        qty = item.quantity or Decimal("1")
        projected_line_total[item.id] = line_total
        projected_unit[item.id] = (line_total / qty).quantize(_PENNY, rounding=ROUND_HALF_UP) if qty else line_total
    return projected_line_total, projected_unit


def _annotate_section_subtotals(rows: list) -> None:
    """Each SECTION's subtotal = Σ line_total of the ITEM rows below it until the next SECTION
    (its group), plus a count of grouped ITEM rows so an EMPTY section can be dropped. Ungrouped
    ITEM rows above the first SECTION are simply not summed. Mutates `rows` in place."""
    current_section = None
    for row in rows:
        if row["display_type"] == "SECTION":
            current_section = row
            row["_item_count"] = 0
        elif row["display_type"] == "ITEM" and current_section is not None:
            current_section["section_subtotal"] += row["line_total"]
            current_section["_item_count"] += 1


def _keep_row(row) -> bool:
    """Wave C polish: a document should never show an EMPTY structural row. Drop a SECTION that
    groups no ITEM lines (the «НОВЫЙ РАЗДЕЛ — 0,00» artifact) and a NOTE with no text — both
    read as a rendering bug to the client. Count-based, NOT subtotal-based: a section whose real
    lines sum to 0 (all free/included) still groups items and MUST render."""
    if row["display_type"] == "SECTION":
        return row.get("_item_count", 0) > 0
    if row["display_type"] == "NOTE":
        return bool((row.get("imported_raw_name") or "").strip())
    return True


def _section_row(item) -> dict:
    """A group header. `line_total` is 0 so Σ line_total over the rows stays penny-exact;
    `section_subtotal` is filled by the second pass once the group's members are known."""
    return {
        "display_type": "SECTION",
        "imported_raw_name": item.imported_raw_name,
        "line_total": Decimal("0"),
        "section_subtotal": Decimal("0"),
    }


def _note_row(item) -> dict:
    """A free-text note — no price, no number."""
    return {
        "display_type": "NOTE",
        "imported_raw_name": item.imported_raw_name,
        "line_total": Decimal("0"),
    }


def quote_line_designation(row: dict, *, own_article: bool = False) -> str:
    """Обозначение позиции КП — ОДНО для PDF и Cabinet (QUOTE-V2-CLIENT, стандарт документов §6 п. 2, Б2): артикул
    изготовителя (строка КП, иначе карточка каталога) · чертёжный номер · внутренний артикул компании — последний только
    если его включил вид «КП» (`print_own_article`). Нет обозначения — пустая строка: внутренний код вместо него не
    подставляется. `row` — строка клиентской проекции (`client_projection_items`)."""
    product = row.get("product")
    parts = (
        (row.get("mpn") or getattr(product, "manufacturer_part_number", "") or "").strip(),
        (row.get("gost_drawing") or "").strip(),
        (getattr(product, "sku", "") or "").strip() if own_article else "",
    )
    return " · ".join(dict.fromkeys(part for part in parts if part))


def _lead_pending(lead_days: int, quote) -> bool:
    """Срок строки неизвестен (D26G-8): срока нет ни у строки, ни у КП, а у КП пометка «срок уточняется» от «Расчёт готов»
    (`quote_lead_pending` — один признак с договором и шапкой)."""
    return not lead_days and quote_lead_pending(quote)


def _item_row(
    item, line_no: int, projected_unit: dict, projected_line_total: dict, *, quote=None, lead_header=None
) -> dict:
    """A priced line carrying ONE all-in delivered price (document charges already spread in).

    NEVER a separate «Доп. расходы» line: a goods-vs-charges breakout would let the buyer
    decompose the seller's cost/charge structure.
    """
    lead_days = quote_line_lead_time(item, quote, lead_header) if quote is not None else item.lead_time_days
    return {
        "display_type": "ITEM",
        "line_no": line_no,
        "product": item.product,
        "imported_raw_name": item.imported_raw_name,
        "mpn": item.mpn,
        "gost_drawing": item.gost_drawing,
        "quantity": item.quantity,
        "unit": item.unit,
        "lead_time_days": lead_days,
        "lead_pending": quote is not None and _lead_pending(lead_days, quote),
        "final_price_excl_vat": projected_unit.get(item.id, Decimal("0")),
        "line_total": projected_line_total.get(item.id, Decimal("0")),
    }


def client_projection_items(quote) -> list:
    """Client-facing КП rows (Odoo `display_type`) in explicit `position` order, with document-level
    charges distributed proportionally into each priced line's delivered price.

    The list mixes three row kinds (each dict carries `display_type`):
      • ITEM    — a priced line: ONE all-in delivered price (charges spread in). NEVER a separate
                  «Доп. расходы» line — the goods-vs-charges breakout would let the buyer decompose
                  the seller's cost/charge structure (confidentiality).
      • SECTION — a group header (`section_subtotal` = Σ of that section's ITEM line totals, up to
                  the next SECTION). `line_total` is 0 so Σ line_total stays penny-exact.
      • NOTE    — a free-text note (`line_total` 0, no price).
    OPTIONAL lines are excluded here (they are quoted outside the totals — see
    `client_optional_items`).
    """
    from crm.models import QuoteItem

    # `product__uom`: единицу позиции без своей строки (`unit`) берёт портал из карточки каталога — без N+1.
    items = list(quote.items.select_related("product__uom", "frozen_currency", "calc").all())  # position order
    # Priced lines the charges distribute across = non-optional ITEM rows only. Sections/notes and
    # optional lines carry no share (sections/notes have no price; optional lines are off-total).
    priced = [it for it in items if it.display_type == QuoteItem.DisplayType.ITEM and not it.is_optional]
    projected_line_total, projected_unit = _distribute_charges(
        priced, quote.subtotal_excl_vat or Decimal("0"), quote.charges_total or Decimal("0")
    )
    lead_header = effective_quote_lead_time(quote, items)  # срок КП — запасной срок строк без своего (одно правило)

    rows: list = []
    line_no = 0  # 1-based sequence over PRICED rows only — sections/notes are not numbered.
    for item in items:
        # Optional priced lines are rendered in their own block, not in the main list.
        if item.display_type == QuoteItem.DisplayType.ITEM and item.is_optional:
            continue
        if item.display_type == QuoteItem.DisplayType.SECTION:
            rows.append(_section_row(item))
        elif item.display_type == QuoteItem.DisplayType.NOTE:
            rows.append(_note_row(item))
        else:
            line_no += 1
            rows.append(
                _item_row(item, line_no, projected_unit, projected_line_total, quote=quote, lead_header=lead_header)
            )

    _annotate_section_subtotals(rows)
    return [row for row in rows if _keep_row(row)]


class ClientBillableLine:
    """A billable КП line as the buyer is allowed to see it in the contract spec / invoice / act:
    the all-in price (document charges spread in), every other attribute delegated to the real
    `QuoteItem`. Read-only view — never saved."""

    def __init__(self, item, unit_price: Decimal, line_total: Decimal):
        self._item = item
        self.final_price_excl_vat = unit_price
        self.line_total = line_total

    def __getattr__(self, name):
        return getattr(self._item, name)


def line_units(items: list) -> list[str]:
    """The unit of each line: its own, else by its unit code, else the product's; unknown stays empty. One query."""
    from django.db.models import Q

    from core.models import UnitOfMeasure

    def read(item, field):
        return item.get(field) if isinstance(item, dict) else getattr(item, field, None)

    codes = {read(item, "unit_code") for item in items if not read(item, "unit") and read(item, "unit_code")}
    ids = {getattr(read(item, "product"), "uom_id", None) for item in items if not read(item, "unit")} - {None}
    by_code, by_id = {}, {}
    if codes or ids:
        for row in UnitOfMeasure.objects.filter(Q(code__in=codes) | Q(pk__in=ids)):
            by_code[row.code], by_id[row.pk] = row.name, row.name
    return [
        read(item, "unit")
        or by_code.get(read(item, "unit_code"))
        or by_id.get(getattr(read(item, "product"), "uom_id", None))
        or ""
        for item in items
    ]


def client_billable_lines(quote) -> list:
    """Billable lines (`quote.items.billable()` order) with charges spread into line prices — the SAME
    distribution as `client_projection_items`, so quote, contract specification, invoice and act show
    identical unit prices and Σ line totals = `quote.total_excl_vat`. Contract/invoice/act MUST use this,
    never raw `final_price_excl_vat`: raw prices next to the quote reveal the seller's charges."""
    items = list(quote.items.billable().select_related("product__uom", "frozen_currency"))
    line_totals, unit_prices = _distribute_charges(
        items, quote.subtotal_excl_vat or Decimal("0"), quote.charges_total or Decimal("0")
    )
    return [ClientBillableLine(it, unit_prices[it.id], line_totals[it.id]) for it in items]


def client_optional_items(quote) -> list:
    """Optional КП lines (is_optional ITEM rows) in `position` order — shown to the buyer with a
    price in a SEPARATE «Опционально» block, but NEVER folded into subtotal/НДС/total. No document
    charges are distributed into them (they are outside the priced offer); the raw per-line price
    and line total are shown as computed by the engine."""
    from crm.models import QuoteItem

    lead_header = effective_quote_lead_time(quote)
    return [
        {
            "product": item.product,
            "imported_raw_name": item.imported_raw_name,
            "mpn": item.mpn,
            "gost_drawing": item.gost_drawing,
            "quantity": item.quantity,
            "unit": item.unit,
            "lead_time_days": quote_line_lead_time(item, quote, lead_header),
            "final_price_excl_vat": item.final_price_excl_vat,
            "line_total": item.line_total,
        }
        for item in quote.items.select_related("product", "frozen_currency", "calc").all()
        if item.display_type == QuoteItem.DisplayType.ITEM and item.is_optional
    ]

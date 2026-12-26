"""Проекции сущностей ERP на язык контракта портала (`erp-portal.yaml` 0.2.0, FIX-21).

Чистые функции без обращения к request: статусы ERP → статусы контракта, строки КП и строки поставки, источник
запроса. Сериализаторы (`portal/serializers.py`) только раскладывают результат по полям контракта, поэтому форма
ответа живёт в одном месте, а сторож (`portal/tests/test_contract_guard.py`) проверяет её по JSON Schema.

Что клиенту видно (FIX-22): КП — только отправленные (`CLIENT_QUOTE_STATUSES`), договоры — на подписи и подписанные
(`CLIENT_CONTRACT_STATUSES`), акты — выставленные, принятые и возвращённые (`client_acts_q`), счета — выставленные.
Правила жизненного цикла (кто и когда подписывает, приёмка) — в сервисах ERP, а не здесь.
Если данных для поля в модели нет, отдаётся `None`, а не выдуманное значение (вопросы — `docs/QUESTIONS.md`).
"""

from __future__ import annotations

import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Iterable, Optional

from django.db.models import Q
from django.utils import timezone

from core.currency import BASE_CURRENCY
from crm.constants import ActStatusCode, ContractStatusCode, DealStageCode, InvoiceStatusCode, QuoteStatusCode
from crm.models import ActivityLog
from crm.services.documents.projection import client_projection_items, quote_line_designation
from crm.services.documents.totals import quote_document_totals
from crm.services.quotes.access import _EXPIRED_STATUS_CODE

DEFAULT_CURRENCY = BASE_CURRENCY
_CENT = Decimal("0.01")

#: КП, которые видит клиент: ушедшие к нему (`SENT`), решённые им и просроченные (`EXPIRED` ставит ночная задача
#: `crm.expire_stale_quotes` — КП не должно пропадать у клиента на следующий день после срока). Всё, что до отправки (черновик, проверка ВЭД,
#: согласование, «готово к отправке»), в портале — 404: у такого КП нет публичной ссылки (`Quote.public_url` в
#: контракте обязателен), а содержимое ещё не обещано клиенту.
CLIENT_QUOTE_STATUSES = (
    QuoteStatusCode.SENT,
    QuoteStatusCode.APPROVED,
    QuoteStatusCode.REJECTED,
    QuoteStatusCode.CLOSED,
    _EXPIRED_STATUS_CODE,
)
#: Договоры, которые видит клиент: ждёт подписи кого-то из сторон или подписан. Черновик и отменённый — нет.
CLIENT_CONTRACT_STATUSES = (
    ContractStatusCode.PENDING_CLIENT,
    ContractStatusCode.PENDING_MANAGER,
    ContractStatusCode.ISSUED_EXTERNAL,  # D2-5: выставлен у оператора — клиенту «Договор на подписании»
    ContractStatusCode.SIGNED,
)


# ── Деньги и сделка ───────────────────────────────────────────────────────────────────────────────


def format_amount(value) -> str:
    """Контракт `Amount`: строка `-?\\d+\\.\\d{2}`; `None` — ноль."""
    return str(Decimal(value if value is not None else 0).quantize(_CENT, rounding=ROUND_HALF_UP))


def money(value, currency_code: Optional[str]) -> dict:
    return {"amount": format_amount(value), "currency": currency_code or DEFAULT_CURRENCY}


def currency_code(currency) -> str:
    return currency.code if currency is not None else DEFAULT_CURRENCY


def deal_number(deal) -> str:
    """Номер сделки для клиента — тот же, что у сотрудников (0.12 плана 2026-11-12, FR-37: один объект — одно имя):
    `Deal.number` — `RQ-ГГГГ-NNN` до принятия КП, `PRJ-ГГГГ-NNN` после (ERP-09). Без номера (старые сделки) — `D-<id>`.
    """
    return deal.number or f"D-{deal.pk}"


def deal_stage(deal) -> str:
    """`DealRef.stage` / `MessageContext.stage`: `request` — заявка до принятия КП, `project` — после (0.12, FR-37);
    полем сделки, не по префиксу номера (задача «Н»)."""
    from sales.services.deal_numbers import stage_of

    return stage_of(deal)


def request_number(deal) -> str:
    """Запрос клиента и сделка — один объект (ERP-09): NNN тот же, что у сделки, а подпись «Заявка …» несёт номер заявки
    `RQ-…` и после принятия КП (у сделки он уже `PRJ-…`); без номера — `Z-<id>`."""
    from sales.services.deal_numbers import request_number_of

    return request_number_of(deal) or f"Z-{deal.pk}"


def blank_to_none(value):
    return value if value not in ("", None) else None


# ── Запросы клиента ───────────────────────────────────────────────────────────────────────────────


def _project_done(deal) -> bool:
    """Единое «проект выполнен» (`crm.services.projects.project_is_done`); импорт внутри — модуль портала грузится раньше."""
    from crm.services.projects import project_is_done

    return project_is_done(deal)


def request_status(deal) -> str:
    """Статус запроса по стадии сделки, её КП и документам (`RequestStatus`).

    Работает на prefetch `quotes__status`, `invoices__status`, `acts__status`. Подписанный договор (`CLOSED_WON`) — это
    проект в работе (`in_progress`); `closed` он становится только когда проект выполнен (`project_is_done`).
    """
    code = deal.stage.code if deal.stage else DealStageCode.DRAFT
    if code == DealStageCode.CLOSED_WON:
        return "closed" if _project_done(deal) else "in_progress"
    if code == DealStageCode.CLOSED_LOST:
        return "closed"
    quotes = list(deal.quotes.all())
    # Клиент вернул КП (`perform_quote_rejection`: версия 1 — REJECTED, ссылка жива, сделка — CALCULATING) и готовится
    # новая версия: слово то же, что у Платформы для стадии `quoting` («В работе», `by_external_stage`), хотя старое КП
    # в списке «Предложения» остаётся (КАБ-1, ПРАВДА-2).
    if code in (DealStageCode.SOURCING, DealStageCode.CALCULATING):
        return "in_progress"
    # «Есть предложение» — только когда клиент уже может его открыть: тот же предикат, что у списка «Предложения»
    # (`client_quotes_visible`). КП на проверке ВЭД, у директора или «готово к отправке» клиенту пока не обещано (КАБ-1).
    if any(client_quotes_visible(q) for q in quotes):
        return "quoted"
    if code == DealStageCode.DRAFT and not quotes:
        return "new"
    return "in_progress"


def request_outcome(deal) -> Optional[str]:
    """Исход закрытого запроса (`won` / `cancelled` / `None`, B-CABFIX-2)."""
    code = deal.stage.code if deal.stage else DealStageCode.DRAFT
    if code == DealStageCode.CLOSED_WON:
        return "won" if _project_done(deal) else None
    if code == DealStageCode.CLOSED_LOST:
        return "cancelled"
    return None


def annotate_request_sources(deals: Iterable) -> None:
    """Ставит `deal.portal_source` (`crm|cabinet|erp`) одним запросом к журналу «сделка создана».

    В модели сделки источника нет (QUESTIONS Q-FIX21-4), поэтому берём факт из журнала: портал пишет
    `source=cabinet`, сотрудник ERP — запись с `actor_email` (источник `erp`); сделка без записи создания пришла
    через интеграцию с CRM (передача, MCP).
    """
    deals = list(deals)
    if not deals:
        return
    created = {
        log.deal_id: log.event_params or {}
        for log in ActivityLog.objects.filter(deal_id__in=[d.pk for d in deals], event_code="deal.created")
        .only("deal_id", "event_params")
        .order_by("-id")
    }
    for deal in deals:
        params = created.get(deal.pk)
        if params is None:
            deal.portal_source = "crm"
        elif params.get("source") in ("crm", "cabinet", "erp"):
            deal.portal_source = params["source"]
        else:
            deal.portal_source = "erp"


def request_source(deal) -> str:
    if not hasattr(deal, "portal_source"):
        annotate_request_sources([deal])
    return deal.portal_source


# ── КП ───────────────────────────────────────────────────────────────────────────────────────────


def quote_status(quote) -> str:
    code = quote.status.code if quote.status else QuoteStatusCode.DRAFT
    if code == QuoteStatusCode.APPROVED:
        return "accepted"
    if code == QuoteStatusCode.REJECTED:
        return "rejected"
    if code in (QuoteStatusCode.CLOSED, QuoteStatusCode.WITHDRAWN):
        return "closed"  # закрыто вместе с заявкой (ЛХ-2) или отозвано нами: клиенту не «отклонено»
    if code == _EXPIRED_STATUS_CODE:
        return "expired"
    if quote.valid_until and quote.valid_until < timezone.localdate():
        return "expired"
    if quote.first_viewed_at:
        return "viewed"
    return "sent"


def quote_number(quote) -> str:
    return quote.number or f"Q-{quote.pk}"


def quote_sent_at(quote) -> datetime.datetime:
    """Когда КП ушло клиенту: момент заморозки цен при отправке. У КП, не прошедшего отправку, — дата создания."""
    return quote.frozen_at or quote.created_at


def quote_public_url(quote) -> Optional[str]:
    from crm.services.documents.public_page import public_quote_url

    return public_quote_url(quote)


def quote_rejected_reason(quote) -> Optional[str]:
    """Причина отказа клиента — из журнала `quote.rejected` (версия в параметрах события); нет записи — `None`."""
    if quote_status(quote) != "rejected":
        return None
    logs = ActivityLog.objects.filter(deal_id=quote.deal_id, event_code="quote.rejected").order_by("-id")
    for log in logs.only("event_params"):
        params = log.event_params or {}
        if params.get("version") == quote.version:
            return blank_to_none(params.get("reason"))
    return None


def quote_subtotal(quote) -> dict:
    """«Итого без НДС» — как в итогах PDF КП (`quote_document_totals`): сумма строк `total`, расходы уже внутри."""
    totals = quote_document_totals(quote)
    return money(totals["subtotal"] or 0, currency_code(quote.quote_currency))


def quote_vat(quote) -> dict:
    """НДС КП: `subtotal + vat = total`, как в PDF (контракт 0.3.0, Q-FIX21-2); 0 — КП без НДС."""
    totals = quote_document_totals(quote)
    return money(totals["vat_amount"] or 0, currency_code(quote.quote_currency))


def _quote_prints_own_article(quote) -> bool:
    """Печатает ли вид «КП» продавца внутренний артикул (`print_own_article`) — тот же параметр, что у PDF."""
    from crm.services.documents import quote_kind
    from crm.services.quotes._shared import _quote_seller_company

    return bool(quote_kind.params_of(quote_kind.template_for(_quote_seller_company(quote))).get("print_own_article"))


def quote_lines(quote) -> list[dict]:
    """Строки КП для клиента — та же клиентская проекция, что у PDF и публичной страницы (`client_projection_items`).

    Статьи расходов уже разнесены по ценам позиций, себестоимости, наценки и НДС в строках нет; разделы и заметки
    не теряются. Суммы строк — без НДС (как в PDF), итог КП — с НДС (QUESTIONS Q-FIX21-2).
    """
    from catalog.item_ref import item_ref, main_photos

    currency = currency_code(quote.quote_currency)
    rows = list(client_projection_items(quote))
    own_article = _quote_prints_own_article(quote)
    # ЕД-4: позиция строки — миниатюра и наш артикул; фото — одной выборкой на КП
    photos = main_photos(row["product"].pk for row in rows if row.get("product") is not None)
    lines = []
    for number, row in enumerate(rows, start=1):
        kind = row["display_type"].lower()
        if kind not in ("section", "note"):
            kind = "item"
        line = {
            "line_no": number,
            "kind": kind,
            "title": row.get("imported_raw_name") or "",
            "description": "",
            "quantity": None,
            "unit": None,
            "unit_price": None,
            "total": None,
            "promised_date": None,
            "lead_time_days": None,
            "lead_pending": False,
            "item": None,
        }
        if kind == "item":
            line["lead_time_days"] = (
                row.get("lead_time_days") or None
            )  # тот же срок, что в PDF (`quote_line_lead_time`)
            line["lead_pending"] = bool(row.get("lead_pending"))  # «уточняется» — как в PDF
            product = row.get("product")
            line["item"] = item_ref(product, photos)
            # Название — как в PDF КП: карточка каталога, иначе строка клиента.
            line["title"] = (product.name if product else "") or row.get("imported_raw_name") or ""
            # Обозначение — то же, что печатает PDF (`quote_line_designation`): Cabinet не показывает свой код рядом
            line["description"] = quote_line_designation(row, own_article=own_article)
            line["quantity"] = str(row["quantity"])
            line["unit"] = blank_to_none(row.get("unit")) or (
                blank_to_none(product.uom.name) if product and product.uom_id else None
            )
            line["unit_price"] = money(row["final_price_excl_vat"], currency)
            line["total"] = money(row["line_total"], currency)
        lines.append(line)
    return lines


# ── Договоры, счета, акты ────────────────────────────────────────────────────────────────────────


def contract_status(contract) -> str:
    """`PENDING_CLIENT` с подписью компании — `signed_by_company`.

    Черновик и отменённый договор клиенту не показываются (`CLIENT_CONTRACT_STATUSES`): раньше черновик выдавался за
    `sent`, и Cabinet рисовал у него кнопку «Подписать». Теперь это ошибка вызова, а не молчаливая подмена.
    """
    code = contract.status.code if contract.status else ContractStatusCode.DRAFT
    if code not in CLIENT_CONTRACT_STATUSES:
        raise ValueError(f"договор в статусе {code} клиенту не показывается")
    if code == ContractStatusCode.SIGNED:
        return "signed"
    if code in (ContractStatusCode.PENDING_MANAGER, ContractStatusCode.ISSUED_EXTERNAL):
        # Сторона клиента сделана (согласована редакция), договор выставлен/ждёт подписи у оператора (D2-5): значения
        # контракта портала не меняются, CAB-02 заведёт для Cabinet отдельные слова.
        return "signed_by_client"
    if contract.manager_signed_at:
        return "signed_by_company"
    return "sent"


def contract_awaits_client_acceptance(contract, *, remarks_open: Optional[bool] = None) -> bool:
    """SIGN-NEXT-1: the client has to agree to the edition: it is with the client, not yet agreed, and no remarks of the
    client wait for our answer (then it is our move). One fact for the home page, the section counter and the row.
    `remarks_open` — preloaded by a list; otherwise read here."""
    if contract_status(contract) not in ("sent", "signed_by_company") or contract.client_signed_at:
        return False
    if remarks_open is None:
        remarks_open = contract.remarks.filter(resolution="").exists()
    return not remarks_open


def contract_awaits_client_signature(contract) -> bool:
    """CONTRACT-SIGN-1: the client agreed to the edition and we have signed: the contract waits for the client's
    signature (given outside the Cabinet). One fact for the home page, the bell and the contract card."""
    code = contract.status.code if contract.status else None
    return (
        code in (ContractStatusCode.PENDING_MANAGER, ContractStatusCode.ISSUED_EXTERNAL)
        and contract.manager_signed_at is not None
    )


def _seller_key(invoice) -> Optional[tuple]:
    """Ключ продавца счёта, если его видно без запросов: счёт по договору с КП (`select_related("contract__quote")`).

    Счета с одним ключом выставляет один продавец (`crm.services.billing._invoice_seller_company`: явный
    `Quote.seller_company`, иначе основная компания составителя, иначе собственная компания) — срок оплаты у них
    общий. Счёт без договора или КП (ручной) ключа не имеет: продавца ищут по его позициям.
    """
    contract = invoice.contract if invoice.contract_id else None
    quote = contract.quote if contract is not None and contract.quote_id else None
    if quote is None:
        return None
    if quote.seller_company_id:
        return ("seller", quote.seller_company_id)
    if quote.prepared_by_id:
        return ("preparer", quote.prepared_by_id)
    return ("own",)


def invoice_due_date(invoice, days_by_seller: Optional[dict] = None) -> Optional[datetime.date]:
    """Срок оплаты счёта для клиента (в контракте обязателен).

    Берётся из счёта. Если срока нет, он считается тем же правилом, по которому ERP ставит его при выставлении
    (`issue_invoice`): дата выставления + срок оплаты продавца (`crm.services.billing.invoice_due_days`). Нет и даты
    выставления — счёт не выставлен, срок выдумывать не из чего (`None`; такой счёт клиенту не показывают).
    """
    if invoice.due_date:
        return invoice.due_date
    if invoice.issued_at:
        return invoice.issued_at + datetime.timedelta(days=_invoice_due_days(invoice, days_by_seller))
    return None


def _invoice_due_days(invoice, days_by_seller: Optional[dict]) -> int:
    """Срок оплаты в днях; в списке `days_by_seller` общий на запрос — продавца и его настройки ищем раз на продавца."""
    from crm.services.billing import invoice_due_days

    key = _seller_key(invoice) if days_by_seller is not None else None
    if key is None:
        return invoice_due_days(invoice)
    if key not in days_by_seller:
        days_by_seller[key] = invoice_due_days(invoice)
    return days_by_seller[key]


def invoice_status(invoice, days_by_seller: Optional[dict] = None) -> str:
    code = invoice.status.code if invoice.status else InvoiceStatusCode.ISSUED
    if code == InvoiceStatusCode.PAID:
        return "paid"
    if code == InvoiceStatusCode.CANCELLED:
        return "cancelled"
    if code == InvoiceStatusCode.OVERDUE:
        return "overdue"
    due_date = invoice_due_date(invoice, days_by_seller)
    if due_date and due_date < timezone.localdate():
        return "overdue"
    if code == InvoiceStatusCode.PARTIAL or (invoice.amount_paid or 0) > 0:
        return "partially_paid"
    return "issued"


def client_acts_q() -> Q:
    """Акты, которые видит клиент: принятые, а также переданные ему через окно «Отправка» (`sent_to_client_at`; выпуск
    признак не ставит) — ждущие приёмки и возвращённые им с причиной (ERP хранит возврат черновиком с
    `rejection_reason`; запись прежнего портала с пустым статусом и причиной — тоже возврат). Черновик без причины и
    аннулированный акт — нет."""
    returned = (Q(status__isnull=True) | Q(status__code=ActStatusCode.DRAFT)) & ~Q(rejection_reason="")
    return Q(status__code=ActStatusCode.SIGNED) | (
        Q(sent_to_client_at__isnull=False) & (Q(status__code=ActStatusCode.ISSUED) | returned)
    )


def client_acts_visible(act) -> bool:
    """Тот же ответ, что `client_acts_q`, для одной записи (список документов и `document_id` спрашивают его)."""
    code = act.status.code if act.status else None
    if code == ActStatusCode.SIGNED:
        return True
    if act.sent_to_client_at is None:
        return False
    if code == ActStatusCode.ISSUED:
        return True
    return code in (None, ActStatusCode.DRAFT) and bool(act.rejection_reason)


def client_quotes_q() -> Q:
    """КП, которые видит клиент: отправленные и решённые (`CLIENT_QUOTE_STATUSES`) с публичной ссылкой."""
    return Q(status__code__in=CLIENT_QUOTE_STATUSES) & ~Q(public_access_token__isnull=True) & ~Q(public_access_token="")


_UNSET = object()


def client_quotes_listed_q() -> Q:
    """КП, которые клиент видит в списке и может открыть ТОЛЬКО на чтение (QUOTE-V2-CLIENT): к `client_quotes_q` добавлена
    версия, которую мы отозвали («Отозвать и исправить»). Раньше она пропадала из списка без следа, а её страница отвечала
    «не найдена»; теперь это строка «Отозвано — готовится новая версия», а после отправки новой — «Версия N — заменена».
    Остальные места портала (документы, сообщения, суммы сделки) по-прежнему берут `client_quotes_q`: отозванное
    предложение документом клиента и суммой сделки не считается."""
    withdrawn = (
        Q(status__code=QuoteStatusCode.WITHDRAWN) & ~Q(public_access_token__isnull=True) & ~Q(public_access_token="")
    )
    return client_quotes_q() | withdrawn


def portal_quote_status(quote) -> str:
    """`QuoteStatus` портала: `quote_status` плюс «отозвано нами» — `withdrawn` (новой версии клиенту ещё нет) или
    `superseded` (новая версия клиенту отправлена); отозванная версия закрытой заявки без новой версии — `closed`."""
    if quote.status and quote.status.code == QuoteStatusCode.WITHDRAWN:
        if replacement_of(quote) is not None:
            return "superseded"
        # Заявку закрыли, не дождавшись исправленной версии: «готовится новая версия» уже неправда — для клиента «закрыто»
        stage = quote.deal.stage.code if quote.deal_id and quote.deal.stage_id else None
        if stage in (DealStageCode.CLOSED_LOST, DealStageCode.CLOSED_WON):
            return "closed"
        return "withdrawn"
    return quote_status(quote)


def replacement_of(quote):
    """Версия, которая заменила эту клиенту (выпущена и открыта клиенту), или `None`. Одно правило с проверкой по QR и
    личной ссылкой (`newer_issued_quote`). Считается один раз на запись: статус и `replaced_by` строки списка берут
    один и тот же ответ, а не по запросу каждый."""
    cached = getattr(quote, "_portal_replacement", _UNSET)
    if cached is not _UNSET:
        return cached
    from portal.services.quote_versions import newer_issued_quote

    newer = newer_issued_quote(quote)
    result = newer if newer is not None and client_quotes_visible(newer) else None
    quote._portal_replacement = result
    return result


def prefetch_replacements(quotes) -> list:
    """Список КП для ответа: замена отозванных версий — ОДНИМ запросом на весь список (а не по запросу на запись),
    результат кладётся в запись для `replacement_of`."""
    from portal.services.quote_versions import newer_issued_quotes

    quotes = list(quotes)
    withdrawn = [q for q in quotes if q.status and q.status.code == QuoteStatusCode.WITHDRAWN]
    if withdrawn:
        newer = newer_issued_quotes(withdrawn)
        for quote in withdrawn:
            candidate = newer[quote.pk]
            quote._portal_replacement = (
                candidate if candidate is not None and client_quotes_visible(candidate) else None
            )
    return quotes


def previous_listed_version(quote):
    """Отозванная версия, которую заменила ИМЕННО эта: ближайшая меньшая отозванная, клиенту видимая, у которой
    `replacement_of` — эта версия. Остальные версии заявки (правее и левее) ссылки на неё не получают."""
    from sales.models import Quote

    candidate = (
        Quote.objects.filter(deal_id=quote.deal_id, version__lt=quote.version, status__code=QuoteStatusCode.WITHDRAWN)
        .exclude(public_access_token__isnull=True)
        .exclude(public_access_token="")
        .order_by("-version")
        .first()
    )
    if candidate is None:
        return None
    replacement = replacement_of(candidate)
    return candidate if replacement is not None and replacement.pk == quote.pk else None


def client_quotes_visible(quote) -> bool:
    """Тот же ответ, что `client_quotes_q`, для одной записи."""
    code = quote.status.code if quote.status else None
    return code in CLIENT_QUOTE_STATUSES and bool(quote.public_access_token)


def client_contracts_q() -> Q:
    """Договоры, которые видит клиент: на подписи и подписанные."""
    return Q(status__code__in=CLIENT_CONTRACT_STATUSES)


def client_contracts_visible(contract) -> bool:
    code = contract.status.code if contract.status else None
    return code in CLIENT_CONTRACT_STATUSES


def client_invoices_q() -> Q:
    """Счета, которые видит клиент: переданные ему через окно «Отправка» (`sent_to_client_at`; выставление признак не
    ставит), не черновик и с понятным сроком (срок или дата выставления — контракту нужен `due_date`)."""
    return (
        Q(sent_to_client_at__isnull=False)
        & ~Q(status__code=InvoiceStatusCode.DRAFT)
        & (Q(due_date__isnull=False) | Q(issued_at__isnull=False))
    )


def client_invoices_visible(invoice) -> bool:
    code = invoice.status.code if invoice.status else None
    return (
        invoice.sent_to_client_at is not None
        and code != InvoiceStatusCode.DRAFT
        and (invoice.due_date is not None or invoice.issued_at is not None)
    )


def act_status(act) -> str:
    """`SIGNED` — `accepted`; возвращённый клиентом акт ERP хранит черновиком с причиной — `returned`."""
    code = act.status.code if act.status else None
    if code == ActStatusCode.SIGNED:
        return "accepted"
    if code == ActStatusCode.ISSUED:
        return "issued"
    if code in (None, ActStatusCode.DRAFT) and act.rejection_reason:
        return "returned"
    raise ValueError(f"акт в статусе {code} клиенту не показывается")


def act_issued_at(act) -> datetime.datetime:
    """Контракту нужен момент выпуска (date-time): подпись исполнителя, иначе дата выпуска, иначе создание."""
    if act.issuer_signed_at:
        return act.issuer_signed_at
    if act.issued_at:
        return timezone.make_aware(datetime.datetime.combine(act.issued_at, datetime.time.min))
    return act.created_at


# ── Документы ────────────────────────────────────────────────────────────────────────────────────

_DOCUMENT_KINDS = {"contract", "invoice", "act", "quote", "specification", "waybill", "receipt"}


def document_kind(document) -> str:
    template = document.template
    code = template.kind.code.lower() if template and template.kind_id else "other"
    return code if code in _DOCUMENT_KINDS else "other"


def document_size(document) -> int:
    if not document.pdf_file:
        return 0
    try:
        return int(document.pdf_file.size)
    except (OSError, ValueError):
        return 0

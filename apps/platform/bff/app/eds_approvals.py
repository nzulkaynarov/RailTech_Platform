"""Сборка экранов «КП на одобрение» и «На согласовании» (контракт BFF 0.24.0, тег `eds-approvals`).

BFF не решает: маршрут, шаги, чек-лист КП и `allowed_decisions` приходят из EDS; здесь — вызовы с
токеном доступа EDS, состав КП, доступность каналов и итог отправки из ERP (частичный ответ
`sources`), вырезание полей `cost_margin` и перевод ошибок решения (`not_your_step`, `route_closed`,
`checklist_not_green`).

D17G-2 (гейт D1-7): каналы отправки — по фактическим контактам клиента, их проверяет ERP
(`channel_availability` КП, те же правила, что у автоотправки), «почта настроена» — CRM. Прежде BFF
искал контакт по `deal.client` (это пользователь ERP, а не контакт) и почти всегда писал «контакт
не получен». Отчёт по каналам после одобрения — из `send_report` КП ERP.
"""

import asyncio
import datetime as dt
import re
from collections.abc import Awaitable
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal
from urllib.parse import quote

from pydantic import ValidationError

from app.deal_number_live import live_deal_number, number_of
from app.deps import Authed
from app.doc_numbers import DOC_NUMBER_RE
from app.eds_documents import API, EdsProxy, eds_error
from app.errors import PlatformError, backend_code, backend_unavailable, from_backend
from app.feeds.feed import Feed
from app.feeds.lang import signing_title, tr
from app.feeds.models import StepCode
from app.feeds.numbers import deal_step, request_path
from app.rbac import allows, strip_restricted
from app.refusal import forbidden_for, who_can_of
from app.schemas_eds_approvals import (
    MEMO_KINDS,
    Channel,
    DeliveryReason,
    DeliveryStatus,
    MemoApprovalCard,
    MemoApprovalPage,
    MemoApprovalRow,
    OnBehalfRecord,
    QuoteApprovalCard,
    QuoteApprovalPage,
    QuoteApprovalRow,
    QuoteCalculator,
    QuoteChannelReasons,
    QuoteChannels,
    QuoteChecklistLine,
    QuoteClientComment,
    QuoteClientDecision,
    QuoteClientLink,
    QuoteDelivery,
    QuoteDeliveryLine,
    QuoteHandedOver,
    QuoteInternal,
    QuoteLetterRef,
    QuoteLine,
    QuoteLineMismatch,
    QuoteMailDocument,
    QuoteRequestRef,
    QuoteTotals,
    RawApproval,
    RawDocument,
    RawListItem,
    RawPage,
    SigningApprovalPage,
    SigningApprovalRow,
    SigningDocument,
    parse,
    person,
    route_step,
)
from app.schemas_eds_documents import (
    EdsDealRef,
    EdsDecision,
    EdsFile,
    EdsMoney,
    EdsPerson,
    QuoteLifecycle,
)
from app.schemas_item_ref import item_ref
from app.schemas_signing_block import to_bar, to_block

UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
# Номер КП и служебной записки — без разбора префикса (`app.doc_numbers`): вид решает реестр.
QUOTE_NUMBER_RE = DOC_NUMBER_RE
MEMO_NUMBER_RE = DOC_NUMBER_RE

# Поля снимка КП и чек-листа с экономикой: без группы `cost_margin` вырезаются до разбора.
MARGIN_RULES = {"cost_margin": ("cost", "margin_amount", "margin_pct", "min_margin_pct")}
ENRICH_PARALLEL = 8
_STAGES: tuple[StepCode, ...] = (
    "REQUEST",
    "RESOLUTION",
    "CALCULATION",
    "QUOTE",
    "CONTRACT",
    "PAYMENT",
    "DONE",
)
_SOFT = (403, 404, 503)  # источник не дал данных — строка остаётся без обогащения


def not_found(what: str) -> PlatformError:
    return PlatformError(
        "NOT_FOUND",
        what,
        status_code=404,
        source="eds",
        details={"backend_status": 404},
    )


def decision_error(response: Any) -> PlatformError:
    """Ошибка решения EDS в формате `Error`; к подкоду добавляются коды красных строк чек-листа."""
    error = eds_error(response)
    try:
        body = response.json()
    except ValueError:
        body = {}
    raw = body.get("details") if isinstance(body, dict) else None
    failed = raw.get("failed") if isinstance(raw, dict) else None
    if isinstance(failed, list):
        details = error.body.details or {}
        details["failed"] = [str(code) for code in failed]
        error.body.details = details
    return error


async def soft[T](call: Awaitable[T]) -> T | None:
    """Вызов, чей отказ не роняет экран (403, 404, недоступность): `None`."""
    try:
        result = await call
    except PlatformError as exc:
        if exc.status_code in _SOFT:
            return None
        raise
    return result


def money(value: Any, currency: Any) -> EdsMoney | None:
    """Сумма EDS (`Amount`) как `EdsMoney`; нулевая или нечисловая — нет суммы."""
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"), ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return None
    if amount <= 0 or not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
        return None
    return EdsMoney(amount=f"{amount:.2f}", currency=currency)


def _dec(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value)) if value not in (None, "") else None
    except InvalidOperation:
        return None


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _plain(value: Decimal) -> str:
    return f"{value:.2f}"


# --- списки --------------------------------------------------------------------------------------


async def _page(
    proxy: EdsProxy,
    templates: list[str],
    *,
    mine: bool,
    status: list[str],
    cursor: str | None,
    limit: int,
) -> RawPage:
    params: dict[str, Any] = {
        "mine": "true" if mine else "false",
        "template": templates,
        "limit": limit,
    }
    if status:
        params["status"] = status
    if cursor:
        params["cursor"] = cursor
    return parse(RawPage, await proxy.request("GET", f"{API}/approvals", params=params), "page")


async def _gather[T](items: list[Any], load: Any) -> list[T | None]:
    sem = asyncio.Semaphore(ENRICH_PARALLEL)

    async def one(item: Any) -> T | None:
        async with sem:
            return await soft(load(item))

    return list(await asyncio.gather(*(one(i) for i in items)))


async def quote_page(
    authed: Authed,
    proxy: EdsProxy,
    *,
    mine: bool,
    status: list[str],
    cursor: str | None,
    limit: int,
) -> QuoteApprovalPage:
    page = await _page(proxy, ["quote"], mine=mine, status=status, cursor=cursor, limit=limit)

    async def detail(item: RawListItem) -> RawApproval:
        return parse(
            RawApproval, await proxy.request("GET", f"{API}/approvals/{item.id}"), "approval"
        )

    details = await _gather(page.items, detail)
    feed = Feed(authed)
    semaphore = asyncio.Semaphore(ENRICH_PARALLEL)

    async def lifecycle(full: RawApproval | None) -> tuple[QuoteLifecycle | None, int | None]:
        async with semaphore:
            return await _state_of(feed, full)

    states = await asyncio.gather(*(lifecycle(full) for full in details))
    rows: list[QuoteApprovalRow] = []
    for item, full, (state, replaced) in zip(page.items, details, states, strict=True):
        snap = full.quote if full else None
        rows.append(
            QuoteApprovalRow(
                id=item.id,
                number=item.object.quote_number or item.title,
                version=item.object.quote_version or 1,
                superseded_by=item.object.superseded_by_version or replaced,
                request_number=item.object.deal_number,
                client_name=snap.client_name if snap else None,
                total=money(snap.total, snap.currency) if snap else None,
                due=snap.due if snap else None,
                status=item.status,
                quote_state=state,
                can_decide=full.can_decide if full else False,
                outgoing_number=full.outgoing_number if full else None,
                created_at=item.created_at,
            )
        )
    return QuoteApprovalPage(items=rows, next_cursor=page.next_cursor)


#: Права EDS шагов визы маршрута подписи (ADR-0025): шаг с таким исполнителем — виза, иначе подпись.
VISA_PERMISSIONS = frozenset({"approvals.visa_finance", "approvals.visa_legal"})


def _step_name(permission: str | None, label: Any) -> str:
    """Name of the current step in the viewer's language; EDS stores the label in Russian."""
    if permission == "approvals.visa_finance":
        return tr("Виза: финансы", "Viza: moliya", "Visa: finance")
    if permission == "approvals.visa_legal":
        return tr("Виза: право", "Viza: huquq", "Visa: legal")
    return tr("Подписать", "Imzolaş", "Sign") if label in (None, "", "Подписать") else str(label)


async def signing_page(proxy: EdsProxy) -> SigningApprovalPage:
    """Открытые шаги маршрута подписи текущего сотрудника (SIGN-4, FX-10; ADR-0025 — визы, затем
    подпись)."""
    data = await proxy.request(
        "GET",
        f"{API}/approvals",
        params={"mine": "true", "template": ["signing"], "status": ["open"], "limit": 100},
    )
    rows = []
    for item in data.get("items", []):
        obj = item.get("object") or {}
        tiyins = obj.get("signing_amount_tiyins")
        step = item.get("current_step") or {}
        permission = (step.get("assignee") or {}).get("permission")
        rows.append(
            SigningApprovalRow(
                id=item["id"],
                kind=obj["signing_kind"],
                action="visa" if permission in VISA_PERMISSIONS else "sign",
                step=_step_name(permission, step.get("label")),
                number=obj["signing_number"],
                title=signing_title(obj["signing_kind"], obj["signing_number"]),
                amount=f"{Decimal(tiyins) / 100:.2f}" if tiyins is not None else None,
                currency=obj.get("signing_currency"),
                created_at=item["created_at"],
                block=to_block(item.get("block")),
                signature_bar=to_bar(item.get("signature_bar")),
                held_by=(item.get("held_by") or {}).get("full_name"),
                visa_bars_signature=item.get("visa_bars_signature") is True,
            )
        )
    return SigningApprovalPage(items=rows)


#: Path of each signable document in ERP and of its PDF (CONTRACT-SIGN-1).
_SIGNING_ERP = {"quote": "quotes", "contract": "contracts", "invoice": "invoices", "act": "acts"}


def _takes_part(route: dict[str, Any], user_id: int) -> bool:
    """The step waits for this employee, or one of the steps names them."""
    if route.get("can_decide"):
        return True
    return any(
        (step.get(field) or {}).get("crm_user_id") == user_id
        for step in route.get("steps") or []
        for field in ("assignee", "decided_by")
    )


async def _signing_object(authed: Authed, proxy: EdsProxy, approval_id: str) -> tuple[str, int]:
    """Kind and ERP id of a route's document, for a participant or a reader of projects."""
    route = await proxy.request("GET", f"{API}/approvals/{approval_id}")
    if not allows(authed.access, "eds.projects") and not (
        isinstance(route, dict) and _takes_part(route, int(authed.data.user_id))
    ):
        raise await forbidden_for(authed.call, "eds.projects", "read")
    obj = route.get("object") if isinstance(route, dict) else None
    obj = obj if isinstance(obj, dict) else {}
    kind, object_id = obj.get("signing_kind"), obj.get("signing_object_id")
    if kind not in _SIGNING_ERP or not isinstance(object_id, int):
        raise not_found("Документ не найден.")
    return kind, object_id


async def signing_document(authed: Authed, proxy: EdsProxy, approval_id: str) -> SigningDocument:
    from app.eds_projects import project_error

    kind, object_id = await _signing_object(authed, proxy, approval_id)
    response = await authed.call(
        "erp", "GET", f"/api/v1/crm/{_SIGNING_ERP[kind]}/{object_id}/signing-card/"
    )
    if response.status_code != 200:
        raise project_error(response)
    try:
        return SigningDocument.model_validate({**response.json(), "kind": kind})
    except ValueError as exc:
        raise backend_unavailable("erp", "bad_response") from exc


async def signing_file_path(
    authed: Authed, proxy: EdsProxy, approval_id: str
) -> tuple[str, str, int]:
    kind, object_id = await _signing_object(authed, proxy, approval_id)
    base = f"/api/v1/crm/{_SIGNING_ERP[kind]}/{object_id}"
    # SIGN-NEXT-1: a contract is shown as it will be signed, not as the stored «ПРОЕКТ» draft.
    tails = {"quote": "export/?export_format=pdf", "contract": "signing-pdf/"}
    tail = tails.get(kind, "download-pdf/")
    return f"{base}/{tail}", kind, object_id


async def memo_page(
    proxy: EdsProxy, *, mine: bool, status: list[str], cursor: str | None, limit: int
) -> MemoApprovalPage:
    page = await _page(
        proxy, list(MEMO_KINDS), mine=mine, status=status, cursor=cursor, limit=limit
    )
    items = [i for i in page.items if i.object.document_id and i.template in MEMO_KINDS]

    async def document(item: RawListItem) -> RawDocument:
        return parse(
            RawDocument,
            await proxy.request("GET", f"{API}/documents/{item.object.document_id}"),
            "document",
        )

    async def detail(item: RawListItem) -> RawApproval:
        return parse(
            RawApproval, await proxy.request("GET", f"{API}/approvals/{item.id}"), "approval"
        )

    docs = await _gather(items, document)
    # `can_decide` — слово EDS по маршруту (`GET /approvals/{id}`), BFF его не вычисляет.
    routes = await _gather(items, detail)
    rows: list[MemoApprovalRow] = []
    for item, doc, route in zip(items, docs, routes, strict=True):
        kind: Any = item.template
        rows.append(
            MemoApprovalRow(
                id=str(item.object.document_id),
                approval_id=item.id,
                number=item.object.number,
                kind=kind,
                subject=doc.subject if doc else item.title,
                author=person(doc.author) if doc else None,
                amount=money(doc.amount.amount, doc.amount.currency)
                if doc and doc.amount
                else None,
                due_date=doc.due_date if doc else None,
                status=item.status,
                step_label=item.current_step.label if item.current_step else None,
                can_decide=route.can_decide if route else False,
                created_at=item.created_at,
            )
        )
    return MemoApprovalPage(items=rows, next_cursor=page.next_cursor)


# --- адресация -----------------------------------------------------------------------------------


async def registry_ids(proxy: EdsProxy, number: str, kind: str | None) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"number": number, "limit": 20}
    if kind:
        params["kind"] = kind
    body = await proxy.request("GET", f"{API}/registry", params=params)
    items = body.get("items") if isinstance(body, dict) else None
    return [
        i
        for i in items or []
        if isinstance(i, dict) and number in (i.get("number"), i.get("previous_number"))
    ]


async def quote_route_id(proxy: EdsProxy, ref: str) -> str:
    if UUID_RE.match(ref):
        return ref.lower()
    if not QUOTE_NUMBER_RE.match(ref):
        raise not_found("КП не найдено.")
    found = [i for i in await registry_ids(proxy, ref, "quote") if i.get("kind") == "quote"]
    if not found:
        raise not_found("КП не найдено.")
    # У номера несколько версий: открытая (ждёт решения), иначе самая свежая.
    found.sort(key=lambda i: str(i.get("registered_at") or ""), reverse=True)
    chosen = next((i for i in found if i.get("status") == "open"), found[0])
    return str(chosen["id"])


async def memo_document_id(proxy: EdsProxy, ref: str) -> str:
    if UUID_RE.match(ref):
        return ref.lower()
    if not MEMO_NUMBER_RE.match(ref):
        raise not_found("Документ не найден.")
    for item in await registry_ids(proxy, ref, None):
        if item.get("kind") in MEMO_KINDS:
            return str(item["id"])
    raise not_found("Документ не найден.")


# --- карточка КП ---------------------------------------------------------------------------------


def _lines(erp_quote: dict[str, Any]) -> list[QuoteLine]:
    lines: list[QuoteLine] = []
    for raw in erp_quote.get("items") or []:
        if not isinstance(raw, dict) or raw.get("display_type", "ITEM") != "ITEM":
            continue
        name = next(
            (
                t
                for k in ("name_canonical", "product_name", "imported_raw_name")
                if (t := _text(raw.get(k)))
            ),
            "—",
        )
        asked = _text(raw.get("imported_raw_name"))
        mismatch = [
            QuoteLineMismatch(unit=str(m["unit"]), asked=str(m["asked"]), card=str(m["card"]))
            for m in raw.get("match_mismatch") or []
            if isinstance(m, dict) and {"unit", "asked", "card"} <= m.keys()
        ]
        # ADR-0027 п. 9: количество дробное (12.5); целым его не считаем — иначе строка «0»
        # и сумма 0
        qty_raw = raw.get("quantity")
        qty = (
            Decimal(str(qty_raw))
            if isinstance(qty_raw, int | float) and not isinstance(qty_raw, bool)
            else Decimal(0)
        )
        price = _dec(raw.get("final_price_excl_vat")) or Decimal(0)
        lead = raw.get("lead_time_days")
        lines.append(
            QuoteLine(
                position=len(lines) + 1,
                name=name,
                asked_name=asked if asked and asked != name and raw.get("item") else None,
                mismatch=mismatch,
                item=item_ref(raw.get("item")),
                quantity=float(qty),
                unit=_text(raw.get("unit")) or _text(raw.get("product_uom")),
                unit_price=_plain(price),
                # как в ERP/PDF/портале: half-up до копейки (f"{:.2f}" даёт half-even)
                amount=_plain((price * qty).quantize(Decimal("0.01"), ROUND_HALF_UP)),
                lead_time_days=lead
                if isinstance(lead, int) and not isinstance(lead, bool)
                else None,
                optional=raw.get("is_optional") is True,
            )
        )
    return lines


def _client_comments(erp_quote: dict[str, Any] | None) -> list[QuoteClientComment]:
    """Комментарии клиента к КП из ERP (кабинет, B-CABFIX-1); битые записи пропускаются."""
    found: list[QuoteClientComment] = []
    for raw in (erp_quote or {}).get("client_comments") or []:
        if not isinstance(raw, dict):
            continue
        try:
            found.append(
                QuoteClientComment(
                    author="manager" if raw.get("author") == "manager" else "client",
                    author_name=_text(raw.get("author_name")),
                    text=str(raw.get("text") or ""),
                    created_at=raw.get("created_at"),
                )
            )
        except ValidationError:
            continue
    return found


def _totals(erp_quote: dict[str, Any]) -> QuoteTotals | None:
    total = _dec(erp_quote.get("total_incl_vat"))
    currency = erp_quote.get("quote_currency")
    if total is None or not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
        return None
    subtotal = _dec(erp_quote.get("subtotal_excl_vat"))
    vat = _dec(erp_quote.get("vat_amount"))
    rate = _dec(erp_quote.get("vat_rate"))
    return QuoteTotals(
        currency=currency,
        subtotal=_plain(subtotal) if subtotal is not None else None,
        vat_rate=f"{rate.normalize():f}" if rate is not None else None,
        vat_amount=_plain(vat) if vat is not None else None,
        total=_plain(total),
    )


CHANNEL_ORDER: tuple[Channel, ...] = ("telegram", "cabinet", "email")
SMTP_READY_PATH = "/api/v1/integrations/smtp/ready"
# Коды ERP (проверки каналов `quote_auto_send._CHECKS`, гейты отправки) -> причины контракта.
_ERP_REASONS: dict[str, DeliveryReason] = {
    "CONTACT_TELEGRAM_REQUIRED": "no_telegram",
    "CLIENT_NOT_IN_CRM": "client_not_in_crm",
    "CABINET_NOT_INVITED": "no_cabinet",
    "CONTACT_EMAIL_REQUIRED": "no_email",
    "QUOTE_BELOW_COST": "below_cost",
    "FX_RATE_MISSING": "fx_missing",
    "QUOTE_HAS_UNPRICED_LINES": "unpriced_lines",
    "BELOW_FLOOR_JUSTIFICATION_REQUIRED": "below_floor",
    "QUOTE_NOT_CLAIMED": "not_claimed",
    "RECIPIENT_REQUIRED": "no_recipient",
}
_STATES: dict[str, Literal["ready", "sent", "closed"]] = {
    "READY_TO_SEND": "ready",
    "SENT": "sent",
    "APPROVED": "closed",
    "REJECTED": "closed",
}
_RESENDABLE: frozenset[DeliveryStatus] = frozenset({"failed", "skipped", "not_selected", "unknown"})


_LIFECYCLE: dict[str, QuoteLifecycle] = {
    "WITHDRAWN": "withdrawn",
    "SENT": "sent",
    "APPROVED": "accepted",
    "REJECTED": "declined",
    "EXPIRED": "expired",
    "CLOSED": "closed",
}


def quote_lifecycle(route_status: str, erp_quote: dict[str, Any] | None) -> QuoteLifecycle | None:
    """КП-СТАТУС: одно слово состояния КП. «Одобрено» — только пока КП не ушло клиенту; дальше слово
    даёт статус КП в ERP (отправлено, принято, отклонено, истекло, закрыто)."""
    if route_status != "approved" or erp_quote is None:
        return None
    return _LIFECYCLE.get(str(erp_quote.get("status_code") or ""))


async def _state_of(
    feed: Feed, raw: RawApproval | None
) -> tuple[QuoteLifecycle | None, int | None]:
    """Состояние КП ERP для одобренного маршрута и версия, которая её заменила (до отправки
    «Исправить» или после отзыва): у заменённой версии слова «Закрыто с заявкой» нет, только
    «Заменена версией N». Нет КП или источник молчит — `(None, None)`."""
    quote_id = raw.object.erp_quote_id if raw else None
    if raw is None or raw.template != "quote" or raw.status != "approved" or quote_id is None:
        return None, None
    erp_quote = await feed.get("erp", f"/api/v1/crm/quotes/{quote_id}/", ttl=15)
    if not isinstance(erp_quote, dict):
        return None, None
    erp_version = erp_quote.get("version")
    version = raw.object.quote_version
    if isinstance(erp_version, int) and version and erp_version != version:
        # Маршрут заменённой версии: статус КП ERP относится к другой версии (слово — «Заменена N»)
        return None, None
    replaced = erp_quote.get("superseded_by_version")
    if isinstance(replaced, int):
        return None, replaced
    return quote_lifecycle(raw.status, erp_quote), None


async def lifecycle_by_route(
    authed: Authed, proxy: EdsProxy, route_ids: list[str]
) -> dict[str, tuple[QuoteLifecycle | None, int | None]]:
    """Состояние КП после отправки для одобренных маршрутов реестра: маршрут EDS -> КП ERP.
    Нет доступа или источник молчит — маршрута в ответе нет, остаётся слово статуса маршрута."""
    feed = Feed(authed)
    semaphore = asyncio.Semaphore(ENRICH_PARALLEL)

    async def one(route_id: str) -> tuple[str, tuple[QuoteLifecycle | None, int | None]]:
        async with semaphore:
            try:
                raw = parse(
                    RawApproval,
                    await proxy.request("GET", f"{API}/approvals/{route_id}"),
                    "approval",
                )
                return route_id, await _state_of(feed, raw)
            except PlatformError as exc:
                if exc.status_code in _SOFT:
                    return route_id, (None, None)
                raise

    found = await asyncio.gather(*(one(i) for i in route_ids))
    return {route_id: pair for route_id, pair in found if pair != (None, None)}


def erp_reason(code: object, detail: object = None) -> DeliveryReason:
    """Код ERP -> причина контракта; недоставленное письмо — по причине почтового сервиса."""
    if code == "EMAIL_DELIVERY_FAILED":
        return "mail_not_configured" if detail == "smtp_not_configured" else "mail_failed"
    return _ERP_REASONS.get(str(code), "send_failed")


def _mail_documents(erp_quote: dict[str, Any] | None) -> list[QuoteMailDocument]:
    """Документы позиций КП, видимые клиенту (ERP `mail_documents`): пусто, если ERP их не отдал."""
    rows = erp_quote.get("mail_documents") if erp_quote else None
    found: list[QuoteMailDocument] = []
    for row in rows if isinstance(rows, list) else []:
        try:
            found.append(QuoteMailDocument.model_validate(row))
        except ValidationError:
            continue
    return found


def _channels(erp_quote: dict[str, Any] | None, mail_ready: bool | None) -> QuoteChannels | None:
    """Доступность каналов из ERP (`channel_availability`) и CRM (почта настроена; `None` —
    не узнали)."""
    found = erp_quote.get("channel_availability") if erp_quote else None
    if not isinstance(found, dict):
        return None
    reasons: dict[str, DeliveryReason | None] = dict.fromkeys(CHANNEL_ORDER)
    for row in found.get("channels") or []:
        if not isinstance(row, dict) or row.get("channel") not in reasons:
            continue
        if row.get("available") is not True:
            reasons[row["channel"]] = erp_reason(row.get("reason"))
    if reasons["email"] is None and mail_ready is False:
        reasons["email"] = "mail_not_configured"
    return QuoteChannels(
        contact_name=_text(found.get("contact_name")),
        company_id=found.get("company_id") if isinstance(found.get("company_id"), int) else None,
        contact_id=found.get("contact_id") if isinstance(found.get("contact_id"), int) else None,
        contact_archived=found.get("contact_archived") is True,
        from_name=_text(found.get("from_name")),
        signature_executor_id=(
            found["signature_executor_id"]
            if isinstance(found.get("signature_executor_id"), int)
            else None
        ),
        language=_text(found.get("language")),
        contact_email=_text(found.get("contact_email")),
        reply_to=[str(a) for a in found.get("reply_to") or [] if isinstance(a, str) and a],
        reply_to_company_mailbox=found.get("reply_to_company_mailbox") is True,
        telegram=reasons["telegram"] is None,
        cabinet=reasons["cabinet"] is None,
        email=reasons["email"] is None,
        reasons=QuoteChannelReasons.model_validate(reasons),
    )


def _line_status(
    channel: Channel,
    state: Literal["ready", "sent", "closed"],
    report: dict[str, Any],
    channels: QuoteChannels | None,
) -> tuple[DeliveryStatus, DeliveryReason | None]:
    skipped = {
        item.get("channel"): item for item in report.get("skipped") or [] if isinstance(item, dict)
    }
    sent_via = report.get("sent_via") or []
    if channel in skipped:
        item = skipped[channel]
        reason = erp_reason(item.get("reason"), item.get("detail"))
        return ("failed" if item.get("reason") == "EMAIL_DELIVERY_FAILED" else "skipped"), reason
    if channel in sent_via and channel != "cabinet":
        if channel == "email" and not report.get("email_sent_at"):
            return "pending", None
        return "sent", None
    error = report.get("error")
    if error and channel in (report.get("requested") or []) and channel not in sent_via:
        return "failed", erp_reason(error)
    if channel == "cabinet" and state != "ready":
        # The cabinet shows an issued quote to the client only if the client can sign in (ERP
        # `channel_availability`: logged in or invitation delivered), so the line follows the live
        # availability, not the fact that ERP listed the channel in `sent_via`.
        if channels is None:
            return "unknown", None
        if not channels.cabinet:
            return "skipped", channels.reasons.cabinet
        return "published", None
    if not report and state != "ready":
        return "unknown", None
    if channels is not None and not getattr(channels, channel):
        # Not requested and unavailable: the reason is the real one, not «not chosen».
        return "skipped", getattr(channels.reasons, channel)
    return "not_selected", None


def _delivery(
    route_status: str,
    erp_quote: dict[str, Any] | None,
    channels: QuoteChannels | None,
    may_send: bool,
    approval_id: str,
) -> QuoteDelivery | None:
    """Отчёт об отправке одобренного КП по каналам (ERP `send_report`, D17G-2)."""
    if route_status != "approved" or erp_quote is None:
        return None
    state = _STATES.get(str(erp_quote.get("status_code") or ""))
    if state is None:
        return None
    raw_report = erp_quote.get("send_report")
    report: dict[str, Any] = raw_report if isinstance(raw_report, dict) else {}
    # WAY-OUT-3: a revoked or expired client link is sent again by the same channel rules.
    link = erp_quote.get("client_link")
    link_dead = isinstance(link, dict) and link.get("state") in ("revoked", "expired")
    lines: list[QuoteDeliveryLine] = []
    for channel in CHANNEL_ORDER:
        status, reason = _line_status(channel, state, report, channels)
        can = (
            may_send
            and state != "closed"
            and channel != "cabinet"
            and (status in _RESENDABLE or (link_dead and status == "sent"))
            # WAY-OUT-3: with a dead link only mail is offered — Telegram gets a personal link only
            # when the contact also has an e-mail address, and then mail is offered anyway
            and not (link_dead and channel == "telegram")
            and channels is not None
            and bool(getattr(channels, channel))
        )
        lines.append(QuoteDeliveryLine(channel=channel, status=status, reason=reason, can_send=can))
    error = report.get("error")
    return QuoteDelivery(
        state=state,
        lines=lines,
        error=erp_reason(error) if error else None,
        can_hand_over=may_send and state == "ready",
        handed_over=_handed_over(report.get("handed_over"), approval_id),
        send_who_can=who_can_of(erp_quote.get("send_who_can")) or [],
    )


def hand_over_url(approval_id: str) -> str:
    return f"/api/v1/eds/quotes/{approval_id}/hand-over/file"


def _handed_over(raw: Any, approval_id: str) -> QuoteHandedOver | None:
    """Запись ERP «передано клиенту вне системы» (`send_report.handed_over`) — в контракт."""
    if not isinstance(raw, dict) or not raw.get("how"):
        return None
    try:
        return QuoteHandedOver.model_validate(
            {
                "how": raw.get("how"),
                "to_name": raw.get("to_name") or "",
                "occurred_on": raw.get("occurred_on") or None,
                "note": _text(raw.get("note")),
                "staff_name": _text(raw.get("recorded_by_name")),
                "file_name": _text(raw.get("file_name")),
                "file_url": hand_over_url(approval_id) if raw.get("file_attachment_id") else None,
            }
        )
    except ValidationError:
        return None


_DECISION_STATES: dict[str, Literal["awaiting", "accepted", "rejected", "expired", "withdrawn"]] = {
    "WITHDRAWN": "withdrawn",
    "SENT": "awaiting",
    "APPROVED": "accepted",
    "REJECTED": "rejected",
    "EXPIRED": "expired",
}


def evidence_url(approval_id: str) -> str:
    return f"/api/v1/eds/quotes/{approval_id}/client-decision/evidence"


def _recorded_by_staff(raw: Any, approval_id: str) -> OnBehalfRecord | None:
    if not isinstance(raw, dict) or not raw.get("channel"):
        return None
    try:
        return OnBehalfRecord.model_validate(
            {
                "staff_name": _text(raw.get("recorded_by_name")),
                "channel": raw.get("channel"),
                "counterparty_person": raw.get("counterparty_person") or "",
                "occurred_on": raw.get("occurred_on") or None,
                "comment": _text(raw.get("comment")),
                "evidence_name": _text(raw.get("evidence_name")),
                "evidence_url": evidence_url(approval_id)
                if raw.get("evidence_attachment_id")
                else None,
            }
        )
    except ValidationError:
        return None


def _client_decision(
    erp_quote: dict[str, Any] | None, approval_id: str, may_record: bool, may_withdraw: bool = False
) -> QuoteClientDecision | None:
    """Решение клиента по отправленному КП (A1): статус ERP, атрибуция записи сотрудником, можно ли
    записать (решает ERP: `can_record_client_decision` — SENT и право `deal.manage`)."""
    if erp_quote is None:
        return None
    state = _DECISION_STATES.get(str(erp_quote.get("status_code") or ""))
    if state is None:
        return None
    staff = _recorded_by_staff(erp_quote.get("client_decision"), approval_id)
    decided_at = None
    if state != "awaiting":
        decided_at = (staff and (erp_quote.get("client_decision") or {}).get("recorded_at")) or (
            erp_quote.get("approved_at") if state == "accepted" else None
        )
    reason = _text(erp_quote.get("client_reject_reason")) if state == "rejected" else None
    withdrawn_by = None
    if state == "withdrawn":
        # «Отозвано нами»: причина, кто и когда — из журнала КП (ERP `withdrawn`), не отказ клиента
        withdrawn = erp_quote.get("withdrawn")
        withdrawn = withdrawn if isinstance(withdrawn, dict) else {}
        reason = _text(withdrawn.get("reason"))
        withdrawn_by = _text(withdrawn.get("by_name"))
        decided_at = withdrawn.get("at")
    return QuoteClientDecision(
        state=state,
        decided_at=decided_at,
        reason=reason,
        recorded_by_staff=staff,
        can_record=bool(
            may_record and state == "awaiting" and erp_quote.get("can_record_client_decision")
        ),
        withdrawn_by=withdrawn_by,
        can_withdraw=bool(may_withdraw and state == "awaiting" and erp_quote.get("can_withdraw")),
        erp_quote_id=erp_quote.get("id") if isinstance(erp_quote.get("id"), int) else None,
    )


def _client_link(erp_quote: dict[str, Any] | None, may_revoke: bool) -> QuoteClientLink | None:
    """Ссылка клиента на КП (ДК-1): факты ERP; «Отозвать» — пока действует и есть право."""
    link = erp_quote.get("client_link") if erp_quote else None
    states = ("none", "active", "revoked", "expired", "superseded")
    if not isinstance(link, dict) or link.get("state") not in states:
        return None
    return QuoteClientLink(
        state=link["state"],
        recipient_hint=_text(link.get("recipient_hint")),
        expires_at=link.get("expires_at"),
        first_opened_at=link.get("first_opened_at"),
        last_opened_at=link.get("last_opened_at"),
        can_revoke=bool(may_revoke and link["state"] == "active"),
        # WAY-OUT: a new link comes with a new send, and a quote is sent only while it waits for one
        new_link_possible=_STATES.get(str((erp_quote or {}).get("status_code") or ""))
        in ("ready", "sent"),
    )


def _stage(deal: dict[str, Any] | None) -> StepCode:
    """«КП» — пока заявка в ERP не ушла дальше (договор, оплата, выполнено) или не закрыта."""
    if deal is None:
        return "QUOTE"
    step = deal_step(deal)
    if step == "LOST":
        return "LOST"
    if step in _STAGES and _STAGES.index(step) > _STAGES.index("QUOTE"):
        return step
    return "QUOTE"


def _request_path(number: str) -> str:
    """Заявка КП — рабочий экран заявки (B-UIA-1, `feeds.numbers.request_path`)."""
    return request_path(number)


async def _letter(proxy: EdsProxy, deal_number: str | None) -> QuoteLetterRef | None:
    if not deal_number:
        return None
    body = await soft(
        proxy.request("GET", f"{API}/letters", params={"q": deal_number, "limit": 10})
    )
    items = body.get("items") if isinstance(body, dict) else None
    best: dict[str, Any] | None = None
    for item in items or []:
        links = item.get("links") if isinstance(item, dict) else None
        if not isinstance(links, dict) or links.get("deal_number") != deal_number:
            continue
        if best is None or str(item.get("received_at")) > str(best.get("received_at")):
            best = item
    number = best.get("number") if best else None
    if not isinstance(number, str):
        return None
    return QuoteLetterRef(number=number, path=f"/eds/inbox/{quote(number, safe='')}")


def _date_or_none(value: Any) -> dt.date | None:
    """Дата из ответа ERP (`YYYY-MM-DD`); нет или не дата — `None`."""
    try:
        return dt.date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


async def quote_card(authed: Authed, proxy: EdsProxy, body: Any) -> QuoteApprovalCard:
    """Карточка КП: маршрут EDS + состав КП, заявка и контакт клиента из ERP."""
    show = "cost_margin" in authed.fields
    raw = parse(RawApproval, strip_restricted(body, authed.fields, MARGIN_RULES), "approval")
    if raw.template != "quote" or raw.object.erp_quote_id is None:
        raise not_found("КП не найдено.")
    feed = Feed(authed)
    quote_id, deal_id = raw.object.erp_quote_id, raw.object.erp_deal_id
    erp_quote, deal, letter, smtp = await asyncio.gather(
        feed.get("erp", f"/api/v1/crm/quotes/{quote_id}/"),
        feed.get("erp", f"/api/v1/crm/deals/{deal_id}/") if deal_id is not None else _none(),
        _letter(proxy, raw.object.deal_number),
        feed.peek("crm", SMTP_READY_PATH, ttl=30),
    )
    erp_quote = erp_quote if isinstance(erp_quote, dict) else None
    # Комментарии клиента — у объекта КП, а не у редакции: видны и тогда, когда строки ERP скрыты
    # ниже.
    comments = _client_comments(erp_quote)
    version = raw.object.quote_version
    erp_version = erp_quote.get("version") if erp_quote else None
    if erp_quote and isinstance(erp_version, int) and version and erp_version != version:
        # У ERP уже другая версия КП (версия маршрута EDS — `Quote.version` ERP, D26G-2): строки
        # заменённой версии не показываем — только снимок EDS.
        erp_quote = None
    deal = deal if isinstance(deal, dict) else None
    channels = _channels(erp_quote, _mail_ready(smtp))
    may_send = erp_quote is not None and erp_quote.get("can_send") is True
    may_send = may_send and allows(authed.access, "crm.clients", "full")

    snap = raw.quote
    number = raw.object.quote_number or raw.title
    title = _text(deal.get("title")) if deal else None
    # Подпись — номер заявки, как его дал EDS (после принятия КП ERP зовёт сделку PRJ-…,
    # а в карточке КП остаётся заявка); адрес — по текущему номеру из ERP,
    # нет ответа — по сохранённому.
    live_number = number_of(deal, raw.object.deal_number)
    request_number = raw.object.deal_number or live_number
    request = (
        QuoteRequestRef(
            number=request_number,
            title=title,
            path=_request_path(live_number or request_number),
        )
        if request_number
        else None
    )
    checklist = [
        QuoteChecklistLine(
            code=c.code,
            ok=c.ok,
            blocking=c.blocking,
            by_name=c.by.full_name if c.by else None,
            at=c.at,
            **({"value": c.value} if c.code != "margin" or show else {}),
        )
        for c in raw.checklist
    ]
    internal: QuoteInternal | None = None
    if show and snap is not None and snap.margin_pct is not None:
        internal = QuoteInternal(
            cost=snap.cost,
            margin_amount=snap.margin_amount,
            margin_pct=snap.margin_pct,
            margin_basis=snap.margin_basis,
            min_margin_pct=snap.min_margin_pct,
            payment_terms=(erp_quote or {}).get("payment_terms") or None,
            valid_until=snap.valid_until,
            supplier_price_until=_date_or_none((erp_quote or {}).get("partner_price_until")),
        )
    extra: dict[str, Any] = {"internal": internal} if internal is not None else {}
    totals = _totals(erp_quote) if erp_quote else None
    snapshot_total = money(snap.total, snap.currency) if snap else None
    mismatch = False
    if totals is not None and snapshot_total is not None:
        erp_total = _dec(totals.total)
        mismatch = totals.currency != snapshot_total.currency or erp_total != _dec(
            snapshot_total.amount
        )
    client_name = (snap.client_name if snap else None) or (
        _text(deal.get("company_name")) if deal else None
    )
    erp_replaced = erp_quote.get("superseded_by_version") if erp_quote else None
    erp_superseded = erp_replaced if isinstance(erp_replaced, int) else None
    superseded_by = raw.object.superseded_by_version or erp_superseded
    return QuoteApprovalCard(
        id=raw.id,
        number=number,
        version=raw.object.quote_version or 1,
        # «Заменена версией N»: версию заменил маршрут EDS, до отправки («Исправить») — версия ERP
        superseded_by=superseded_by,
        superseded_in_calc=raw.object.superseded_by_version is None and erp_superseded is not None,
        round=raw.round,
        status=raw.status,
        # у заменённой версии состояния нет: действия по ней относятся к новой версии
        quote_state=None if superseded_by else quote_lifecycle(raw.status, erp_quote),
        stage=_stage(deal),
        can_decide=raw.can_decide,
        acting_for=person(raw.acting_for) if raw.acting_for else None,
        allowed_decisions=raw.allowed_decisions,
        approved_late=raw.approved_late,
        outgoing_number=raw.outgoing_number,
        created_at=raw.created_at,
        ready_at=snap.ready_at if snap else None,
        due=snap.due if snap else None,
        client_name=client_name,
        request=request,
        letter=letter,
        calculated_by=[
            QuoteCalculator(name=c.by_name, zone="goods" if c.code == "visa_goods" else "services")
            for c in checklist
            if c.code in ("visa_goods", "visa_services") and c.by_name
        ],
        snapshot_total=snapshot_total,
        totals_mismatch=mismatch,
        lines=_lines(erp_quote) if erp_quote else None,
        totals=totals,
        checklist=checklist,
        steps=[route_step(s) for s in raw.steps],
        channels=channels,
        mail_documents=_mail_documents(erp_quote),
        delivery=_delivery(raw.status, erp_quote, channels, may_send, raw.id),
        client_comments=comments,
        client_decision=_client_decision(
            erp_quote,
            raw.id,
            allows(authed.access, "crm.clients", "full"),
            allows(authed.access, "erp.calc", "full"),
        ),
        client_link=_client_link(erp_quote, may_send),
        can_revise_before_send=bool(
            erp_quote
            and allows(authed.access, "erp.calc", "full")
            and erp_quote.get("can_revise_before_send")
        ),
        erp_quote_id=(
            erp_quote.get("id") if erp_quote and isinstance(erp_quote.get("id"), int) else None
        ),
        sources=feed.sources,
        **extra,
    )


async def _none() -> None:
    return None


SEND_FAILED_MESSAGE = "КП не отправлено: канал недоступен или отправка остановлена."


async def send_quote(
    authed: Authed,
    proxy: EdsProxy,
    approval_id: str,
    channel: str,
    idempotency_key: str | None = None,
    document_ids: list[int] | None = None,
) -> Any:
    """«Отправить» КП по каналу (D17G-2): ERP `deliver` по КП маршрута; ответ — маршрут EDS.

    Право и объектную проверку (своя заявка или `quote.review`) решает ERP; недоступный канал и гейт
    отправки — 409 с причиной контракта, `INVALID_STATUS` — `invalid_status`.
    """
    body = await proxy.request("GET", f"{API}/approvals/{approval_id}")
    raw = parse(RawApproval, strip_restricted(body, authed.fields, MARGIN_RULES), "approval")
    if raw.template != "quote" or raw.object.erp_quote_id is None:
        raise not_found("КП не найдено.")
    response = await authed.call(
        "erp",
        "POST",
        f"/api/v1/crm/quotes/{raw.object.erp_quote_id}/deliver/",
        json={"channel": channel, "document_ids": document_ids or []},
        # ERP повторяет первый ответ на тот же ключ, не отправляя второй раз (`core.idempotency`)
        headers={"Idempotency-Key": idempotency_key} if idempotency_key else None,
    )
    if response.status_code == 400:
        raise _send_conflict(response)
    if response.status_code >= 400:
        raise from_backend("erp", response)
    return body


def _send_conflict(response: Any) -> PlatformError:
    """ERP 400 при отправке (канал недоступен, гейт, статус) -> 409 с причиной контракта."""
    code = backend_code(response) or ""
    invalid = code in ("INVALID_STATUS", "UNKNOWN_CHANNEL")
    reason = "invalid_status" if invalid else erp_reason(code)
    return PlatformError(
        "CONFLICT",
        SEND_FAILED_MESSAGE,
        status_code=409,
        source="erp",
        details={"reason": reason, "backend_code": code},
    )


async def stage_mail_documents(
    authed: Authed, proxy: EdsProxy, approval_id: str, document_ids: list[int]
) -> None:
    """Выбор документов товаров из окна одобрения → ERP `mail-documents` до решения директора.

    Видимость клиенту и пределы письма проверяет ERP (не окно): невидимый документ или превышение —
    409 с причиной, решение не принимается и письмо не уходит."""
    _body, quote_id = await _route_quote_id(authed, proxy, approval_id)
    response = await authed.call(
        "erp",
        "POST",
        f"/api/v1/crm/quotes/{quote_id}/mail-documents/",
        json={"document_ids": document_ids},
        preparatory=True,
    )
    if response.status_code == 400:
        raise _send_conflict(response)
    if response.status_code >= 400:
        raise from_backend("erp", response)


async def hand_over_quote(
    authed: Authed, proxy: EdsProxy, approval_id: str, content: bytes, content_type: str
) -> Any:
    """«Передано клиенту» (КЛИЕНТ-ЗА-1): ERP `hand-over` по КП маршрута, форма multipart как есть.

    Поля, файл и право проверяет ERP; ошибки полей — 422, гейт отправки и статус — 409 с причиной.
    Ответ — маршрут EDS."""
    from app.eds_projects import project_error

    body, quote_id = await _route_quote_id(authed, proxy, approval_id)
    response = await authed.call(
        "erp",
        "POST",
        f"/api/v1/crm/quotes/{quote_id}/hand-over/",
        content=content,
        content_type=content_type,
    )
    if response.status_code == 400 and (backend_code(response) or "") not in HAND_OVER_FIELD_CODES:
        raise _send_conflict(response)
    if response.status_code != 200:
        raise project_error(response)
    return body


HAND_OVER_FIELD_CODES = frozenset(
    {
        "HOW_INVALID",
        "RECIPIENT_NAME_REQUIRED",
        "OCCURRED_ON_INVALID",
        "OCCURRED_ON_IN_FUTURE",
        "NOTE_TOO_LONG",
        "FILE_INVALID",
    }
)


async def _route_quote_id(authed: Authed, proxy: EdsProxy, approval_id: str) -> tuple[Any, int]:
    body = await proxy.request("GET", f"{API}/approvals/{approval_id}")
    raw = parse(RawApproval, strip_restricted(body, authed.fields, MARGIN_RULES), "approval")
    if raw.template != "quote" or raw.object.erp_quote_id is None:
        raise not_found("КП не найдено.")
    return body, raw.object.erp_quote_id


async def record_client_decision(
    authed: Authed, proxy: EdsProxy, approval_id: str, content: bytes, content_type: str
) -> Any:
    """«Клиент принял / отклонил» по подтверждению клиента (A1): ERP `record-client-decision` по КП
    маршрута, форма multipart как есть (поля, файл и право проверяет ERP); ответ — маршрут EDS."""
    from app.eds_projects import project_error

    body, quote_id = await _route_quote_id(authed, proxy, approval_id)
    response = await authed.call(
        "erp",
        "POST",
        f"/api/v1/crm/quotes/{quote_id}/record-client-decision/",
        content=content,
        content_type=content_type,
    )
    if response.status_code != 200:
        raise project_error(response)
    return body


async def revoke_client_link(authed: Authed, proxy: EdsProxy, approval_id: str) -> Any:
    """«Отозвать ссылку» (ДК-1): ERP `revoke-public-link` по КП маршрута — гасит ссылки клиента и
    старую страницу; право и повтор решает ERP (идемпотентно). Ответ — маршрут EDS."""
    from app.eds_projects import project_error

    body, quote_id = await _route_quote_id(authed, proxy, approval_id)
    path = f"/api/v1/crm/quotes/{quote_id}/revoke-public-link/"
    response = await authed.call("erp", "POST", path)
    if response.status_code != 200:
        raise project_error(response)
    return body


async def evidence_path(
    authed: Authed, proxy: EdsProxy, approval_id: str, *, handed_over: bool = False
) -> str:
    """Путь файла в ERP: решение клиента КП или запись «передано» (`handed_over`)."""
    _, quote_id = await _route_quote_id(authed, proxy, approval_id)
    response = await authed.call("erp", "GET", f"/api/v1/crm/quotes/{quote_id}/")
    if response.status_code != 200:
        from app.eds_projects import project_error

        raise project_error(response)
    quote_body = response.json() if response.content else {}
    if handed_over:
        report = quote_body.get("send_report")
        meta = report.get("handed_over") if isinstance(report, dict) else None
        attachment_id = meta.get("file_attachment_id") if isinstance(meta, dict) else None
    else:
        meta = quote_body.get("client_decision")
        attachment_id = meta.get("evidence_attachment_id") if isinstance(meta, dict) else None
    if not isinstance(attachment_id, int):
        raise not_found("Файла нет.")
    return f"/api/v1/sourcing/attachments/{attachment_id}/download/"


async def quote_pdf_path(
    authed: Authed, proxy: EdsProxy, approval_id: str
) -> tuple[str, str | None]:
    """Путь PDF КП в ERP и номер КП для имени файла; КП — из маршрута (чужой — 404)."""
    body, quote_id = await _route_quote_id(authed, proxy, approval_id)
    raw = parse(RawApproval, strip_restricted(body, authed.fields, MARGIN_RULES), "approval")
    return f"/api/v1/crm/quotes/{quote_id}/download-pdf/", raw.object.quote_number


def pdf_conflict(response: Any) -> PlatformError:
    """ERP 409 у PDF КП (ниже себестоимости, нет курса, не закреплено) -> 409 контракта."""
    code = backend_code(response) or ""
    return PlatformError(
        "CONFLICT",
        "PDF сейчас нельзя собрать: проверьте КП.",
        status_code=409,
        source="erp",
        details={"reason": erp_reason(code), "backend_code": code},
    )


def _mail_ready(body: Any) -> bool | None:
    """CRM `smtp/ready`: почта настроена; не ответила или отказала — неизвестно (`None`)."""
    configured = body.get("configured") if isinstance(body, dict) else None
    return configured if isinstance(configured, bool) else None


# --- карточка документа --------------------------------------------------------------------------


async def memo_card(
    proxy: EdsProxy, doc_body: Any, approval_body: Any | None = None, *, authed: Authed
) -> MemoApprovalCard:
    doc = parse(RawDocument, doc_body, "document")
    if doc.kind not in MEMO_KINDS:
        raise not_found("Документ не найден.")
    if approval_body is None:
        if doc.approval_id is None:
            raise not_found("Документ не отправлялся на согласование.")
        approval_body = await proxy.request("GET", f"{API}/approvals/{doc.approval_id}")
    approval = parse(RawApproval, approval_body, "approval")
    kind: Any = doc.kind
    return MemoApprovalCard(
        id=doc.id,
        approval_id=approval.id,
        number=doc.number,
        kind=kind,
        subject=doc.subject,
        text=doc.text,
        document_status=doc.status,
        status=approval.status,
        round=approval.round,
        author=EdsPerson(crm_user_id=doc.author.crm_user_id or 0, full_name=doc.author.full_name),
        addressee=person(doc.addressee),
        amount=money(doc.amount.amount, doc.amount.currency) if doc.amount else None,
        due_date=doc.due_date,
        files=[
            EdsFile(id=f.id, name=f.name, content_type=f.content_type, size=f.size)
            for f in doc.files
        ],
        deal=EdsDealRef(
            erp_deal_id=doc.erp_deal_id,
            number=await live_deal_number(authed, doc.erp_deal_id, doc.deal_number),
        )
        if doc.erp_deal_id is not None
        else None,
        steps=[route_step(s) for s in approval.steps],
        accountant_step=any(
            s.status == "current"
            and s.assignee is not None
            and s.assignee.permission == "payments.confirm"
            for s in approval.steps
        ),
        decisions=[
            EdsDecision(
                round=d.round,
                step=d.step,
                decision=d.decision,
                comment=d.comment,
                by=EdsPerson(crm_user_id=d.by.crm_user_id or 0, full_name=d.by.full_name),
                at=d.at,
            )
            for d in doc.decisions
        ],
        can_decide=approval.can_decide,
        acting_for=person(approval.acting_for) if approval.acting_for else None,
        allowed_decisions=approval.allowed_decisions,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )

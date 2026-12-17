"""«Запросить цену у поставщика» из расчёта (D2-2, SPEC-v3 §7.4 «Расчёт»): письмо поставщику и журнал запроса.

Снабженец выбирает поставщика и строки-товары расчёта; ERP составляет письмо по шаблону `price_request` (адрес поставщика —
почта компании или основного контакта; ответить можно на почту сотрудника: `Reply-To`) и пишет журнал: кто, когда, кому, по
каким строкам, ушло ли письмо. Ответ поставщика вносится вручную: цена — в строку расчёта («Закупка»), отметка «ответ
получен» — здесь (`mark_answered`). Попытка, не ушедшая из-за почты, остаётся в журнале со статусом «не отправлен» (письмо
можно отправить заново новым запросом) — 201, не 5xx: журнал важнее статуса почты.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Optional

from django.db import transaction
from django.utils import timezone
from inventory.access import StockError, can_see_supplier_prices, person_name, require_staff, require_supply
from supply.models import PriceRequest, PriceRequestLine, PriceRequestStatus
from supply.services.orders import get_supplier, supplier_email

from catalog.candidates import clean_partner_name, is_unconfirmed_card
from core.person_ref import person_ref

logger = logging.getLogger(__name__)

MAX_LINES = 100
MAX_ROWS = 100


def _deal_and_items(deal_id: int, item_ids: list[int]):
    from sales.models import Deal

    from crm.services.calculation import calc_quote, zone_of

    deal = Deal.objects.select_related("company").filter(pk=deal_id).first()
    if deal is None:
        raise StockError("DEAL_NOT_FOUND", 404)
    quote = calc_quote(deal)
    if quote is None:
        raise StockError("CALC_NOT_STARTED", 409)
    ids = list(dict.fromkeys(item_ids))
    items = {
        i.pk: i
        for i in quote.items.billable()
        .select_related("product__domain_type", "product__status", "calc")
        .filter(pk__in=ids)
    }
    # Объектная проверка: строки должны быть строками расчёта этой заявки.
    if len(items) != len(ids):
        raise StockError("LINE_NOT_FOUND", 404)
    ordered = [items[i] for i in ids]
    if any(zone_of(item) != "goods" for item in ordered):
        raise StockError("LINE_NOT_GOODS", 409)  # услугу у поставщика товаров не запрашивают
    return deal, ordered


def create(
    user,
    deal_id: int,
    supplier_id: int,
    item_ids: list[int],
    *,
    note: str = "",
    to_email: str = "",
    partner_names: Optional[dict[int, dict]] = None,
) -> PriceRequest:
    require_supply(user)
    if not item_ids:
        raise StockError("LINES_REQUIRED", 400)
    if len(item_ids) > MAX_LINES:
        raise StockError("TOO_MANY_LINES", 400)
    deal, items = _deal_and_items(deal_id, item_ids)
    supplier = get_supplier(supplier_id)
    recipient = (to_email or "").strip() or supplier_email(supplier)
    if not recipient:
        raise StockError("SUPPLIER_EMAIL_REQUIRED", 409)
    # The partner sees what is asked, not our project number (СЦ-10): «Рельс Р65 и ещё 2 позиции» — НАШИМИ словами:
    # название и артикул карточки каталога; слова клиента — только после подтверждения сотрудником (В-2).
    rows = partner_lines(items, partner_names)
    missing = [row for row in rows if row["name"] is None]
    if missing:
        raise StockError("PARTNER_NAME_REQUIRED", 409)
    reference = _summary(rows[0]["name"], len(rows) - 1)
    subject = f"Запрос цены и срока поставки — {reference}"
    with transaction.atomic():
        request = PriceRequest.objects.create(
            supplier=supplier,
            deal=deal,
            requested_by=user if getattr(user, "pk", None) else None,
            to_email=recipient,
            subject=subject,
            note=(note or "").strip()[:1000],
            status=PriceRequestStatus.SENT,
        )
        PriceRequestLine.objects.bulk_create(
            PriceRequestLine(
                request=request,
                quote_item=row["item"],
                name=row["name"][:500],
                article=row["article"][:120],
                quantity=row["item"].quantity,
                unit=row["item"].unit,
            )
            for row in rows
        )
    failed = _dispatch(user, request, supplier, recipient, reference)
    _log_deal(deal, user, request, supplier.name, failed)
    return request


def _dispatch(user, request: PriceRequest, supplier, recipient: str, reference: str) -> bool:
    """Письма и колокольчик партнёру; вернуть True, если письмо не ушло (статус FAILED записан).

    ДК-5: партнёру с Кабинетом запрос уходит одним письмом на контакт, который может ответить, — PDF и кнопка на личную
    ссылку этого контакта (уведомление `partner_rfq_sent`). Прежнее письмо «ответьте на это письмо» нужно только адресу,
    которого среди этих контактов нет (общая почта поставщика), и партнёру без Кабинета; сотрудник отмечает такой ответ сам.
    """
    from portal.models import NoticeChannel
    from portal.services.notices import REASON_DISABLED_BY_CONTACT
    from supply.services.orders import partner_confirms_in_cabinet

    from notifications.emails import send_templated_email
    from notifications.text_format import text_qty

    in_cabinet = partner_confirms_in_cabinet(supplier)
    notices = _notify_contacts(request, letters=True) if in_cabinet else []
    emailed = {n.contact.email.strip().lower() for n in notices if n.channel == NoticeChannel.EMAIL}
    if in_cabinet and recipient.strip().lower() in emailed:
        return False  # одно письмо: адрес запроса — контакт, который уже получил письмо со ссылкой
    if in_cabinet and any(n.email_reason == REASON_DISABLED_BY_CONTACT for n in notices):
        return False  # контакт отключил письма партнёрских событий: у него остаётся колокольчик (как у заказа)
    context = {
        "supplier_name": supplier.name,
        "reference": reference,
        "sender_name": person_name(user),
        "sender_email": getattr(user, "email", "") or "",
        # Подпись по стандарту §9 — сотрудник, отправивший запрос
        "signed": True,
        "executor_name": person_name(user),
        "executor_email": getattr(user, "email", "") or "",
        "note": request.note,
        "answer_in_cabinet": in_cabinet,
        "lines": [
            {"name": line.name, "article": line.article, "quantity": text_qty(line.quantity), "unit": line.unit}
            for line in request.lines.all()
        ],
    }
    try:
        log = send_templated_email(
            "price_request",
            context,
            to=[recipient],
            channel="transactional",
            user=None,
            language=supplier.language or None,
            reply_to=[user.email] if getattr(user, "email", "") else None,
            fail_silently=True,
        )
        # W18A-P1: письмо передано почтовому сервису CRM — «В очереди» (QUEUED), итог придёт событием; не ушло —
        # только если передать не удалось (FAILED).
        failed = log is None or log.status == "FAILED"
        if log is not None and log.pk:
            request.email_log = log
            request.save(update_fields=["email_log"])
        error = (log.error or "")[:500] if failed else ""
    except Exception as exc:  # noqa: BLE001 — журнал запроса важнее исключения почты
        logger.exception("Запрос цены %s не отправлен", request.pk)
        failed, error = True, f"{exc.__class__.__name__}: {exc}"[:500]
    if failed:
        request.status = PriceRequestStatus.FAILED
        request.error = error
        request.save(update_fields=["status", "error"])
    elif not in_cabinet:
        _notify_contacts(request, letters=False)
    return failed


def _notify_contacts(request: PriceRequest, *, letters: bool) -> list:
    """Колокольчик и письмо со ссылкой выбранному контакту партнёра (адрес запроса), если он может ответить (право — как в
    Кабинете) и партнёр отвечает в Кабинете (`letters`); остальным контактам не уходит ничего (OUT-A2)."""
    try:
        from portal.services import notice_sources
        from supply.services.orders import picked_contact

        contact = picked_contact(request.supplier, request.to_email)
        if contact is None:
            return []
        skip = {} if contact.can_act or not letters else {contact.pk: "no_right"}
        if not letters:
            skip = {contact.pk: "no_cabinet"}
        return notice_sources.partner_rfq_notices(request, email_skip=skip, contact_ids=[contact.pk])
    except Exception:
        logger.exception("Не удалось отправить уведомление о запросе цены %s", request.pk)
        return []


def create_from_order(
    user, order_id: int, line_ids: Optional[list[int]] = None, *, note: str = "", to_email: str = ""
) -> PriceRequest:
    """«Запросить цену» из черновика заказа (СЦ-10): строки без цены уходят партнёру этого заказа; заказ остаётся
    черновиком, а ответ партнёра из кабинета вписывает цены в его строки (`partner_orders._price_draft`)."""
    from supply.models import OrderStatus
    from supply.services import orders

    require_supply(user)
    order = orders._order_or_404(order_id, lock=True)
    if order.status != OrderStatus.DRAFT:
        raise StockError("ORDER_NOT_DRAFT", 409)
    if order.supplier_id is None:
        raise StockError("SUPPLIER_REQUIRED", 409)  # автозаказ «Поставщик не выбран»: сначала выбрать поставщика
    lines = list(order.lines.select_related("product__status", "deal"))
    if line_ids:
        by_id = {line.pk: line for line in lines}
        if any(pk not in by_id for pk in line_ids):
            raise StockError("LINE_NOT_FOUND", 404)
        chosen = [by_id[pk] for pk in dict.fromkeys(line_ids)]
    else:
        chosen = [line for line in lines if line.unit_price is None]
    if not chosen:
        raise StockError("NOTHING_TO_PRICE", 409)
    if len(chosen) > MAX_LINES:
        raise StockError("TOO_MANY_LINES", 400)
    from supply.services.orders import refresh_partner_names, unconfirmed_lines

    if unconfirmed_lines(chosen):
        raise StockError("PARTNER_NAME_REQUIRED", 409)  # название строки — слова клиента, карточку не подтвердили
    refresh_partner_names(chosen)  # карточку могли переименовать и опубликовать после создания строки
    recipient = (to_email or "").strip() or supplier_email(order.supplier)
    if not recipient:
        raise StockError("SUPPLIER_EMAIL_REQUIRED", 409)
    deals = {line.deal_id for line in chosen if line.deal_id}
    deal = chosen[0].deal if len(deals) == 1 and chosen[0].deal_id else None
    reference = _summary(chosen[0].name, len(chosen) - 1)  # без нашего номера заказа (СЦ-10, #694)
    with transaction.atomic():
        request = PriceRequest.objects.create(
            supplier=order.supplier,
            deal=deal,
            supplier_order=order,
            requested_by=user if getattr(user, "pk", None) else None,
            to_email=recipient,
            subject=f"Запрос цены и срока поставки — {reference}",
            note=(note or "").strip()[:1000],
            status=PriceRequestStatus.SENT,
        )
        PriceRequestLine.objects.bulk_create(
            PriceRequestLine(
                request=request,
                order_line=line,
                product=line.product,
                quote_item_id=line.quote_item_id,
                name=line.name[:500],
                article=(line.article or "")[:120],
                quantity=line.quantity,
                unit=line.unit,
            )
            for line in chosen
        )
    failed = _dispatch(user, request, order.supplier, recipient, reference)
    if deal is not None:
        _log_deal(deal, user, request, order.supplier.name, failed)
    return request


def _log_deal(deal, user, request: PriceRequest, supplier_name: str, failed: bool) -> None:
    from sales.models import ActivityLog

    ActivityLog.objects.create(
        action="Запрос цены у поставщика" + (" (не отправлен)" if failed else ""),
        detail=f"{supplier_name}: {request.lines.count()} поз.",
        user=user if getattr(user, "pk", None) else None,
        level="WARNING" if failed else "INFO",
        entity_type="deal",
        entity_id=deal.pk,
        deal=deal,
        company_id=deal.company_id,
        event_code="rfq.price_requested",
        event_params={"supplier": supplier_name, "request_id": request.pk, "lines": request.lines.count()},
    )


def partner_lines(items, partner_names: Optional[dict[int, dict]] = None) -> list[dict]:
    """Строки запроса цены ТАК, как их увидит партнёр (В-2, аудит конфиденциальности 2026-11-25).

    Название и артикул — нашей карточки каталога (`product.name`, `product.sku`). Слова клиента из заявки
    (`imported_raw_name`: название объекта, станция, своя компания, номер чертежа) партнёру не уходят никогда сами:
    строка без карточки получает название только из подтверждённого сотрудником «как назвать партнёру»
    (`partner_names[item.pk]["name"]`; там же можно переименовать и строку с карточкой). Нет ни карточки, ни подтверждения —
    `name=None` (`source="missing"`): отправить нельзя.
    """
    given = partner_names or {}
    rows = []
    for item in items:
        confirmed = given.get(item.pk) or {}
        staff_name = clean_partner_name(confirmed.get("name"))
        product = item.product if item.product_id else None
        # карточка-черновик заведена расчётом из слов клиента и человеком не подтверждена: как её нет
        trusted = product if product is not None and not is_unconfirmed_card(product) else None
        if staff_name:
            source, name = "staff", staff_name
        elif trusted is not None:
            source, name = "card", trusted.name
        else:
            source, name = "missing", None
        # артикул — только наш (`sku` подтверждённой карточки); mpn и чертёж из заявки клиента партнёру не уходят
        article = clean_partner_name(confirmed.get("article")) or (trusted.sku if trusted is not None else "")
        rows.append(
            {
                "item": item,
                "name": name,
                "article": article or "",
                "source": source,
                "client_name": item.imported_raw_name or "",
            }
        )
    return rows


def _preview_supplier(supplier_id: int):
    """Партнёр для предпросмотра: роль «поставщик» ему ставят в момент отправки (ЕД-6), поэтому до отправки подходит любая
    чужая не архивная компания; сама отправка проверяет `get_supplier`."""
    from parties.models import Company
    from supply.services.orders import _own_company_id

    company = Company.objects.exclude(pk=_own_company_id() or 0).filter(pk=supplier_id).first()
    if company is None or getattr(company, "is_archived", False):
        raise StockError("SUPPLIER_NOT_FOUND", 404)
    return company


def preview(
    user,
    deal_id: int,
    supplier_id: int,
    item_ids: list[int],
    *,
    note: str = "",
    to_email: str = "",
    partner_names: Optional[dict[int, dict]] = None,
) -> dict:
    """Предпросмотр запроса цены ровно в том виде, в каком он уйдёт партнёру: тема, строки (название партнёру, откуда оно,
    слова клиента — только сотруднику, чтобы поправить), заметка текстом и адрес. Ничего не отправляет и не пишет."""
    require_supply(user)
    if not item_ids:
        raise StockError("LINES_REQUIRED", 400)
    if len(item_ids) > MAX_LINES:
        raise StockError("TOO_MANY_LINES", 400)
    _deal, items = _deal_and_items(deal_id, item_ids)
    supplier = _preview_supplier(supplier_id)
    rows = partner_lines(items, partner_names)
    ready = all(row["name"] is not None for row in rows)
    first = next((row["name"] for row in rows if row["name"]), "") or "…"
    return {
        "subject": f"Запрос цены и срока поставки — {_summary(first, len(rows) - 1)}",
        "supplier": {"id": supplier.pk, "name": supplier.name},
        "to_email": (to_email or "").strip() or supplier_email(supplier) or "",
        "note": (note or "").strip()[:1000] or None,
        "ready": ready,
        "lines": [
            {
                "quote_item_id": row["item"].pk,
                "name": row["name"],
                "article": row["article"],
                "source": row["source"],
                "client_name": row["client_name"],
                "quantity": row["item"].quantity,
                "unit": row["item"].unit,
            }
            for row in rows
        ],
    }


def _summary(name: str, rest: int) -> str:
    """«Рельс Р65 и ещё 2 позиции»: имя первой позиции (до 80 знаков) и сколько ещё, со склонением."""
    name = name.strip()
    if len(name) > 80:
        name = name[:79].rstrip() + "…"
    if rest <= 0:
        return name
    tail = rest % 100
    word = (
        "позиций"
        if 11 <= tail <= 14
        else {1: "позиция", 2: "позиции", 3: "позиции", 4: "позиции"}.get(rest % 10, "позиций")
    )
    return f"{name} и ещё {rest} {word}"


@transaction.atomic
def mark_answered(user, request_id: int, note: str = "") -> PriceRequest:
    require_supply(user)
    request = PriceRequest.objects.select_for_update().filter(pk=request_id).first()
    if request is None:
        raise StockError("REQUEST_NOT_FOUND", 404)
    # Сотрудник отмечает ответ и при неотправленном письме: партнёр мог ответить по телефону
    if request.status not in (PriceRequestStatus.SENT, PriceRequestStatus.FAILED):
        raise StockError("REQUEST_NOT_SENT", 409)
    if request.answered_at is not None:
        raise StockError("ALREADY_ANSWERED", 409)
    request.answered_at = timezone.now()
    request.answered_by = user if getattr(user, "pk", None) else None
    request.answer_note = (note or "").strip()[:1000]
    request.save(update_fields=["answered_at", "answered_by", "answer_note"])
    return request


SOURCE_FROM_MAX = 200


def answer_on_behalf(
    user,
    request_id: int,
    *,
    lines: list[dict],
    note: str = "",
    currency: Optional[str] = None,
    valid_until=None,
    channel: str,
    from_name: str,
    occurred_on,
) -> PriceRequest:
    """ПАРТНЁР-ЗА-1: сотрудник вносит ответ партнёра на запрос цен — те же последствия, что у ответа из кабинета.

    Партнёр отвечает письмом, звонком, в мессенджере или на бумаге, а кабинетом пользоваться не обязан (правило владельца
    2026-11-29). Ядро — `portal.services.partner_orders.record_price_answer`, одно на обоих; отличие — запись, кто внёс и
    откуда пришёл ответ (канал, от кого, когда). Ответ без строк — «Ответ получен» (`mark_answered`)."""
    from portal.exceptions import PortalConflict, PortalValidationError
    from portal.services.partner_orders import record_price_answer
    from supply.models import AnswerChannel

    require_supply(user)
    if any(row.get("unit_price") is not None for row in lines) and not can_see_supplier_prices(user):
        raise StockError("PRICES_FORBIDDEN", 403)
    from_name = (from_name or "").strip()
    if channel not in AnswerChannel.values or not from_name or len(from_name) > SOURCE_FROM_MAX:
        raise StockError("VALIDATION_ERROR", 400)
    if occurred_on is None or occurred_on > timezone.localdate() or not lines:
        raise StockError("VALIDATION_ERROR", 400)
    source = {"channel": channel, "from_name": from_name, "occurred_on": occurred_on}
    with transaction.atomic():
        request = (
            PriceRequest.objects.select_for_update(of=("self",))
            .select_related("supplier", "deal")
            .filter(pk=request_id)
            .first()
        )
        if request is None:
            raise StockError("REQUEST_NOT_FOUND", 404)
        try:
            record_price_answer(
                request,
                request.supplier,
                None,
                note or "",
                lines,
                currency,
                valid_until,
                staff=user,
                source=source,
            )
        except (PortalConflict, PortalValidationError) as exc:
            raise StockError(str(exc.detail), 409 if isinstance(exc, PortalConflict) else 400) from None
    return request


def attach_answers(item) -> int:
    """ЦЕНА-ОТВЕТ: ответ партнёра, внесённый ДО сопоставления строки с каталогом, цепляется к строке, когда у неё появилась
    карточка: цена ответа становится предложением поставщика на карточку (как при ответе по уже сопоставленной строке),
    а строка запроса получает карточку — повтор ничего не делает. Так же ответ переезжает с карточки-черновика на
    настоящую, когда строку сопоставили вручную. «Нет предложения», аналог и ответ без цены не берутся;
    более свежее предложение того же партнёра по этой карточке ответом не затирается. Возвращает число принятых ответов.
    """
    from portal.services.partner_orders import _update_supplier_price

    from catalog.models import SupplierOffer

    if not item.product_id or item.pk is None:
        return 0
    rows = (
        PriceRequestLine.objects.filter(
            quote_item=item,
            answer_price__isnull=False,
            answer_no_offer=False,
            answer_analogue="",
            request__answered_at__isnull=False,
            request__answer_currency__isnull=False,
        )
        .select_related(
            "request__supplier",
            "request__answer_currency",
            "request__answered_on_behalf_by",
        )
        .exclude(product_id=item.product_id)
        .order_by("request__answered_at", "pk")
    )
    taken = 0
    for row in rows:
        req = row.request
        known = SupplierOffer.objects.filter(product_id=item.product_id, supplier=req.supplier).first()
        if known is None or known.updated_at < req.answered_at:
            staff = req.answered_on_behalf_by
            source = (
                {
                    "channel": req.answer_source,
                    "from_name": req.answer_source_from,
                    "occurred_on": req.answer_source_date,
                }
                if staff is not None and req.answer_source and req.answer_source_date
                else None
            )
            _update_supplier_price(
                req.supplier,
                None,
                item.product_id,
                row.answer_price,
                req.answer_currency,
                req.answer_valid_until,
                staff=staff if source else None,
                source=source,
                answered_at=req.answered_at,
                lead_days=row.answer_lead_days,
                line=row,
            )
            taken += 1
        row.product_id = item.product_id
        row.save(update_fields=["product"])
    return taken


def reload(request_id: int, user) -> dict:
    """Запрос после записи — как его отдаёт журнал."""
    request = (
        PriceRequest.objects.select_related(
            "supplier",
            "deal",
            "supplier_order",
            "answer_currency",
            "requested_by",
            "answered_by",
            "answered_on_behalf_by",
            "email_log",
        )
        .defer("email_log__body_text", "email_log__body_html")
        .prefetch_related("lines")
        .get(pk=request_id)
    )
    return present(request, prices=can_see_supplier_prices(user))


def _present_source(request: PriceRequest) -> Optional[dict]:
    """Откуда пришёл ответ, который внёс сотрудник за партнёра; у ответа из кабинета — `None`."""
    if request.answered_on_behalf_by_id is None:
        return None
    return {
        "channel": request.answer_source,
        "from_name": request.answer_source_from,
        "occurred_on": request.answer_source_date.isoformat() if request.answer_source_date else None,
        "recorded_by": person_ref(request.answered_on_behalf_by),
        "recorded_by_name": person_name(request.answered_on_behalf_by),
    }


def delivery_outcome(request: PriceRequest) -> tuple[str, str]:
    """(статус, код причины) запроса с итогом письма из журнала писем (ФРОНТ-1.6): «передано почте» не значит «ушло».

    `status` запроса фиксирует только синхронную передачу почте; итог (`smtp_not_configured`, `rejected`…) CRM возвращает
    событием позже и пишет в `EmailLog`. Письмо не ушло — запрос «не отправлен» с причиной, и после ответа сотрудника за партнёра тоже; письма
    по шаблону нет (запрос ушёл ссылкой в Кабинет партнёра) — прежний статус."""
    from notifications.mail_fact import FAILED, fact_of_log, logged_fact

    code = (request.error or "").split(":", 1)[0].strip()
    if request.status != PriceRequestStatus.SENT:
        return request.status, code if request.status == PriceRequestStatus.FAILED else ""
    if request.email_log_id:
        fact = fact_of_log(request.email_log)
    else:  # запись до связи со строкой журнала: адрес без учёта регистра и окно по времени
        fact = logged_fact(
            "price_request", request.to_email, request.requested_at, until=request.requested_at + timedelta(minutes=2)
        )
    if fact is not None and fact[0] == FAILED:
        return PriceRequestStatus.FAILED, fact[1] or "failed"
    return request.status, ""


def present(request: PriceRequest, *, prices: bool = False) -> dict:
    status, reason = delivery_outcome(request)
    return {
        "id": request.pk,
        "supplier": {"id": request.supplier_id, "name": request.supplier.name},
        "deal_id": request.deal_id,
        "deal_number": request.deal.number if request.deal_id and request.deal.number else None,
        "supplier_order_id": request.supplier_order_id,
        "supplier_order_number": request.supplier_order.number if request.supplier_order_id else None,
        "requested_at": request.requested_at.isoformat(),
        "requested_by_name": person_name(request.requested_by) if request.requested_by_id else None,
        "requested_by": person_ref(request.requested_by) if request.requested_by_id else None,
        "to_email": request.to_email,
        "subject": request.subject,
        "note": request.note or None,
        "status": status,
        "error": reason or None,  # код причины; слова — на экране (MailFact)
        "answered_at": request.answered_at.isoformat() if request.answered_at else None,
        "answered_by_name": person_name(request.answered_by) if request.answered_by_id else None,
        "answered_by": person_ref(request.answered_by) if request.answered_by_id else None,
        "answer_note": request.answer_note or None,
        "answer_currency": request.answer_currency.code if request.answer_currency_id else None,
        "answer_source": _present_source(request),
        "lines": [
            {
                "id": line.pk,
                "answer_price": f"{line.answer_price:.2f}" if prices and line.answer_price is not None else None,
                "answer_lead_days": line.answer_lead_days,
                "answer_availability": line.answer_availability or None,
                "answer_analogue": line.answer_analogue or None,
                "answer_no_offer": line.answer_no_offer,
                "quote_item_id": line.quote_item_id,
                "name": line.name,
                "article": line.article,
                "quantity": line.quantity,
                "unit": line.unit,
            }
            for line in request.lines.all()
        ],
    }


def list_requests(
    user,
    *,
    deal_id: Optional[int] = None,
    supplier_id: Optional[int] = None,
    supplier_order_id: Optional[int] = None,
) -> list[dict]:
    require_staff(user)
    qs = PriceRequest.objects.select_related(
        "supplier",
        "deal",
        "supplier_order",
        "answer_currency",
        "requested_by__crm_user_mapping",
        "answered_by__crm_user_mapping",
        "answered_on_behalf_by__crm_user_mapping",
        "email_log",
    )
    qs = qs.defer("email_log__body_text", "email_log__body_html").prefetch_related("lines")
    if deal_id:
        qs = qs.filter(deal_id=deal_id)
    if supplier_id:
        qs = qs.filter(supplier_id=supplier_id)
    if supplier_order_id:
        qs = qs.filter(supplier_order_id=supplier_order_id)
    prices = can_see_supplier_prices(user)
    return [present(r, prices=prices) for r in qs[:MAX_ROWS]]

import datetime
from typing import Optional, Tuple

from django.db import transaction

from accounts.models import CustomUser
from core.currency import BASE_CURRENCY
from crm.services.pdf_storage import save_rendered_pdf

from ..constants import FULFILLMENT_NOTE_ISSUED_STATUSES, DealStageCode, FulfillmentStatusCode
from ..models import Deal
from .deals import transition_deal_stage

# ──────────────────────────────────────────────────────────────────────────
# Fulfillment (post-sale)
# ──────────────────────────────────────────────────────────────────────────


@transaction.atomic
def delivery_note_number(fulfillment) -> str:
    """Номер накладной для показа: присвоенный из схемы либо ЛЕГАСИ-вид `DN-{id}`.

    У отгрузок, напечатанных до перехода на схему, номер уже у контрагента на руках —
    переписывать его нельзя (правило E3 «выпущенный документ не переписывается»).
    """
    return fulfillment.note_number or f"DN-{fulfillment.id}"


def _assign_delivery_note_number(fulfillment, seller_company) -> Tuple[str, bool]:
    """(номер, присвоен ли он этим вызовом). Строка перечитывается под `select_for_update`: параллельный вызов,
    у которого в памяти строка без номера, получает уже присвоенный номер и не тратит второй (FIX-55, m2 D-6)."""
    from django.db import transaction

    from .numbering import next_document_number

    if fulfillment.note_number:
        return fulfillment.note_number, False
    with transaction.atomic():
        current = type(fulfillment).objects.select_for_update().only("note_number").get(pk=fulfillment.pk)
        if current.note_number:
            fulfillment.note_number = current.note_number
            return current.note_number, False
        # Блокировка счётчика живёт до коммита — контракт `next_document_number`.
        number = next_document_number("DN", company=seller_company)
        fulfillment.note_number = number
        fulfillment.save(update_fields=["note_number", "updated_at"])
    return number, True


def ensure_delivery_note_number(fulfillment, seller_company) -> str:
    """Присвоить номер из ОБЩЕЙ схемы при первой печати; дальше он неизменен.

    Эталон: Odoo даёт `stock.picking` имя из последовательности, у SAP delivery note —
    собственный номерной диапазон. До этого номер собирался как `DN-{id}` в пяти местах кода,
    мимо схемы, по которой идут все прочие документы (квитанция уже по схеме).
    """
    return _assign_delivery_note_number(fulfillment, seller_company)[0]


def _delivery_note_supplier(fulfillment):
    """Компания-продавец накладной — продавец КП победившего договора (`None` — платформенная схема нумерации)."""
    from .quotes import _quote_seller_company

    contract = fulfillment.contract
    quote = contract.quote if (contract and contract.quote_id) else None
    return _quote_seller_company(quote) if quote else None


def issue_delivery_note(fulfillment) -> str:
    """Выпуск накладной: итоговый номер по схеме нумерации — один раз — и постановка рендера PDF.

    Раньше номер присваивался только воркером при первой печати: до рендера документ в портале жил как `DN-<id>`,
    а после менял номер (FIX-55, m2 D-6). Теперь номер появляется при выпуске (отгрузка) и больше не меняется;
    рендер ставится только вместе с присвоением номера (повторные статусы его не дублируют). Выпущенная ранее
    накладная с номером не трогается.
    """
    if fulfillment.note_number:
        return fulfillment.note_number
    number, assigned = _assign_delivery_note_number(fulfillment, _delivery_note_supplier(fulfillment))
    if assigned:
        from django.db import transaction

        from ..tasks import render_document_pdf

        fulfillment_id = fulfillment.pk
        transaction.on_commit(lambda: render_document_pdf.delay("delivery_note", fulfillment_id))
    return number


@transaction.atomic
def ensure_fulfillment(deal: Deal, contract=None) -> object:
    """Отгрузка сделки, создаётся идемпотентно.

    `contract` — ПРИВЯЗКА К ВЛАДЕЛЬЦУ, а не украшение. Видимость биллинга у продавца
    (`crm/views/billing.py:_seller_side_q`) считает документ своим, если он привязан к его
    компании через `contract → quote.seller_company`; при неопределённом владельце включается
    фолбэк «виден любому ЗАРОУТИНЕННОМУ продавцу». Раньше `contract` не заполнялся никогда,
    поэтому отгрузка выигранной сделки всегда уходила в фолбэк — и её видел проигравший
    со-роутед продавец (нарушение «скрытой конкуренции», ADR-0003 §5; у инвойсов и актов
    привязка есть, у отгрузки не было).

    Договор может появиться ПОЗЖЕ отгрузки, поэтому недостающая привязка дозаполняется при
    повторном вызове. Уже проставленная НЕ перезаписывается — победитель сделки один.
    """
    from ..models import Fulfillment, FulfillmentStatus

    # status is now a FK (null=True); stamp the PENDING lookup on creation so a new
    # fulfillment keeps the old CharField default behaviour.
    obj, created = Fulfillment.objects.get_or_create(
        deal=deal,
        defaults={
            "status": FulfillmentStatus.objects.get(code=FulfillmentStatusCode.PENDING),
            "contract": contract,
        },
    )
    if created:
        from integration.services import events

        # Исполнение заведено: `delivery.status_changed` на шину rt_bus в транзакции создания (ход поставки для CRM начинается
        # со статуса «собирается»).
        events.publish_delivery_event("delivery.status_changed", obj)
    if contract is not None and obj.contract_id is None:
        obj.contract = contract
        obj.save(update_fields=["contract", "updated_at"])
    return obj


def _coerce_delivery_date(value) -> Tuple[Optional[datetime.date], bool]:
    """`date` из значения поля даты поставки: `date`, `datetime`, строка `ГГГГ-ММ-ДД`; пусто → `(None, True)` (не менять)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, True
    if isinstance(value, datetime.datetime):
        return value.date(), True
    if isinstance(value, datetime.date):
        return value, True
    if isinstance(value, str):
        try:
            return datetime.date.fromisoformat(value.strip()), True
        except ValueError:
            return None, False
    return None, False


@transaction.atomic
def update_fulfillment_status(
    deal_id: int,
    actor: Optional[CustomUser],
    status_code: str,
    *,
    client_contact=None,
    on_behalf_by=None,
    **extra,
) -> Tuple[Optional[object], Optional[str]]:
    """Сменить статус исполнения сделки.

    КЛИЕНТ-ЗА-2: `on_behalf_by` — сотрудник с правом отметок доставки (`delivery_progress.may_mark`), записавший приёмку со
    слов клиента: единственный путь сотрудника к статусам заказчика. Его зовёт только `sales.services.delivery_lines`
    после записи строк с источником (канал, лицо клиента); голый вызов сотрудника по-прежнему отказ.

    Продавец ведёт отгрузку, приёмку и спор подтверждает ЗАКАЗЧИК. Заказчика-пользователя в ERP нет (FIX-13), поэтому
    изнутри ERP голым вызовом приёмку не делает никто, и администратор тоже (RESP-OWNER-2): факт всегда
    несёт источник — действие клиента или запись сотрудника со строками (`on_behalf_by`). Единственный путь клиента — `client_contact`: контакт
    портала с `can_act` компании сделки, который принял ВСЕ строки поставки (`sales.services.delivery_lines`,
    FIX-62). Это системный актор «клиент», а не человек-исполнитель: `actor` для него `None`, кто принял — в журнале
    (`fulfillment.accepted_by_client`) и в событии `delivery.status_changed` (`actor.type=client`). Статусы продавца
    `client_contact` не выдаёт.
    """
    from django.utils import timezone

    from accounts.services import is_seller

    from ..models import Fulfillment, FulfillmentStatus

    valid = set(FulfillmentStatusCode.values)
    if status_code not in valid:
        return None, "FULFILLMENT_INVALID_STATUS"
    # Дата поставки приходит строкой из тела запроса: приводим к `date` здесь, у источника, иначе в модели остаётся
    # строка, и событие `delivery.*` (`.isoformat()`, сравнение с прежней датой) падало 500 (LIST 25).
    if "expected_delivery_date" in extra:
        eta, eta_valid = _coerce_delivery_date(extra["expected_delivery_date"])
        if not eta_valid:
            return None, "FULFILLMENT_INVALID_DATE"
        extra["expected_delivery_date"] = eta
    # Seller drives shipping (PENDING→…→DELIVERED); the buyer ACCEPTS or DISPUTES on
    # receipt. Authorize the actor against the side that owns the target status.
    buyer_statuses = {FulfillmentStatusCode.ACCEPTED, FulfillmentStatusCode.DISPUTED}
    if client_contact is not None:
        # Право клиента проверяется ниже, когда сделка найдена (компания контакта = компания сделки).
        if status_code not in buyer_statuses or not client_contact.can_act:
            return None, "MEMBER_REQUIRED_FOR_ACTION"
        authorized = True
    elif on_behalf_by is not None and status_code in buyer_statuses:
        from sales.services.delivery_progress import may_mark

        authorized = may_mark(on_behalf_by)
    elif status_code in buyer_statuses:
        # Приёмку и спор подтверждает ЗАКАЗЧИК, а заказчика-пользователя в ERP нет (FIX-13):
        # шаг вернёт портал (FIX-24). Продавцу говорим именно это, а не общее «нужно членство»:
        # прежний общий код витрина переводила как «действие доступно только членам компании» —
        # продавцу, который членом СВОЕЙ компании является, это читается как поломка.
        return None, "FULFILLMENT_ACCEPTANCE_IS_BUYER_STEP"
    else:
        # Seller status: own-company staff (the seller of every deal).
        authorized = is_seller(actor)
    if not authorized:
        return None, "MEMBER_REQUIRED_FOR_ACTION"
    # Право проверено раньше поиска: без него существование сделки и отгрузки по id не раскрывается (FIX-55).
    obj = Fulfillment.objects.select_for_update().select_related("deal").filter(deal_id=deal_id).first()
    if obj is None:
        # Отгрузку создаёт Celery-задача после подписания договора: до неё менять нечего (FIX-55, m2 D-2).
        from ..models import Deal

        return None, ("FULFILLMENT_NOT_READY" if Deal.objects.filter(pk=deal_id).exists() else "NOT_FOUND")
    if client_contact is not None and client_contact.company_id != obj.deal.company_id:
        return None, "MEMBER_REQUIRED_FOR_ACTION"
    # Товар уходит клиенту только по подписанному договору и выставленному счёту (SHIP-NEXT-1); факты об уже ушедшем
    # товаре это не держит. Принять или оспорить можно только ушедший товар (SHIP-NEXT-2).
    from sales.services import delivery_progress

    if status_code in delivery_progress.GONE_STATUSES and not delivery_progress.goods_gone(obj):
        if reason := delivery_progress.shipping_blocker(obj.deal):
            return None, delivery_progress.BLOCKED_CODES[reason]
        if status_code in buyer_statuses:
            return None, "GOODS_NOT_SHIPPED"
    if status_code in FULFILLMENT_NOTE_ISSUED_STATUSES:
        # Номер накладной — ДО смены статуса: событие `document.created` для CRM (шина rt_bus, на переходе в «выпущенный»)
        # должно нести итоговый номер, а не `DN-<id>` (FIX-55, m2 D-6).
        issue_delivery_note(obj)
    from integration.services import document_events, events

    prev_status_code = obj.status.code if obj.status_id else None
    prev_eta = obj.expected_delivery_date
    with document_events.watch_document_issue("waybill", obj):  # document.created на выпуске накладной
        obj.status = FulfillmentStatus.objects.get(code=status_code)
        now = timezone.now()
        # Отметки доставки из Платформы (L0-1, `sales.services.delivery_progress`) передают дату отправки и доставки явно;
        # «В пути» и «Доставлено» без отметки «Отгружено» тоже значат, что товар ушёл — дата отгрузки не остаётся пустой.
        moved = (FulfillmentStatusCode.SHIPPED, FulfillmentStatusCode.IN_TRANSIT, FulfillmentStatusCode.DELIVERED)
        if status_code in moved and not obj.shipped_at:
            obj.shipped_at = extra.get("shipped_at") or now
        if status_code == FulfillmentStatusCode.DELIVERED and (extra.get("delivered_at") or not obj.delivered_at):
            obj.delivered_at = extra.get("delivered_at") or now
        if status_code == FulfillmentStatusCode.ACCEPTED and not obj.accepted_at:
            obj.accepted_at = now
        for key in ("tracking_number", "carrier", "expected_delivery_date", "notes"):
            if key in extra and extra[key] is not None:
                setattr(obj, key, extra[key])
        obj.save()
    # Строки поставки идут за исполнением в той же транзакции (создаются, если их ещё нет): иначе карточка проекта
    # показывает «Комплектуется» у уже отгруженного, пока клиент не откроет портал.
    from sales.services.delivery_lines import sync_delivery_lines

    sync_delivery_lines([obj])
    # События шины (rt_bus) о ходе поставки — в транзакции изменения. Приёмку делает клиент (`client_contact`): лицо события —
    # клиент, а не «система». В контракте у статуса поставки нет `accepted`, поэтому CRM видит «доставлено», а то, что
    # принято, говорит `line_summary`.
    if client_contact is not None:
        actor = events.client_actor(client_contact)
    elif on_behalf_by is not None:
        actor = events.build_actor(user=on_behalf_by)
    else:
        actor = None
    if prev_status_code != status_code:
        events.publish_delivery_event(
            "delivery.status_changed",
            obj,
            line_summary=(
                "Все строки приняты клиентом" if status_code == FulfillmentStatusCode.ACCEPTED else "Строки поставки"
            ),
            previous_eta=prev_eta,
            actor=actor,
        )
    if prev_eta and obj.expected_delivery_date and prev_eta != obj.expected_delivery_date:
        events.publish_delivery_event("delivery.eta_changed", obj, previous_eta=prev_eta)
    if client_contact is not None:
        from core.audit import log_admin_action

        log_admin_action(
            entity_type="fulfillment",
            entity_id=obj.pk,
            action="Исполнение принято клиентом",
            detail=f"Сделка #{obj.deal_id}: все строки поставки приняты, принял {client_contact.name}",
            event_code="fulfillment.accepted_by_client",
            event_params={"deal_id": obj.deal_id, "fulfillment_id": obj.pk, "contact_id": client_contact.pk},
            level="SUCCESS",
            company_id=obj.deal.company_id,
            contact_id=client_contact.pk,
            deal_id=obj.deal_id,
        )
    elif on_behalf_by is not None:
        from core.audit import log_admin_action

        log_admin_action(
            entity_type="fulfillment",
            entity_id=obj.pk,
            action="Исполнение принято: записал сотрудник",
            detail=f"Сделка #{obj.deal_id}: все строки поставки приняты со слов клиента",
            actor=on_behalf_by,
            event_code="fulfillment.accepted_on_behalf",
            event_params={"deal_id": obj.deal_id, "fulfillment_id": obj.pk, "user_id": on_behalf_by.pk},
            level="SUCCESS",
            company_id=obj.deal.company_id,
            deal_id=obj.deal_id,
        )
    # Auto-close deal when accepted by client
    if status_code == FulfillmentStatusCode.ACCEPTED:
        transition_deal_stage(obj.deal, DealStageCode.CLOSED_WON, actor=on_behalf_by, reason="Приёмка клиентом")
    # Движение груза не порождало ни одного уведомления: покупатель, ждущий поставку, не
    # узнавал ни об отгрузке, ни о доставке. Адресат — противоположная сторона.
    from django.db import transaction

    from .deal_notifications import notify_fulfillment_status

    transaction.on_commit(lambda: notify_fulfillment_status(obj, status_code, actor, on_behalf_by=on_behalf_by))
    return obj, None


def _render_delivery_note_pdf(fulfillment) -> None:
    """Накладная на отгрузку (D2b, паттерн Odoo Delivery Slip): печатный артефакт отгрузки.

    Состав отправления — billable-позиции КП победившего договора (юридически согласованный
    товар); подписи «двух рук» (отправитель/получатель) — печатное основание приёмки для
    двустороннего акта (G1).
    """
    from io import BytesIO

    from django.core.files.base import ContentFile
    from django.template.loader import render_to_string
    from weasyprint import HTML

    from .document_blocks import company_template_for, render_delivery_note_body
    from .documents import brand_context_for_pdf, document_brand_context

    contract = fulfillment.contract
    quote = contract.quote if (contract and contract.quote_id) else None
    supplier = _delivery_note_supplier(fulfillment)
    number = ensure_delivery_note_number(fulfillment, supplier)
    brand = document_brand_context(supplier)
    ccy = contract.currency.code if (contract and contract.currency_id) else BASE_CURRENCY
    items = quote.items.billable().select_related("product") if quote else []
    template = company_template_for(supplier, "DELIVERY_NOTE")
    body = render_delivery_note_body(
        fulfillment, items, ccy, template, seller=brand.get("seller"), seller_profile=brand.get("seller_profile")
    )
    html_string = render_to_string(
        "crm/delivery_note_pdf_templated.html",
        {
            "fulfillment": fulfillment,
            "note_number": number,
            "company": fulfillment.deal.company,
            "contact": getattr(fulfillment.deal, "contact", None),
            "body_html": body,
            **brand_context_for_pdf(brand),
        },
    )
    buf = BytesIO()
    HTML(string=html_string).write_pdf(buf)
    save_rendered_pdf(fulfillment, f"DeliveryNote_{number}.pdf", ContentFile(buf.getvalue()))

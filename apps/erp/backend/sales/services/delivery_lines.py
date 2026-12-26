"""Строки поставки (FIX-22): создание из подтверждённого заказа, перенос хода исполнения, приёмка и замечание клиента.

Бизнес-логика только здесь; портал (`portal/views.py`) — тонкая обёртка. Ошибки — кортеж `(объект, None)` /
`(None, КОД)`, как у остальных сервисов ERP; код портал переводит в свой `ErrorCode`.

Откуда берутся строки. Заказ клиента — оплачиваемые позиции (`QuoteItem.objects.billable()`) последней версии КП в
статусе `APPROVED`. Пока склада и заказов поставщикам нет (M4), ход исполнения ведёт `Fulfillment` сделки (один на
сделку), и `sync_delivery_lines` переносит его статус, срок, трек и дату отгрузки на все строки сделки. Строка,
которую клиент принял или оспорил, больше не перезаписывается: это его решение, а не ход склада. События для CRM
(`delivery.line_accepted|disputed`, FIX-37) уходят из `accept_delivery_line` / `dispute_delivery_line`.
"""

from __future__ import annotations

import logging
from typing import Iterable, Optional, Tuple

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone
from sales.models import ActivityLog, DeliveryLine, DeliveryLineStatus, Fulfillment, Quote, QuoteItem

from crm.constants import FulfillmentStatusCode, QuoteStatusCode
from notifications.text_format import deal_ref

logger = logging.getLogger(__name__)

#: Статус исполнения сделки → статус строки поставки. `READY_TO_SHIP` у `Fulfillment` нет (склад — M4).
FULFILLMENT_TO_LINE_STATUS = {
    FulfillmentStatusCode.PENDING: DeliveryLineStatus.ASSEMBLING,
    FulfillmentStatusCode.SHIPPED: DeliveryLineStatus.SHIPPED,
    FulfillmentStatusCode.IN_TRANSIT: DeliveryLineStatus.IN_TRANSIT,
    FulfillmentStatusCode.DELIVERED: DeliveryLineStatus.DELIVERED,
    FulfillmentStatusCode.ACCEPTED: DeliveryLineStatus.ACCEPTED,
    FulfillmentStatusCode.DISPUTED: DeliveryLineStatus.DISPUTED,
}

#: Решения клиента: после них ход склада строку не меняет.
CLIENT_FINAL_STATUSES = (DeliveryLineStatus.ACCEPTED, DeliveryLineStatus.DISPUTED)

#: WAY-ACCEPT-1: почему по строке сейчас нельзя записать решение клиента — код называет причину, а не «другой статус».
ALREADY_ACCEPTED, ALREADY_DISPUTED = "DELIVERY_LINE_ALREADY_ACCEPTED", "DELIVERY_LINE_ALREADY_DISPUTED"
NOT_DELIVERED, NOT_SHIPPED = "DELIVERY_LINE_NOT_DELIVERED", "DELIVERY_LINE_NOT_SHIPPED"
STATE_REFUSALS = (ALREADY_ACCEPTED, ALREADY_DISPUTED, NOT_DELIVERED, NOT_SHIPPED)


def line_state_refusal(statuses: Iterable[str]) -> str:
    """Причина отказа по статусам строк, ни одна из которых не ждёт решения клиента: уже решено — прежде всего (окно
    устарело), затем «ещё не доставлено» и «ещё не отгружено»."""
    found = set(statuses)
    if DeliveryLineStatus.ACCEPTED in found:
        return ALREADY_ACCEPTED
    if DeliveryLineStatus.DISPUTED in found:
        return ALREADY_DISPUTED
    if found & {DeliveryLineStatus.SHIPPED, DeliveryLineStatus.IN_TRANSIT}:
        return NOT_DELIVERED
    return NOT_SHIPPED


def claim_refusal(line: DeliveryLine) -> Optional[str]:
    """CLAIM-LATE-1: may a claim be filed for this line — the one rule of the Cabinet, the card and its record. `None` —
    yes: the line is with the client and undecided. Whether the project is completed plays no part (owner decision
    2026-12-26), and no deadline is set."""
    return None if line.status == DeliveryLineStatus.DELIVERED else line_state_refusal([line.status])


def _line_status(fulfillment: Fulfillment) -> str:
    code = fulfillment.status.code if fulfillment.status_id else FulfillmentStatusCode.PENDING
    return FULFILLMENT_TO_LINE_STATUS.get(code, DeliveryLineStatus.ASSEMBLING)


def shipments_by_item(quote_item_ids) -> dict[int, list[dict]]:
    """Отгрузки со склада по строкам заказа: `{quote_item_id: [{shipped_at, quantity, tracking, carrier}]}` по порядку.

    Факт, из которого строка становится «Отгружено», пока исполнение сделки целиком ещё «Собирается» (частичная
    отгрузка): статус исполнения ставится только когда ушёл весь товар, а склад уже отдал часть строк. Отсюда же клиент
    видит, сколько ушло и каждую накладную перевозчика. Склад, ячейка и номер внутренней накладной клиенту не уходят.
    """
    from django.db.models import Sum
    from inventory.models import ShipmentLine

    rows = (
        ShipmentLine.objects.filter(quote_item_id__in=quote_item_ids)
        .values(
            "quote_item_id",
            "shipment_id",
            "shipment__shipped_at",
            "shipment__tracking",
            "shipment__carrier",
        )
        .annotate(total=Sum("quantity"))
        .order_by("shipment__shipped_at", "shipment_id")
    )
    result: dict[int, list[dict]] = {}
    for row in rows:
        result.setdefault(row["quote_item_id"], []).append(
            {
                "shipped_at": row["shipment__shipped_at"],
                "quantity": row["total"],
                "tracking": row["shipment__tracking"],
                "carrier": row["shipment__carrier"],
            }
        )
    return result


def _line_tracking(shipments: list[dict], fulfillment: Fulfillment, deal_trackings: set) -> str:
    """Накладные строки: свои отгрузки; нет своих — накладная исполнения, если это не накладная чужой отгрузки."""
    limit = DeliveryLine._meta.get_field("tracking").max_length
    own: list[str] = []
    for tracking in dict.fromkeys(row["tracking"] for row in shipments if row["tracking"]):
        if len(", ".join([*own, tracking])) <= limit:
            own.append(tracking)
    if own:
        return ", ".join(own)
    common = fulfillment.tracking_number or ""
    return "" if shipments and common in deal_trackings else common


def _shipment_trackings(deal_ids: list[int]) -> dict[int, set]:
    from inventory.models import Shipment

    result: dict[int, set] = {}
    for deal_id, tracking in Shipment.objects.filter(deal_id__in=deal_ids).values_list("deal_id", "tracking"):
        if tracking:
            result.setdefault(deal_id, set()).add(tracking)
    return result


def _unit_name(item: QuoteItem) -> str:
    if item.unit:
        return item.unit
    product = item.product
    return product.uom.name if product is not None and product.uom_id else ""


def _title(item: QuoteItem) -> str:
    product = item.product
    return ((product.name if product is not None else "") or item.imported_raw_name or "")[:500]


def _approved_quotes_by_deal(deal_ids: list[int]) -> dict[int, Quote]:
    quotes = (
        Quote.objects.filter(deal_id__in=deal_ids, status__code=QuoteStatusCode.APPROVED)
        .order_by("deal_id", "-version")
        .prefetch_related(
            # Позиции заказа в порядке КП; товар и единица — одним запросом, чтобы не ходить за ними по строкам.
            Prefetch(
                "items",
                queryset=QuoteItem.objects.billable().select_related("product__uom").order_by("position", "id"),
                to_attr="order_items",
            )
        )
    )
    by_deal: dict[int, Quote] = {}
    for quote in quotes:
        by_deal.setdefault(quote.deal_id, quote)  # старшая версия подтверждённого КП
    return by_deal


def sync_delivery_lines(fulfillments: Iterable[Fulfillment]) -> int:
    """Довести строки поставки до состояния исполнения сделок. Идемпотентно. Возвращает число созданных строк.

    Создаёт недостающие строки подтверждённого заказа и обновляет статус, срок, трек и дату отгрузки у строк,
    которые клиент ещё не принял и не оспорил. Сам `Fulfillment` не меняет.
    """
    fulfillments = [f for f in fulfillments]
    if not fulfillments:
        return 0
    deal_ids = [f.deal_id for f in fulfillments]
    quotes = _approved_quotes_by_deal(deal_ids)
    # Строки читаются ДО факта склада: параллельная отгрузка между двумя чтениями может дать лишь «ещё не отгружено»
    # по устаревшему снимку строк, но не откатит строку назад (факт склада читается позже и не старее строк).
    existing: dict[int, DeliveryLine] = {
        line.quote_item_id: line
        for line in DeliveryLine.objects.filter(deal_id__in=deal_ids).select_related("quote_item")
    }
    shipments = shipments_by_item([item.pk for quote in quotes.values() for item in quote.order_items])
    deal_trackings = _shipment_trackings(deal_ids)

    to_create: list[DeliveryLine] = []
    to_update: list[tuple[list[int], dict]] = []  # (id строк, новые значения) — по сделке
    stale_ids: list[int] = []
    for fulfillment in fulfillments:
        quote = quotes.get(fulfillment.deal_id)
        if quote is None:
            continue  # заказа нет — строк нет, выдумывать нечего
        # Заказ пересобран новой версией КП: строки старой, которых клиент не касался, больше не поставка.
        stale_ids += [
            line.pk
            for line in existing.values()
            if line.deal_id == fulfillment.deal_id
            and line.quote_item.quote_id != quote.pk
            and line.status not in CLIENT_FINAL_STATUSES
        ]
        wanted = {
            "status": _line_status(fulfillment),
            "eta": fulfillment.expected_delivery_date,
            "tracking": fulfillment.tracking_number or "",
            "shipped_at": fulfillment.shipped_at,
            "accepted_at": fulfillment.accepted_at if _line_status(fulfillment) in CLIENT_FINAL_STATUSES else None,
        }
        changed_ids: list[int] = []
        for number, item in enumerate(quote.order_items, start=1):
            line = existing.get(item.pk)
            own = shipments.get(item.pk, [])
            line_wanted = wanted
            tracking = _line_tracking(own, fulfillment, deal_trackings.get(fulfillment.deal_id, set()))
            if tracking != wanted["tracking"]:
                line_wanted = {**wanted, "tracking": tracking}
            shipped_qty = sum(row["quantity"] for row in own)
            if item.quantity is not None and shipped_qty and shipped_qty >= item.quantity:
                # Склад отдал строку целиком: дата отгрузки — факт склада, а не момент, когда ушло всё исполнение
                # (при отгрузке в разные дни дата ушедшей раньше строки не должна сдвигаться).
                line_wanted = {**line_wanted, "shipped_at": own[-1]["shipped_at"]}
                if wanted["status"] == DeliveryLineStatus.ASSEMBLING:
                    # Исполнение ещё «Собирается» (ушла часть заказа), а эта строка отгружена целиком.
                    line_wanted["status"] = DeliveryLineStatus.SHIPPED
            if line is None:
                to_create.append(
                    DeliveryLine(
                        deal_id=fulfillment.deal_id,
                        quote_item=item,
                        line_no=number,
                        title=_title(item),
                        quantity=item.quantity,
                        unit=_unit_name(item),
                        **line_wanted,
                    )
                )
            elif line.status not in CLIENT_FINAL_STATUSES and any(
                getattr(line, field) != value for field, value in line_wanted.items()
            ):
                if line_wanted is wanted:
                    changed_ids.append(line.pk)
                else:
                    to_update.append(([line.pk], line_wanted))
        if changed_ids:
            to_update.append((changed_ids, wanted))

    # Строки прочитаны заранее, а клиент мог принять или оспорить их, пока sync считал: запись и удаление идут с
    # условием «решения клиента нет» прямо в SQL (а не по прочитанному снимку), иначе решение пропало бы.
    if stale_ids:
        DeliveryLine.objects.filter(pk__in=stale_ids).exclude(status__in=CLIENT_FINAL_STATUSES).delete()
    if to_create:
        # Две вкладки портала открывают список одновременно: вторая вставка ничего не ломает.
        DeliveryLine.objects.bulk_create(to_create, ignore_conflicts=True)
    for ids, values in to_update:
        DeliveryLine.objects.filter(pk__in=ids).exclude(status__in=CLIENT_FINAL_STATUSES).update(
            **values, updated_at=timezone.now()
        )
    return len(to_create)


def sync_company_delivery_lines(company) -> None:
    """Строки поставки по всем сделкам компании клиента (портал зовёт перед чтением и перед приёмкой)."""
    sync_delivery_lines(Fulfillment.objects.filter(deal__company=company).select_related("status"))


def _can_act(contact, line: DeliveryLine) -> bool:
    return bool(contact is not None and contact.can_act and contact.company_id == line.deal.company_id)


def _publish_decision(line: DeliveryLine, contact) -> None:
    """Событие шины о решении клиента (FIX-37): `delivery.line_accepted|disputed`, в транзакции решения.

    Откат решения — нет события; сбой публикации откатывает и само решение клиента (события и состояния не расходятся,
    `except Exception` вокруг публикации нет): клиент видит ошибку и повторяет.
    """
    from integration.services import events

    meta = line.decision_meta if isinstance(line.decision_meta, dict) else {}
    events.publish_delivery_line_decision(line, contact, client_name=meta.get("counterparty_person") or None)


def close_fulfillment_if_all_accepted(deal_id: int, contact, staff=None) -> Optional[Fulfillment]:
    """Все строки поставки сделки приняты клиентом → исполнение сделки `ACCEPTED` (FIX-62, Q-FIX22-5 ч. 2).

    Идёт через сервис `update_fulfillment_status` с актором «клиент» (`client_contact`): сервис по-прежнему отвергает
    любого пользователя ERP (FIX-13), а след — запись `fulfillment.accepted_by_client` и событие `delivery.status_changed`
    с `actor.type=client`. Условия: исполнение в `DELIVERED` (до склада строки принять нельзя), строк ≥ 1 и каждая
    `accepted`; частичная приёмка и спор (`disputed` среди строк) исполнение не меняют. Строка исполнения блокируется
    ДО подсчёта строк: две вкладки, принимающие последние строки одновременно, сходятся в одном месте, и закрывает
    исполнение та транзакция, что видит решение соседней. Сбой перехода решение клиента по строке не отменяет: след
    в журнале (`fulfillment.accept_failed`) для ручного разбора. Возвращает исполнение, если оно сменило статус.
    """
    fulfillment = (
        Fulfillment.objects.select_for_update(of=("self",)).select_related("status").filter(deal_id=deal_id).first()
    )
    if fulfillment is None or fulfillment.status is None or fulfillment.status.code != FulfillmentStatusCode.DELIVERED:
        return None
    statuses = set(DeliveryLine.objects.filter(deal_id=deal_id).values_list("status", flat=True))
    if statuses != {DeliveryLineStatus.ACCEPTED}:
        return None

    from crm.services import fulfillment as fulfillment_service

    error: Optional[str] = None
    changed = None
    try:
        with transaction.atomic():
            changed, error = fulfillment_service.update_fulfillment_status(
                deal_id, None, FulfillmentStatusCode.ACCEPTED, client_contact=contact, on_behalf_by=staff
            )
            if error:
                transaction.set_rollback(True)
    except (ValueError, ValidationError, ObjectDoesNotExist):
        # Ошибки самого перехода исполнения (валидация, FSM, нет справочника): изолированы точкой сохранения выше и не отменяют
        # решение клиента по строке — след в журнале ниже. Всё прочее (в том числе сбой шины `RtBusError` и БД) идёт наверх:
        # публикация не глотается, откатывается и решение клиента (клиент повторит), событие и состояние не расходятся.
        logger.exception("Не удалось перевести исполнение сделки #%s в ACCEPTED после приёмки всех строк", deal_id)
        error = "EXCEPTION"
    if error:
        deal = fulfillment.deal
        ActivityLog.objects.create(
            action="Исполнение не переведено в «принято»",
            detail=f"Все строки сделки #{deal_id} приняты клиентом, но исполнение не сменило статус ({error}); "
            "перевести вручную",
            event_code="fulfillment.accept_failed",
            event_params={"deal_id": deal_id, "error": error},
            level="ERROR",
            deal=deal,
            company_id=deal.company_id,
        )
        return None
    return changed


def _decision_allowed(contact, line: DeliveryLine, on_behalf) -> bool:
    """Решение по строке: клиент из портала или сотрудник, записавший его со слов клиента (КЛИЕНТ-ЗА-2)."""
    if on_behalf is not None:
        from sales.services.delivery_progress import may_mark

        return may_mark(on_behalf.recorded_by)
    return _can_act(contact, line)


def _decider_log(contact, on_behalf) -> dict:
    """Кто записан в журнал: контакт клиента или сотрудник с источником (`event_params.on_behalf`)."""
    if on_behalf is None:
        return {"params": {"contact_id": contact.pk}, "who": contact.name, "user": None, "contact": contact}
    return {
        "params": {"on_behalf": on_behalf.journal(), "recorded_by": on_behalf.recorded_by.pk},
        "who": f"{on_behalf.counterparty_person}, {on_behalf.words()}",
        "user": on_behalf.recorded_by,
        "contact": None,
    }


def _line_params(line: DeliveryLine) -> dict:
    """Какая строка — для истории проекта и лент."""
    return {"line_id": line.pk, "line_no": line.line_no, "deal_id": line.deal_id, "title": line.title}


def _meta(kind: str, on_behalf) -> dict:
    """Снимок на строке: чья запись и из какого источника; решил сам клиент — пусто."""
    return {} if on_behalf is None else {**on_behalf.meta(kind), "kind": kind}


@transaction.atomic
def accept_delivery_line(line_id: int, contact, *, on_behalf=None) -> Tuple[Optional[DeliveryLine], Optional[str]]:
    """Клиент принимает строку: только `delivered` → `accepted`; `on_behalf` — то же со слов клиента, записал сотрудник.

    Строку уже принял сотрудник со слов клиента — повтор в кабинете не ошибка и не действие; свой повтор клиента и
    запись сотрудника по уже решённой строке — отказ с причиной (`line_state_refusal`).
    """
    line = DeliveryLine.objects.select_for_update().select_related("deal").get(pk=line_id)
    if not _decision_allowed(contact, line, on_behalf):
        return None, "MEMBER_REQUIRED_FOR_ACTION"
    recorded = line.status == DeliveryLineStatus.ACCEPTED and line.decision_meta.get("kind") == "accepted"
    if recorded and on_behalf is None:
        return line, None  # приёмку уже записал сотрудник со слов клиента: повтор клиентом в кабинете ничего не меняет
    if line.status != DeliveryLineStatus.DELIVERED:
        return None, line_state_refusal([line.status])
    who = _decider_log(contact, on_behalf)
    line.status = DeliveryLineStatus.ACCEPTED
    line.accepted_at = timezone.now()
    line.decision_meta = _meta("accepted", on_behalf)
    line.save(update_fields=["status", "accepted_at", "decision_meta", "updated_at"])
    ActivityLog.objects.create(
        action="Поставка принята клиентом",
        detail=f"Строка {line.line_no} «{line.title}» по сделке #{line.deal_id} принята: {who['who']}",
        event_code="delivery.line_accepted",
        event_params={**_line_params(line), **who["params"]},
        user=who["user"],
        contact=who["contact"],
        level="SUCCESS",
        deal=line.deal,
        company_id=line.deal.company_id,
    )
    staff = on_behalf.recorded_by if on_behalf is not None else None
    _publish_decision(line, contact)
    close_fulfillment_if_all_accepted(line.deal_id, contact, staff)
    return line, None


@transaction.atomic
def dispute_delivery_line(
    line_id: int, contact, reason: str, *, on_behalf=None
) -> Tuple[Optional[DeliveryLine], Optional[str]]:
    """Клиент оспаривает строку: только `delivered` → `disputed` (`claim_refusal`), причина в `remark`, менеджеру —
    задача. Проект это не открывает заново: стадия, счета и акт остаются как были."""
    clean_reason = (reason or "").strip()
    if not clean_reason:
        return None, "REASON_REQUIRED"
    line = DeliveryLine.objects.select_for_update().select_related("deal").get(pk=line_id)
    if not _decision_allowed(contact, line, on_behalf):
        return None, "MEMBER_REQUIRED_FOR_ACTION"
    if refusal := claim_refusal(line):
        return None, refusal
    who = _decider_log(contact, on_behalf)
    line.status = DeliveryLineStatus.DISPUTED
    line.remark = clean_reason
    line.accepted_at = timezone.now()
    line.decision_meta = _meta("claim", on_behalf)
    line.save(update_fields=["status", "remark", "accepted_at", "decision_meta", "updated_at"])
    params = {**_line_params(line), "reason": clean_reason, **who["params"]}
    ActivityLog.objects.create(
        action="Поставка оспорена клиентом",
        detail=f"Строка {line.line_no} «{line.title}» по сделке #{line.deal_id}: {clean_reason}",
        event_code="delivery.line_disputed",
        event_params=params,
        user=who["user"],
        contact=who["contact"],
        level="WARNING",
        deal=line.deal,
        company_id=line.deal.company_id,
    )
    _publish_decision(line, contact)
    transaction.on_commit(lambda: _notify_dispute(line, clean_reason, recorded_by=on_behalf is not None))
    return line, None


#: Итог претензии, который записывает сотрудник (КЛИЕНТ-ЗА-2): принято, заменено, возврат, снижена цена.
RESOLUTIONS = ("accepted", "replaced", "returned", "price_reduced")


@transaction.atomic
def settle_delivery_line(line_id: int, actor, outcome: str, note: str) -> Tuple[Optional[DeliveryLine], Optional[str]]:
    """Сотрудник закрывает претензию: `disputed` → `accepted` с итогом и заметкой; претензия остаётся в `remark` и журнале.

    Коды: `MEMBER_REQUIRED_FOR_ACTION`, `RESOLUTION_INVALID`, `NOTE_REQUIRED`, `DELIVERY_LINE_NOT_DISPUTED`. Все строки приняты —
    исполнение и сделка закрываются так же, как после приёмки клиентом."""
    from sales.services.delivery_progress import may_mark

    clean = (note or "").strip()
    if outcome not in RESOLUTIONS:
        return None, "RESOLUTION_INVALID"
    if not clean:
        return None, "NOTE_REQUIRED"
    line = DeliveryLine.objects.select_for_update().select_related("deal").get(pk=line_id)
    if not may_mark(actor):
        return None, "MEMBER_REQUIRED_FOR_ACTION"
    if line.status != DeliveryLineStatus.DISPUTED:
        return None, "DELIVERY_LINE_NOT_DISPUTED"
    now = timezone.now()
    line.status = DeliveryLineStatus.ACCEPTED
    line.resolution = outcome
    line.resolution_note = clean
    line.accepted_at = now
    meta = dict(line.decision_meta) if isinstance(line.decision_meta, dict) else {}
    meta["settlement"] = {
        "recorded_by_id": actor.pk,
        "recorded_by_name": (actor.get_full_name() or "").strip() or actor.email,
        "recorded_at": now.isoformat(),
    }
    line.decision_meta = meta
    line.save(update_fields=["status", "resolution", "resolution_note", "accepted_at", "decision_meta", "updated_at"])
    ActivityLog.objects.create(
        action="Претензия клиента закрыта",
        detail=f"Строка {line.line_no} «{line.title}» по сделке #{line.deal_id}: {outcome}, {clean}",
        event_code="delivery.line_settled",
        event_params={**_line_params(line), "outcome": outcome, "note": clean},
        user=actor,
        level="SUCCESS",
        deal=line.deal,
        company_id=line.deal.company_id,
    )
    _publish_decision(line, None)
    _close_dispute_notices(line)
    close_fulfillment_if_all_accepted(line.deal_id, None, actor)
    return line, None


def _close_dispute_notices(line: DeliveryLine) -> None:
    """Претензия закрыта — её уведомление менеджеру ничего больше не ждёт и из колокольчика уходит (§17.5)."""
    from notifications.models import Notification

    Notification.objects.filter(
        deal_id=line.deal_id,
        event_code="delivery.line_disputed",
        event_params__line_no=line.line_no,
        is_read=False,
    ).update(is_read=True)


def _notify_dispute(line: DeliveryLine, reason: str, *, recorded_by: bool = False) -> None:
    """Задача ответственному сделки и тем, кто ведёт поставки: уведомление ERP с разбором причины (центр уведомлений бэк-офиса).

    `recorded_by` — претензию записал сотрудник со слов клиента: так и сказано (§18.3)."""
    from crm.services.deal_notifications import notify_deal_users
    from crm.services.deal_recipients import deal_event_recipients
    from notifications.services import spa_link

    notify_deal_users(
        deal_event_recipients(line.deal, "fulfillment.manage", event="delivery.line_disputed"),
        deal=line.deal,
        title="Поставка оспорена: отмечено сотрудником" if recorded_by else "Клиент оспорил поставку",
        message=f"Сделка {deal_ref(line.deal)}, строка {line.line_no} «{line.title}»: {reason}",
        link=spa_link("fulfillments"),
        type_code="WARNING",
        event_code="delivery.line_disputed",
        event_params={"deal_id": line.deal_id, "line_no": line.line_no, "title": line.title, "reason": reason}
        | ({"on_behalf": True} if recorded_by else {}),
    )

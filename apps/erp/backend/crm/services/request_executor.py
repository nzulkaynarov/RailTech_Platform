"""Исполнитель заявки — наш человек, чьи имя, телефон и почта печатаются в документах (`deal.manager`).

Передать заявку коллеге может тот, кто может её закрыть (ответственный или держатель `deal.manage`, `can_close_request`);
принять — активный сотрудник своей компании с правом `quote.send` (отправка КП клиенту: «Клиенты» Платформы — полный
доступ). Поле то же, что и у заявки из CRM (`manager_for`), новой таблицы нет; журнал — `ActivityLog` сделки.
Уже отправленные КП не меняются: у них замороженный PDF, новый исполнитель виден только следующим документам."""

from __future__ import annotations

from typing import Any

from django.db import transaction

from accounts.models import CustomUser
from accounts.services.permissions import member_has_permission
from core.tenant import own_company_id
from crm.services import calculation as calc
from notifications.mail_address import clean_address

CHANGE_EVENT = "request.executor_changed"
SEND_PERMISSION = "quote.send"


def executor_of(deal):
    """Кто печатается в КП и показан в карточке: `deal.manager`, иначе ответственный, взявший заявку; нет обоих — никто."""
    return getattr(deal, "manager", None) or getattr(deal, "assigned_to", None)


def signature_of(deal) -> dict[str, str | bool]:
    """Подпись документного письма контрагенту (стандарт документов §9): исполнитель заявки — имя, должность, телефон, почта.
    Нет исполнителя (или он отключён) — подпишет название компании, не платформы и не автор документа (клиенту он не показан,
    `_quote_manager`). `signed` включает подпись в оболочке письма."""
    person = executor_of(deal) if deal is not None else None
    name = (person.get_full_name() or "").strip() if person is not None and person.is_active else ""
    if not name:
        return {"signed": True}
    return {
        "signed": True,
        "executor_name": name,
        "executor_position": (getattr(person, "position", "") or "").strip(),
        "executor_phone": (getattr(person, "phone", "") or "").strip(),
        "executor_email": (getattr(person, "email", "") or "").strip(),
    }


def reply_to_for(deal) -> list[str]:
    """Адрес для ответа на письмо с документом контрагенту (DOC-REPLY-TO, DECISIONS 2026-12-15): почта исполнителя заявки —
    того, чьё имя напечатано в документе. Нет исполнителя, он отключён или у него нет (или негодная) почта — пусто: автор
    документа не подставляется (клиенту он не показан, `_quote_manager`). Общий ящик компании добавляет почтовый сервис CRM
    при отправке письма документа. Единственное место правила на стороне ERP — все письма документов зовут это."""
    person = executor_of(deal) if deal is not None else None
    if person is None or not getattr(person, "is_active", False):
        return []
    address = clean_address(getattr(person, "email", ""))
    return [address] if address else []


def can_hand_over(deal, user) -> bool:
    """Тот же круг, что у правки заявки («Закрыть заявку»): ответственный, держатель зоны продаж, администратор."""
    return calc.can_close_request(deal, user)


def _is_open(deal) -> bool:
    stage = deal.stage.code if deal.stage_id else calc.DealStageCode.DRAFT
    return stage in calc.CLOSABLE_STAGES and not deal.is_project


def _eligible(user) -> bool:
    """Активный сотрудник своей компании с правом отправлять КП: тот, на кого заявку можно оформить."""
    company_id = own_company_id()
    if not company_id or not user.is_active or user.is_service:  # RESP-2: служебная запись — не исполнитель
        return False
    if not user.memberships.filter(company_id=company_id, is_active=True).exists():
        return False
    return member_has_permission(user, company_id, SEND_PERMISSION)


def executor_options(deal_id: int, user) -> list[dict[str, Any]]:
    """Кому можно передать заявку: активные сотрудники с правом, по имени. Ответственный — отдельной пометкой."""
    calc._require_staff(user)
    deal = calc._deal_or_404(deal_id)
    company_id = own_company_id()
    current = executor_of(deal)
    if not company_id:
        return []
    candidates = (
        CustomUser.objects.filter(
            is_active=True,
            memberships__company_id=company_id,
            memberships__is_active=True,
        )
        .distinct()
        .order_by("first_name", "last_name", "email")
    )
    return [
        {
            "id": person.pk,
            "name": calc.person_name(person),
            "position": person.position or None,
            "current": current is not None and person.pk == current.pk,
        }
        for person in candidates
        if _eligible(person)
    ]


@transaction.atomic
def hand_over(deal_id: int, user, executor_id: int) -> dict:
    """Передать заявку коллеге: `deal.manager` — он; в журнал — кто и кому. Тот же человек — без изменений и записи."""
    calc._require_staff(user)
    deal = calc._locked_deal_or_404(deal_id)
    if not can_hand_over(deal, user):
        raise calc.CalcError("ROLE_NOT_PERMITTED", 403)
    if not _is_open(deal):
        raise calc.CalcError("REQUEST_NOT_EDITABLE", 409)
    target = CustomUser.objects.filter(pk=executor_id).first()
    if target is None or not _eligible(target):
        raise calc.CalcError("EXECUTOR_NOT_ELIGIBLE", 400)
    previous = deal.manager
    if previous is None or previous.pk != target.pk:
        deal.manager = target
        deal.save(update_fields=["manager"])
        calc._log(
            deal,
            user,
            "Заявка передана",
            f"{calc.person_name(previous) or '—'} → {calc.person_name(target)}",
            CHANGE_EVENT,
            {
                "from_user_id": previous.pk if previous else None,
                "from": calc.person_name(previous) if previous else None,
                "to_user_id": target.pk,
                "to": calc.person_name(target),
            },
        )
        if target.pk != user.pk:
            _notify_new_executor(deal, target, user)
    deal.refresh_from_db()
    return calc._request_card(deal, calc.latest_task(deal.id), user)


def _notify_new_executor(deal, target, by) -> None:
    """Колокольчик новому исполнителю: заявка теперь у него (REQ-WAITING)."""
    from notifications.models import Notification, NotificationType
    from notifications.services import push_notification_ws
    from notifications.text_format import request_ref

    notification = Notification.objects.create(
        user_id=target.pk,
        type=NotificationType.objects.filter(code="INFO").first(),
        title="Вам передали заявку",
        message=f"Заявка {request_ref(deal)} теперь у вас. Передал(а) {calc.person_name(by)}.",
        link=f"#deal/{deal.id}",
        deal=deal,
        event_code="calc.request_handed_over",
        event_params={"deal_id": deal.id},
    )
    push_notification_ws(notification)

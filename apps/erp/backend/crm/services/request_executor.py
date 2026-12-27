"""Исполнитель заявки — наш человек, чьи имя, телефон и почта печатаются в документах (`deal.manager`).

Передать заявку коллеге может тот, кто может её закрыть (ведущий, держатель `deal.manage` или, пока ведущего нет, любой, кто
отправляет КП, `can_close_request`);
принять — активный сотрудник своей компании с правом `quote.send` (отправка КП клиенту: «Клиенты» Платформы — полный
доступ). Поле то же, что и у заявки из CRM (`manager_for`), новой таблицы нет; журнал — `ActivityLog` сделки.
Уже отправленные КП не меняются: у них замороженный PDF, новый исполнитель виден только следующим документам."""

from __future__ import annotations

from typing import Any

from django.db import transaction

from accounts.models import CustomUser
from accounts.services.staff_position import position_of
from crm.services import calculation as calc
from crm.services import zone_access
from crm.services.assignment import leader_can_act
from crm.services.calc_tasks import reconcile_request
from notifications.mail_address import clean_address

CHANGE_EVENT = "request.executor_changed"
SEND_PERMISSION = "quote.send"


def executor_of(deal):
    """Кто печатается в КП и показан в карточке: `deal.manager`, иначе ответственный, взявший заявку; нет обоих — никто."""
    return getattr(deal, "manager", None) or getattr(deal, "assigned_to", None)


def shown_executor(deal):
    """Whom the client is shown as ours on this request (RESP-2): the executor (`executor_of`) while a working Platform
    employee (`leader_can_act`), else nobody — no one is substituted. One rule for the documents, the letters, the
    «Отправка» window and Reply-To."""
    person = executor_of(deal) if deal is not None else None
    # not an account — the invented person of a template preview (`documents.sample`), shown as is
    if person is None or (isinstance(person, CustomUser) and not leader_can_act(person)):
        return None
    return person


def signature_by(person) -> dict[str, Any]:
    """Подпись письма с документом (SIG-1, стандарт документов §9): ERP её не собирает, а называет CRM только, кто подписывает
    (идентификатор сотрудника в CRM) и что письмо несёт документ; подпись — имя, должность, телефон, почта — строит CRM
    из своих данных сотрудника, на языке письма. Нет сотрудника, он отключён или не сопоставлен с CRM — `executor_id` пуст:
    подпишет компания, без имени."""
    crm_id = None
    if leader_can_act(person):
        mapping = getattr(person, "crm_user_mapping", None)
        crm_id = mapping.crm_user_id if mapping is not None else None
    return {"kind": "document", "executor_id": crm_id}


def signature_request(deal) -> dict[str, Any]:
    """Подпись письма с документом заявки: подписывает исполнитель заявки (`shown_executor`), не автор документа — клиенту он не
    показан (`_quote_manager`)."""
    return signature_by(shown_executor(deal))


def reply_to_for(deal) -> list[str]:
    """Адрес для ответа на письмо с документом контрагенту (DOC-REPLY-TO, DECISIONS 2026-12-15): почта исполнителя заявки —
    того, чьё имя напечатано в документе. Нет исполнителя, он отключён или у него нет (или негодная) почта — пусто: автор
    документа не подставляется (клиенту он не показан, `_quote_manager`). Общий ящик компании добавляет почтовый сервис CRM
    при отправке письма документа. Единственное место правила на стороне ERP — все письма документов зовут это."""
    person = shown_executor(deal)
    if person is None:
        return []
    address = clean_address(getattr(person, "email", ""))
    return [address] if address else []


def can_hand_over(deal, user) -> bool:
    """Тот же круг, что у правки заявки («Закрыть заявку»): общее правило `calc.may_act_on_request` (RESP-3)."""
    return calc.can_close_request(deal, user)


#: Всё, что ещё в работе: заявки до КП, отправленное КП и проекты после договора (закрытые — история).
IN_WORK_STAGES = (*calc.CLOSABLE_STAGES, calc.DealStageCode.CONTRACT_SIGNED)


def _is_open(deal) -> bool:
    """Заявку, чей ведущий действует, передают как прежде: до КП и не проект. Если человека нет (отключён, служебная
    запись) — на любом этапе работы и для проекта: иначе объект из списка «Без ответственного» не передать (RESP-3b)."""
    stage = deal.stage.code if deal.stage_id else calc.DealStageCode.DRAFT
    if calc.request_is_free(deal):
        return stage in IN_WORK_STAGES
    return stage in calc.CLOSABLE_STAGES and not deal.is_project


def _eligible(user) -> bool:
    """Кому можно передать заявку: действующий сотрудник своей компании (не администратор платформы и не служебная учётная
    запись: у них право «есть всегда») с правом отправлять КП, сотрудник Платформы. Одно правило с исполнителем зоны расчёта (`zone_access`).
    """
    return bool(user.is_active) and user.pk in zone_access.taker_ids(SEND_PERMISSION)


def executor_options(deal_id: int, user) -> list[dict[str, Any]]:
    """Кому можно передать заявку: активные сотрудники с правом, по имени. Ответственный — отдельной пометкой."""
    calc._require_staff(user)
    deal = calc._deal_or_404(deal_id)
    current = executor_of(deal)
    return [
        {
            "id": person.pk,
            "name": calc.person_name(person),
            "position": position_of(person) or None,
            "current": current is not None and person.pk == current.pk,
            # Сотрудник CRM (RESP-3b): список «без ответственного» Платформы называет принявшего по id CRM
            "crm_user_id": getattr(getattr(person, "crm_user_mapping", None), "crm_user_id", None),
        }
        for person in zone_access.holders_of(SEND_PERMISSION)
    ]


@transaction.atomic
def hand_over(deal_id: int, user, executor_id: int) -> dict:
    """Передать заявку коллеге: `deal.manager` — он; в журнал — кто и кому. Тот же человек — без изменений и записи."""
    calc._require_staff(user)
    deal = calc._locked_deal_or_404(deal_id)
    if not can_hand_over(deal, user):
        raise calc.request_refusal()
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
        reconcile_request(deal)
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

"""Уведомления по сделке: кому и куда (Rule 8).

Собрано в одном месте, потому что «кому уходит событие» раньше решалось на каждой площадке
заново, и на пути после договора половина событий не уведомляла никого: оплату продавец не
видел вовсе, акт не порождал ни одного уведомления, просрочка доставки уходила на legacy-поле
`deal.manager`, которое у реальных сделок покупатель/продавец почти всегда пустое.

Про ссылки. У уведомления есть FK на сделку, и центр уведомлений умеет вести на карточку по
нему. Точная ссылка (`spa_link`) ставится ТОЛЬКО когда у получателя есть доступная страница
этого документа: например, реестр актов открыт только продавцу (SELLER_PAGES), поэтому
покупателю по акту точная ссылка не ставится — он попадает на карточку сделки, где акт теперь
виден в блоке цепочки.
"""

from typing import Iterable, List

from notifications.services import notify_user, spa_link
from notifications.text_format import deal_ref, text_date, text_money


def buyer_team_user_ids(deal) -> List[int]:
    """Активные члены компании-покупателя (владельца сделки)."""
    if not deal.company_id:
        return []
    return list(deal.company.members.filter(is_active=True).values_list("user_id", flat=True))


def seller_team_user_ids(deal) -> List[int]:
    """Активные продающие сотрудники компании-владельца — продавца любой сделки (BUSINESS §3.3)."""
    from accounts.models import CustomUser
    from core.tenant import own_company_id

    company_id = own_company_id()
    if not company_id:
        return []
    return list(
        CustomUser.objects.filter(
            is_active=True,
            is_service=False,
            memberships__is_active=True,
            memberships__can_sell=True,
            memberships__company_id=company_id,
        )
        .values_list("id", flat=True)
        .distinct()
    )


def permission_holder_user_ids(permission: str) -> List[int]:
    """Активные сотрудники своей компании с правом `permission` в ролях (СОТР-1): кому адресовано действие, а не
    «всем продавцам». Суперпользователи не берутся: у администратора есть все права, но задача — не его."""
    from accounts.models import CompanyMember
    from core.tenant import own_company_id

    company_id = own_company_id()
    if not company_id:
        return []
    members = CompanyMember.objects.filter(
        company_id=company_id,
        is_active=True,
        user__is_active=True,
        user__is_superuser=False,
        user__is_service=False,  # RESP-2: служебная запись — не держатель права «для людей»
    ).prefetch_related("company_roles")
    return [m.user_id for m in members if any(permission in (role.permissions or []) for role in m.company_roles.all())]


def responsible_seller_ids(deal) -> List[int]:
    """Ответственный продавец сделки — взявший её из очереди (`assigned_to`), иначе прежний `manager`;
    только если он ещё сотрудник своей компании."""
    responsible = getattr(deal, "assigned_to_id", None) or getattr(deal, "manager_id", None)
    if not responsible:
        return []
    return [uid for uid in seller_team_user_ids(deal) if uid == responsible]


def notify_deal_users(
    user_ids: Iterable[int],
    *,
    deal,
    title: str,
    message: str,
    link: str,
    type_code: str,
    event_code: str = "",
    event_params: dict | None = None,
) -> int:
    """Разослать одно событие сделки списку получателей. Возвращает число отправленных.

    L1: `event_code`/`event_params` едут в уведомление, чтобы текст собирался на языке
    ЗРИТЕЛЯ; `title`/`message` остаются RU-fallback (Unfold-админка и строки до L1).
    """
    from accounts.models import CustomUser

    sent = 0
    for user in CustomUser.objects.filter(id__in=list(user_ids)):
        if notify_user(
            user=user,
            title=title,
            message=message,
            link=link,
            deal=deal,
            type_code=type_code,
            event_code=event_code,
            event_params=event_params or {},
        ):
            sent += 1
    return sent


def notify_payment_recorded(payment) -> int:
    """Продавцу — что деньги пришли. Раньше об оплате он не узнавал никак: событие писалось
    только в журнал активности."""
    invoice = payment.invoice
    deal = invoice.deal
    return notify_deal_users(
        seller_team_user_ids(deal),
        deal=deal,
        title="Оплата получена",
        message=f"По счёту {invoice.number} записана оплата на сумму {text_money(payment.amount, invoice.currency.code if invoice.currency_id else '')}",
        link=spa_link("invoices", invoice.id),
        type_code="SUCCESS",
        event_code="payment.recorded",
        event_params={"number": invoice.number, "amount": str(payment.amount)},
    )


def notify_act_issued(act) -> int:
    """Покупателю — что выставлен акт. Точной ссылки нет намеренно: реестр актов покупателю
    закрыт, и он попадёт на карточку сделки, где акт виден в цепочке."""
    deal = act.deal
    return notify_deal_users(
        buyer_team_user_ids(deal),
        deal=deal,
        title="Акт выставлен",
        message=f"По сделке {deal_ref(deal)} выставлен акт {act.number} — требуется подпись",
        link="",
        type_code="INFO",
        event_code="act.issued",
        event_params={"number": act.number, "deal_id": deal.pk},
    )


def notify_act_signed(act, signer, *, accepted_by_client: bool = False, on_behalf: bool = False) -> int:
    """Обеим сторонам — что акт принят; себе уведомление не шлём.

    Приёмка клиентом в кабинете — не подпись: в тексте «принят клиентом» (решение владельца 2026-11-22); скан,
    прикреплённый сотрудником, остаётся «подписан». `on_behalf` — приёмку записал сотрудник со слов клиента: так и
    сказано (§18.3), клиент сам ничего не нажимал."""
    if on_behalf:
        title, message = (
            "Акт принят: отмечено сотрудником",
            f"Акт {act.number} по сделке {deal_ref(act.deal)}: сотрудник отметил приёмку со слов клиента",
        )
    elif accepted_by_client:
        title, message = (
            "Акт принят клиентом",
            f"Акт {act.number} по сделке {deal_ref(act.deal)} принят клиентом",
        )
    else:
        title, message = ("Акт подписан", f"Акт {act.number} по сделке {deal_ref(act.deal)} подписан")
    deal = act.deal
    recipients = set(buyer_team_user_ids(deal)) | set(seller_team_user_ids(deal))
    recipients.discard(getattr(signer, "id", None))
    return notify_deal_users(
        recipients,
        deal=deal,
        title=title,
        message=message,
        link="",
        type_code="SUCCESS",
        event_code="act.signed",
        event_params={"number": act.number, "deal_id": deal.pk} | ({"on_behalf": True} if on_behalf else {}),
    )


def notify_act_rejected(act, actor, reason: str) -> int:
    """Исполнителю — что заказчик вернул акт с причиной (G2).

    Без этого отказ был бы тише согласия: акт молча уезжал обратно в черновик, и продавец
    узнавал бы об этом, только зайдя в реестр.
    """
    deal = act.deal
    # Акт возвращён на доработку: его дорабатывает тот, кто ведёт исполнение (`fulfillment.act`), и ответственный продавец
    recipients = set(permission_holder_user_ids("fulfillment.act")) | set(responsible_seller_ids(deal))
    recipients.discard(getattr(actor, "id", None))
    return notify_deal_users(
        recipients,
        deal=deal,
        title="Акт отклонён заказчиком",
        message=f"Акт {act.number} по сделке {deal_ref(deal)} возвращён на доработку: {reason}",
        link=spa_link("acts", act.id),
        type_code="WARNING",
        event_code="act.rejected",
        event_params={"number": act.number, "deal_id": deal.pk, "reason": reason},
    )


def notify_act_cancelled(act, actor, reason: str) -> int:
    """Заказчику — что исполнитель отозвал акт, и почему.

    Причина уходит вместе с уведомлением так же, как её включают в письмо об отзыве DocuSign и
    Adobe Acrobat Sign: документ исчезает из списка дел заказчика, и без основания это выглядит
    как сбой, а не как решение контрагента.
    """
    deal = act.deal
    recipients = set(buyer_team_user_ids(deal))
    recipients.discard(getattr(actor, "id", None))
    return notify_deal_users(
        recipients,
        deal=deal,
        title="Акт аннулирован исполнителем",
        message=f"Акт {act.number} по сделке {deal_ref(deal)} отозван: {reason}",
        link="",
        type_code="WARNING",
        event_code="act.cancelled",
        event_params={"number": act.number, "deal_id": deal.pk, "reason": reason},
    )


def notify_fulfillment_status(fulfillment, status_code: str, actor, *, on_behalf_by=None) -> int:
    """Смена статуса отгрузки — противоположной стороне.

    Отгружает продавец, принимает покупатель, поэтому адресат зависит от того, кто ходил:
    иначе человек получал бы уведомление о собственном действии. `on_behalf_by` — приёмку записал сотрудник со слов
    клиента: в тексте «отмечено сотрудником», а не «принята» (§18.3).
    """
    from ..constants import FulfillmentStatusCode

    deal = fulfillment.deal
    buyer_side_event = status_code in (FulfillmentStatusCode.ACCEPTED, FulfillmentStatusCode.DISPUTED)
    recipients = set(seller_team_user_ids(deal)) if buyer_side_event else set(buyer_team_user_ids(deal))
    recipients.discard(getattr(actor, "id", None))
    titles = {
        FulfillmentStatusCode.SHIPPED: "Груз отгружен",
        FulfillmentStatusCode.IN_TRANSIT: "Груз в пути",
        FulfillmentStatusCode.DELIVERED: "Груз доставлен",
        FulfillmentStatusCode.ACCEPTED: "Поставка принята",
        FulfillmentStatusCode.DISPUTED: "Поставка оспорена",
    }
    title = titles.get(status_code)
    if title is None:
        return 0
    marked = on_behalf_by is not None and status_code in (
        FulfillmentStatusCode.ACCEPTED,
        FulfillmentStatusCode.DISPUTED,
    )
    if marked:
        title = f"{title}: отмечено сотрудником"
    return notify_deal_users(
        recipients,
        deal=deal,
        title=title,
        message=f"Сделка {deal_ref(deal)}: статус поставки — {title.lower()}",
        link=spa_link("fulfillments"),
        type_code="WARNING" if status_code == FulfillmentStatusCode.DISPUTED else "INFO",
        # Один код на все статусы: сам статус — параметр, клиент печатает его из своего же
        # словаря статусов отгрузки (тот, что уже питает страницу «Отгрузки»).
        event_code="fulfillment.status_changed",
        event_params={"deal_id": deal.pk, "status_code": status_code} | ({"on_behalf": True} if marked else {}),
    )


def notify_delivery_overdue(fulfillment) -> int:
    """Просрочка доставки — ОБЕИМ сторонам.

    Прежде уведомление уходило на `deal.manager` — legacy-поле, у реальных сделок
    покупатель/продавец почти всегда пустое, так что задача считала обработанные строки, но
    де-факто не извещала никого.
    """
    from notifications.models import Notification

    deal = fulfillment.deal
    # Один раз на поставку и срок: задача идёт каждый день, а просрочка — одно событие. Новый
    # ожидаемый срок (перенесли и снова просрочили) — новое уведомление.
    marker = {"fulfillment_id": fulfillment.pk, "expected": str(fulfillment.expected_delivery_date or "")}
    if Notification.objects.filter(event_code="fulfillment.overdue", event_params__contains=marker).exists():
        return 0
    recipients = set(buyer_team_user_ids(deal)) | set(seller_team_user_ids(deal))
    return notify_deal_users(
        recipients,
        deal=deal,
        title="Просрочка по доставке",
        message=(
            f"Сделка {deal_ref(deal)}: ожидали {text_date(fulfillment.expected_delivery_date)}, "
            f"статус — {fulfillment.status.name if fulfillment.status else '—'}"
        ),
        link=spa_link("fulfillments"),
        type_code="WARNING",
        event_code="fulfillment.overdue",
        event_params={
            "deal_id": deal.pk,
            "fulfillment_id": fulfillment.pk,
            "expected": str(fulfillment.expected_delivery_date or ""),
            "status_code": fulfillment.status.code if fulfillment.status_id else "",
        },
    )

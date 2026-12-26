import logging
from functools import partial

from django.db import transaction
from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from crm.models import Deal

from .models import Notification, NotificationType
from .services import deal_path, platform_url, push_notification_ws
from .text_format import deal_ref, request_ref

logger = logging.getLogger(__name__)


#: RESP-3: the signal of the client's manager. Its own code: it is news for somebody who does not lead the request, so
#: it is not closed by the «new request» rule (`done.py`) and stays until read.
CLIENT_REQUEST = "deal.client_request"


def notify_new_rfq_by_email(
    deal, user_ids, *, assigned: bool = False, screens: dict[int, str] | None = None, extra: dict | None = None
) -> None:
    """W1 (spec-inbound-rfq): the instant-assign-notification email — the addressee must learn
    about a new заявка even OFFLINE (the in-app bell reaches only who is logged in; the B2B
    median first response of 42h is lost exactly here). One task PER RECIPIENT — addresses
    never share one message. Enqueued
    on_commit (never announce a заявка a rollback would erase); a broker outage must not
    break the stage transition — log and move on."""
    from accounts.models import CustomUser

    from .gate import staff_recipients

    user_ids = staff_recipients(user_ids, deal)  # ТЕСТ-2: запись тестовой компании — только с включённым показом
    emails = list(
        CustomUser.objects.filter(pk__in=user_ids, is_active=True).exclude(email="").values_list("email", "pk")
    )
    if not emails:
        return
    context = {
        "request_number": request_ref(deal),
        "buyer_name": deal.company.name if deal.company else "",
        "deal_title": deal.title or "",
        "deal_url": platform_url(deal_path(deal)),
        "assigned": assigned,
        **(extra or {}),
    }
    screens = screens or {}

    def _enqueue():
        from .tasks import send_transactional_email

        for email, user_id in emails:
            try:
                own = context
                if user_id in screens:  # RESP-3: the button names what it opens
                    target = "inbox" if screens[user_id] == "/eds/inbox" else "client"
                    own = {**context, "deal_url": platform_url(screens[user_id]), "target": target}
                send_transactional_email.delay(
                    "new_rfq_seller", own, to=[email], channel="transactional", user_id=user_id
                )
            except Exception:  # noqa: BLE001 — a dead broker must not fail the заявка submit
                logger.exception("new_rfq_seller email enqueue failed for deal %s", deal.pk)

    transaction.on_commit(_enqueue)


def notify_client_manager(deal, *, actor_id: int | None = None, by_assistant: bool = False) -> int | None:
    """«Новая заявка по вашему клиенту» (RESP-3): one bell row and mail to the client's manager who neither leads the
    request nor entered it. One open row per request: nothing is added while the previous one is unread. A record of
    the past (historical import, closed request, finished project) is nothing to tell about.

    Returns the person it belongs to, so that the same request does not reach them twice.
    """
    from crm.constants import DealStageCode
    from crm.services.deal_recipients import other_client_manager_id, screens_instead_of_costing
    from crm.services.projects import project_is_done

    closed = (DealStageCode.CLOSED_WON, DealStageCode.CLOSED_LOST)
    if (deal.origin_ref or {}).get("historical"):
        return None
    if deal.stage_id is not None and (deal.stage.code in closed or project_is_done(deal)):
        return None
    manager_id = other_client_manager_id(deal, actor_id)
    if manager_id is None:
        return None
    if Notification.objects.filter(user_id=manager_id, deal=deal, event_code=CLIENT_REQUEST, is_read=False).exists():
        return manager_id
    from accounts.models import CustomUser

    actor = CustomUser.objects.filter(pk=actor_id).first() if actor_id else None
    entered_by = (actor.get_full_name() or "").strip() if actor else ""  # a name only, never an address
    company_name = deal.company.name
    said = f"Заявка {request_ref(deal)} от «{company_name}»"
    if entered_by:
        said += f". Внёс: {entered_by}"
    elif actor:
        said += ". Внёс коллега"
    elif by_assistant:
        said += ". Внёс помощник"
    screens = screens_instead_of_costing(deal, [manager_id])
    notif = Notification.objects.create(
        user_id=manager_id,
        type=NotificationType.objects.filter(code="INFO").first(),
        title="Новая заявка по вашему клиенту",
        message=said,
        link=screens.get(manager_id, f"/crm/deals/{deal.pk}"),
        deal=deal,
        event_code=CLIENT_REQUEST,
        event_params={"deal_id": deal.pk, "company": company_name, "entered_by": entered_by},
    )
    transaction.on_commit(partial(push_notification_ws, notif))
    notify_new_rfq_by_email(
        deal,
        [manager_id],
        screens=screens,
        extra={
            "client_manager": True,
            "entered_by": entered_by,
            "by_colleague": actor is not None and not entered_by,
            "by_assistant": by_assistant,
        },
    )
    return manager_id


def close_client_manager_rows(deal) -> None:
    """RESP-3: the deal got another client — the row told the previous client's manager is no longer about their
    client."""
    Notification.objects.filter(deal=deal, event_code=CLIENT_REQUEST, is_read=False).update(is_read=True)


def notify_new_request(deal, *, actor_id: int | None = None, by_assistant: bool = False) -> None:
    """The one staff signal «new request» (STAFF-SIGNAL-2): bell and mail, raised where a request is born.

    Called by the two functions that create one — `create_request_deal` and `register_new_deal` — and by nothing else: a
    stage change is not a birth. To the lead of the deal, or while nobody leads it to those who appoint one
    (`deal_recipients`, STAFF-SIGNAL-1); `actor_id` — the employee who entered it, never told about their own action.
    A deal without a company is a calculator draft, and a historical import was handled outside the Platform: neither is
    a request somebody has to take up. The client's manager who does not lead it gets their own signal instead
    (`notify_client_manager`, RESP-3); who leads the request is not changed here.
    """
    from crm.services.deal_recipients import deal_event_recipients, screens_instead_of_costing

    if deal.company_id is None or (deal.origin_ref or {}).get("historical"):
        return
    manager_id = notify_client_manager(deal, actor_id=actor_id, by_assistant=by_assistant)
    seller_user_ids = [
        uid for uid in deal_event_recipients(deal, event="rfq.new", actor_id=actor_id) if uid != manager_id
    ]
    if not seller_user_ids:
        return
    info_type = NotificationType.objects.filter(code="INFO").first()
    company_name = deal.company.name
    screens = screens_instead_of_costing(deal, seller_user_ids)
    notifications = [
        Notification(
            user_id=uid,
            type=info_type,
            title="Новая заявка",
            message=f"Заявка {request_ref(deal)} от «{company_name}» ожидает КП",
            link=screens.get(uid, f"/crm/deals/{deal.pk}"),
            deal=deal,
            event_code="rfq.new",
            event_params={"deal_id": deal.pk, "company": company_name},
        )
        for uid in seller_user_ids
    ]
    for notif in Notification.objects.bulk_create(notifications):
        transaction.on_commit(partial(push_notification_ws, notif))  # a rolled back request is never announced
    # W1: the same event by EMAIL — the only channel that reaches an offline seller.
    notify_new_rfq_by_email(deal, seller_user_ids, screens=screens)


@receiver(pre_save, sender=Deal)
def remember_previous_stage(sender, instance, **kwargs):
    """Запоминает прежнюю стадию сделки (`_prev_stage_id`) для `notify_deal_stage_change` — одно чтение на save (FIX-54).

    `save(update_fields=[...])` без стадии стадию не меняет — прежнюю запись читать незачем. (До B3 этот признак ставил
    сигнал из приложения интеграции вместе с вебхуками; события теперь публикует сервисный слой на шину rt_bus.)
    """
    update_fields = kwargs.get("update_fields")
    if not instance.pk:
        instance._prev_stage_id = None
    elif update_fields is not None and not {"stage", "stage_id"} & set(update_fields):
        instance._prev_stage_id = instance.stage_id
    else:
        instance._prev_stage_id = Deal.objects.filter(pk=instance.pk).values_list("stage_id", flat=True).first()


@receiver(post_save, sender=Deal)
def notify_deal_stage_change(sender, instance, created, **kwargs):
    """Notify client when deal stage changes.

    Прежнюю стадию отдаёт `remember_previous_stage` (`_prev_stage_id`). Нет признака (save не прошёл через pre_save) —
    стадия не менялась.
    """
    if created:
        return  # New deal, skip

    prev_stage_id = getattr(instance, "_prev_stage_id", instance.stage_id)
    if prev_stage_id == instance.stage_id:
        return

    info_type = NotificationType.objects.filter(code="INFO").first()
    new_stage = instance.stage
    new_stage_name = new_stage.name if new_stage else "N/A"

    # Buyer (client) learns their заявка/deal moved stage.
    if instance.client:
        notif = Notification.objects.create(
            user=instance.client,
            type=info_type,
            title="Статус сделки изменён",
            message=f"Сделка {deal_ref(instance)} перешла в стадию: {new_stage_name}",
            link="/cabinet/deals",
            deal=instance,
            event_code="deal.stage_changed",
            # Код стадии, а не её RU-название: клиент печатает стадию из своего словаря
            # dealStages — того же, что питает канбан и карточку сделки.
            event_params={"deal_id": instance.pk, "stage_code": new_stage.code if new_stage else ""},
        )
        push_notification_ws(notif)

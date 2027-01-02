"""Центр уведомлений: ленты ERP (`erp:<id>`) и CRM (`crm:<id>`, W15-H7); вкладки — по коду события.

Лента CRM (`staff_notifications`: ответ на обращение, привязка Telegram) читается для каждого
сотрудника независимо от его разделов CRM: она общая для всех, своя у каждого. Обе ленты
сливаются по времени; непрочитанные считаются по обеим.

ERP отдаёт уведомления постранично, без счётчика непрочитанных и без фильтра `is_read`. BFF берёт
новейшие 200 (максимум страницы ERP) и страничит их сам: курсор непрозрачный (смещение),
непрочитанные считаются по этим же 200 (разрыв — docs/QUESTIONS.md, Q-PLT-14-2).
Текст — RU-вариант ERP.
"""

import base64
import binascii
import re
from typing import Any
from urllib.parse import quote

from app.feeds.feed import SNAPSHOT_TTL_SECONDS, Feed, rows
from app.feeds.models import Notification, NotificationPage, NotificationTab, ObjectKind, ObjectRef
from app.feeds.notification_text import localized_title
from app.feeds.numbers import (
    client_path,
    deal_number,
    deal_ref,
    deal_step,
    lead_id_of,
    lead_ref,
    letter_task_ref,
    memo_ref,
    outgoing_document_path,
    supplier_order_ref,
)
from app.feeds.snapshot import Snapshot
from app.feeds.text import join, parse_dt, short
from app.rbac import allows

ERP_PAGE = 200
NOTIFICATIONS_PATH = "/api/v1/notifications/"
NOTIFICATIONS_PARAMS = {"page_size": ERP_PAGE}
DEFAULT_LIMIT = 20

# Решения: от сотрудника ждут действия.
_DECISIONS = frozenset(
    {
        "quote.submitted_for_review",
        "quote.sent_below_floor",
        "quote.approval_step_rejected",
        "deal.assigned",
        "rfq.new",
        "contract.signed_client",
        "act.rejected",
        "delivery.line_disputed",
        # B-CABFIX-1: клиент приложил платёжку («Я оплатил») или прокомментировал КП в кабинете —
        # ждут ответа сотрудника.
        "payment.proof_received",
        "quote.client_commented",
        "fulfillment.accept_failed",
        "delivery.line_event_failed",
        "supplier_order.overdue",
        # КОЛОКОЛ-3: расчёт, черновик счёта и отгрузка партнёра — действия сотрудника; когда причина
        # снята, ERP (`notifications/done.py`) помечает её прочитанной, и она уходит из «Требуют».
        "deal.calc_assigned",
        "deal.calc_executor_missing",
        "invoice.draft_created",
        "supplier_order.partner_shipped",
        # УВ-2: почта не приняла письмо (договор, счёт, акт, приглашение, заказ поставщику) —
        # отправителю нужно проверить адрес и отправить снова.
        "contract.email_failed",
        "invoice.email_failed",
        "act.email_failed",
        "invitation.email_failed",
        "supplier_order.email_failed",
        # SEND-TRUE-2: не дошло письмо партнёру о решении по карточке — сообщить самому.
        "partner_card.email_failed",
        # OUT-C2: об отгрузке или доставке клиенту не дошло — сообщить самому или добавить почту.
        "delivery.email_failed",
        # OUT-D: не дошла ссылка в мессенджере получателю без почты.
        "contract.link_failed",
        "invoice.link_failed",
        "act.link_failed",
        # SEC-CODE-1: ссылка отозвана после неверных кодов — отправить документ снова.
        "quote.link_closed",
        "contract.link_closed",
        "invoice.link_closed",
        "act.link_closed",
        "price_request.link_closed",
        "supplier_order.link_closed",
    }
)
# Клиенты: что произошло с клиентом, его заявкой и документами.
_CLIENTS = (
    "quote.",
    "document.",
    "invoice.",
    "payment.",
    "act.",
    "contract.",
    "delivery.",
    "fulfillment.",
    "deal.",
    "company.",
)


def tab_of(event_code: str) -> NotificationTab:
    if event_code in _DECISIONS:
        return "decisions"
    if event_code.startswith(_CLIENTS):
        return "clients"
    return "system"


# КП не ушло по каналу (D17G-2): уведомление ведёт в карточку КП — там отчёт и «Отправить».
_QUOTE_CARD_EVENTS = frozenset({"quote.auto_send_failed"})


# Адреса, которые Платформа действительно открывает: EDS и ERP целиком, из CRM — только точные
# разделы «Лиды», «Клиенты», «База знаний». Остальные старые ссылки ERP (`/crm/deals/<pk>`,
# `/crm/quotes`, `/crm/documents`) Платформа не знает — уведомление открывает заявку или проект.
_PLATFORM_LINK = re.compile(r"^/(?:(?:eds|erp)(?:/|\?|$)|crm/(?:leads|clients|kb)(?:\?|$))")
# Шаг согласования КП ждёт решения сотрудника: открываем вкладку «Одобрение» с кнопками решения.
_QUOTE_APPROVAL_EVENTS = frozenset(
    {"quote.approval_your_turn", "quote.submitted_for_review", "quote.sent_below_floor"}
)
# Смена банковских реквизитов контрагента — очередь в «Клиенты · Смена реквизитов».
_BANK_CHANGE_EVENT = "portal.bank_change_requested"
_BANK_CHANGES_PATH = "/crm/clients?view=waiting"
_LINK_KINDS: tuple[tuple[str, ObjectKind], ...] = (
    ("/eds/payments", "invoice"),
    ("/eds/projects", "project"),
    ("/eds/inbox", "letter"),
    ("/eds/drafts", "quote"),  # web-links: ignore (a prefix of a link, not a link)
    ("/crm/leads", "lead"),
    ("/crm/clients", "client"),
)


def _link_object(row: dict[str, Any], *, can_drafts: bool) -> ObjectRef | None:
    """Объект по полю `link` уведомления ERP: известный Платформе адрес или переход к КП по номеру.

    `can_drafts` — у сотрудника есть раздел «Черновики и КП» EDS. У исполнителя расчёта (визы КП)
    его нет: он открывает заявку (экран расчёта), а не КП — иначе «Запрещено».
    """
    link = row.get("link")
    params = row.get("event_params")
    number = params.get("number") if isinstance(params, dict) else None
    code = str(row.get("event_code") or "")
    label = str(params.get("company") or "") if isinstance(params, dict) else ""
    if code == _BANK_CHANGE_EVENT:
        return ObjectRef(kind="client", number=label or "Реквизиты", path=_BANK_CHANGES_PATH)
    if code.startswith("quote.") and isinstance(number, str) and number:
        if not can_drafts:
            return None
        tab = "approve" if code in _QUOTE_APPROVAL_EVENTS else "card"
        return ObjectRef(
            kind="quote",
            number=number,
            path=f"/eds/drafts/{quote(number, safe='')}?panel=open&tab={tab}",
        )
    if isinstance(link, str) and _PLATFORM_LINK.match(link):
        kind = next((k for prefix, k in _LINK_KINDS if link.startswith(prefix)), "integration")
        return ObjectRef(kind=kind, number=label or short(row.get("title"), 60) or "—", path=link)
    return None


_LEGACY_DEAL_LINK = re.compile(r"^#deal(?:-quote)?/(\d+)$")


def _legacy_deal_id(row: dict[str, Any]) -> int | None:
    """Шаги согласования КП пишут сделку только в ссылке старого фронта (`#deal-quote/<id>`)."""
    match = _LEGACY_DEAL_LINK.match(str(row.get("link") or ""))
    return int(match.group(1)) if match else None


def _at_client_link(row: dict[str, Any], obj: ObjectRef | None) -> ObjectRef | None:
    """WAY-OUT-3: «link closed» opens the card at the link block of THAT document."""
    code = str(row.get("event_code") or "")
    if obj is None or not code.endswith(".link_closed"):
        return obj
    path = obj.path.split("?", 1)[0]
    if not path.startswith(("/eds/drafts/", "/eds/projects/", "/erp/stock/")):
        return obj
    params = row.get("event_params")
    number = params.get("number") if isinstance(params, dict) else None
    doc = (
        f"&doc={code.removesuffix('.link_closed')}:{quote(str(number), safe='')}" if number else ""
    )
    return obj.model_copy(update={"path": f"{path}?focus=client-link{doc}"})


#: WAY-OUT-3: what is left to do about a closed link, where the send is not the way (ru, uz, en)
_LINK_DONE = ("отправлять не нужно", "yuboriş şart emas", "nothing to send")
_LINK_NEW_REQUEST = ("создайте новый запрос", "yangi sörov yarating", "create a new request")


def _link_advice(row: dict[str, Any], language: str) -> str | None:
    code = str(row.get("event_code") or "")
    if not code.endswith(".link_closed"):
        return None
    if code == "price_request.link_closed":
        forms = _LINK_NEW_REQUEST
    elif row.get("open_work") is False:
        forms = _LINK_DONE
    else:
        return None
    return forms[{"uz": 1, "en": 2}.get(language, 0)]


def _object(
    row: dict[str, Any], deals: dict[int, dict[str, Any]], can_drafts: bool = True
) -> ObjectRef | None:
    params = row.get("event_params")
    if (
        row.get("event_code") in _QUOTE_CARD_EVENTS
        and isinstance(params, dict)
        and isinstance(params.get("number"), str)
        and params["number"]
    ):
        number = params["number"]
        return ObjectRef(kind="quote", number=number, path=f"/eds/drafts/{quote(number, safe='')}")
    if (
        str(row.get("event_code") or "").startswith("supplier_order.")
        and isinstance(params, dict)
        and isinstance(params.get("number"), str)
    ):
        # Заказ поставщику (D2-2): заявки у уведомления нет, ведёт на карточку ЗП.
        supplier = params.get("supplier")
        return supplier_order_ref(params["number"], supplier if isinstance(supplier, str) else None)
    linked = _link_object(row, can_drafts=can_drafts)
    if linked is not None:
        return linked
    deal_id = row.get("deal") if isinstance(row.get("deal"), int) else _legacy_deal_id(row)
    deal = deals.get(deal_id) if deal_id is not None else None
    if deal is None:
        return None
    return deal_ref(deal)


#: The ERP text of this event is the news itself: «нужен исполнитель» starts with the request and
#: fits the limit (ZONE-EXEC-1). The deal line is added only to a text without the request number.
_MESSAGE_EVENTS = frozenset({"deal.calc_executor_missing"})


def _many_handed_over(row: dict[str, Any], language: str) -> bool:
    """A hand-over of several requests: the ERP text says how many and from whom. It is Russian, so
    uz and en keep the deal line; one request is named by its number and client in any language."""
    params = row.get("event_params")
    count = params.get("count") if isinstance(params, dict) else None
    return (
        row.get("event_code") == "calc.request_handed_over"
        and language == "ru"
        and isinstance(count, int)
        and count > 1
    )


_HANDLERS_SHOWN = 3


def _handled_by(row: dict[str, Any], language: str) -> str | None:
    """CLAIM-LATE-2: получатель сам сделать не может — кто это делает (`handled_by` от ERP)."""
    people = [p for p in row.get("handled_by") or [] if isinstance(p, dict) and p.get("name")]
    if not people:
        return None
    names = ", ".join(str(p["name"]) for p in people[:_HANDLERS_SHOWN])
    rest = len(people) - _HANDLERS_SHOWN
    if rest > 0:
        names += {"uz": f" va yana {rest}", "en": f" and {rest} more"}.get(
            language, f" и ещё {rest}"
        )
    if all(p.get("assign") for p in people):
        forms = ("назначить может", "tayinlay oladi", "can be assigned by")
    else:
        forms = ("претензию закрывают", "eʼtirozni yopadi", "the claim is closed by")
    label = {"uz": forms[1], "en": forms[2]}.get(language, forms[0])
    return f"{label}: {names}"


def _entered_by(row: dict[str, Any], language: str) -> str | None:
    """RESP-3: «Новая заявка по вашему клиенту» says who entered it — a name only."""
    params = row.get("event_params")
    if row.get("event_code") != "deal.client_request" or not isinstance(params, dict):
        return None
    name = params.get("entered_by")
    if not name:
        return None
    label = {"uz": "kiritdi", "en": "entered by"}.get(language, "внёс")
    return f"{label}: {name}"


def _subtitle(
    row: dict[str, Any], deals: dict[int, dict[str, Any]], language: str = "ru"
) -> str | None:
    deal = deals.get(row["deal"]) if isinstance(row.get("deal"), int) else None
    advice = _link_advice(row, language)
    if advice:
        return join(deal_number(deal) if deal is not None else None, advice)
    handlers = _handled_by(row, language)
    if handlers:
        return join(deal_number(deal) if deal is not None else None, handlers)
    said = row.get("event_code") in _MESSAGE_EVENTS or _many_handed_over(row, language)
    if said:
        text = short(row.get("message"), 160)
        if text:
            # A row written before the text carried the number keeps the deal line in front of it
            if deal is None or row.get("event_code") != "deal.calc_executor_missing":
                return text
            number = deal_number(deal)
            return text if number in text else join(number, text)
    if deal is not None:
        company = deal.get("company_name")
        return (
            join(
                deal_number(deal),
                str(company) if company else None,
                _entered_by(row, language),
            )
            or None
        )
    message = short(row.get("message"), 110)
    return message if message and message != row.get("title") else None


def _tab(row: dict[str, Any]) -> NotificationTab:
    """WAY-OUT-3: a closed link with nothing left to send is news, not a decision."""
    code = str(row.get("event_code") or "")
    if code.endswith(".link_closed") and row.get("open_work") is False:
        return "clients" if code.startswith(_CLIENTS) else "system"
    return tab_of(code)


def _closed(row: dict[str, Any], deals: dict[int, dict[str, Any]]) -> bool:
    """КОЛОКОЛ-1: решение по выполненному или закрытому проекту действия не ждёт (письмо с актом,
    платёжка): строка считается прочитанной и из «Требуют действия» уходит. CLAIM-LATE-2: событие со
    своим правилом «сделано» (ERP `open_work`) закрывает только это правило (`is_read`), шаг проекта
    его не трогает: претензию подают и по выполненному."""
    if row.get("open_work") is not None:
        return False
    deal_id = row.get("deal")
    deal = deals.get(deal_id) if isinstance(deal_id, int) else None
    return (
        deal is not None
        and tab_of(str(row.get("event_code") or "")) == "decisions"
        and deal_step(deal) in ("DONE", "LOST")
    )


def map_erp(
    row: dict[str, Any],
    deals: dict[int, dict[str, Any]],
    language: str = "ru",
    can_drafts: bool = True,
) -> Notification | None:
    created = parse_dt(row.get("created_at"))
    if not isinstance(row.get("id"), int) or created is None:
        return None
    obj = _at_client_link(row, _object(row, deals, can_drafts))
    closed = _closed(row, deals)
    read = bool(row.get("is_read")) or closed
    return Notification(
        id=f"erp:{row['id']}",
        tab=_tab(row),
        title=localized_title(str(row.get("event_code") or ""), row.get("event_params"), language)
        or short(row.get("title"), 160)
        or "Уведомление",
        subtitle=_subtitle(row, deals, language),
        object=obj,
        created_at=created,
        read=read,
        # A read row is history: the source reads it once the matter is decided (SIGN-NEXT-2).
        # CLAIM-LATE-2: nor is it a task of a recipient who cannot do the work (`open_work` false)
        needs_action=_tab(row) == "decisions" and not read and row.get("open_work") is not False,
        is_test=bool(row.get("is_test")),
    )


CRM_PATH = "/api/v1/me/notifications"
_MEMO_DECISION_KINDS = frozenset({"eds.approve_memo", "eds.pay_memo"})
_TABS = frozenset({"decisions", "clients", "system"})


def _crm_object(row: dict[str, Any]) -> ObjectRef | None:
    """Объект уведомления CRM: обращение (автору — «Мои обращения», админу — карточка) или входящее
    письмо по поручению (P8b, событие EDS `notice.requested`) — рабочий экран письма; лид,
    переданный первой линией (D17G-1), — диалог в «Ждут ответа»."""
    number = row.get("object_number")
    if row.get("object_kind") == "client":
        # Заявка клиента из кабинета: уведомление открывает карточку клиента (как в поиске).
        client_id = row.get("object_id")
        if not isinstance(client_id, str) or not client_id:
            return None
        return ObjectRef(
            kind="client",
            number=number if isinstance(number, str) and number else client_id,
            path=client_path(client_id),
        )
    if not isinstance(number, str) or not number:
        return None
    if row.get("object_kind") == "lead":
        lead_id = lead_id_of(number)
        return lead_ref(lead_id, None, conversation=True) if lead_id is not None else None
    if row.get("object_kind") == "letter":
        letter_id = row.get("object_id")
        if not isinstance(letter_id, str) or not letter_id:
            return None
        return letter_task_ref(letter_id, number, None)
    if row.get("object_kind") == "document":
        # EDS-REPLY-1: ответ на входящее (передан на регистрацию, не ушёл) — карточка исходящего
        document_id = row.get("object_id")
        if not isinstance(document_id, str) or not document_id:
            return None
        if row.get("kind") in _MEMO_DECISION_KINDS:
            # «Согласуйте» / «Примите к оплате» — окно решения с кнопками, не карточка документа.
            # Адрес — по UUID документа: номер у документа без регистрации пуст.
            return memo_ref(document_id, None).model_copy(update={"number": number})
        return ObjectRef(kind="memo", number=number, path=outgoing_document_path(document_id))
    if row.get("object_kind") == "approval":
        # ГЛ-2: КП на одобрение или шаг подписи коммерческого документа — маршрут без документа EDS
        route_id = row.get("object_id")
        if not isinstance(route_id, str) or not route_id:
            return None
        if row.get("kind") == "eds.approve_quote":
            return ObjectRef(
                kind="quote",
                number=number,
                path=f"/eds/drafts/{quote(number, safe='')}?panel=open&tab=approve",
            )
        return ObjectRef(
            kind="contract",
            number=number,
            path=f"/dashboard/queue?signing={quote(route_id, safe='')}",
        )
    if row.get("object_kind") != "ticket":
        return None
    segment = quote(number, safe="")
    if row.get("kind") == "ticket_new":
        path = f"/admin/tickets/{segment}?panel=open&tab=card"
    else:
        path = f"/help/requests/{segment}"
    return ObjectRef(kind="ticket", number=number, path=path)


def _crm_link(row: dict[str, Any]) -> str | None:
    """SEND-TRUE-1: письмо сотруднику не доставлено — его карточка в «Сотрудники»."""
    user_id = row.get("object_id")
    if row.get("object_kind") != "employee" or not isinstance(user_id, str):
        return None
    return f"/admin/org/{quote(user_id, safe='')}" if user_id.isdigit() else None


def map_crm(row: dict[str, Any]) -> Notification | None:
    created = parse_dt(row.get("created_at"))
    if not isinstance(row.get("id"), int) or created is None:
        return None
    tab = row.get("tab")
    return Notification(
        id=f"crm:{row['id']}",
        tab=tab if tab in _TABS else "system",
        title=short(row.get("title"), 160) or "Уведомление",
        subtitle=short(row.get("subtitle"), 160) or None,
        object=_crm_object(row),
        link=_crm_link(row),
        created_at=created,
        read=bool(row.get("read")),
        needs_action=tab == "decisions" and not row.get("read"),
    )


async def _crm_part(feed: Feed) -> tuple[list[Notification], int]:
    """Лента CRM и число непрочитанных в ней. Не зависит от разделов CRM у сотрудника."""
    before = feed.states["crm"]
    if before == "not_applicable":
        feed.states["crm"] = (
            "ok"  # уведомления CRM есть у каждого; источник для агрегатов — прежний
        )
    payload = await feed.get("crm", CRM_PATH, ttl=SNAPSHOT_TTL_SECONDS)
    if before == "not_applicable" and feed.states["crm"] == "ok":
        feed.states["crm"] = "not_applicable"
    if not isinstance(payload, dict):
        return [], 0
    items = [n for row in rows(payload) if (n := map_crm(row)) is not None]
    unread = payload.get("unread_count")
    return items, unread if isinstance(unread, int) else sum(1 for n in items if not n.read)


def _offset(cursor: str | None) -> int:
    if not cursor:
        return 0
    try:
        return max(int(base64.urlsafe_b64decode(cursor.encode()).decode().removeprefix("o:")), 0)
    except (ValueError, binascii.Error):
        return 0


def _cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(f"o:{offset}".encode()).decode()


# TODO(ERP-16): `unread_count` и фильтр `is_read` в ERP; пока считаем по новейшим 200 уведомлениям.
async def list_notifications(
    feed: Feed, snap: Snapshot, tab: NotificationTab, cursor: str | None, limit: int
) -> NotificationPage:
    payload = await feed.get(
        "erp", NOTIFICATIONS_PATH, NOTIFICATIONS_PARAMS, ttl=SNAPSHOT_TTL_SECONDS
    )
    deals = snap.deal_index
    language = feed.authed.data.language
    can_drafts = allows(feed.authed.access, "eds.drafts", "read")
    mapped = [
        n for row in rows(payload) if (n := map_erp(row, deals, language, can_drafts)) is not None
    ]
    crm_items, crm_unread = await _crm_part(feed)
    mapped = [*mapped, *crm_items]
    mapped.sort(key=lambda n: n.created_at, reverse=True)
    unread = sum(1 for n in mapped if not n.read and n.id.startswith("erp:")) + crm_unread
    shown = [n for n in mapped if tab == "all" or n.tab == tab]
    start = _offset(cursor)
    page = shown[start : start + limit]
    more = start + limit < len(shown)
    return NotificationPage(
        items=page,
        next_cursor=_cursor(start + limit) if more else None,
        unread_count=unread,
        sources=feed.sources,
    )

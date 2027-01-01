"""Dashboard, уведомления и поиск: объединение источников CRM и ERP, недоступный бэкенд (`sources`),
роли «вида», вырезание полей с ограничением (PLT-14)."""

import asyncio
from typing import Any

import httpx
import pytest

from app.feeds.feed import RESTRICTED_KEYS
from app.rbac import strip_restricted
from tests.conftest import ContractChecker, Web
from tests.feeds_support import (
    FeedBackends,
    Moments,
    deal,
    escalation,
    lead,
    notification,
    quote,
)
from tests.roles import custom, rid


@pytest.fixture
def fb(web: Web) -> FeedBackends:
    return FeedBackends(web.be.router, Moments(web.clock))


# --- Моя очередь: MANAGER (CRM /inbox) ------------------------------------------------------------


async def test_manager_queue_comes_from_crm_inbox(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    m = fb.m
    fb.state["inbox"] = {
        # передача бота: свободная, со сроком SLA сегодня
        "escalations": [
            lead(
                2041,
                "Демо Клиентов",
                summary="Просит КП на 40 приводов задвижек",
                escalation=escalation(sla_due_at=m.ahead(hours=2), reason="Просит цену и договор"),
                last_msg=m.ago(minutes=20),
            ),
            # передача, которую взял другой менеджер, — не в очереди
            lead(2042, "Чужой Лид", escalation=escalation(taken_by=99)),
            # передача, отложенная на будущее, — не в очереди
            lead(2043, "Отложенный", escalation=escalation(snoozed_until=m.ahead(hours=5))),
        ],
        "mine": [
            lead(2050, "Ждёт ответа", unread=True, last_msg=m.ago(hours=3)),
            lead(2051, "Без новостей", unread=False),
            lead(2041, "Повтор той же передачи", unread=True),
        ],
        "unassigned": [
            lead(2060, "Свободный", summary="Нужны кабельные крепления", created=m.ago(hours=1))
        ],
    }
    await web.login(["MANAGER"])

    response = await web.client.get("/api/v1/queue")

    assert response.status_code == 200
    check(response, "/queue", "get")
    body = response.json()
    assert body["sources"] == {"crm": "ok", "erp": "ok", "eds": "ok"}
    assert [(i["object"]["number"], i["kind"]) for i in body["items"]] == [
        ("L-2041", "take_lead"),
        ("L-2050", "answer_lead"),
        ("L-2060", "take_lead"),
    ]
    first = body["items"][0]
    assert first["role_id"] == rid("MANAGER")
    assert first["title"] == "Взять в работу лида L-2041"
    assert first["due_label"] == "today"
    assert "Демо Клиентов" in first["subtitle"]
    assert "Просит цену и договор" in first["subtitle"]
    assert first["object"]["path"] == "/crm/leads?lead=L-2041&panel=open&tab=dialog"
    assert body["items"][1]["title"] == "Ответить лиду L-2050"
    assert "3 ч назад" in body["items"][1]["subtitle"]
    assert fb.calls(fb.erp["approvals"]) == 0  # у менеджера ERP-очереди нет


async def test_my_escalation_is_answered_not_taken(web: Web, fb: FeedBackends) -> None:
    fb.state["inbox"]["escalations"] = [
        lead(2070, "Мой лид", escalation=escalation(taken_by=7, sla_due_at=fb.m.ago(minutes=5)))
    ]
    await web.login(["MANAGER"])

    items = (await web.client.get("/api/v1/queue")).json()["items"]

    assert [(i["kind"], i["due_label"]) for i in items] == [("answer_lead", "overdue")]


async def test_queue_is_sorted_overdue_today_tomorrow_later(web: Web, fb: FeedBackends) -> None:
    m = fb.m
    fb.state["inbox"]["escalations"] = [
        lead(1, "Позже", escalation=escalation(sla_due_at=m.ahead(days=3))),
        lead(2, "Завтра", escalation=escalation(sla_due_at=m.ahead(hours=14))),
        lead(3, "Просрочено", escalation=escalation(sla_due_at=m.ago(hours=1))),
        lead(4, "Сегодня", escalation=escalation(sla_due_at=m.ahead(hours=1))),
    ]
    await web.login(["MANAGER"])

    items = (await web.client.get("/api/v1/queue")).json()["items"]

    assert [(i["object"]["number"], i["due_label"]) for i in items] == [
        ("L-0003", "overdue"),
        ("L-0004", "today"),
        ("L-0002", "tomorrow"),
        ("L-0001", "later"),
    ]


# --- Моя очередь: DIRECTOR (EDS: КП на моём шаге маршрута, D26G-4) ----------------------------


def director_data(fb: FeedBackends) -> None:
    fb.state["approvals"] = {
        "count": 2,
        "next": None,
        "previous": None,
        "results": [
            quote(11, 5, number="КП-2026/118", valid_until="2027-01-16"),
            quote(12, 6, number=None, version=3, total="900000.50"),
        ],
    }
    fb.state["deals"]["results"] = [
        deal(5, "QUOTE_SENT", title="Приводы задвижек"),
        deal(6, "SOURCING", company="ООО «Демо-Трейд»"),
    ]


async def test_director_queue_comes_from_eds_quote_routes(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    director_data(fb)
    await web.login(["DIRECTOR"])

    response = await web.client.get("/api/v1/queue")

    check(response, "/queue", "get")
    items = response.json()["items"]
    assert [i["title"] for i in items] == [
        "Одобрить КП-2026/118",
        "Одобрить Коммерческое предложение, версия 3",
    ]
    first = items[0]
    assert first["role_id"] == rid("DIRECTOR")
    assert first["kind"] == "approve_quote"
    assert first["due_label"] == "tomorrow"  # КП действует до 16.01 — завтра по календарю компании
    assert first["subtitle"].startswith("Приводы задвижек · 12 450 000 сум")
    assert first["object"] == {
        "kind": "quote",
        "number": "КП-2026/118",
        "title": "Приводы задвижек",
        "path": "/eds/drafts/%D0%9A%D0%9F-2026%2F118?panel=open&tab=approve",
    }
    assert items[1]["subtitle"].startswith("ООО «Демо-Трейд» · 900 000,50 сум")
    assert items[1]["due_label"] == "later"
    # R-1b: у директора лиды только на чтение — видов работы «лиды» нет, входящие CRM не читаются.
    assert fb.calls(fb.crm["inbox"]) == 0


async def test_cost_and_margin_never_reach_the_response(web: Web, fb: FeedBackends) -> None:
    director_data(fb)
    await web.login(["DIRECTOR"])

    text = (await web.client.get("/api/v1/queue")).text

    for secret in ("margin_percent", "economics", "gross_profit", "23.40", "charges"):
        assert secret not in text


def test_restricted_keys_are_stripped_for_roles_without_the_group() -> None:
    payload = {"id": 1, "margin_percent": "23.4", "items": [{"supplier_price": "5", "name": "x"}]}

    manager = strip_restricted(payload, [], RESTRICTED_KEYS)
    director = strip_restricted(payload, ["cost_margin", "supplier_prices"], RESTRICTED_KEYS)
    accountant = strip_restricted(payload, ["totals_only"], RESTRICTED_KEYS)

    assert manager == {"id": 1, "items": [{"name": "x"}]}
    assert director == payload  # директору видны и маржа, и цены поставщиков
    assert accountant == {"id": 1, "items": [{"name": "x"}]}


def test_accountant_template_sees_no_supplier_price_keys_in_feeds() -> None:
    """Q-D2-1-4 (D2-1): шаблон «Бухгалтер» каталога — без `supplier_prices` (в БД CRM — миграция
    0047_accountant_supplier_prices); ключи цен поставщика не доходят до бухгалтера в ленте."""
    from app.rbac_generated import TEMPLATES

    fields = TEMPLATES["ACCOUNTANT"]["restricted_fields"]
    assert "supplier_prices" not in fields
    payload = {
        "offer": {"price": "1"},
        "items": [{"supplier_price": "5", "purchase_price": "4", "unit_cost": "3", "name": "x"}],
    }
    assert strip_restricted(payload, fields, RESTRICTED_KEYS) == {"items": [{"name": "x"}]}


# --- Роли: объединение, явный role -------------------------------------------------


async def test_queue_unites_roles(web: Web, fb: FeedBackends) -> None:
    director_data(fb)
    fb.state["inbox"]["unassigned"] = [lead(2060, "Свободный")]
    await web.login(["MANAGER", "DIRECTOR"])

    union = (await web.client.get("/api/v1/queue")).json()["items"]

    assert {i["role_id"] for i in union} == {rid("MANAGER"), rid("DIRECTOR")}
    assert len(union) == 3


async def test_explicit_role_parameter(web: Web, fb: FeedBackends, check: ContractChecker) -> None:
    director_data(fb)
    fb.state["inbox"]["unassigned"] = [lead(2060, "Свободный")]
    await web.login(["MANAGER", "DIRECTOR"])

    response = await web.client.get("/api/v1/queue", params={"role": rid("MANAGER")})
    check(response, "/queue", "get")
    assert {i["role_id"] for i in response.json()["items"]} == {rid("MANAGER")}

    foreign = await web.client.get("/api/v1/queue", params={"role": rid("ADMIN")})
    assert foreign.status_code == 403
    check(foreign, "/queue", "get")
    assert foreign.json()["details"]["reason"] == "role_not_assigned"


@pytest.mark.parametrize("role", ["SUPPLY", "ENGINEER", "ACCOUNTANT", "ADMIN"])
async def test_other_roles_have_an_empty_queue(
    web: Web, fb: FeedBackends, check: ContractChecker, role: str
) -> None:
    await web.login([role])

    response = await web.client.get("/api/v1/queue")

    check(response, "/queue", "get")
    # 0.3 (FR-13): у снабженца разделов CRM нет — источник CRM ему не нужен
    crm = "not_applicable" if role == "SUPPLY" else "ok"
    assert response.json() == {"items": [], "sources": {"crm": crm, "erp": "ok", "eds": "ok"}}
    assert fb.calls(fb.crm["inbox"]) == 0
    assert fb.calls(fb.erp["approvals"]) == 0


MIXED = custom(
    40,
    "Менеджер и бухгалтер",
    {"dashboard.queue": "full", "crm.leads": "full", "eds.payments": "full"},
)
# Раздел без прав в CRM. «Счета и оплаты» сюда не годятся: с B-D18-1 раздел даёт CRM зону переписки
# (`chats:invoiced`), и CRM для него — источник.
CASHIER = custom(41, "Архив", {"dashboard.queue": "full", "eds.projects": "read"})


async def test_created_role_gets_the_lead_queue_by_its_sections(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    """Очередь — по секции `queue` каталога: роль без кода с «CRM · лиды» full получает лиды."""
    fb.state["inbox"]["unassigned"] = [lead(2060, "Свободный")]
    await web.login([MIXED])

    response = await web.client.get("/api/v1/queue", params={"role": "40"})

    check(response, "/queue", "get")
    assert [(i["kind"], i["role_id"]) for i in response.json()["items"]] == [("take_lead", "40")]
    assert fb.calls(fb.erp["approvals"]) == 0


async def test_employee_without_crm_sections_never_calls_crm(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    """Ни одна роль не даёт прав в CRM: агрегаты не зовут CRM (был бы 403), источник —
    `not_applicable`, ошибки на экране нет."""
    fb.state["inbox"]["unassigned"] = [lead(2060, "Свободный")]
    await web.login([CASHIER])

    queue = await web.client.get("/api/v1/queue")
    cards = await web.client.get("/api/v1/queue/cards")
    counters = await web.client.get("/api/v1/menu-counters")
    found = await web.client.get("/api/v1/search", params={"q": "L-2060"})

    for response, path in ((queue, "/queue"), (cards, "/queue/cards"), (found, "/search")):
        assert response.status_code == 200
        check(response, path, "get")
        assert response.json()["sources"]["crm"] == "not_applicable"
    assert counters.json()["sources"]["crm"] == "not_applicable"
    assert queue.json()["items"] == []
    assert fb.calls(fb.crm["inbox"]) == 0
    assert fb.calls(fb.crm["leads"]) == 0
    assert fb.lead.call_count == 0


# --- Недоступный бэкенд и сотрудник без ERP -------------------------------------------------------


@pytest.mark.parametrize("failure", [httpx.ConnectTimeout("t"), 503])
async def test_erp_down_keeps_crm_part_and_marks_source(
    web: Web, fb: FeedBackends, check: ContractChecker, failure: Exception | int
) -> None:
    director_data(fb)
    fb.state["inbox"]["unassigned"] = [lead(2060, "Свободный")]
    fb.erp_down = failure
    await web.login(["MANAGER", "DIRECTOR"])

    response = await web.client.get("/api/v1/queue")

    assert response.status_code == 200
    check(response, "/queue", "get")
    body = response.json()
    assert body["sources"] == {"crm": "ok", "erp": "unavailable", "eds": "ok"}
    # D26G-4: КП на одобрении — маршруты EDS: без ERP строки остаются (клиент и сумма — снимок EDS)
    # ГЛ-1: у лида без срока «сегодня» не выдумывается — он идёт после КП со сроком
    assert [i["object"]["number"] for i in body["items"]] == [
        "КП-2026/118",
        "L-2060",
        "Коммерческое предложение, версия 3",
    ]


async def test_crm_down_keeps_erp_part_and_marks_source(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    director_data(fb)
    fb.crm_down = httpx.ConnectError("down")
    await web.login(["MANAGER", "DIRECTOR"])

    response = await web.client.get("/api/v1/queue")

    check(response, "/queue", "get")
    body = response.json()
    assert body["sources"] == {"crm": "unavailable", "erp": "ok", "eds": "ok"}
    assert [i["role_id"] for i in body["items"]] == [rid("DIRECTOR"), rid("DIRECTOR")]


async def test_both_backends_down_is_still_a_200(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    fb.crm_down = fb.erp_down = 503
    await web.login(["MANAGER", "DIRECTOR"])

    response = await web.client.get("/api/v1/queue")

    check(response, "/queue", "get")
    assert response.json() == {
        "items": [],
        "sources": {"crm": "unavailable", "erp": "unavailable", "eds": "ok"},
    }


async def test_employee_without_erp_access_gets_not_applicable(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    web.be.profile["platform_access"] = ["crm"]
    fb.state["inbox"]["unassigned"] = [lead(2060, "Свободный")]
    await web.login(["MANAGER", "DIRECTOR"])

    response = await web.client.get("/api/v1/queue")

    check(response, "/queue", "get")
    body = response.json()
    assert body["sources"] == {"crm": "ok", "erp": "not_applicable", "eds": "ok"}
    assert [i["object"]["number"] for i in body["items"]] == ["L-2060"]
    assert fb.calls(fb.erp["approvals"]) == 0


async def test_erp_unavailable_since_login_recovers_when_it_answers(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    director_data(fb)
    web.be.exchange_status = 503  # ERP не ответила при входе: сессия без токенов ERP
    await web.login(["DIRECTOR"])
    first = await web.client.get("/api/v1/queue")
    assert first.json()["sources"]["erp"] == "unavailable"

    web.be.exchange_status = 200
    web.clock.advance(120)  # пауза между переподключениями прошла
    second = await web.client.get("/api/v1/queue")

    check(second, "/queue", "get")
    assert second.json()["sources"]["erp"] == "ok"
    assert len(second.json()["items"]) == 2


async def test_dashboard_needs_a_session(web: Web) -> None:
    for path in ("/queue", "/queue/cards", "/menu-counters", "/activity/today", "/notifications"):
        response = await web.client.get(f"/api/v1{path}")
        assert response.status_code == 401, path
    assert (await web.client.get("/api/v1/search", params={"q": "ab"})).status_code == 401


async def test_screens_refreshed_together_share_one_backend_call(
    web: Web, fb: FeedBackends
) -> None:
    """Подсказка потока (B5): пять экранов перезапрашиваются разом, общие списки — один вызов."""
    director_data(fb)
    await web.login(["DIRECTOR"])
    paths = ("/queue", "/queue/cards", "/menu-counters", "/notifications", "/activity/today")
    responses = await asyncio.gather(*(web.client.get(f"/api/v1{path}") for path in paths))
    assert [r.status_code for r in responses] == [200] * len(paths)
    assert fb.calls(fb.erp["deals"]) == 1
    assert fb.quote_lists() == 1
    # следующий опрос в пределах кэша не ходит в бэкенд вовсе
    await web.client.get("/api/v1/queue")
    assert fb.calls(fb.erp["deals"]) == 1


# --- Карточки и счётчики меню ---------------------------------------------------------------------


async def test_cards_for_director(web: Web, fb: FeedBackends, check: ContractChecker) -> None:
    director_data(fb)
    fb.state["deals"]["results"] += [
        deal(7, "CLOSED_WON"),
        deal(8, "CLOSED_WON", complete=True),
        deal(9, "CONTRACT_SIGNED"),
    ]
    await web.login(["DIRECTOR"])

    response = await web.client.get("/api/v1/queue/cards")

    check(response, "/queue/cards", "get")
    cards = {c["key"]: c for c in response.json()["cards"]}
    # R-1b: лиды у директора только на чтение — карточек «Лиды без ответа / без менеджера» нет.
    assert list(cards) == [
        "letters_without_resolution",
        "quotes_to_approve",
        "memos_to_approve",
        "projects_in_work",
    ]
    assert cards["quotes_to_approve"]["count"] == 2
    assert cards["quotes_to_approve"]["path"] == "/eds/documents?box=outgoing&kind=quote"
    assert cards["projects_in_work"]["count"] == 2  # исполнение закрыто целиком у одного
    assert cards["projects_in_work"]["hint"] == "Главная · Проекты"


async def test_cards_for_manager_count_queue_kinds(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    fb.state["inbox"]["mine"] = [lead(1, "А", unread=True), lead(2, "Б", unread=True)]
    fb.state["inbox"]["unassigned"] = [lead(3, "В")]
    fb.state["deals"]["results"] = [deal(5, "CLOSED_WON")]
    fb.state["lead_view_counts"].update(waiting=2, unassigned=1)
    await web.login(["MANAGER"])

    response = await web.client.get("/api/v1/queue/cards")

    check(response, "/queue/cards", "get")
    cards = {c["key"]: c["count"] for c in response.json()["cards"]}
    assert cards == {"leads_without_answer": 2, "leads_to_take": 1, "projects_in_work": 1}
    # ЛИД-2: карточки ведут в вид списка, число которого они показывают
    paths = {c["key"]: c["path"] for c in response.json()["cards"]}
    assert paths["leads_without_answer"] == "/crm/leads?view=waiting"
    assert paths["leads_to_take"] == "/crm/leads?view=unassigned"


async def test_cards_for_admin_are_empty_and_erp_down_is_flagged(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    await web.login(["ADMIN"])
    admin = await web.client.get("/api/v1/queue/cards")
    check(admin, "/queue/cards", "get")
    assert admin.json()["cards"] == []

    fb.erp_down = 503
    await web.client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": web.csrf})
    await web.login(["DIRECTOR"])
    director = await web.client.get("/api/v1/queue/cards")
    check(director, "/queue/cards", "get")
    assert director.json()["sources"]["erp"] == "unavailable"


async def test_menu_counters_follow_roles(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    director_data(fb)
    fb.state["inbox"]["unassigned"] = [lead(2060, "Свободный")]
    fb.state["lead_view_counts"].update(waiting=1, unassigned=1)
    await web.login(["MANAGER", "DIRECTOR"])

    response = await web.client.get("/api/v1/menu-counters")

    check(response, "/menu-counters", "get")
    counters = {
        (c["module"], c["section"]): (c["count"], c["attention"]) for c in response.json()["items"]
    }
    assert counters[("dashboard", "queue")] == (3, True)
    assert counters[("crm", "messages")] == (1, True)
    assert counters[("eds", "drafts")] == (2, True)
    assert counters[("eds", "projects")][1] is False


async def test_lead_cards_and_badge_equal_the_crm_view_counts(web: Web, fb: FeedBackends) -> None:
    """LID-1: the numbers come from CRM `/leads/view-counts`, not from the rows of the queue."""
    fb.state["inbox"]["mine"] = [lead(1, "А", unread=True)]
    fb.state["lead_view_counts"].update(waiting=7, unassigned=4)
    await web.login(["MANAGER"])

    cards = (await web.client.get("/api/v1/queue/cards")).json()["cards"]
    counters = (await web.client.get("/api/v1/menu-counters")).json()["items"]

    by_key = {c["key"]: c["count"] for c in cards}
    assert (by_key["leads_without_answer"], by_key["leads_to_take"]) == (7, 4)
    badge = next(c for c in counters if (c["module"], c["section"]) == ("crm", "messages"))
    assert (badge["count"], badge["attention"]) == (7, True)


async def test_lead_cards_and_badge_are_absent_when_crm_counts_fail(
    web: Web, fb: FeedBackends
) -> None:
    """CRM did not answer the counters: no lead card and no badge (zero would be a lie)."""
    fb.state["inbox"]["mine"] = [lead(1, "А", unread=True)]
    fb.state["lead_view_counts"] = (500, {"code": "x", "message": "x", "details": {}})
    await web.login(["MANAGER"])

    cards = (await web.client.get("/api/v1/queue/cards")).json()["cards"]
    counters = (await web.client.get("/api/v1/menu-counters")).json()["items"]
    assert not {"leads_without_answer", "leads_to_take"} & {c["key"] for c in cards}
    assert ("crm", "messages") not in {(c["module"], c["section"]) for c in counters}


async def test_menu_counters_for_supply_have_no_action_badges(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    await web.login(["SUPPLY"])

    response = await web.client.get("/api/v1/menu-counters")

    check(response, "/menu-counters", "get")
    assert [(c["module"], c["section"], c["attention"]) for c in response.json()["items"]] == [
        ("dashboard", "queue", False),
        ("erp", "stock", False),
        ("erp", "calc", False),  # D2-8: «Мои расчёты» — заданий нет, бейдж серый
        ("dashboard", "projects", False),
        ("eds", "projects", False),
    ]


# --- Лента «Сегодня» ------------------------------------------------------------------------------


def log(entry_id: int, when: str, action: str, **extra: object) -> dict[str, Any]:
    return {
        "id": entry_id,
        "action": action,
        "detail": "",
        "event_code": "",
        "event_params": {},
        "user_name": "Демо Бухгалтерова",
        "level": "INFO",
        "timestamp": when,
        **extra,
    }


async def test_activity_from_the_platform_log_for_admins(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    m = fb.m
    fb.state["activity_logs"] = {
        "results": [
            log(1, m.ago(minutes=10), "[MANUAL_MODE] Зафиксирован платёж"),
            log(2, m.ago(days=2), "Вчерашнее событие"),
            log(3, m.ago(hours=1), "Сделка создана", user_name=""),
        ]
    }
    await web.login(["DIRECTOR"])

    response = await web.client.get("/api/v1/activity/today")

    check(response, "/activity/today", "get")
    items = response.json()["items"]
    assert [i["text"] for i in items] == ["Зафиксирован платёж", "Сделка создана"]
    assert items[0]["actor"] == {"id": "", "name": "Демо Бухгалтерова", "initials": "ДБ"}
    assert items[1]["actor"]["name"] == "Система"
    assert fb.calls(fb.erp["timeline"]) == 0


async def test_activity_drops_service_events_and_never_shows_a_raw_code(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    m = fb.m
    fb.state["activity_logs"] = {
        "results": [
            # вход сотрудника через SSO и отзыв сессий: служебные, в ленте их нет
            log(1, m.ago(minutes=1), "sso.exchange", event_code="sso.exchange"),
            log(2, m.ago(minutes=2), "sso.revoke", event_code="sso.revoke"),
            log(3, m.ago(minutes=3), "auth.login", event_code=""),
            # код есть в таблице: берётся человеческая строка таблицы
            log(4, m.ago(minutes=4), "quote.sent", event_code="quote.sent"),
            # кода в таблице нет, но ERP прислал фразу: показывается она, без служебной метки
            log(5, m.ago(minutes=5), "[FORCE_ADMIN] Договор отменён", event_code="x.unknown"),
            # неизвестный машинный код: нейтральная фраза, не сырой код
            log(6, m.ago(minutes=6), "some.new_event", event_code="some.new_event"),
            log(7, m.ago(minutes=7), "", event_code=""),
            log(8, m.ago(minutes=8), "admin.thing.updated", event_code="admin.thing.updated"),
        ]
    }
    await web.login(["DIRECTOR"])

    response = await web.client.get("/api/v1/activity/today")

    check(response, "/activity/today", "get")
    assert [i["text"] for i in response.json()["items"]] == [
        "КП отправлено клиенту",
        "Договор отменён",
        "Действие в системе",
        "Действие в системе",
        "Административное действие",
    ]
    for raw in ("sso.", "auth.", "some.new_event", "[FORCE_ADMIN]"):
        assert raw not in response.text


async def test_activity_admin_events_are_words_not_raw_verbs(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    """O-5 (W15-H8): «Справочник deleted: ZZ», «Шаблон письма created: …» словами, не глаголами."""
    m = fb.m
    fb.state["activity_logs"] = {
        "results": [
            log(1, m.ago(minutes=1), "Справочник deleted: ZZ", event_code="admin.lookup.deleted"),
            log(
                2,
                m.ago(minutes=2),
                "Шаблон письма created: act_issued",
                event_code="admin.email_template.created",
            ),
            # кода нет в таблице, а фраза журнала — с сырым глаголом: нейтральная фраза, не глагол
            log(3, m.ago(minutes=3), "Банк updated: 5", event_code="admin.bank.updated"),
            log(4, m.ago(minutes=4), "quote.sent", event_code="quote.sent"),
        ]
    }
    await web.login(["DIRECTOR"])

    response = await web.client.get("/api/v1/activity/today")

    check(response, "/activity/today", "get")
    items = response.json()["items"]
    assert [i["text"] for i in items] == [
        "Строка справочника удалена",
        "Шаблон письма добавлен",
        "Административное действие",
        "КП отправлено клиенту",
    ]
    assert [i.get("code") for i in items] == [
        "admin.lookup.deleted",
        "admin.email_template.created",
        None,  # кода нет в таблице: SPA покажет фразу BFF
        None,  # не административное событие
    ]
    for raw in ("deleted", "created", "updated"):
        assert all(raw not in i["text"] for i in items)


def test_cabinet_legal_events_have_russian_feed_text() -> None:
    from app.feeds.events import event_text

    assert event_text("portal.legal.accepted", "Acceptance of privacy edition x") == (
        "Клиент принял условия или политику кабинета"
    )
    assert "edition" not in event_text("admin.portal_legal.published", "Published terms edition x")


async def test_activity_falls_back_to_deal_timelines_when_log_is_closed(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    m = fb.m
    fb.state["deals"]["results"] = [deal(5, "QUOTE_SENT", title="Приводы задвижек")]
    fb.state["timeline"] = [
        log(21, m.ago(minutes=30), "КП отправлено клиенту", deal_id=5, entity_type="quote"),
        log(22, m.ago(days=3), "Старое", deal_id=5, entity_type="deal"),
    ]
    await web.login(["MANAGER"])

    response = await web.client.get("/api/v1/activity/today")

    check(response, "/activity/today", "get")
    items = response.json()["items"]
    assert [i["text"] for i in items] == ["КП отправлено клиенту · ЗВ-2027-005"]
    assert items[0]["module"] == "eds"
    # B-UIA-1: номер ЗВ — рабочий экран заявки, «Заявки в расчёте» с окном «Задание»
    assert items[0]["object"]["path"].startswith("/erp/requests?request=")
    assert items[0]["object"]["path"].endswith("panel=open&tab=task")
    assert fb.query(fb.erp["timeline"])["deal_id"] == "5"


async def test_activity_with_erp_down(web: Web, fb: FeedBackends, check: ContractChecker) -> None:
    fb.erp_down = httpx.ConnectError("down")
    await web.login(["DIRECTOR"])

    response = await web.client.get("/api/v1/activity/today")

    check(response, "/activity/today", "get")
    assert response.json() == {"items": [], "sources": {"crm": "ok", "erp": "unavailable"}}


# --- Уведомления ----------------------------------------------------------------------------------


def erp_notifications(fb: FeedBackends) -> None:
    m = fb.m
    fb.state["deals"]["results"] = [deal(5, "QUOTE_SENT", title="Приводы задвижек")]
    fb.state["notifications"]["results"] = [
        notification(
            1,
            "quote.submitted_for_review",
            "КП на согласовании",
            deal_id=5,
            created=m.ago(minutes=5),
        ),
        notification(
            2, "quote.viewed", "Клиент открыл КП", deal_id=5, read=True, created=m.ago(hours=1)
        ),
        notification(
            3, "integration.pairing_code_issued", "Выдан код сопряжения", created=m.ago(days=1)
        ),
        notification(4, "payment.recorded", "Платёж записан", deal_id=5, created=m.ago(minutes=40)),
    ]


async def test_notifications_come_from_erp_with_tabs_and_objects(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    erp_notifications(fb)
    await web.login(["DIRECTOR"])

    response = await web.client.get("/api/v1/notifications")

    assert response.status_code == 200
    check(response, "/notifications", "get")
    page = response.json()
    assert page["unread_count"] == 3
    assert page["sources"] == {"crm": "ok", "erp": "ok"}
    assert "next_cursor" not in page or page["next_cursor"] is None
    assert [n["id"] for n in page["items"]] == ["erp:1", "erp:4", "erp:2", "erp:3"]  # новые сверху
    by_id = {n["id"]: n for n in page["items"]}
    assert by_id["erp:1"]["tab"] == "decisions"
    assert by_id["erp:4"]["tab"] == "clients"
    assert by_id["erp:3"]["tab"] == "system"
    assert by_id["erp:2"]["read"] is True
    assert by_id["erp:1"]["object"]["number"] == "ЗВ-2027-005"
    # B-UIA-1: заявка (ещё не проект) открывается окном «Задание» в «Заявках в расчёте»
    assert by_id["erp:1"]["object"]["path"].startswith("/erp/requests?request=")
    assert by_id["erp:1"]["object"]["path"].endswith("panel=open&tab=task")
    assert by_id["erp:1"]["subtitle"] == "ЗВ-2027-005 · ООО «Демо-Сервис»"
    assert "object" not in by_id["erp:3"]  # системное событие без сделки — без объекта


async def test_notifications_tab_filter_and_pagination(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    erp_notifications(fb)
    await web.login(["DIRECTOR"])

    clients = await web.client.get("/api/v1/notifications", params={"tab": "clients"})
    check(clients, "/notifications", "get")
    assert [n["id"] for n in clients.json()["items"]] == ["erp:4", "erp:2"]
    assert clients.json()["unread_count"] == 3  # счётчик не зависит от вкладки

    first = await web.client.get("/api/v1/notifications", params={"limit": 3})
    cursor = first.json()["next_cursor"]
    assert [n["id"] for n in first.json()["items"]] == ["erp:1", "erp:4", "erp:2"]
    assert cursor
    second = await web.client.get("/api/v1/notifications", params={"limit": 3, "cursor": cursor})
    check(second, "/notifications", "get")
    assert [n["id"] for n in second.json()["items"]] == ["erp:3"]
    assert second.json().get("next_cursor") is None
    bad = await web.client.get("/api/v1/notifications", params={"cursor": "###"})
    assert [n["id"] for n in bad.json()["items"]][:1] == ["erp:1"]  # битый курсор — с начала


async def test_notifications_with_erp_down_return_what_there_is(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    fb.erp_down = httpx.ConnectError("down")
    await web.login(["DIRECTOR"])

    response = await web.client.get("/api/v1/notifications")

    assert response.status_code == 200
    check(response, "/notifications", "get")
    assert response.json() == {
        "items": [],
        "unread_count": 0,
        "sources": {"crm": "ok", "erp": "unavailable"},
    }


async def test_mark_read_goes_to_erp(web: Web, fb: FeedBackends, check: ContractChecker) -> None:
    await web.login(["DIRECTOR"])

    response = await web.send("POST", "/api/v1/notifications/erp:17/read")

    assert response.status_code == 204
    check(response, "/notifications/{id}/read", "post")
    assert str(fb.mark_read.calls.last.request.url).endswith("/api/v1/notifications/17/mark_read/")
    erp_token = web.redis.read_session(web.sid)["erp"]["access"]
    assert fb.mark_read.calls.last.request.headers["authorization"] == f"Bearer {erp_token}"


async def test_mark_read_unknown_and_crm_ids(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    await web.login(["DIRECTOR"])

    crm = await web.send("POST", "/api/v1/notifications/crm:5/read")
    assert crm.status_code == 204  # лента CRM (W15-H7): отметка уходит в CRM
    check(crm, "/notifications/{id}/read", "post")
    assert str(fb.crm_read.calls.last.request.url).endswith("/api/v1/me/notifications/5/read")
    fb.crm_read_status = 404
    gone = await web.send("POST", "/api/v1/notifications/crm:6/read")
    assert gone.status_code == 404
    check(gone, "/notifications/{id}/read", "post")

    fb.mark_read_status = 404
    missing = await web.send("POST", "/api/v1/notifications/erp:999/read")
    assert missing.status_code == 404
    check(missing, "/notifications/{id}/read", "post")

    malformed = await web.send("POST", "/api/v1/notifications/abc/read")
    assert malformed.status_code == 422


async def test_mark_read_requires_csrf_and_reports_erp_failure(web: Web, fb: FeedBackends) -> None:
    await web.login(["DIRECTOR"])

    no_csrf = await web.send("POST", "/api/v1/notifications/erp:1/read", csrf="wrong")
    assert no_csrf.status_code == 403
    assert no_csrf.json()["code"] == "CSRF_FAILED"

    fb.erp_down = 503
    down = await web.send("POST", "/api/v1/notifications/erp:1/read")
    assert down.status_code == 503
    assert down.json()["source"] == "erp"


async def test_mark_all_read(web: Web, fb: FeedBackends, check: ContractChecker) -> None:
    await web.login(["DIRECTOR"])

    response = await web.send("POST", "/api/v1/notifications/read-all")

    assert response.status_code == 204
    check(response, "/notifications/read-all", "post")
    assert fb.calls(fb.mark_all) == 1

    # без доступа к ERP отмечать нечего: CRM-ленты пока нет
    await web.client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": web.csrf})
    web.be.profile["platform_access"] = ["crm"]
    await web.login(["MANAGER"])
    again = await web.send("POST", "/api/v1/notifications/read-all")
    assert again.status_code == 204
    assert fb.calls(fb.mark_all) == 1


# --- Поиск ----------------------------------------------------------------------------------------


def search_data(fb: FeedBackends) -> None:
    fb.state["leads"] = {
        "items": [lead(2041, "ООО «Демо-Сервис»", summary="Просит КП на приводы задвижек")],
        "total": 1,
    }
    fb.state["clients"] = [
        {
            "id": 17,
            "name": "ООО «Демо-Сервис»",
            "inn": "300000001",
            "segment": None,
            "owner_user_id": None,
            "is_active": True,
            "notes": None,
            "created_at": "2027-01-01T00:00:00Z",
            "open_deals": 1,
            "last_activity_at": None,
        }
    ]
    fb.state["deals"]["results"] = [
        deal(104, "SOURCING", title="Приводы задвижек", created="2027-01-08T00:00:00Z"),
        deal(99, "CLOSED_WON", title="Кабельные крепления", company="АО «Демо-Трейд»"),
    ]
    fb.state["documents"] = {
        "results": [
            {
                "type": "quote",
                "id": 1,
                "label": "КП-2026/118",
                "status_code": "SENT",
                "date": "x",
                "deal": 104,
            },
            {
                "type": "invoice",
                "id": 2,
                "label": "СЧ-2026/142",
                "status_code": "ISSUED",
                "date": "x",
                "deal": 99,
            },
            {
                "type": "contract",
                "id": 3,
                "label": "ДОГ-2026/091",
                "status_code": "SIGNED",
                "date": "x",
                "deal": 99,
            },
            {
                "type": "receipt",
                "id": 4,
                "label": "Квитанция",
                "status_code": "X",
                "date": "x",
                "deal": 99,
            },
        ]
    }


async def test_search_merges_crm_and_erp_into_module_groups(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    search_data(fb)
    await web.login(["MANAGER", "DIRECTOR"])

    response = await web.client.get("/api/v1/search", params={"q": "Демо"})

    assert response.status_code == 200
    check(response, "/search", "get")
    body = response.json()
    assert body["sources"] == {"crm": "ok", "erp": "ok", "eds": "ok"}
    groups = {g["module"]: g["items"] for g in body["groups"]}
    assert list(groups) == ["crm", "eds"]
    assert [h["object"]["kind"] for h in groups["crm"]] == ["lead", "client", "request"]
    assert groups["crm"][0]["object"]["number"] == "L-2041"
    # поиск открывает лида карточкой («Все лиды»), а не диалогом: диалог — у строки очереди
    assert groups["crm"][0]["object"]["path"] == "/crm/leads?lead=L-2041&panel=open&tab=lead"
    assert groups["crm"][1]["subtitle"] == "ИНН 300000001"
    assert fb.query(fb.crm["leads"])["q"] == "Демо"
    # из документов нашлись КП, счёт и договор; «Квитанция» Платформа не открывает
    assert {h["object"]["number"] for h in groups["eds"] if h["object"]["kind"] != "project"} == {
        "КП-2026/118",
        "СЧ-2026/142",
        "ДОГ-2026/091",
    }
    assert len(groups["eds"]) == 3 + 1  # и проект ПР-… (сделка с совпавшей компанией)


async def test_search_opens_the_document_itself_not_the_section(web: Web, fb: FeedBackends) -> None:
    """Счёт открывает свою карточку (с проектом и без), договор и акт — свою строку в проекте."""
    search_data(fb)
    fb.state["documents"]["results"] += [
        {
            "type": "act",
            "id": 5,
            "label": "АКТ-2026/007",
            "status_code": "X",
            "date": "x",
            "deal": 99,
        },
        {
            "type": "invoice",
            "id": 6,
            "label": "СЧ-2026/150",
            "status_code": "X",
            "date": "x",
            "deal": None,
        },
        {
            "type": "contract",
            "id": 7,
            "label": "ДОГ-2026/099",
            "status_code": "X",
            "date": "x",
            "deal": None,
        },
    ]
    await web.login(["MANAGER", "DIRECTOR"])

    response = await web.client.get("/api/v1/search", params={"q": "Демо"})

    groups = {g["module"]: g["items"] for g in response.json()["groups"]}
    paths = {h["object"]["number"]: h["object"]["path"] for h in groups["eds"]}
    assert paths["СЧ-2026/142"] == "/eds/payments/2?panel=open&tab=payment"
    assert paths["СЧ-2026/150"] == "/eds/payments/6?panel=open&tab=payment"
    project = next(h["object"]["path"] for h in groups["eds"] if h["object"]["kind"] == "project")
    assert paths["ДОГ-2026/091"] == f"{project}?focus=contract:3"
    assert paths["АКТ-2026/007"] == f"{project}?focus=act:5"
    assert paths["ДОГ-2026/099"] == "/eds/documents?scope=all&kind=contract"


async def test_search_finds_catalog_products_by_name_for_roles_with_the_catalog(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    """FR-26: товар по названию (ERP ищет с опечатками) — группа ERP со ссылкой на карточку."""
    search_data(fb)
    fb.state["catalog"] = {
        "results": [
            {
                "id": 7,
                "name": "Насос центробежный Н65 1/11",
                "article": "НЦ-Н65-11",
                "kind": "goods",
            },
            {"id": 8, "name": "Монтаж насосного агрегата", "article": "", "kind": "service"},
        ]
    }
    await web.login(["SUPPLY"])

    response = await web.client.get("/api/v1/search", params={"q": "strelochniy"})

    check(response, "/search", "get")
    groups = {g["module"]: g["items"] for g in response.json()["groups"]}
    assert [
        (h["object"]["kind"], h["object"]["number"], h.get("subtitle")) for h in groups["erp"]
    ] == [
        ("product", "НЦ-Н65-11", "НЦ-Н65-11"),
        ("product", "8", None),
    ]
    assert groups["erp"][0]["object"]["path"] == "/erp/catalog?item=7"
    assert fb.query(fb.erp["catalog"]) == {"q": "strelochniy"}


async def test_search_skips_the_catalog_without_the_catalog_section(
    web: Web, fb: FeedBackends
) -> None:
    search_data(fb)
    await web.login(["REGISTRAR"])
    response = await web.client.get("/api/v1/search", params={"q": "Демо"})
    assert response.status_code == 200
    assert fb.calls(fb.erp["catalog"]) == 0


async def test_search_finds_a_deal_by_its_number(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    search_data(fb)
    fb.state["documents"] = {"results": []}
    fb.state["leads"] = {"items": [], "total": 0}
    fb.state["clients"] = []
    await web.login(["MANAGER_ALL"])

    response = await web.client.get("/api/v1/search", params={"q": "зв-2027-104"})

    check(response, "/search", "get")
    hit = response.json()["groups"][0]["items"][0]
    assert response.json()["groups"][0]["module"] == "crm"
    assert hit["object"]["kind"] == "request"
    assert hit["object"]["number"] == "ЗВ-2027-104"
    # B-UIA-1: поиск по номеру открывает заявку, а не заглушку «Клиенты · Заявки»
    assert hit["object"]["path"] == (
        "/erp/requests?request=%D0%97%D0%92-2027-104&panel=open&tab=task"
    )
    assert hit["title"] == "ЗВ-2027-104 · Приводы задвижек"
    assert hit["subtitle"] == "ООО «Демо-Сервис» · Расчёт"


@pytest.mark.parametrize(
    "query",
    ["ЗВ-2027-104", "зв-2027-104", "ZV-2027-104", "zv 2027 104", "ZV2027104", "ЗВ-2027-104 "],
)
async def test_search_leaves_the_request_number_to_erp(
    web: Web, fb: FeedBackends, query: str
) -> None:
    """Номер ЗВ ищет ERP (ERP-09): латиница и пробелы — его забота, BFF шлёт запрос как набран."""
    search_data(fb)
    fb.state["documents"] = {"results": []}
    await web.login(["MANAGER", "SUPPLY"])

    response = await web.client.get("/api/v1/search", params={"q": query})

    numbers = [h["object"]["number"] for g in response.json()["groups"] for h in g["items"]]
    assert "ЗВ-2027-104" in numbers
    sent = fb.query(fb.erp["deals"])
    assert sent["search"] == query.strip()
    assert sent["page_size"] == "10"
    assert fb.calls(fb.erp["deals"]) == 1  # не перебор новейших сделок: один запрос с `search`


async def test_search_shows_the_number_erp_gave_and_d_id_when_it_gave_none(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    fb.state["deals"]["results"] = [
        # номер выдал ERP: BFF его не составляет из года и id (год создания другой, id другой)
        deal(
            1,
            "SOURCING",
            title="Насосные станции",
            created="2026-03-01T00:00:00Z",
            number="ЗВ-2030-777",
        ),
        deal(
            104,
            "SOURCING",
            title="Насосные агрегаты",
            created="2026-03-01T00:00:00Z",
            number=None,
        ),
        deal(7, "CLOSED_WON", title="Задвижки", created="2026-03-01T00:00:00Z"),
    ]
    await web.login(["MANAGER", "DIRECTOR"])

    async def found(query: str) -> list[str]:
        response = await web.client.get("/api/v1/search", params={"q": query})
        check(response, "/search", "get")
        return [h["object"]["number"] for g in response.json()["groups"] for h in g["items"]]

    assert await found("Насосные") == ["ЗВ-2030-777", "D-104"]
    assert await found("PR-2026-007") == ["ПР-2026-007"]  # латинский PR — проект (шаг «Договор»)
    assert await found("зв-2030-777") == ["ЗВ-2030-777"]
    assert await found("ZV-2026-999") == []  # id из номера BFF не разбирает


async def test_search_gets_the_deal_of_a_document_by_id_when_search_did_not_find_it(
    web: Web, fb: FeedBackends
) -> None:
    """Проект документа (СЧ) не совпал с запросом: его сделку BFF берёт по id, а не из перебора."""
    search_data(fb)
    await web.login(["DIRECTOR"])

    response = await web.client.get("/api/v1/search", params={"q": "СЧ-2026/142"})

    hits = {
        h["object"]["number"]: h["object"] for g in response.json()["groups"] for h in g["items"]
    }
    assert hits["СЧ-2026/142"]["path"] == "/eds/payments/2?panel=open&tab=payment"  # карточка счёта
    assert fb.calls(fb.deal_by_id) >= 1
    assert fb.calls(fb.erp["deals"]) == 1  # и один поиск, без перебора 100 сделок
    assert fb.query(fb.erp["deals"])["page_size"] == "10"


async def test_role_without_deal_sections_does_not_search_deals(web: Web, fb: FeedBackends) -> None:
    search_data(fb)
    await web.login(
        [custom(93, "Только счета", {"dashboard.queue": "full", "eds.payments": "read"})]
    )

    await web.client.get("/api/v1/search", params={"q": "Демо"})

    assert fb.calls(fb.erp["deals"]) == 0


@pytest.mark.parametrize(
    ("typed", "sent"),
    [
        ("КП-2026-00001", "КП-2026-00001"),  # реальный формат ERP: {type}-{YYYY}-{seq}, ширина 5
        ("кп-2026-0", "кп-2026-0"),  # набор по мере ввода не перестраивается
        ("kp-2026-00001", "kp-2026-00001"),  # префикс не переписывается (СЦ-5)
        ("KP-2026-0", "KP-2026-0"),
        ("СЧ-2026/142", "СЧ-2026/142"),
        ("price list", "price list"),  # «pr…» без разделителя — не префикс номера
    ],
)
async def test_search_sends_document_query_to_erp_as_typed(
    web: Web, fb: FeedBackends, typed: str, sent: str
) -> None:
    search_data(fb)
    await web.login(["DIRECTOR"])

    await web.client.get("/api/v1/search", params={"q": typed})

    assert fb.query(fb.erp["documents"])["q"] == sent


async def test_search_by_lead_number_asks_crm_for_that_lead(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    fb.state["lead"] = (200, lead(2041, "Демо Клиентов"))
    await web.login(["MANAGER"])

    response = await web.client.get("/api/v1/search", params={"q": "L-2041"})

    check(response, "/search", "get")
    assert response.json()["groups"][0]["items"][0]["object"]["number"] == "L-2041"
    assert str(fb.lead.calls.last.request.url).endswith("/api/v1/leads/2041")


async def test_search_hides_what_the_role_cannot_see(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    search_data(fb)
    await web.login(["ACCOUNTANT"])

    response = await web.client.get("/api/v1/search", params={"q": "Демо"})

    check(response, "/search", "get")
    groups = {g["module"]: g["items"] for g in response.json()["groups"]}
    # бухгалтеру закрыты лиды (CRM) и черновики КП; клиенты и проекты, счета, договоры — открыты
    assert fb.calls(fb.crm["leads"]) == 0
    assert "lead" not in {h["object"]["kind"] for h in groups["crm"]}
    assert "quote" not in {h["object"]["kind"] for h in groups["eds"]}
    assert {"invoice", "contract"} <= {h["object"]["kind"] for h in groups["eds"]}

    await web.client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": web.csrf})
    await web.login(["ADMIN"])
    admin = await web.client.get("/api/v1/search", params={"q": "Демо"})
    assert admin.json()["groups"] == []  # у администратора нет ни CRM, ни EDS в матрице


async def test_search_with_erp_down_returns_crm_part(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    search_data(fb)
    fb.erp_down = httpx.ConnectError("down")
    await web.login(["MANAGER", "DIRECTOR"])

    response = await web.client.get("/api/v1/search", params={"q": "Демо"})

    assert response.status_code == 200
    check(response, "/search", "get")
    body = response.json()
    assert body["sources"] == {"crm": "ok", "erp": "unavailable", "eds": "ok"}
    assert [g["module"] for g in body["groups"]] == ["crm"]


async def test_search_validates_the_query(web: Web, check: ContractChecker) -> None:
    await web.login(["MANAGER"])

    short = await web.client.get("/api/v1/search", params={"q": "a"})
    assert short.status_code == 422
    check(short, "/search", "get")
    assert (await web.client.get("/api/v1/search")).status_code == 422
    assert (await web.client.get("/api/v1/search", params={"q": "x" * 101})).status_code == 422


# --- Кэш снимка источников ---------------------------------------------------------------------


def _deals_calls(fb: FeedBackends) -> int:
    return fb.calls(fb.erp["deals"])


async def test_endpoints_in_a_row_share_one_erp_snapshot(web: Web, fb: FeedBackends) -> None:
    director_data(fb)
    erp_notifications(fb)
    await web.login(["DIRECTOR"])

    for path in ("/queue", "/queue/cards", "/menu-counters", "/notifications", "/activity/today"):
        assert (await web.client.get(f"/api/v1{path}")).status_code == 200

    assert _deals_calls(fb) == 1  # сделки ERP — один запрос на все экраны
    assert fb.quote_lists() == 1
    assert fb.calls(fb.erp["notifications"]) == 1


async def test_snapshot_expires_after_a_few_seconds(web: Web, fb: FeedBackends) -> None:
    director_data(fb)
    await web.login(["DIRECTOR"])
    await web.client.get("/api/v1/queue")
    web.clock.advance(5)
    await web.client.get("/api/v1/queue/cards")
    assert _deals_calls(fb) == 1

    web.clock.advance(5)  # 10 с с первого запроса — кэш устарел
    await web.client.get("/api/v1/queue")

    assert _deals_calls(fb) == 2


async def test_snapshot_is_per_session(web: Web, fb: FeedBackends) -> None:
    director_data(fb)
    await web.login(["DIRECTOR"])
    await web.client.get("/api/v1/queue")
    await web.client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": web.csrf})
    await web.login(["DIRECTOR"])

    await web.client.get("/api/v1/queue")

    assert _deals_calls(fb) == 2  # чужой снимок другой сессии не используется


async def test_failed_source_is_not_cached(web: Web, fb: FeedBackends) -> None:
    director_data(fb)
    fb.erp_down = 503
    await web.login(["DIRECTOR"])
    assert (await web.client.get("/api/v1/queue")).json()["sources"]["erp"] == "unavailable"

    fb.erp_down = None
    again = await web.client.get("/api/v1/queue")

    assert again.json()["sources"]["erp"] == "ok"
    assert len(again.json()["items"]) == 2


async def test_mark_read_drops_the_cached_notifications(web: Web, fb: FeedBackends) -> None:
    erp_notifications(fb)
    await web.login(["DIRECTOR"])
    first = (await web.client.get("/api/v1/notifications")).json()
    assert first["unread_count"] == 3

    fb.state["notifications"]["results"][0]["is_read"] = True
    await web.send("POST", "/api/v1/notifications/erp:1/read")
    second = (await web.client.get("/api/v1/notifications")).json()

    assert second["unread_count"] == 2
    assert fb.calls(fb.erp["notifications"]) == 2

    fb.state["notifications"]["results"][2]["is_read"] = True
    await web.send("POST", "/api/v1/notifications/read-all")
    third = (await web.client.get("/api/v1/notifications")).json()
    assert third["unread_count"] == 1
    assert fb.calls(fb.erp["notifications"]) == 3


async def test_refused_activity_log_is_remembered_for_a_minute(web: Web, fb: FeedBackends) -> None:
    fb.state["deals"]["results"] = [deal(5, "QUOTE_SENT")]
    await web.login(["MANAGER"])

    await web.client.get("/api/v1/activity/today")
    assert fb.calls(fb.erp["activity_logs"]) == 1

    web.clock.advance(20)  # кэш снимка уже устарел, но отказ ERP помнится
    await web.client.get("/api/v1/activity/today")
    assert fb.calls(fb.erp["activity_logs"]) == 1

    web.clock.advance(45)  # минута прошла — спрашиваем снова
    await web.client.get("/api/v1/activity/today")
    assert fb.calls(fb.erp["activity_logs"]) == 2


# --- Утечка полей с ограничением и токен сотрудника ---------------------------------------------

SECRETS = ("margin_percent", "economics", "gross_profit", "23.40", "supplier_price", "7777.77")


async def test_search_never_returns_restricted_fields(web: Web, fb: FeedBackends) -> None:
    search_data(fb)
    for row in fb.state["deals"]["results"]:
        row["margin_percent"] = "23.40"
        row["active_quote"]["supplier_price"] = "7777.77"
    for doc in fb.state["documents"]["results"]:
        doc["margin_percent"] = "23.40"
        doc["economics"] = {"gross_profit": "7777.77"}
    await web.login(["MANAGER", "DIRECTOR", "SUPPLY", "ACCOUNTANT"])

    text = (await web.client.get("/api/v1/search", params={"q": "Демо"})).text

    assert "КП-2026/118" in text  # данные есть, но поля с ограничением в ответ не попали
    for secret in SECRETS:
        assert secret not in text


async def test_activity_never_returns_restricted_fields(web: Web, fb: FeedBackends) -> None:
    fb.state["deals"]["results"] = [deal(5, "QUOTE_SENT")]
    fb.state["activity_logs"] = {
        "results": [
            log(
                1,
                fb.m.ago(minutes=5),
                "КП одобрено",
                event_params={"margin_percent": "23.40", "economics": {"gross_profit": "7777.77"}},
                detail="маржа 23.40 %",
                deal_id=5,
            )
        ]
    }
    await web.login(["MANAGER"])

    response = await web.client.get("/api/v1/activity/today")

    assert [i["text"] for i in response.json()["items"]] == ["КП одобрено · ЗВ-2027-005"]
    for secret in ("margin_percent", "economics", "gross_profit", "7777.77"):
        assert secret not in response.text


async def test_every_backend_read_carries_the_employee_token(web: Web, fb: FeedBackends) -> None:
    director_data(fb)
    erp_notifications(fb)
    search_data(fb)
    fb.state["inbox"]["unassigned"] = [lead(2060, "Свободный")]
    fb.state["lead"] = (200, lead(2041, "Демо Клиентов"))
    await web.login(["MANAGER", "DIRECTOR"])
    stored = web.redis.read_session(web.sid)
    tokens = {"crm": stored["crm"]["access"], "erp": stored["erp"]["access"]}

    for path in ("/queue", "/queue/cards", "/menu-counters", "/notifications", "/activity/today"):
        await web.client.get(f"/api/v1{path}")
    await web.client.get("/api/v1/search", params={"q": "L-2041"})
    await web.send("POST", "/api/v1/notifications/erp:1/read")
    await web.send("POST", "/api/v1/notifications/read-all")

    seen = 0
    for backend, routes in (
        ("crm", [*fb.crm.values(), fb.lead]),
        ("erp", [*fb.erp.values(), fb.mark_read, fb.mark_all]),
    ):
        for route in routes:
            for call in route.calls:
                seen += 1
                assert call.request.headers["authorization"] == f"Bearer {tokens[backend]}"
                assert "service" not in call.request.headers["authorization"].lower()
    assert seen >= 10


SALES_AND_MONEY = custom(
    45, "Менеджер и бухгалтер", {"crm.leads": "full", "eds.payments": "full"}, ("totals_only",)
)


async def test_role_without_dashboard_searches_its_own_sections(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    """Роль без «Моей очереди» ищет в шапке по своим разделам (R-2): лиды и счета, без клиентов,
    КП и договоров."""
    search_data(fb)
    await web.login([SALES_AND_MONEY])

    response = await web.client.get("/api/v1/search", params={"q": "Демо"})

    assert response.status_code == 200
    check(response, "/search", "get")
    groups = {g["module"]: g["items"] for g in response.json()["groups"]}
    assert [h["object"]["kind"] for h in groups["crm"]] == ["lead"]
    assert {h["object"]["number"] for h in groups.get("eds", [])} <= {"СЧ-2026/142"}
    assert fb.calls(fb.crm["clients"]) == 0
    # Без раздела «Моя очередь» очередь закрыта, а поиск — нет.
    assert (await web.client.get("/api/v1/queue")).status_code == 403


async def test_search_needs_at_least_one_section(web: Web, fb: FeedBackends) -> None:
    await web.login([custom(46, "Пустая", {})])

    response = await web.client.get("/api/v1/search", params={"q": "Демо"})

    assert response.status_code == 403
    assert response.json()["details"] == {"reason": "no_sections"}


@pytest.mark.parametrize("code", ["payment.proof_received", "quote.client_commented"])
def test_client_actions_from_the_cabinet_are_decisions(code: str) -> None:
    """B-CABFIX-1: «Я оплатил» и комментарий к КП ждут ответа сотрудника — «Решения»."""
    from app.feeds.notifications import tab_of

    assert tab_of(code) == "decisions"


async def test_request_hits_need_the_costing_section_where_the_request_opens(
    web: Web, fb: FeedBackends
) -> None:
    """B-UIA-1: заявка открывается в «Заявках в расчёте» (`erp.calc`); роль без раздела ссылку на
    чужой экран не получает."""
    search_data(fb)
    fb.state["documents"] = {"results": []}
    await web.login(["REGISTRAR"])  # 0.3: у менеджера расчёт есть; у делопроизводителя — нет

    response = await web.client.get("/api/v1/search", params={"q": "ЗВ-2027-104"})

    kinds = [h["object"]["kind"] for g in response.json()["groups"] for h in g["items"]]
    assert "request" not in kinds


def test_activity_event_texts_exist_in_every_language() -> None:
    """СЦ-7: у каждого кода ленты есть строка на uz и en; язык — из запроса, иначе русский."""
    from app.feeds.events import EVENT_TEXTS, event_text
    from app.feeds.events_i18n import EVENT_TEXTS_EN, EVENT_TEXTS_UZ
    from app.feeds.lang import lang_var

    assert set(EVENT_TEXTS) == set(EVENT_TEXTS_UZ) == set(EVENT_TEXTS_EN)
    token = lang_var.set("uz")
    try:
        assert event_text("invoice.issued", "") == "Hisob çiqarildi"
        assert event_text("zzz.unknown", "") == "Tizimdagi harakat"
        lang_var.set("en")
        assert event_text("invoice.issued", "") == "Invoice issued"
        assert event_text("admin.zzz", "") == "Administrative action"
    finally:
        lang_var.reset(token)
    assert event_text("invoice.issued", "") == "Счёт выставлен"


async def test_activity_today_follows_accept_language(web: Web, fb: FeedBackends) -> None:
    """СЦ-7: `/activity/today` с `Accept-Language: uz` отвечает по-узбекски, без — по-русски."""
    m = fb.m
    fb.state["activity_logs"] = {
        "results": [
            log(1, m.ago(minutes=1), "quote.sent", event_code="quote.sent"),
            log(2, m.ago(minutes=2), "", event_code="", user_name=""),
            log(3, m.ago(minutes=3), "", event_code="some.new_event"),
        ]
    }
    await web.login(["DIRECTOR"])

    uz = await web.client.get("/api/v1/activity/today", headers={"Accept-Language": "uz-UZ"})
    ru = await web.client.get("/api/v1/activity/today")

    assert uz.json()["items"][0]["text"] == "TT mijozga yuborildi"
    assert "Tizim" in [i["actor"]["name"] for i in uz.json()["items"]]
    assert "Tizimdagi harakat" in [i["text"] for i in uz.json()["items"]]
    assert ru.json()["items"][0]["text"] == "КП отправлено клиенту"

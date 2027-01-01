"""EDS в «Моей очереди», счётчиках и поиске (D1-6, контракт 0.25.0): письма без резолюции и
служебки на моём шаге маршрута — строки по секции `queue` каталога, поиск по реестру EDS,
частичный ответ `sources.eds`, права — по токену `aud=eds` и разделам каталога."""

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from app.feeds.text import COMPANY_TZ, ago_value
from tests.conftest import ContractChecker, Web
from tests.feeds_support import FeedBackends, Moments, deal, quote
from tests.roles import custom, rid


@pytest.fixture
def fb(web: Web) -> FeedBackends:
    return FeedBackends(web.be.router, Moments(web.clock))


LETTER_ID = "20000000-0000-4000-8000-000000000104"


def letter_row(number: str = "ВХ-104/26", *, urgent: bool = True, due: str | None = None) -> Any:
    return {
        "id": LETTER_ID
        if number == "ВХ-104/26"
        else f"2000{number[3:6]}-0000-4000-8000-000000000001",
        "number": number,
        "subject": "Запрос коммерческого предложения на приводы задвижек",
        "sender": {"name": "ООО «Демо-Трейд»", "inn": "300123456", "contact": "Алия Демо"},
        "received_at": "2027-01-13",
        "status": "awaiting_resolution",
        "links": {"deal_number": "ЗВ-2026-104"},
        "urgent": urgent,
        "due": due,
    }


def route(number: str = "СЗ-2026/031", *, template: str = "memo", step: str = "Директор") -> Any:
    tail = number.split("/")[-1].zfill(12)
    return {
        "id": f"50000000-0000-4000-8000-{tail}",
        "template": template,
        "title": "Закупка кофе для офиса",
        "object": {
            "kind": "document",
            "document_id": f"60000000-0000-4000-8000-{tail}",
            "number": number,
        },
        "status": "open",
        "current_step": {"index": 1, "label": step, "status": "current"},
        "created_at": "2027-01-14T04:00:00Z",
    }


def page(*items: Any) -> dict[str, Any]:
    return {"items": list(items), "next_cursor": None}


def registry_item(kind: str, number: str | None, **over: Any) -> dict[str, Any]:
    return {
        "kind": kind,
        "id": "70000000-0000-4000-8000-000000000001",
        "number": number,
        "title": "Закупка кофе для офиса",
        "status": "open",
        "registered_at": "2027-01-14T04:00:00Z",
        "responsible": None,
        "client": {"name": "ООО «Демо-Трейд»"},
        "links": {},
        **over,
    }


# --- Моя очередь ------------------------------------------------------------------------------


async def test_director_queue_gets_letters_and_memos_from_eds(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    fb.state["letters"] = page(letter_row(), letter_row("ВХ-105/26", urgent=False))
    fb.state["memos"] = page(route(), route("ЗЯ-2026/003", template="application"))
    fb.state["approvals"] = {
        "count": 1,
        "results": [quote(11, 5, number="КП-2026/118", valid_until="2027-01-16")],
    }
    fb.state["deals"]["results"] = [deal(5, "QUOTE_SENT", title="Приводы задвижек")]
    await web.login(["DIRECTOR"])

    response = await web.client.get("/api/v1/queue")

    assert response.status_code == 200
    check(response, "/queue", "get")
    body = response.json()
    assert body["sources"] == {"crm": "ok", "erp": "ok", "eds": "ok"}
    by_number = {i["object"]["number"]: i for i in body["items"]}
    urgent = by_number["ВХ-104/26"]
    assert urgent["kind"] == "resolve_letter"
    assert urgent["title"] == "Наложить резолюцию на письмо ВХ-104/26"
    assert (urgent["due_label"], urgent["group"]) == (
        "later",
        "later",
    )  # срока нет — «сегодня» не выдумывается
    assert urgent["role_id"] == rid("DIRECTOR")
    assert "ООО «Демо-Трейд»" in urgent["subtitle"]
    assert urgent["object"]["path"] == "/eds/inbox/%D0%92%D0%A5-104%2F26?panel=open&tab=resolution"
    assert by_number["ВХ-105/26"]["due_label"] == "later"
    memo = by_number["СЗ-2026/031"]
    assert (memo["kind"], memo["due_label"]) == ("approve_memo", "memo")
    assert memo["title"] == "Согласовать СЗ-2026/031 · Закупка кофе для офиса"
    assert memo["object"]["kind"] == "memo"
    assert memo["object"]["path"] == "/eds/approvals/%D0%A1%D0%97-2026%2F031?panel=open&tab=agree"
    assert by_number["ЗЯ-2026/003"]["kind"] == "approve_memo"
    assert by_number["КП-2026/118"]["kind"] == "approve_quote"  # D26G-4: КП — маршрут EDS
    # КП со сроком на завтра выше срочного письма без срока (оно «позже», «сегодня» не выдумывается)
    assert body["items"][0]["object"]["number"] == "КП-2026/118"
    # EDS читают под токеном сотрудника (aud=eds), запросы — по виду работы
    letters = fb.eds["letters"].calls.last.request
    assert letters.headers["authorization"] == "Bearer eds-access-1"
    assert dict(letters.url.params) == {"status": "awaiting_resolution", "limit": "50"}
    lists = [c.request.url.params for c in fb.eds["approvals"].calls]
    memos = next(p for p in lists if "memo" in p.get_list("template"))
    assert memos["mine"] == "true"
    assert memos.get_list("template") == ["memo", "application", "report"]
    quotes = next(p for p in lists if "quote" in p.get_list("template"))
    assert (quotes["mine"], quotes["status"], quotes.get_list("template")) == (
        "true",
        "open",
        ["quote"],
    )
    assert fb.calls(fb.erp["approvals"]) == 0  # ERP `my-approval-queue` больше не источник


async def test_letter_received_date_has_no_hours(web: Web, fb: FeedBackends) -> None:
    """EDS отдаёт `received_at` датой без времени: «N ч назад» выдумывало бы час (СЦ-7)."""
    today = fb.m.now.astimezone(COMPANY_TZ).date()
    fb.state["letters"] = page(
        {**letter_row(), "received_at": today.isoformat()},
        {
            **letter_row("ВХ-105/26", urgent=False),
            "received_at": (today - timedelta(days=1)).isoformat(),
        },
        {
            **letter_row("ВХ-106/26", urgent=False),
            "received_at": (today - timedelta(days=5)).isoformat(),
        },
    )
    await web.login(["DIRECTOR"])

    items = (await web.client.get("/api/v1/queue")).json()["items"]

    sub = {i["object"]["number"]: i["subtitle"] for i in items if i["kind"] == "resolve_letter"}
    assert sub["ВХ-104/26"].endswith("· сегодня")
    assert sub["ВХ-105/26"].endswith("· вчера")
    assert sub["ВХ-106/26"].endswith((today - timedelta(days=5)).strftime("· %d.%m.%Y"))
    assert not any("назад" in v for v in sub.values())


def test_ago_value_date_only_and_timestamp() -> None:
    now = datetime(2026, 11, 22, 5, 0, tzinfo=UTC)  # 10:00 в поясе компании
    assert ago_value("2026-11-22", now) == "сегодня"
    assert ago_value("2026-11-21", now) == "вчера"
    assert ago_value("2026-11-10", now) == "10.11.2026"
    assert ago_value("2026-11-22T03:00:00Z", now) == "2 ч назад"  # со временем — как раньше
    assert ago_value(None, now) == ""


async def test_letter_due_date_gives_the_badge(web: Web, fb: FeedBackends) -> None:
    fb.state["letters"] = page(letter_row(urgent=False, due="2027-01-16"))
    await web.login(["DIRECTOR"])

    items = (await web.client.get("/api/v1/queue")).json()["items"]

    letter = next(i for i in items if i["kind"] == "resolve_letter")
    assert (letter["due_label"], letter["due_at"]) == ("tomorrow", "2027-01-16T18:59:59Z")


async def test_accountant_gets_memos_on_his_step_to_pay(web: Web, fb: FeedBackends) -> None:
    fb.state["memos"] = page(route("СЗ-2026/015", step="Бухгалтер"))
    await web.login(["ACCOUNTANT"])

    items = (await web.client.get("/api/v1/queue")).json()["items"]

    assert [(i["kind"], i["title"]) for i in items] == [
        ("pay_memo", "Принять к оплате СЗ-2026/015 · Закупка кофе для офиса")
    ]
    assert items[0]["subtitle"].startswith("Бухгалтер")
    assert fb.calls(fb.eds["letters"]) == 0  # писем бухгалтеру не нужно: резолюция — директору


async def test_personal_memo_addressee_without_the_section_gets_the_task(
    web: Web, fb: FeedBackends
) -> None:
    """STAND22-FIX N1: шаг служебки назначен лично сотруднику без `eds.memo.approve` — EDS отдаёт
    строку по `mine=true`, она попадает в «Мои задачи» тем же правилом адресата."""
    step = route("СЗ-2026/041")
    step["current_step"]["assignee"] = {"crm_user_id": 7, "permission": None}
    fb.state["memos"] = page(step)
    await web.login(["ENGINEER"])

    items = (await web.client.get("/api/v1/queue")).json()["items"]

    assert [(i["kind"], i["object"]["number"]) for i in items if i["object"]["kind"] == "memo"] == [
        ("approve_memo", "СЗ-2026/041")
    ]


async def test_manager_all_gets_the_memo_to_pay_on_the_accountant_step(
    web: Web, fb: FeedBackends
) -> None:
    """D26G-9: «Оплатить служебку» положена держателю права оплаты (`eds.payments: full` →
    `payments.confirm`), а не роли с кодом «Бухгалтер»: на пилоте шаг ведёт менеджер-универсал. Чей
    шаг — решает EDS по токену (`mine`), BFF показывает строку, которую EDS вернул."""
    step = route("СЗ-2026/015", step="Бухгалтер")
    step["current_step"]["assignee"] = {"crm_user_id": None, "permission": "payments.confirm"}
    fb.state["memos"] = page(step)
    await web.login(["MANAGER_ALL"])

    items = (await web.client.get("/api/v1/queue")).json()["items"]
    counters = (await web.client.get("/api/v1/menu-counters")).json()["items"]

    assert [(i["kind"], i["title"], i["role_id"]) for i in items] == [
        (
            "pay_memo",
            "Принять к оплате СЗ-2026/015 · Закупка кофе для офиса",
            rid("MANAGER_ALL"),
        )
    ]
    memo_lists = [
        c.request.url.params
        for c in fb.eds["approvals"].calls
        if "memo" in c.request.url.params.get_list("template")
    ]
    assert memo_lists
    assert all(p["mine"] == "true" for p in memo_lists)
    assert fb.quote_lists() == 0  # КП одобряет директор: у менеджера «КП на одобрение» — чтение
    badges = {(c["module"], c["section"]): c["count"] for c in counters}
    assert badges[("dashboard", "queue")] == 1


async def test_director_sees_the_quote_waiting_on_his_eds_step(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    """D26G-4: КП ждёт одобрения в EDS (маршрут на шаге директора) — в «Моих задачах» строка
    «Одобрить КП-…», карточка «КП на одобрение» и бейдж — то же число. Клиент, сумма и срок — снимок
    КП из карточки маршрута EDS; экономика КП в ответ не попадает."""
    fb.state["approvals"] = {
        "count": 2,
        "results": [
            quote(
                21,
                5,
                number="КП-2026-00002",
                version=2,
                total="280000000.00",
                valid_until="2027-01-16",
                client_name="АО «Демо-Транс»",
                deal_number="ЗВ-2026-002",
            ),
            quote(22, 6, number="КП-2026-00003", snapshot=False, deal_number="ЗВ-2026-003"),
        ],
    }
    fb.state["deals"]["results"] = [deal(6, "SOURCING", company="ООО «Демо-Трейд»")]
    await web.login(["DIRECTOR"])

    queue = await web.client.get("/api/v1/queue")
    cards = await web.client.get("/api/v1/queue/cards")
    counters = await web.client.get("/api/v1/menu-counters")

    check(queue, "/queue", "get")
    rows = [i for i in queue.json()["items"] if i["kind"] == "approve_quote"]
    assert [r["title"] for r in rows] == ["Одобрить КП-2026-00002", "Одобрить КП-2026-00003"]
    first, second = rows
    total = "280\u00a0000\u00a0000\u00a0сум"
    assert first["subtitle"].startswith(f"АО «Демо-Транс» · {total} · ЗВ-2026-002")
    assert (first["due_label"], first["role_id"]) == ("tomorrow", rid("DIRECTOR"))
    assert first["object"]["path"] == "/eds/drafts/%D0%9A%D0%9F-2026-00002?panel=open&tab=approve"
    # снимка нет (карточка не ответила) — клиент по сделке ERP, без суммы
    assert second["subtitle"].startswith("ООО «Демо-Трейд» · ЗВ-2026-003")
    assert "сум" not in second["subtitle"]
    for secret in ("margin", "23.40", "9000000"):
        assert secret not in queue.text
    card = {c["key"]: c for c in cards.json()["cards"]}["quotes_to_approve"]
    assert (card["count"], card["hint"]) == (2, "Документы · Исходящие")
    badges = {(c["module"], c["section"]): c for c in counters.json()["items"]}
    assert (badges[("eds", "drafts")]["count"], badges[("eds", "drafts")]["attention"]) == (2, True)
    assert fb.calls(fb.erp["approvals"]) == 0


async def test_no_quote_waiting_means_no_row_and_a_zero_card(web: Web, fb: FeedBackends) -> None:
    await web.login(["DIRECTOR"])

    items = (await web.client.get("/api/v1/queue")).json()["items"]
    cards = (await web.client.get("/api/v1/queue/cards")).json()["cards"]

    assert [i for i in items if i["kind"] == "approve_quote"] == []
    assert {c["key"]: c["count"] for c in cards}["quotes_to_approve"] == 0


async def test_eds_down_keeps_the_rest_and_marks_the_source(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    fb.eds_down = httpx.ConnectError("down")
    fb.state["approvals"] = {"count": 1, "results": [quote(11, 5, number="КП-2026/118")]}
    fb.state["deals"]["results"] = [deal(5, "QUOTE_SENT", title="Приводы задвижек")]
    await web.login(["DIRECTOR"])

    response = await web.client.get("/api/v1/queue")

    assert response.status_code == 200
    check(response, "/queue", "get")
    body = response.json()
    assert body["sources"] == {"crm": "ok", "erp": "ok", "eds": "unavailable"}
    # D26G-4: КП на одобрении — тоже EDS; очередь пуста, но плашка в `sources` говорит почему
    assert body["items"] == []


async def test_eds_5xx_is_a_partial_answer_too(web: Web, fb: FeedBackends) -> None:
    fb.eds_down = 503
    await web.login(["DIRECTOR"])

    body = (await web.client.get("/api/v1/queue")).json()

    assert body["sources"]["eds"] == "unavailable"


async def test_eds_refuses_the_employee_by_token_not_by_the_bff(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    """Права — по токену `aud=eds`: EDS не пустил сотрудника — ни строк, ни плашки."""
    fb.eds_exchange_status = 403
    fb.state["approvals"] = {"count": 1, "results": [quote(11, 5, number="КП-2026/118")]}
    fb.state["deals"]["results"] = [deal(5, "QUOTE_SENT")]
    await web.login(["DIRECTOR"])

    response = await web.client.get("/api/v1/queue")

    assert response.status_code == 200
    check(response, "/queue", "get")
    body = response.json()
    assert body["sources"]["eds"] == "not_applicable"
    assert body["items"] == []


async def test_no_eds_section_means_no_eds_call(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    await web.login(
        [custom(90, "Только клиенты", {"dashboard.queue": "full", "crm.leads": "full"})]
    )

    response = await web.client.get("/api/v1/queue")

    check(response, "/queue", "get")
    assert response.json()["sources"] == {"crm": "ok", "erp": "ok"}  # `eds` — нет: не обращались
    assert fb.eds_exchange.call_count == 0
    assert fb.calls(fb.eds["letters"]) == fb.calls(fb.eds["approvals"]) == 0


async def test_manager_with_read_only_eds_sections_does_not_call_eds(
    web: Web, fb: FeedBackends
) -> None:
    """У менеджера `eds.inbox` и `eds.drafts` — чтение: решений по письмам и КП у него нет. EDS он
    читает только ради своих возвращённых документов («Доработать», D1-6b)."""
    await web.login(["MANAGER"])

    body = (await web.client.get("/api/v1/queue")).json()

    assert body["sources"]["eds"] == "ok"
    assert fb.calls(fb.eds["letters"]) == 0
    # КП не читаются; служебки — только «мои» (шаг назначен лично, N1 STAND22-FIX) и «Подписать»
    # (СЦ-9): кому решать и подписывать, решает EDS, роль строку не режет
    # SIGN-DEPUTY-1: and the signing routes he has decided, to close his «awaits visas» rows
    asked = [c.request.url.params for c in fb.eds["approvals"].calls]
    templates = [p.get_list("template") for p in asked if p.get("decided") != "true"]
    assert sorted(templates) == [["memo", "application", "report"], ["signing"]]


# --- карточки и бейджи меню -------------------------------------------------------------------


async def test_director_cards_and_menu_badges_count_eds_work(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    fb.state["letters"] = page(letter_row(), letter_row("ВХ-105/26"), letter_row("ВХ-106/26"))
    fb.state["memos"] = page(route())
    fb.state["approvals"] = {"count": 2, "results": [quote(11, 5, number="КП-2026/118")]}
    await web.login(["DIRECTOR"])

    cards_response = await web.client.get("/api/v1/queue/cards")
    counters_response = await web.client.get("/api/v1/menu-counters")

    check(cards_response, "/queue/cards", "get")
    cards = {c["key"]: c for c in cards_response.json()["cards"]}
    assert list(cards)[:3] == [
        "letters_without_resolution",
        "quotes_to_approve",
        "memos_to_approve",
    ]
    assert cards["letters_without_resolution"]["count"] == 3
    assert cards["letters_without_resolution"]["path"] == "/eds/inbox"
    assert cards["memos_to_approve"]["count"] == 1
    assert cards["memos_to_approve"]["path"] == "/eds/documents?box=internal"
    # EDS отдал одну строку и ещё страницу: число — строки очереди, подсказка «не меньше»
    assert cards["quotes_to_approve"]["count"] == 1
    assert cards["quotes_to_approve"]["hint"] == "Документы · Исходящие · не меньше"
    check(counters_response, "/menu-counters", "get")
    counters = {(c["module"], c["section"]): c for c in counters_response.json()["items"]}
    assert counters[("eds", "inbox")]["count"] == 3
    assert counters[("eds", "inbox")]["attention"] is True
    assert counters[("eds", "approvals")]["count"] == 1


async def test_eds_down_hides_its_cards_and_badges(web: Web, fb: FeedBackends) -> None:
    """Ноль вместо «не знаем» был бы ложью: карточек и бейджей EDS нет, плашка — в `sources`."""
    fb.eds_down = httpx.ConnectError("down")
    await web.login(["DIRECTOR"])

    cards = (await web.client.get("/api/v1/queue/cards")).json()
    counters = (await web.client.get("/api/v1/menu-counters")).json()

    assert "letters_without_resolution" not in [c["key"] for c in cards["cards"]]
    assert "memos_to_approve" not in [c["key"] for c in cards["cards"]]
    assert "quotes_to_approve" not in [c["key"] for c in cards["cards"]]
    assert ("eds", "drafts") not in [(c["module"], c["section"]) for c in counters["items"]]
    assert cards["sources"]["eds"] == counters["sources"]["eds"] == "unavailable"
    assert ("eds", "inbox") not in [(c["module"], c["section"]) for c in counters["items"]]


# --- поиск по реестру EDS ---------------------------------------------------------------------


async def test_search_finds_letters_memos_and_documents_in_the_eds_registry(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    fb.state["registry"] = page(
        registry_item("letter_in", "ВХ-104/26", title="Запрос КП на приводы задвижек"),
        registry_item("memo", "СЗ-2026/031", status="on_approval"),
        registry_item("application", "ЗЯ-2026/003", status="draft"),
        registry_item("letter_out", "ИСХ-027/26", status="sent"),
        registry_item("quote", "КП-2026/118", status="open"),
        registry_item("report", None),  # без номера — не показываем
    )
    await web.login(["DIRECTOR"])

    response = await web.client.get("/api/v1/search", params={"q": "kp-2026"})

    assert response.status_code == 200
    check(response, "/search", "get")
    body = response.json()
    assert body["sources"]["eds"] == "ok"
    hits = {h["object"]["number"]: h["object"] for g in body["groups"] for h in g["items"]}
    assert hits["ВХ-104/26"]["path"] == "/eds/inbox/%D0%92%D0%A5-104%2F26?panel=open&tab=resolution"
    assert hits["СЗ-2026/031"]["path"].startswith("/eds/approvals/%D0%A1%D0%97-2026%2F031")
    assert hits["СЗ-2026/031"]["path"].endswith("?panel=open&tab=agree")
    doc = "doc=70000000-0000-4000-8000-000000000001"
    assert hits["ЗЯ-2026/003"]["path"] == f"/eds/documents?box=internal&scope=all&{doc}&panel=open"
    assert hits["ИСХ-027/26"]["path"] == f"/eds/documents?box=outgoing&scope=all&{doc}&panel=open"
    assert hits["КП-2026/118"]["path"].endswith("tab=approve")
    assert "None" not in hits
    # EDS получил запрос как набран (префикс не переписывается, СЦ-5) и токен сотрудника
    request = fb.eds["registry"].calls.last.request
    assert request.url.params["q"] == "kp-2026"
    assert request.headers["authorization"] == "Bearer eds-access-1"


async def test_record_kind_not_opened_by_a_section_of_the_role_is_not_found(
    web: Web, fb: FeedBackends
) -> None:
    """EDS вернул записи, но разделы каталога роли их вид не открывают — их нет в результатах.

    Второй замок: сам доступ к реестру EDS проверяет по `registry.read` (тест EDS
    `test_registry_requires_registry_read`), BFF только не показывает вид, не открытый роли."""
    fb.state["registry"] = page(
        registry_item("letter_in", "ВХ-104/26"),
        registry_item("quote", "КП-2026/118"),
        registry_item("memo", "СЗ-2026/031", status="on_approval"),
    )
    # читает только КП (eds.drafts): письма и служебки — не его разделы
    await web.login([custom(91, "Только КП", {"dashboard.queue": "full", "eds.drafts": "read"})])

    response = await web.client.get("/api/v1/search", params={"q": "2026"})

    numbers = [h["object"]["number"] for g in response.json()["groups"] for h in g["items"]]
    assert numbers == ["КП-2026/118"]


async def test_role_with_no_document_section_never_reaches_eds_in_search(
    web: Web, fb: FeedBackends
) -> None:
    fb.state["registry"] = page(registry_item("letter_in", "ВХ-104/26"))
    await web.login([custom(92, "Клиенты", {"dashboard.queue": "full", "crm.leads": "read"})])

    response = await web.client.get("/api/v1/search", params={"q": "ВХ-104"})

    assert response.json()["groups"] == []
    assert "eds" not in response.json()["sources"]
    assert fb.calls(fb.eds["registry"]) == 0


async def test_eds_refusal_in_search_finds_nothing_from_eds(web: Web, fb: FeedBackends) -> None:
    """Нет `registry.read` в EDS (403 по токену): документов EDS у сотрудника нет, поиск жив."""
    fb.state["registry"] = (403, {"code": "FORBIDDEN", "message": "x", "source": "eds"})
    await web.login(["DIRECTOR"])

    response = await web.client.get("/api/v1/search", params={"q": "ВХ-104"})

    assert response.status_code == 200
    assert response.json()["sources"]["eds"] == "not_applicable"


async def test_eds_down_in_search_marks_the_source(web: Web, fb: FeedBackends) -> None:
    fb.eds_down = httpx.ConnectError("down")
    await web.login(["DIRECTOR"])

    response = await web.client.get("/api/v1/search", params={"q": "ВХ-104"})

    assert response.status_code == 200
    assert response.json()["sources"]["eds"] == "unavailable"


async def test_two_versions_of_one_quote_give_one_hit_and_returned_opens_the_draft(
    web: Web, fb: FeedBackends
) -> None:
    """У каждой версии КП свой маршрут EDS и общий номер; реестр отдаёт новые первыми."""
    fb.state["registry"] = page(
        registry_item(
            "quote", "КП-2026/118", id="70000000-0000-4000-8000-0000000000b2", status="returned"
        ),
        registry_item(
            "quote", "КП-2026/118", id="70000000-0000-4000-8000-0000000000b1", status="rejected"
        ),
        registry_item("quote", "КП-2026/119", status="approved"),
    )
    await web.login(["DIRECTOR"])

    response = await web.client.get("/api/v1/search", params={"q": "КП-2026"})

    hits = [h["object"] for g in response.json()["groups"] for h in g["items"]]
    assert [h["number"] for h in hits] == ["КП-2026/118", "КП-2026/119"]
    # возвращённое КП — в «Черновик» на «Одобрение»; одобренное (отправленное) — в «Исходящие»
    assert hits[0]["path"] == "/eds/drafts/%D0%9A%D0%9F-2026%2F118?panel=open&tab=approve"
    assert hits[1]["path"].startswith("/eds/drafts/")


async def test_memo_row_kind_follows_the_permission_of_the_current_step(
    web: Web, fb: FeedBackends
) -> None:
    """Директор с ролью бухгалтера на шаге бухгалтера: «Принять к оплате», а не «Согласовать»
    (сам директор «Счета и оплаты» только читает, D2-4)."""
    director_step = route("СЗ-2026/031")
    director_step["current_step"]["assignee"] = {"crm_user_id": None, "permission": "memos.approve"}
    pay_step = route("СЗ-2026/015", step="Бухгалтер")
    pay_step["current_step"]["assignee"] = {"crm_user_id": None, "permission": "payments.confirm"}
    named = route("СЗ-2026/016")
    named["current_step"]["assignee"] = {"crm_user_id": 7, "permission": None}
    fb.state["memos"] = page(director_step, pay_step, named)
    await web.login(["DIRECTOR", "ACCOUNTANT"])

    items = (await web.client.get("/api/v1/queue")).json()["items"]

    assert {i["object"]["number"]: i["kind"] for i in items} == {
        "СЗ-2026/031": "approve_memo",
        "СЗ-2026/015": "pay_memo",
        "СЗ-2026/016": "approve_memo",  # шаг конкретного сотрудника — вид по разделу роли
    }
    pay = next(i for i in items if i["kind"] == "pay_memo")
    assert pay["title"].startswith("Принять к оплате СЗ-2026/015")


async def test_card_says_not_fewer_when_eds_has_another_page(web: Web, fb: FeedBackends) -> None:
    fb.state["letters"] = {"items": [letter_row()], "next_cursor": "c2"}
    fb.state["memos"] = page(route())
    await web.login(["DIRECTOR"])

    cards = {c["key"]: c for c in (await web.client.get("/api/v1/queue/cards")).json()["cards"]}

    assert cards["letters_without_resolution"]["hint"] == "Документы · Входящие · не меньше"
    assert cards["memos_to_approve"]["hint"] == "Документы · Внутренние"


# --- P8b: поручения, переносы срока, ознакомление ------------------------------------------------


def task_letter(number: str = "ВХ-112/26") -> dict[str, Any]:
    return {
        "id": "40000000-0000-4000-8000-000000000112",
        "number": number,
        "subject": "Требование ГНК о пояснениях",
        "sender_name": "ГНК Мирабадского района",
        "urgent": True,
    }


def instruction_task(task_id: str, *, kind: str = "execute", **over: Any) -> dict[str, Any]:
    return {
        "id": task_id,
        "letter": task_letter(),
        "kind": kind,
        "role": "responsible",
        "due": "2027-01-20",
        "overdue": False,
        "extension_pending": False,
        "created_at": "2027-01-14T04:00:00Z",
        **over,
    }


INSTR_A = "50000000-0000-4000-8000-0000000000a1"
INSTR_B = "50000000-0000-4000-8000-0000000000b1"


async def test_executor_sees_instructions_and_acquaintance_rows_without_duplicates(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    fb.state["letter_tasks"] = {
        "instructions": [
            instruction_task(INSTR_A, due="2027-01-10", overdue=True, extension_pending=True),
            instruction_task(INSTR_B, kind="reply"),
            instruction_task(INSTR_B, kind="reply"),  # повтор EDS — одна строка
        ],
        "extensions": [],
        "acquaintances": [{"letter": task_letter(), "created_at": "2027-01-14T04:00:00Z"}],
    }
    await web.login(["SUPPLY"])

    response = await web.client.get("/api/v1/queue")

    check(response, "/queue", "get")
    items = {i["id"]: i for i in response.json()["items"]}
    assert set(items) == {
        f"instruction:{INSTR_A}",
        f"instruction:{INSTR_B}",
        "acquaint:40000000-0000-4000-8000-000000000112",
    }
    late = items[f"instruction:{INSTR_A}"]
    assert (late["kind"], late["due_label"]) == ("instruction", "overdue")
    assert late["title"] == "Исполнить поручение по письму ВХ-112/26"
    assert "запрошен перенос" in late["subtitle"]
    assert late["object"] == {
        "kind": "letter",
        "number": "ВХ-112/26",
        "title": "Требование ГНК о пояснениях",
        "path": "/eds/tasks/40000000-0000-4000-8000-000000000112",
    }
    reply = items[f"instruction:{INSTR_B}"]
    assert reply["title"] == "Подготовить ответ на письмо ВХ-112/26"
    assert reply["due_label"] == "later"
    acquaint = items["acquaint:40000000-0000-4000-8000-000000000112"]
    assert (acquaint["kind"], acquaint["title"]) == ("acquaint", "Ознакомиться с письмом ВХ-112/26")
    # просроченное поручение — первым
    assert response.json()["items"][0]["id"] == f"instruction:{INSTR_A}"


async def test_director_sees_the_extension_request_and_others_do_not(
    web: Web, fb: FeedBackends
) -> None:
    fb.state["letter_tasks"] = {
        "instructions": [],
        "extensions": [
            {
                "id": "60000000-0000-4000-8000-000000000001",
                "instruction_id": INSTR_A,
                "letter": task_letter(),
                "executor": {"crm_user_id": 7, "full_name": "Иван Исполнитель"},
                "old_due": "2027-01-16",
                "new_due": "2027-01-22",
                "reason": "Ждём выписку банка.",
                "requested_at": "2027-01-14T04:00:00Z",
            }
        ],
        "acquaintances": [],
    }
    await web.login(["DIRECTOR"])
    [row] = [
        i
        for i in (await web.client.get("/api/v1/queue")).json()["items"]
        if i["kind"] == "instruction_extension"
    ]
    assert row["title"] == "Решить перенос срока по ВХ-112/26"
    assert row["subtitle"].startswith("Иван Исполнитель · новый срок 22.01")
    # срок — действующий срок поручения (old_due), а не выдуманное «сегодня»
    assert row["due_label"] == "tomorrow"
    assert row["role_id"] == rid("DIRECTOR")

    # строку переноса видит только держатель резолюции (`eds.inbox: full`)
    await web.login(["SUPPLY"])
    kinds = {i["kind"] for i in (await web.client.get("/api/v1/queue")).json()["items"]}
    assert "instruction_extension" not in kinds


async def test_eds_down_leaves_the_rest_of_the_queue(web: Web, fb: FeedBackends) -> None:
    fb.eds_down = 503
    await web.login(["SUPPLY"])

    response = await web.client.get("/api/v1/queue")

    assert response.status_code == 200
    assert not [i for i in response.json()["items"] if i["kind"] == "instruction"]
    assert response.json()["sources"]["eds"] == "unavailable"

"""«Мои задачи»: работа ERP (D2-8, B-W15H9-1, B-UIA-2; SPEC-v3 §1.2 п. 3, §4.1).

Задания на расчёт и визы (`calc_task`), платёжки на подтверждение (`confirm_payment`), счета к
выставлению (`issue_invoice`), договор (`issue_contract`, `attach_scan`) и акт (`issue_act`): строка
— по праву роли из секции `queue` каталога, ведёт на экран, где действие делается; у совмещённой
роли дублей нет; бейджи меню и карточки — из тех же ответов ERP.
"""

from typing import Any
from urllib.parse import quote

import pytest

from tests.conftest import ContractChecker, Web
from tests.feeds_support import FeedBackends, Moments
from tests.rbac_oracle import access_of
from tests.roles import custom, rid

NUMBER = "ЗВ-2027-104"
ENCODED = "%D0%97%D0%92-2027-104"


@pytest.fixture
def fb(web: Web) -> FeedBackends:
    return FeedBackends(web.be.router, Moments(web.clock))


def task(
    deal_id: int = 104,
    *,
    state: str = "in_progress",
    visas: dict[str, str] | None = None,
    due: str = "2027-01-15",
    number: str = NUMBER,
    zones: tuple[str, ...] = ("goods", "services"),
) -> dict[str, Any]:
    """Строка ERP `GET /calc/tasks/?mine=1` (`list_tasks_page`): `zones` — зоны сотрудника
    (`my_zones`), которые ERP назвал по правилу «Мои»."""
    return {
        "deal": {
            "id": deal_id,
            "number": number,
            "title": "Приводы задвижек",
            "client_name": "ООО «Демо-Сервис»",
            "stage_code": "CALCULATING",
            "created_at": "2027-01-10T08:00:00Z",
            "manager_name": "Демо Менеджеров",
        },
        "letter_number": "ВХ-104/27",
        "due": due,
        "state": state,
        "lines": 3,
        "visas": visas or {"stock": "none", "supply": "waiting", "engineer": "done"},
        "assignees": [{"zone": "goods", "name": "Демо Широков"}],
        "my_zones": [{"zone": zone, "kind": "assigned"} for zone in zones],
    }


def receivable(inv_id: int, status: str, **over: Any) -> dict[str, Any]:
    """Строка доски ERP `GET /finance/receivables/` (`ReceivableRow`)."""
    base: dict[str, Any] = {
        "id": inv_id,
        "number": f"СЧ-2027/{inv_id}",
        "deal_id": 97,
        "deal_number": "ПР-2027-097",
        "deal_year": 2027,
        "client_name": "ООО «Север-Путь»",
        "currency": "UZS",
        "total_incl_vat": "28000000.00",
        "amount_paid": "0.00",
        "balance_due": "28000000.00",
        "issued_at": None if status == "draft" else "2027-01-05",
        "due_date": None if status == "draft" else "2027-01-25",
        "display_status": status,
        "days_overdue": None,
        "has_pending_proof": status == "proof_received",
        "proof_received_at": "2027-01-15T05:00:00Z" if status == "proof_received" else None,
    }
    return {**base, **over}


def project(
    deal_id: int,
    *,
    step: str = "CONTRACT",
    client_status: str = "contract_review",
    contract: dict[str, Any] | None = None,
    invoice: dict[str, Any] | None = None,
    act: dict[str, Any] | None = None,
    problems: list[str] | None = None,
    act_needs_delivery: bool = False,
) -> dict[str, Any]:
    """Строка ERP `GET /crm/projects/` (`ProjectRow`)."""
    return {
        "deal_id": deal_id,
        "number": f"ПР-2027-{deal_id:03d}",
        "title": "Насосные агрегаты",
        "company_name": "АО «Тест-Логистика»",
        "created_at": "2027-01-02T08:00:00Z",
        "step": step,
        "client_status": client_status,
        "total": {"amount": "56000000.00", "currency": "UZS"},
        "manager": None,
        "responsible": None,
        "due_date": None,
        "documents": {
            "quote": {"id": 1, "number": "КП-2027/001", "status": "accepted", "version": 1},
            "contract": contract,
            "invoice": invoice,
            "act": act,
        },
        "problems": problems or [],
        "act_blocker": None,
        "act_needs_delivery": act_needs_delivery,
    }


def contract(
    status: str,
    *,
    sent: bool = True,
    number: str = "ДОГ-2027/106",
    blocker: str | None = None,
    ours: bool = False,
    signing_state: str | None = None,
) -> dict[str, Any]:
    return {
        "id": 312,
        "number": number,
        "status": status,
        "sent_to_client": sent,
        "send_blocker_code": blocker,
        "signed_by_us": ours,
        "signing_state": signing_state,
    }


def morning(fb: FeedBackends) -> None:
    """Утро менеджера-универсала (план 2026-11-01 §6 п. 3): расчёт, платёжка, счёт, договор."""
    fb.state["calc_tasks"] = {"results": [task(state="not_started")]}
    fb.state["receivables"] = {
        "proofs": [receivable(145, "proof_received")],
        "to_issue": [
            receivable(143, "draft", deal_id=107, client_name="АО «Тест-Логистика»"),
            # строка не черновик (гонка доски) — выставлять нечего, строки нет
            receivable(144, "issued"),
        ],
    }
    fb.state["receivable_counts"] = {"to_issue": 1, "awaiting": 3, "proofs": 1, "overdue": 0}
    fb.state["projects"] = {
        "CONTRACT": [project(106, contract=contract("issued_at_operator", ours=True))],
        "PAYMENT": [],
    }


async def queue_of(web: Web, check: ContractChecker | None = None) -> list[dict[str, Any]]:
    response = await web.client.get("/api/v1/queue")
    assert response.status_code == 200, response.json()
    if check is not None:
        check(response, "/queue", "get")
    items: list[dict[str, Any]] = response.json()["items"]
    return items


async def test_manager_all_morning_has_costing_payment_invoice_and_contract_rows(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    morning(fb)
    await web.login(["MANAGER_ALL"])

    items = await queue_of(web, check)

    by_kind = {i["kind"]: i for i in items}
    calc = by_kind["calc_task"]
    assert calc["title"] == f"Начать расчёт по заявке {NUMBER}"
    assert calc["subtitle"] == "ООО «Демо-Сервис» · Приводы задвижек · по письму ВХ-104/27"
    assert calc["due_label"] == "today"
    assert calc["object"] == {
        "kind": "request",
        "number": NUMBER,
        "title": "Приводы задвижек",
        "path": f"/erp/calc/{ENCODED}",
        "step": "CALCULATION",
    }
    pay = by_kind["confirm_payment"]
    assert pay["title"] == "Подтвердить оплату по счёту СЧ-2027/145"
    assert "ООО «Север-Путь»" in pay["subtitle"]
    assert "ПР-2027-097" in pay["subtitle"]
    assert pay["object"]["path"] == "/eds/payments/145?panel=open&tab=payment"
    assert pay["due_label"] == "later"  # срока у подтверждения нет — без выдуманного «сегодня»
    assert [i["object"]["number"] for i in items if i["kind"] == "issue_invoice"] == ["СЧ-2027/143"]
    issue = by_kind["issue_invoice"]
    assert issue["title"] == "Выставить счёт СЧ-2027/143"
    assert issue["object"]["path"] == "/eds/payments/143?panel=open&tab=payment"
    scan = by_kind["attach_scan"]
    assert scan["title"] == "Внести скан, подписанный клиентом: договор ДОГ-2027/106 по ПР-2027-106"
    assert scan["object"]["kind"] == "contract"
    assert scan["object"]["path"] == ("/eds/projects/%D0%9F%D0%A0-2027-106")
    # одна строка — одно действие: у роли, совмещающей пять ролей SPEC, дублей нет
    ids = [i["id"] for i in items]
    assert len(ids) == len(set(ids))
    assert [i["kind"] for i in items].count("calc_task") == 1


@pytest.mark.parametrize(
    ("state", "visas", "role", "title"),
    [
        (
            "in_progress",
            {"stock": "none", "supply": "waiting", "engineer": "done"},
            "SUPPLY",
            "Завизировать строки расчёта по заявке",
        ),
        (
            "in_progress",
            {"stock": "none", "supply": "waiting", "engineer": "done"},
            "ENGINEER",
            "Рассчитать заявку",
        ),
        (
            "in_progress",
            {"stock": "done", "supply": "none", "engineer": "done"},
            "SUPPLY",
            "Отправить на утверждение расчёт по заявке",
        ),
        (
            "returned",
            {"stock": "done", "supply": "none", "engineer": "done"},
            "ENGINEER",
            "Доработать расчёт по заявке",
        ),
    ],
)
async def test_costing_row_says_what_the_executor_does_now(
    web: Web, fb: FeedBackends, state: str, visas: dict[str, str], role: str, title: str
) -> None:
    """Виза строки — держателю визы зоны (`erp.calc.goods` — склад и снабжение, `erp.calc.services`
    — гл. инженер); состояние расчёта и визы решает ERP."""
    zones = ("goods",) if role == "SUPPLY" else ("services",)
    fb.state["calc_tasks"] = {"results": [task(state=state, visas=visas, zones=zones)]}
    await web.login([role])

    items = [i for i in await queue_of(web) if i["kind"] == "calc_task"]

    assert [i["title"] for i in items] == [f"{title} {NUMBER}"]
    assert fb.query(fb.erp["calc_tasks"]) == {"mine": "1"}  # «мои» решает ERP по резолюции


async def test_request_waiting_for_resolution_is_not_a_start_action(
    web: Web, fb: FeedBackends
) -> None:
    """REQ-WAITING: заявка без задания (`waiting: true`) приходит в «мои» исполнителю,
    но это не действие: ни строки «Начать расчёт», ни прибавки к счётчику меню."""
    waiting = {
        **task(state="not_started"),
        "waiting": True,
        "visas": {"stock": "none", "supply": "none", "engineer": "none"},
    }
    fb.state["calc_tasks"] = {"results": [waiting]}
    await web.login(["MANAGER_ALL"])
    assert "calc_task" not in [i["kind"] for i in await queue_of(web)]


async def test_executor_without_zones_is_not_told_to_cost_while_zone_visas_wait(
    web: Web, fb: FeedBackends
) -> None:
    """Виза ждёт держателя зоны; исполнитель заявки без зон не получает «Рассчитать заявку»."""
    fb.state["calc_tasks"] = {"results": [task(state="in_progress", zones=())]}
    access = {
        k: v
        for k, v in access_of("MANAGER_ALL").items()
        if k not in ("erp.calc.goods", "erp.calc.services")
    }
    own = custom(71, "Исполнитель без зон", access)
    await web.login([own])
    assert "calc_task" not in [i["kind"] for i in await queue_of(web)]


@pytest.mark.parametrize("state", ["at_director", "approved", "rejected"])
async def test_costing_at_the_director_or_closed_is_not_the_executors_work(
    web: Web, fb: FeedBackends, state: str
) -> None:
    fb.state["calc_tasks"] = {"results": [task(state=state)]}
    await web.login(["SUPPLY"])
    assert "calc_task" not in [i["kind"] for i in await queue_of(web)]


async def test_client_rejected_quote_is_a_manager_row_with_the_reason(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    """D26G-3 (SPEC-v3 §3.3): клиент отклонил КП — менеджеру строка с причиной; она ведёт на расчёт,
    где «Новая версия КП» и «Отказ по заявке»."""
    rejected = task(state="rejected")
    rejected.update(rejected_by="client", reject_reason="Дорого, конкурент дал на 7% ниже")
    fb.state["calc_tasks"] = {"results": [rejected]}
    await web.login(["MANAGER_ALL"])

    [row] = [i for i in await queue_of(web, check) if i["kind"] == "calc_task"]

    assert row["title"] == f"Клиент отклонил КП по заявке {NUMBER}"
    assert row["subtitle"] == (
        "Причина: Дорого, конкурент дал на 7% ниже · ООО «Демо-Сервис» · Приводы задвижек"
        " · по письму ВХ-104/27"
    )
    assert row["object"]["path"] == f"/erp/calc/{ENCODED}"


@pytest.mark.parametrize("role", ["SUPPLY", "ENGINEER"])
async def test_client_rejection_is_not_a_row_for_calc_executors_without_clients(
    web: Web, fb: FeedBackends, role: str
) -> None:
    rejected = task(state="rejected")
    rejected.update(rejected_by="client", reject_reason=None)
    fb.state["calc_tasks"] = {"results": [rejected]}
    await web.login([role])
    assert "calc_task" not in [i["kind"] for i in await queue_of(web)]


async def test_director_rejection_is_not_a_row(web: Web, fb: FeedBackends) -> None:
    rejected = task(state="rejected")
    rejected.update(rejected_by="director", reject_reason="Не наш профиль")
    fb.state["calc_tasks"] = {"results": [rejected]}
    await web.login(["MANAGER_ALL"])
    assert "calc_task" not in [i["kind"] for i in await queue_of(web)]


async def test_overdue_costing_is_red(web: Web, fb: FeedBackends) -> None:
    fb.state["calc_tasks"] = {"results": [task(due="2027-01-10")]}
    await web.login(["SUPPLY"])
    items = [i for i in await queue_of(web) if i["kind"] == "calc_task"]
    assert items[0]["due_label"] == "overdue"


@pytest.mark.parametrize("role", ["DIRECTOR", "MANAGER"])
async def test_payments_go_only_to_holders_of_the_payments_section_in_full(
    web: Web, fb: FeedBackends, role: str
) -> None:
    """Подтверждает оплату и выставляет счёт держатель `eds.payments: full` (бухгалтер,
    менеджер-универсал); директор и менеджер только читают — строк нет, ERP не спрашивается."""
    morning(fb)
    await web.login([role])

    kinds = [i["kind"] for i in await queue_of(web)]

    assert "confirm_payment" not in kinds
    assert "issue_invoice" not in kinds
    assert fb.calls(fb.erp["receivables"]) == 0


async def test_accountant_gets_payment_rows_cards_and_badge_from_the_same_board(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    """U1: пустая очередь бухгалтера не пишет «Платёжек нет», когда они есть; число бейджа и
    карточек — из той же доски ERP, что строки."""
    morning(fb)
    fb.state["receivable_counts"] = {"to_issue": 2, "awaiting": 3, "proofs": 1, "overdue": 0}
    await web.login(["ACCOUNTANT"])

    kinds = [i["kind"] for i in await queue_of(web)]
    assert kinds.count("confirm_payment") == 1
    assert kinds.count("issue_invoice") == 1
    assert "calc_task" not in kinds  # расчёт бухгалтер только читает

    cards = await web.client.get("/api/v1/queue/cards")
    check(cards, "/queue/cards", "get")
    by_key = {c["key"]: c for c in cards.json()["cards"]}
    assert by_key["payments_to_confirm"]["count"] == 1
    assert by_key["payments_to_confirm"]["path"] == "/eds/payments?show=proofs"
    assert by_key["invoices_to_issue"]["count"] == 2
    assert by_key["invoices_to_issue"]["path"] == "/eds/payments?show=to_issue"

    counters = await web.client.get("/api/v1/menu-counters")
    check(counters, "/menu-counters", "get")
    badges = {(c["module"], c["section"]): c for c in counters.json()["items"]}
    # one tab, not the sum of two: the number and the view it opens
    assert badges[("eds", "payments")]["count"] == 1
    assert badges[("eds", "payments")]["view"] == "/eds/payments?show=proofs"
    assert badges[("eds", "payments")]["attention"] is True


async def test_menu_badge_of_requests_counts_my_open_requests_not_the_queue_rows(
    web: Web, fb: FeedBackends
) -> None:
    """The item opens «В работе · Мои»: its total, asked as the register asks it."""
    fb.state["calc_tasks"] = {"count": 4, "results": [task()]}
    await web.login(["SUPPLY"])

    counters = (await web.client.get("/api/v1/menu-counters")).json()["items"]

    badge = next(c for c in counters if (c["module"], c["section"]) == ("erp", "calc"))
    assert badge == {
        "module": "erp",
        "section": "calc",
        "count": 4,
        "attention": True,
        "view": "/erp/requests?mine=1",
    }


@pytest.mark.parametrize(("state", "titles"), [("visas", []), ("on_signature", 1), (None, 1)])
async def test_signing_for_the_company_is_not_a_task_while_the_visas_wait(
    web: Web, fb: FeedBackends, state: str | None, titles: list[str] | int
) -> None:
    """SIGN-DEPUTY-4: ERP refuses it then, so the card has only the reason."""
    waiting = contract(
        "project", sent=False, blocker="CONTRACT_NEEDS_OUR_SIGNATURE", signing_state=state
    )
    fb.state["projects"] = {"CONTRACT": [project(104, contract=waiting)], "PAYMENT": []}
    await web.login(["ACCOUNTANT"])

    found = [i["title"] for i in await queue_of(web) if i["kind"] == "issue_contract"]

    wanted = "Подписать от компании договор ДОГ-2027/106 по ПР-2027-104"
    assert found == ([wanted] if titles else [])


@pytest.mark.parametrize(
    ("row", "kind", "title"),
    [
        (
            project(104, problems=["no_contract"]),
            "issue_contract",
            "Сформировать проект договора по ПР-2027-104",
        ),
        (
            project(104, contract=contract("project", sent=False)),
            "issue_contract",
            "Отправить клиенту проект договора ДОГ-2027/106 по ПР-2027-104",
        ),
        (
            # Х-1: без собранных виз «Отправить клиенту» не говорим — слово по факту блокировки ERP
            project(104, contract=contract("project", sent=False, blocker="visas_not_requested")),
            "issue_contract",
            "Отправить на визы договор ДОГ-2027/106 по ПР-2027-104",
        ),
        (
            project(104, contract=contract("project", sent=False, blocker="visas_pending")),
            "issue_contract",
            "Ждёт виз договор ДОГ-2027/106 по ПР-2027-104",
        ),
        (
            # ДОК-10: у договора по шаблону шаг — по факту «нет нашей подписи», а не «отправить»
            project(
                104,
                contract=contract("project", sent=False, blocker="CONTRACT_NEEDS_OUR_SIGNATURE"),
            ),
            "issue_contract",
            "Подписать от компании договор ДОГ-2027/106 по ПР-2027-104",
        ),
        (
            project(
                104,
                client_status="contract_signing",
                contract=contract("client_agreed", ours=True),
            ),
            "attach_scan",
            "Внести скан, подписанный клиентом: договор ДОГ-2027/106 по ПР-2027-104",
        ),
        (
            project(104, contract=contract("rejected"), problems=["contract_rejected"]),
            "issue_contract",
            "Доработать договор ДОГ-2027/106 по ПР-2027-104",
        ),
    ],
)
async def test_contract_step_waiting_for_the_company_is_a_row(
    web: Web, fb: FeedBackends, row: dict[str, Any], kind: str, title: str
) -> None:
    fb.state["projects"] = {"CONTRACT": [row], "PAYMENT": []}
    await web.login(["ACCOUNTANT"])

    items = [i for i in await queue_of(web) if i["kind"] == kind]

    assert [i["title"] for i in items] == [title]
    assert "panel=open" not in items[0]["object"]["path"]
    assert items[0]["object"]["path"].startswith("/eds/projects/")


@pytest.mark.parametrize("status", ["client_agreed", "issued_at_operator"])
@pytest.mark.parametrize(
    ("signing_state", "title"),
    [
        (None, "Отправить на визы договор ДОГ-2027/106 по ПР-2027-104"),
        ("visas", None),
        ("on_signature", None),
    ],
)
async def test_contract_agreed_by_the_client_before_our_signature_is_not_a_mark_signed_row(
    web: Web, fb: FeedBackends, status: str, signing_state: str | None, title: str | None
) -> None:
    """КОНТРАКТ-РОЛИ: нашей подписи нет — не «Отметить подписанным», а «Отправить на визы»."""
    row = project(
        104,
        client_status="contract_signing",
        contract=contract(status, ours=False, signing_state=signing_state),
    )
    fb.state["projects"] = {"CONTRACT": [row], "PAYMENT": []}
    await web.login(["ACCOUNTANT"])

    items = [i for i in await queue_of(web) if i["kind"] in {"attach_scan", "issue_contract"}]

    assert [i["title"] for i in items] == ([title] if title else [])
    assert "attach_scan" not in {i["kind"] for i in items}


@pytest.mark.parametrize(
    ("status", "turn", "title"),
    [
        (
            "project",
            "answer_remarks",
            "Ответить на замечания клиента по договору ДОГ-2027/106 по ПР-2027-104",
        ),
        (
            "client_agreed",
            "new_edition",
            "Подготовить новую редакцию договора ДОГ-2027/106 по ПР-2027-104",
        ),
    ],
)
async def test_contract_that_waits_for_our_answer_is_a_row_with_its_own_words(
    web: Web, fb: FeedBackends, status: str, turn: str, title: str
) -> None:
    """SIGN-ORDER-2: the client has had their say: the task names our step, not visas or a scan."""
    ref = contract(status, sent=True, ours=False) | {"our_turn": turn, "our_turn_mine": True}
    fb.state["projects"] = {"CONTRACT": [project(104, contract=ref)], "PAYMENT": []}
    await web.login(["ACCOUNTANT"])

    items = [i for i in await queue_of(web) if i["kind"] in {"attach_scan", "issue_contract"}]

    assert [i["title"] for i in items] == [title]


@pytest.mark.parametrize(("role", "mine"), [("DIRECTOR", True), ("ACCOUNTANT", False)])
async def test_the_answer_to_the_client_is_a_row_of_those_erp_names(
    web: Web, fb: FeedBackends, role: str, mine: bool
) -> None:
    """The people the project header names: a director who may decide gets it, another does not."""
    ref = contract("project") | {"our_turn": "answer_remarks", "our_turn_mine": mine}
    fb.state["projects"] = {"CONTRACT": [project(104, contract=ref)], "PAYMENT": []}
    await web.login([role])

    titles = [i["title"] for i in await queue_of(web) if "ДОГ-2027/106" in i["title"]]

    expected = ["Ответить на замечания клиента по договору ДОГ-2027/106 по ПР-2027-104"]
    assert titles == (expected if mine else [])


@pytest.mark.parametrize("turn", ["answer_remarks", "new_edition", "terms"])
async def test_while_the_move_is_ours_the_signature_is_not_a_row(
    web: Web, fb: FeedBackends, turn: str
) -> None:
    """The route stays open in EDS (visas kept), but its row would ask to sign what is disputed."""
    ref = (
        contract("project", sent=False, blocker="CONTRACT_DEVIATION_PENDING")
        if turn == "terms"
        else contract("project") | {"our_turn": turn, "our_turn_mine": True}
    )
    fb.state["projects"] = {"CONTRACT": [project(104, contract=ref)], "PAYMENT": []}
    route = {
        "id": "80000000-0000-4000-8000-000000000081",
        "template": "signing",
        "title": "Договор ДОГ-2027/106",
        "object": {
            "kind": "signing",
            "signing_kind": "contract",
            "signing_number": "ДОГ-2027/106",
        },
        "status": "open",
        "round": 1,
        "current_step": {
            "index": 1,
            "label": "Виза бухгалтера",
            "status": "current",
            "assignee": {"crm_user_id": None, "permission": "approvals.visa_finance"},
        },
        "acting_for": None,
        "created_at": "2027-01-14T04:00:00Z",
    }
    fb.state["signing"] = {"items": [route], "next_cursor": None}
    await web.login(["ACCOUNTANT"])

    about = [i["title"] for i in await queue_of(web) if "ДОГ-2027/106" in i["title"]]

    assert len(about) == (0 if turn == "terms" else 1)
    assert not any(title.startswith("Завизировать") for title in about)


async def test_contract_waiting_for_a_deviation_decision_is_not_the_senders_row(
    web: Web, fb: FeedBackends
) -> None:
    """ДОК-10: отступление ждёт решения «Право» — отправлять нечего, строки отправителю нет."""
    row = project(
        104, contract=contract("project", sent=False, blocker="CONTRACT_DEVIATION_PENDING")
    )
    fb.state["projects"] = {"CONTRACT": [row], "PAYMENT": []}
    await web.login(["ACCOUNTANT"])

    kinds = {i["kind"] for i in await queue_of(web)}

    assert "issue_contract" not in kinds


async def test_contract_at_the_client_or_signed_is_not_a_row(web: Web, fb: FeedBackends) -> None:
    fb.state["projects"] = {
        "CONTRACT": [project(104, contract=contract("project", sent=True))],
        "PAYMENT": [
            project(
                105, step="PAYMENT", client_status="awaiting_payment", contract=contract("signed")
            )
        ],
    }
    await web.login(["ACCOUNTANT"])
    kinds = {i["kind"] for i in await queue_of(web)}
    assert not kinds & {"issue_contract", "attach_scan", "issue_act"}


async def test_act_is_issued_after_payment_and_reissued_after_a_return(
    web: Web, fb: FeedBackends
) -> None:
    paid = {"id": 9, "number": "СЧ-2027/150", "status": "paid", "count": 1}
    fb.state["projects"] = {
        "CONTRACT": [],
        "PAYMENT": [
            project(
                97,
                step="PAYMENT",
                client_status="fulfilling",
                contract=contract("signed"),
                invoice=paid,
            ),
            project(
                101,
                step="PAYMENT",
                client_status="fulfilling",
                contract=contract("signed"),
                invoice=paid,
                act_needs_delivery=True,
            ),  # оплачен, но товар не доставлен — акт после доставки (СЦ-9)
            project(
                98,
                step="PAYMENT",
                client_status="awaiting_payment",
                contract=contract("signed"),
                invoice={**paid, "status": "issued"},
            ),  # не оплачен — акт рано
            project(
                100,
                step="PAYMENT",
                client_status="awaiting_payment",
                contract=contract("signed"),
                invoice=paid,
            ),  # последний счёт оплачен, но другой ещё ждёт денег — акт рано
            project(
                99,
                step="PAYMENT",
                client_status="fulfilling",
                contract=contract("signed"),
                invoice=paid,
                act={"id": 3, "number": "АКТ-2027/003", "status": "returned"},
                problems=["act_returned"],
            ),
            project(
                102,
                step="PAYMENT",
                client_status="fulfilling",
                contract=contract("signed"),
                invoice=paid,
                act={
                    "id": 4,
                    "number": "АКТ-2027/004",
                    "status": "issued",
                    "sent_to_client": False,
                },
            ),  # выпущен, но не отправлен — отправить
            project(
                103,
                step="PAYMENT",
                client_status="awaiting_acceptance",
                contract=contract("signed"),
                invoice=paid,
                act={"id": 5, "number": "АКТ-2027/005", "status": "issued", "sent_to_client": True},
            ),
        ],
    }
    await web.login(["ACCOUNTANT"])

    acts = [i for i in await queue_of(web) if i["kind"] == "issue_act"]

    assert [i["title"] for i in acts] == [
        "Выпустить акт по ПР-2027-097",
        "Выпустить заново акт АКТ-2027/003 по ПР-2027-099",
        "Отправить клиенту акт АКТ-2027/004 по ПР-2027-102",
    ]
    assert all(
        i["object"]["path"].startswith("/eds/projects/") and "panel=open" not in i["object"]["path"]
        for i in acts
    )


async def test_erp_down_leaves_the_rest_and_hides_erp_badges(web: Web, fb: FeedBackends) -> None:
    morning(fb)
    fb.erp_down = 503
    await web.login(["ACCOUNTANT"])

    response = await web.client.get("/api/v1/queue")
    assert response.status_code == 200
    assert response.json()["sources"]["erp"] == "unavailable"
    kinds = {i["kind"] for i in response.json()["items"]}
    assert not kinds & {"confirm_payment", "issue_invoice", "issue_contract", "attach_scan"}
    counters = (await web.client.get("/api/v1/menu-counters")).json()["items"]
    assert ("eds", "payments") not in {(c["module"], c["section"]) for c in counters}


# --- директор: только решения (решение архитектора 2026-11-02, PR #357) ------------------------

EXECUTION = {"calc_task", "confirm_payment", "issue_invoice", "issue_contract", "attach_scan"}


def everything(fb: FeedBackends) -> None:
    """Работа ERP всех видов, в том числе задание, где сотрудник — исполнитель."""
    morning(fb)
    fb.state["projects"]["CONTRACT"].append(project(104, problems=["no_contract"]))


async def test_system_director_gets_no_execution_rows_and_erp_is_not_asked(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    """У директора разделы расчёта и проектов полные, но в очереди — только решения: исполнение он
    контролирует через разделы. ERP за расчётами, счетами и проектами не спрашивается."""
    everything(fb)
    fb.state["calc_tasks"] = {"results": [task(zones=())]}  # зон директору ERP не назвал
    await web.login(["DIRECTOR"])

    items = await queue_of(web, check)

    assert not {i["kind"] for i in items} & (EXECUTION | {"issue_act"})
    assert (
        fb.calls(fb.erp["calc_tasks"]) == 1
    )  # чьё задание, решает ERP (RESP-CALC-HOME); без его зон строки нет
    # only the contract step: whether a client's remarks await the director's answer (SIGN-ORDER-2)
    assert fb.calls(fb.erp["projects"]) == 1
    assert fb.calls(fb.erp["receivables"]) == 0
    counters = (await web.client.get("/api/v1/menu-counters")).json()["items"]
    sections = {(c["module"], c["section"]) for c in counters}
    assert ("eds", "payments") not in sections


async def test_director_with_a_second_role_gets_execution_by_that_role(
    web: Web, fb: FeedBackends
) -> None:
    """Директор и менеджер-универсал в одном лице: строки исполнения — по второй роли, её id."""
    everything(fb)
    await web.login(["DIRECTOR", "MANAGER_ALL"])

    items = await queue_of(web)

    rows = [i for i in items if i["kind"] in EXECUTION]
    assert {i["kind"] for i in rows} == EXECUTION
    assert {i["role_id"] for i in rows} == {rid("MANAGER_ALL")}


async def test_a_created_role_with_the_director_approval_sections_gets_only_decisions(
    web: Web, fb: FeedBackends, check: ContractChecker
) -> None:
    """ЕВ-5а: «только решения» — признак набора прав (одобрение КП и служебок), а не названия роли:
    созданная роль с разделами директора получает ту же очередь, ERP за исполнением не спрошен."""
    everything(fb)
    fb.state["calc_tasks"] = {"results": [task(zones=())]}
    own = custom(70, "Своя роль с разделами директора", access_of("DIRECTOR"))
    await web.login([own])

    items = await queue_of(web, check)

    assert not {i["kind"] for i in items} & (EXECUTION | {"issue_act"})
    assert (
        fb.calls(fb.erp["calc_tasks"]) == 1
    )  # чьё задание, решает ERP (RESP-CALC-HOME); без его зон строки нет
    # only the contract step: whether a client's remarks await the director's answer (SIGN-ORDER-2)
    assert fb.calls(fb.erp["projects"]) == 1
    assert fb.calls(fb.erp["receivables"]) == 0


async def test_a_role_without_one_of_the_approval_sections_keeps_execution_rows(
    web: Web, fb: FeedBackends
) -> None:
    """Без одного из двух разделов одобрения роль — исполнитель: строки по каталогу."""
    everything(fb)
    for missing in ("eds.drafts", "eds.memo.approve"):
        access = {k: v for k, v in access_of("DIRECTOR").items() if k != missing}
        await web.login([custom(71, f"Без {missing}", access)])

        kinds = {i["kind"] for i in await queue_of(web)}

        assert {"issue_contract", "attach_scan"} <= kinds, missing


async def test_a_created_role_with_approval_sections_and_a_second_role_executes_by_the_second(
    web: Web, fb: FeedBackends
) -> None:
    """Заместитель по зоне (своя роль с одобрением) и менеджер-универсал в одном лице: исполнение —
    по второй роли, как у директора с двумя ролями."""
    everything(fb)
    own = custom(72, "Заместитель", access_of("DIRECTOR"))
    await web.login([own, "MANAGER_ALL"])

    rows = [i for i in await queue_of(web) if i["kind"] in EXECUTION]

    assert {i["kind"] for i in rows} == EXECUTION
    assert {i["role_id"] for i in rows} == {rid("MANAGER_ALL")}


# --- RESP-CALC-HOME: «Главная» берёт зоны сотрудника у ERP, а не по роли шаблона ---


def with_zones(*zones: tuple[str, str], **over: Any) -> dict[str, Any]:
    return {
        **task(state="not_started", **over),
        "my_zones": [{"zone": z, "kind": k} for z, k in zones],
    }


async def calc_items(web: Web) -> list[dict[str, Any]]:
    return [i for i in await queue_of(web) if i["kind"] == "calc_task"]


async def test_director_holding_the_zone_rights_gets_the_costing_with_the_free_zone_reason(
    web: Web, fb: FeedBackends
) -> None:
    fb.state["calc_tasks"] = {"results": [with_zones(("goods", "free"), ("services", "free"))]}
    await web.login(["DIRECTOR"])

    [item] = await calc_items(web)

    assert item["title"] == f"Начать расчёт по заявке {NUMBER}"
    assert item["reason"] == "зона свободна — право у вас"


async def test_director_without_zones_in_the_erp_row_gets_no_costing(
    web: Web, fb: FeedBackends
) -> None:
    fb.state["calc_tasks"] = {"results": [with_zones()]}
    await web.login(["DIRECTOR"])
    assert await calc_items(web) == []


@pytest.mark.parametrize(
    ("kind", "reason"),
    [("assigned", "расчёт поручен вам"), ("free", "зона свободна — право у вас")],
)
async def test_reason_tells_assigned_from_free_zone(
    web: Web, fb: FeedBackends, kind: str, reason: str
) -> None:
    fb.state["calc_tasks"] = {"results": [with_zones(("services", kind))]}
    await web.login(["ENGINEER"])
    [item] = await calc_items(web)
    assert item["reason"] == reason


async def test_visa_row_follows_the_erp_zones_not_the_role_sections(
    web: Web, fb: FeedBackends
) -> None:
    """Инженер по шаблону держит услуги, но ERP не назвал ему зон: визу товаров он не получает."""
    raw = {
        **with_zones(),
        "state": "in_progress",
        "visas": {"stock": "waiting", "supply": "none", "engineer": "none"},
    }
    fb.state["calc_tasks"] = {"results": [raw]}
    await web.login(["ENGINEER"])
    assert [i["title"] for i in await calc_items(web)] == []


@pytest.mark.parametrize("own_route", [True, False])
async def test_a_person_with_a_visa_row_gets_no_second_row_about_the_same_contract(
    web: Web, fb: FeedBackends, own_route: bool
) -> None:
    """SIGN-NEXT-2: «Ждёт виз» beside «Завизировать» for the same contract is one matter twice."""
    fb.state["projects"] = {
        "CONTRACT": [
            project(104, contract=contract("project", sent=False, blocker="visas_pending"))
        ],
        "PAYMENT": [],
    }
    route = {
        "id": "80000000-0000-4000-8000-000000000081",
        "template": "signing",
        "title": "Договор ДОГ-2027/106",
        "object": {
            "kind": "signing",
            "signing_kind": "contract",
            "signing_number": "ДОГ-2027/106",
        },
        "status": "open",
        "round": 1,
        "current_step": {
            "index": 1,
            "label": "Виза бухгалтера",
            "status": "current",
            "assignee": {"crm_user_id": None, "permission": "approvals.visa_finance"},
        },
        "acting_for": None,
        "created_at": "2027-01-14T04:00:00Z",
    }
    fb.state["signing"] = {"items": [route] if own_route else [], "next_cursor": None}
    await web.login(["ACCOUNTANT"])

    items = await queue_of(web)

    about = [i["title"] for i in items if "ДОГ-2027/106" in i["title"]]
    assert about == (
        ["Завизировать договор ДОГ-2027/106"]
        if own_route
        else ["Ждёт виз договор ДОГ-2027/106 по ПР-2027-104"]
    )


@pytest.mark.parametrize("decided", [True, False])
async def test_having_put_a_visa_one_gets_no_awaits_visas_row(
    web: Web, fb: FeedBackends, decided: bool
) -> None:
    """SIGN-DEPUTY-1: a row of work comes only to who can act; the own visa is already in."""
    fb.state["projects"] = {
        "CONTRACT": [
            project(104, contract=contract("project", sent=False, blocker="visas_pending"))
        ],
        "PAYMENT": [],
    }
    route = {
        "id": "80000000-0000-4000-8000-000000000081",
        "template": "signing",
        "object": {
            "kind": "signing",
            "signing_kind": "contract",
            "signing_number": "ДОГ-2027/106",
        },
    }
    fb.state["signing_decided"] = {"items": [route] if decided else [], "next_cursor": None}
    await web.login(["ACCOUNTANT"])

    items = await queue_of(web)

    about = [i["title"] for i in items if "ДОГ-2027/106" in i["title"]]
    assert about == ([] if decided else ["Ждёт виз договор ДОГ-2027/106 по ПР-2027-104"])


async def test_an_open_claim_is_a_row_of_whoever_erp_names_even_on_a_completed_project(
    web: Web, fb: FeedBackends
) -> None:
    """CLAIM-LATE-1: BFF спрашивает проекты с открытой претензией (`open_claim=true`; чьи они,
    решает ERP) и называет следующий шаг на языке запроса."""
    fb.state["projects"] = {
        "open_claim": [project(111, step="DONE", client_status="done")],
    }
    await web.login(["MANAGER"])

    rows_ = [i for i in await queue_of(web) if i["kind"] == "problem_project"]

    assert [(i["title"], i["action_label"], i["object"]["path"]) for i in rows_] == [
        (
            "Разобрать претензию по ПР-2027-111",
            "Разобрать",
            "/eds/projects/" + quote("ПР-2027-111"),
        )
    ]
    assert rows_[0]["reason"] == "по поставке открыта претензия клиента"
    asked = [dict(call.request.url.params).get("open_claim") for call in fb.erp["projects"].calls]
    assert "true" in asked
    for language, label in (("uz", "Körib çiqiş"), ("en", "Handle")):
        response = await web.client.get("/api/v1/queue", headers={"Accept-Language": language})
        items = response.json()["items"]
        assert [i["action_label"] for i in items if i["kind"] == "problem_project"] == [label]


@pytest.mark.parametrize("role", ["SUPPLY", "ENGINEER", "MANAGER"])
async def test_the_claim_row_reaches_a_closer_who_only_reads_projects(
    web: Web, fb: FeedBackends, role: str
) -> None:
    """CLAIM-LATE-2: чья строка, решает ERP (право закрыть претензию); разделу проектов хватает
    чтения — с ним же карточка принимает «Претензия закрыта»."""
    fb.state["projects"] = {"open_claim": [project(111, step="DONE", client_status="done")]}
    await web.login([role])

    assert [i["kind"] for i in await queue_of(web) if i["kind"] == "problem_project"] == [
        "problem_project"
    ]


async def test_a_director_who_leads_the_deal_gets_no_claim_row(web: Web, fb: FeedBackends) -> None:
    """У директора в «Задачах» только решения, в том числе по своей сделке: о претензии ему говорит
    колокольчик (`sales/tests/test_claim_after_completion.py`), ERP о претензиях не спрошен."""
    fb.state["projects"] = {"open_claim": [project(111, step="DONE", client_status="done")]}
    await web.login(["DIRECTOR"])

    assert not [i for i in await queue_of(web) if i["kind"] == "problem_project"]
    asked = [call.request.url.params for call in fb.erp["projects"].calls]
    assert [dict(p).get("step") for p in asked] == ["CONTRACT"]


async def test_free_zone_row_offers_take_only_where_erp_and_the_section_allow(
    web: Web, fb: FeedBackends
) -> None:
    """ZONE-EXEC-1: «Взять расчёт» в строке — зоны с `can_take` от ERP и с разделом зоны."""
    row = with_zones(("goods", "free"), ("services", "free"))
    row["my_zones"] = [{**zone, "can_take": True} for zone in row["my_zones"]]
    fb.state["calc_tasks"] = {"results": [row]}
    await web.login(["ENGINEER"])
    [item] = await calc_items(web)
    assert item["take_zones"] == ["services"]


async def test_assigned_or_signed_zone_offers_no_take(web: Web, fb: FeedBackends) -> None:
    row = with_zones(("services", "assigned"), ("goods", "free"))
    row["my_zones"] = [{**zone, "can_take": False} for zone in row["my_zones"]]
    fb.state["calc_tasks"] = {"results": [row]}
    await web.login(["DIRECTOR"])
    [item] = await calc_items(web)
    assert item["take_zones"] == []


async def test_the_free_zone_reason_says_where_to_take_when_the_row_has_no_button(
    web: Web, fb: FeedBackends
) -> None:
    """ZONE-EXEC-2: «решающий» берёт зону в расчёте, а не из «Задач» — строка не обещает кнопку."""
    row = with_zones(("services", "free"))
    row["my_zones"] = [{**zone, "can_take": True} for zone in row["my_zones"]]
    fb.state["calc_tasks"] = {"results": [row]}
    await web.login(["DIRECTOR"])

    [item] = await calc_items(web)

    assert item["take_zones"] == []
    assert item["reason"] == "зона свободна — взять расчёт можно в самом расчёте"

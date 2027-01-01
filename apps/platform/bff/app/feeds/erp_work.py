"""Работа ERP в «Моих задачах» (D2-8, SPEC-v3 §1.2 п. 3, §4.1): расчёт, счета и платёжки, договор и
акт проекта.

BFF не решает, чья это работа и что ждёт: задания на расчёт «мои» и зоны сотрудника в них
(`my_zones`: исполнитель зоны или держатель права свободной нужной зоны), состояние расчёта и виз —
ERP `GET /calc/tasks/?mine=1`; счета с платёжкой клиента и черновики к выставлению — доска ERP
`GET /finance/receivables/?tab=proofs|to_issue`; шаг договора и акта — проекты ERP
`GET /crm/projects/?step=CONTRACT|PAYMENT`. Вид строки попадает к сотруднику по секции `queue`
каталога (`calc_task` — `erp.calc`, `confirm_payment` и `issue_invoice` — `eds.payments`,
`issue_contract`, `attach_scan` и `issue_act` — `eds.projects`, все — полный). Одна строка — одно
действие над одним объектом: у роли, которая совмещает несколько видов, дублей нет. Каждая строка
ведёт на экран, где это действие делается. Системному директору исполнения нет — только решения
(`feeds/work_roles.py`, решение архитектора 2026-11-02), кроме задания расчёта: его он получает,
если ERP назвал ему зону (держит право зоны по роли, DECISIONS 2026-12-17).
"""

from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal

from pydantic import ValidationError

from app.eds_payments import project_number as invoice_project_number
from app.eds_projects import project_number
from app.feeds.lang import tr
from app.feeds.models import QueueItem, QueueItemKind
from app.feeds.numbers import (
    calc_ref,
    deal_number,
    deal_title,
    invoice_ref,
    project_doc_ref,
)
from app.feeds.snapshot import Snapshot, wants_signing
from app.feeds.text import ago, due_label, join, money, parse_deadline, parse_dt, short
from app.feeds.work_roles import executor_access, executor_roles, wants_work
from app.rbac import View, allows
from app.schemas_eds_projects import RawRow

RoleOf = Callable[[QueueItemKind], str]
Work = tuple[QueueItem, datetime | None]

# Группы виз расчёта по зоне строки: товары — склад и снабжение, услуги — гл. инженер (D2-1).
_ZONES = {"goods": ("stock", "supply"), "services": ("engineer",)}


def _my_groups(task: dict[str, Any]) -> set[str]:
    """Группы виз, которые ведёт сам сотрудник: ERP отдаёт зоны строки (`my_zones`: он исполнитель
    или держатель права свободной нужной зоны) — «Мои» и «Главная» отбирают по одному правилу."""
    zones = task.get("my_zones")
    names = (
        {z.get("zone") for z in zones if isinstance(z, dict)} if isinstance(zones, list) else set()
    )
    return {group for zone, groups in _ZONES.items() if zone in names for group in groups}


def _zone_reason(task: dict[str, Any], take_zones: list[Literal["goods", "services"]]) -> str:
    """«Почему это у вас»: зона поручена или свободна, а право у сотрудника. Свободную зону, которую
    взять можно, а кнопки в строке нет («решающий»), берут в самом расчёте — строка говорит где."""
    zones = task.get("my_zones")
    kinds = (
        {z.get("kind") for z in zones if isinstance(z, dict)} if isinstance(zones, list) else set()
    )
    if "assigned" in kinds:
        return tr(
            "расчёт поручен вам", "hisob-kitob sizga topşirilgan", "the costing is assigned to you"
        )
    if "free" in kinds:
        takeable = any(isinstance(z, dict) and z.get("can_take") is True for z in zones or [])
        if takeable and not take_zones:
            return tr(
                "зона свободна — взять расчёт можно в самом расчёте",
                "zona boş — hisob-kitobni uning özida olş mumkin",
                "the zone is free — take it in the costing itself",
            )
        return tr(
            "зона свободна — право у вас",
            "zona boş — huquq sizda",
            "the zone is free — you hold the right",
        )
    return tr("заявка у вас", "ariza sizda", "the request is yours")


def _take_zones(task: dict[str, Any], view: View) -> list[Literal["goods", "services"]]:
    """Зоны «Взять расчёт»: что взять можно, говорит ERP (`can_take`); раздел зоны — Платформа."""
    zones = task.get("my_zones")
    free = {
        z.get("zone")
        for z in (zones if isinstance(zones, list) else [])
        if isinstance(z, dict) and z.get("can_take") is True
    }
    access = executor_access(view)
    out: list[Literal["goods", "services"]] = []
    if "goods" in free and allows(access, "erp.calc.goods", "full"):
        out.append("goods")
    if "services" in free and allows(access, "erp.calc.services", "full"):
        out.append("services")
    return out


def _calc_action(task: dict[str, Any], mine: set[str]) -> str | None:
    """Что сделать с расчётом сейчас (состояние и визы — ERP); `None` — ход не за исполнителем
    (расчёт у директора, одобрен или отклонён)."""
    if task.get("waiting") is True:
        return (
            None  # заявка без задания: ход у резолюции или CRM, а не «начать расчёт» (REQ-WAITING)
        )
    state = task.get("state")
    if state == "not_started":
        return tr(
            "Начать расчёт по заявке",
            "Ariza böyiça hisob-kitobni boşlaş",
            "Start the costing for request",
        )
    if state == "returned":
        return tr(
            "Доработать расчёт по заявке",
            "Ariza böyiça hisob-kitobni qayta işlaş",
            "Rework the costing for request",
        )
    if state != "in_progress":
        return None
    raw_visas = task.get("visas")
    visas: dict[str, Any] = raw_visas if isinstance(raw_visas, dict) else {}
    if any(visas.get(group) == "waiting" for group in mine):
        return tr(
            "Завизировать строки расчёта по заявке",
            "Ariza böyiça hisob-kitob qatorlarini vizalaş",
            "Visa the costing lines for request",
        )
    states = [visas.get(group) for group in ("stock", "supply", "engineer")]
    if "done" in states and all(s in ("none", "done") for s in states):
        return tr(
            "Отправить на утверждение расчёт по заявке",
            "Ariza böyiça hisob-kitobni tasdiqlaşga yuboriş",
            "Send the costing for approval for request",
        )
    if not mine and "waiting" in states:
        return None  # без зон: визы ждут держателей зон, «Рассчитать» — не его ход (REQ-WAITING)
    return tr("Рассчитать заявку", "Arizani hisoblaş", "Cost request")


def _client_rejected(task: dict[str, Any]) -> bool:
    return task.get("state") == "rejected" and task.get("rejected_by") == "client"


def calc_rows(snap: Snapshot, now: datetime, view: View, role_of: RoleOf) -> list[Work]:
    """Мои задания на расчёт: исполнителю по резолюции; «Завизировать» — если ждут визы строки зоны,
    которую даёт роль. Строка открывает расчёт заявки."""
    if not wants_work(view, "calc_task") or not snap.calc_tasks:
        return []
    # «Решающий» (директор) исполнения не ведёт, пока ERP не назвал его зону
    # (строка без `my_zones` ему не приходит)
    decider = not executor_roles(view)
    # Решение после отказа клиента («Новая версия КП» или «Отказ по заявке», D26G-3) — менеджеру
    # заявки: роли с клиентами на полном доступе, а не снабженцу и гл. инженеру.
    decides = allows(executor_access(view), "crm.clients", "full")
    role_id = role_of("calc_task")
    out: list[Work] = []
    for task in snap.calc_tasks:
        deal = task.get("deal")
        if not isinstance(deal, dict) or not isinstance(deal.get("id"), int):
            continue
        mine = _my_groups(task)
        if decider and not task.get("my_zones"):
            continue
        rejected = _client_rejected(task)
        if rejected and not decides:
            continue
        action = (
            tr(
                "Клиент отклонил КП по заявке",
                "Mijoz ariza böyiça TTni rad etdi",
                "The client declined the quote for request",
            )
            if rejected
            else _calc_action(task, mine)
        )
        if action is None:
            continue
        number = deal_number(deal)
        title = deal_title(deal)
        due_at = parse_deadline(task.get("due"))
        letter = task.get("letter_number")
        reason = short(task.get("reject_reason"), 140) if rejected else None
        take_zones = [] if rejected else _take_zones(task, view)
        item = QueueItem(
            id=f"calc:{deal['id']}",
            role_id=role_id,
            kind="calc_task",
            title=f"{action} {number}",
            subtitle=join(
                (
                    tr(f"Причина: {reason}", f"Sabab: {reason}", f"Reason: {reason}")
                    if reason
                    else tr("Причина не указана", "Sabab körsatilmagan", "No reason given")
                )
                if rejected
                else None,
                str(deal.get("client_name") or "") or None,
                short(deal.get("title"), 70) or None,
                tr(f"по письму {letter}", f"{letter} xati böyiça", f"on letter {letter}")
                if isinstance(letter, str) and letter
                else None,
            ),
            due_label=due_label(due_at, now),
            due_at=due_at,
            object=calc_ref(number, title, is_test=bool(deal.get("is_test"))),
            reason=None if rejected else _zone_reason(task, take_zones),
            take_zones=take_zones,
        )
        out.append((item, None))
    return out


def _invoice(raw: dict[str, Any]) -> tuple[int, str, str, str | None] | None:
    """(id, номер, ПР, клиент) строки доски ERP или `None` — строка битая."""
    invoice_id, number = raw.get("id"), raw.get("number")
    deal_id, deal_number = raw.get("deal_id"), raw.get("deal_number")
    if not isinstance(invoice_id, int) or not isinstance(number, str) or not number:
        return None
    if not isinstance(deal_id, int):
        return None
    client = str(raw.get("client_name") or "") or None
    project = invoice_project_number(deal_id, deal_number if isinstance(deal_number, str) else "")
    return invoice_id, number, project, client


def invoice_rows(snap: Snapshot, now: datetime, view: View, role_of: RoleOf) -> list[Work]:
    """Платёжки клиентов на подтверждение и счета-черновики к выставлению: строка открывает счёт в
    «Счетах и оплатах» с окном «Оплата». Срока у этой работы нет — бейдж «без срока»."""
    out: list[Work] = []
    if wants_work(view, "confirm_payment"):
        role_id = role_of("confirm_payment")
        for raw in snap.invoices_with_proofs:
            parsed = _invoice(raw)
            if parsed is None or raw.get("has_pending_proof") is not True:
                continue
            invoice_id, number, project, client = parsed
            received = parse_dt(raw.get("proof_received_at"))
            item = QueueItem(
                id=f"invoice:{invoice_id}:confirm",
                role_id=role_id,
                kind="confirm_payment",
                title=tr(
                    f"Подтвердить оплату по счёту {number}",
                    f"{number} hisob böyiça tölovni tasdiqlaş",
                    f"Confirm payment for invoice {number}",
                ),
                subtitle=join(
                    client,
                    money(raw.get("balance_due"), raw.get("currency")),
                    project,
                    tr(
                        f"платёжное поручение {ago(received, now)}",
                        f"tölov topşiriqnomasi {ago(received, now)}",
                        f"payment order {ago(received, now)}",
                    )
                    if received
                    else tr(
                        "платёжное поручение получено",
                        "tölov topşiriqnomasi olindi",
                        "payment order received",
                    ),
                ),
                due_label="later",
                object=invoice_ref(invoice_id, number, client),
            )
            out.append((item, received))
    if wants_work(view, "issue_invoice"):
        role_id = role_of("issue_invoice")
        for raw in snap.invoices_to_issue:
            parsed = _invoice(raw)
            if parsed is None or raw.get("display_status") != "draft":
                continue
            invoice_id, number, project, client = parsed
            item = QueueItem(
                id=f"invoice:{invoice_id}:issue",
                role_id=role_id,
                kind="issue_invoice",
                title=tr(
                    f"Выставить счёт {number}",
                    f"{number} hisobni çiqariş",
                    f"Issue invoice {number}",
                ),
                subtitle=join(
                    client, money(raw.get("total_incl_vat"), raw.get("currency")), project
                ),
                due_label="later",
                object=invoice_ref(invoice_id, number, client),
            )
            out.append((item, None))
    return out


#: Х-1: причины, при которых шаг за сотрудником — отправить договор «На подпись».
_VISAS_TO_REQUEST = {"visas_not_requested", "visas_declined", "visas_returned", "no_visa_holder"}
_BLOCKER_WHY = {
    "visas_not_requested": ("визы не запрошены", "vizalar söralmagan", "visas not requested"),
    "visas_declined": (
        "договор не принят на визы",
        "şartnoma vizaga qabul qilinmadi",
        "the contract was not accepted for visas",
    ),
    "visas_returned": ("виза возвращена", "viza qaytarilgan", "a visa was returned"),
    "no_visa_holder": (
        "некому поставить визу",
        "viza qöyadigan kişi yöq",
        "nobody can give a visa",
    ),
    "visas_pending": ("визы собираются", "vizalar yiğilmoqda", "visas are being collected"),
}


def _contract_step(row: RawRow) -> tuple[QueueItemKind, str, str] | None:
    """Шаг договора, который ждёт сотрудника: (вид, действие, подпись) или `None` — ход за
    клиентом или договор подписан."""
    contract = row.documents.contract
    if contract is None:
        if "no_contract" not in row.problems:
            return None
        return (
            "issue_contract",
            tr(
                "Сформировать проект договора по",
                "Şartnoma loyihasini tayyorlaş:",
                "Prepare the draft contract for",
            ),
            tr("КП принято клиентом", "Mijoz TTni qabul qildi", "the client accepted the quote"),
        )
    if contract.our_turn == "answer_remarks":
        return (
            "issue_contract",
            tr(
                f"Ответить на замечания клиента по договору {contract.number} по",
                f"{contract.number} şartnoma böyiça mijoz izohlariga javob beriş:",
                f"Answer the client's remarks on contract {contract.number} —",
            ),
            tr(
                "замечания клиента ждут нашего ответа",
                "mijoz izohlari javobimizni kutmoqda",
                "the client's remarks await our answer",
            ),
        )
    if contract.our_turn == "new_edition":
        return (
            "issue_contract",
            tr(
                f"Подготовить новую редакцию договора {contract.number} по",
                f"{contract.number} şartnomaning yangi tahririni tayyorlaş:",
                f"Prepare a new edition of contract {contract.number} —",
            ),
            tr(
                "правка клиента принята, в тексте договора её нет",
                "mijoz tahriri qabul qilingan, şartnoma matnida u yöq",
                "the client's change is accepted and not in the text yet",
            ),
        )
    if contract.status == "project" and not contract.sent_to_client:
        # Х-1 и ДОК-10: шаг по факту единой проверки ERP (`send_blocker_code`), не по статусу.
        code = contract.send_blocker_code
        if code == "CONTRACT_DEVIATION_PENDING":
            return None  # ход за держателем «Право»: у отправителя строки нет
        if code == "CONTRACT_NEEDS_OUR_SIGNATURE":
            if contract.signing_state == "visas":
                return None  # ERP refuses it until the visas are in: nobody has anything to do here
            return (
                "issue_contract",
                tr(
                    f"Подписать от компании договор {contract.number} по",
                    f"{contract.number} şartnomani kompaniya nomidan imzolaş:",
                    f"Sign contract {contract.number} for the company —",
                ),
                tr(
                    "до отправки клиенту нужна наша подпись",
                    "mijozga yuborişdan oldin bizning imzo kerak",
                    "our signature is needed before it goes to the client",
                ),
            )
        if code is not None:
            return (
                "issue_contract",
                (
                    tr(
                        f"Отправить на визы договор {contract.number} по",
                        f"{contract.number} şartnomani vizaga yuboriş:",
                        f"Send contract {contract.number} for visas —",
                    )
                    if code in _VISAS_TO_REQUEST
                    else tr(
                        f"Ждёт виз договор {contract.number} по",
                        f"{contract.number} şartnoma vizalarni kutmoqda:",
                        f"Contract {contract.number} awaits visas —",
                    )
                ),
                tr(*_BLOCKER_WHY[code]),
            )
        return (
            "issue_contract",
            tr(
                f"Отправить клиенту проект договора {contract.number} по",
                f"{contract.number} şartnoma loyihasini mijozga yuboriş:",
                f"Send the draft of contract {contract.number} to the client —",
            ),
            tr("проект не отправлен", "loyiha yuborilmagan", "the draft has not been sent"),
        )
    if contract.status in ("client_agreed", "issued_at_operator"):
        if not contract.signed_by_us:
            # КОНТРАКТ-РОЛИ: клиент согласовал раньше нашей подписи — «отметить подписанным» рано.
            # Шаг есть, пока договор не отправлен на визы; дальше ход за визирующими и подписантом
            # (их строки — «Завизировать», «Подписать»)
            if contract.signing_state is not None:
                return None
            return (
                "issue_contract",
                tr(
                    f"Отправить на визы договор {contract.number} по",
                    f"{contract.number} şartnomani vizaga yuboriş:",
                    f"Send contract {contract.number} for visas —",
                ),
                tr(
                    "клиент согласовал, нашей подписи нет",
                    "mijoz kelişdi, bizning imzo yöq",
                    "the client agreed, our signature is missing",
                ),
            )
        # ДП-1: согласован — «Ожидает подписания»; сотрудник отмечает подпись сканом или заметкой
        return (
            "attach_scan",
            tr(
                f"Внести скан, подписанный клиентом: договор {contract.number} по",
                f"Mijoz imzolagan skanni kiritiş: {contract.number} şartnoma,",
                f"Add the scan signed by the client: contract {contract.number} —",
            ),
            tr(
                "договор ожидает подписания",
                "şartnoma imzolaşni kutmoqda",
                "the contract awaits signing",
            ),
        )
    if contract.status == "rejected":
        return (
            "issue_contract",
            tr(
                f"Доработать договор {contract.number} по",
                f"{contract.number} şartnomani qayta işlaş:",
                f"Rework contract {contract.number} —",
            ),
            tr("клиент отклонил", "mijoz rad etdi", "the client declined"),
        )
    return None


def _act_step(row: RawRow) -> tuple[str, str] | None:
    """Акт к действию: выпущен и не отправлен клиенту — отправить; заказчик вернул акт —
    выпустить заново; счета оплачены, акта нет — выпустить
    (выпуск по выставленному счёту и право решает ERP)."""
    act, invoice = row.documents.act, row.documents.invoice
    if act is not None and act.status == "issued" and not act.sent_to_client:
        return (
            tr(
                f"Отправить клиенту акт {act.number} по",
                f"{act.number} aktni mijozga yuboriş:",
                f"Send act {act.number} to the client —",
            ),
            tr(
                "акт выпущен, клиент его не получил",
                "akt çiqarilgan, mijoz uni olmagan",
                "issued, the client has not got it",
            ),
        )
    if act is not None and act.status == "returned":
        return (
            tr(
                f"Выпустить заново акт {act.number} по",
                f"{act.number} aktni qaytadan çiqariş:",
                f"Reissue act {act.number} —",
            ),
            tr("заказчик вернул акт", "buyurtmaçi aktni qaytardi", "the customer returned the act"),
        )
    # Акт — после доставки: блокер считает ERP (`not_delivered`), своего правила у очереди нет.
    paid = row.client_status == "fulfilling" and invoice is not None and invoice.status == "paid"
    if act is None and paid and row.act_blocker is None:
        return (
            tr("Выпустить акт по", "Aktni çiqariş:", "Issue the act for"),
            tr(
                "товар доставлен, счета оплачены",
                "tovar yetkazildi, hisoblar tölangan",
                "goods delivered, invoices paid",
            ),
        )
    return None


def _rows(raw: list[dict[str, Any]]) -> list[RawRow]:
    out: list[RawRow] = []
    for item in raw:
        try:
            out.append(RawRow.model_validate(item))
        except ValidationError:
            continue
    return out


def _contract_numbers(routes: list[dict[str, Any]] | None) -> set[str]:
    objects = [route.get("object") for route in routes or []]
    return {
        str(obj.get("signing_number"))
        for obj in objects
        if isinstance(obj, dict) and obj.get("signing_kind") == "contract"
    }


def _contracts_on_my_step(snap: Snapshot, view: View) -> set[str]:
    """Numbers of the contracts whose open signing route waits for this employee (`?mine`)."""
    if not (wants_signing(view) or snap.deputy):
        return set()
    return _contract_numbers(snap.signing)


def held_contract_numbers(snap: Snapshot) -> set[str]:
    """Contracts where the move is ours (client spoke, or conditions wait): no signature
    or visa is offered."""
    return {
        contract.number
        for row in _rows(snap.projects_contract)
        if (contract := row.documents.contract) is not None
        and (contract.our_turn or contract.send_blocker_code == "CONTRACT_DEVIATION_PENDING")
    }


def project_rows(snap: Snapshot, now: datetime, view: View, role_of: RoleOf) -> list[Work]:
    """Договор (сформировать, отправить, выставить в ЭДО, скан, доработать), акт к выпуску
    и открытая претензия: строка открывает карточку проекта."""
    del now
    out: list[Work] = []
    seen: set[str] = set()

    def add(item: QueueItem, since: datetime | None) -> None:
        if item.id not in seen:
            seen.add(item.id)
            out.append((item, since))

    # SIGN-NEXT-2: whoever has a visa or signature row for this contract gets no second row about it
    mine = _contracts_on_my_step(snap, view)
    # SIGN-DEPUTY-1: a row of work comes only to who can act; having put a visa, one only waits
    decided = _contract_numbers(snap.signing_decided)
    for row in _rows(snap.projects_contract):
        if row.step != "CONTRACT":
            continue
        step = _contract_step(row)
        if step is None:
            continue
        contract = row.documents.contract
        our_turn = contract.our_turn if contract is not None else None
        # SIGN-ORDER-2: answering the client is a decision: ERP's list of people rules, not the role
        if contract is not None and our_turn == "answer_remarks":
            if not contract.our_turn_mine:
                continue
        elif not wants_work(view, step[0]):
            continue
        kind, action, why = step
        project = project_number(row)
        if (
            contract is not None
            and contract.status == "project"
            and contract.number in mine
            and not our_turn
        ):
            continue
        # my visa is in: the rest is somebody else's move
        if (
            contract is not None
            and contract.send_blocker_code == "visas_pending"
            and (contract.number in decided)
        ):
            continue
        client = row.company_name or None
        ref = (
            project_doc_ref("contract", contract.number, project, client)
            if contract is not None
            else project_doc_ref("project", project, project, client)
        )
        item = QueueItem(
            id=f"project:{row.deal_id}:contract",
            role_id=role_of(kind) or str(view.roles[0].id),
            kind=kind,
            title=f"{action} {project}",
            subtitle=join(client, short(row.title, 70) or None, why),
            due_label="later",
            object=ref,
        )
        add(item, row.created_at)
    if wants_work(view, "issue_act"):
        role_id = role_of("issue_act")
        for row in _rows(snap.projects_payment):
            if row.step != "PAYMENT":
                continue
            act_step = _act_step(row)
            if act_step is None:
                continue
            action, why = act_step
            project = project_number(row)
            client = row.company_name or None
            act = row.documents.act
            ref = (
                project_doc_ref("act", act.number, project, client)
                if act is not None
                else project_doc_ref("project", project, project, client)
            )
            item = QueueItem(
                id=f"project:{row.deal_id}:act",
                role_id=role_id,
                kind="issue_act",
                title=f"{action} {project}",
                subtitle=join(client, short(row.title, 70) or None, why),
                due_label="later",
                object=ref,
            )
            add(item, row.created_at)
    # CLAIM-LATE-1: открытая претензия — дело ответственного, пока по ней не записан итог
    for row in _rows(snap.projects_claim):
        if not wants_work(view, "problem_project"):
            break
        project = project_number(row)
        client = row.company_name or None
        item = QueueItem(
            id=f"project:{row.deal_id}:claim",
            role_id=role_of("problem_project"),
            kind="problem_project",
            title=tr(
                f"Разобрать претензию по {project}",
                f"{project} böyiça eʼtirozni körib çiqiş",
                f"Handle the claim on {project}",
            ),
            subtitle=join(client, short(row.title, 70) or None),
            due_label="later",
            object=project_doc_ref("project", project, project, client),
        )
        add(item, row.created_at)
    return out

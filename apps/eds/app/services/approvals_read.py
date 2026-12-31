"""Чтение маршрутов: карточка (шаги, чек-лист и снимок КП, что можно решить) и очередь «ждёт меня»."""

import uuid

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import not_found
from app.models import ApprovalRoute, ApprovalStep, Document, Employee
from app.schemas.approvals import (
    Approval,
    ApprovalListItem,
    ApprovalObject,
    ApprovalPage,
    ApprovalTemplate,
    ChecklistItem,
    Decision,
    QuoteSnapshot,
    RouteStatus,
    StepAssignee,
)
from app.schemas.approvals import ApprovalStep as StepOut
from app.schemas.common import PersonRef
from app.schemas.pagination import decode_cursor
from app.security.permissions import EdsPermission as P
from app.services import access, approvals, checklist, commercial_signing, paging, test_companies
from app.services.people import Directory, load_directory


def object_of(
    route: ApprovalRoute, document: Document | None, newer: dict[uuid.UUID, int] | None = None
) -> ApprovalObject:
    if route.template == ApprovalTemplate.QUOTE.value:
        return ApprovalObject(
            kind=ApprovalTemplate.QUOTE,
            erp_quote_id=route.erp_quote_id,
            quote_number=route.quote_number,
            quote_version=route.quote_version,
            erp_deal_id=route.erp_deal_id,
            deal_number=route.deal_number,
            superseded_by_version=(newer or {}).get(route.id),
        )
    if route.template == ApprovalTemplate.SIGNING.value:
        snap = route.signing_snapshot or {}
        return ApprovalObject(
            kind=ApprovalTemplate.SIGNING,
            signing_kind=snap.get("kind"),
            signing_object_id=snap.get("object_id"),
            signing_number=snap.get("number"),
            signing_version=snap.get("version"),
            signing_amount_tiyins=snap.get("amount_tiyins"),
            signing_currency=snap.get("currency"),
        )
    return ApprovalObject(
        kind=ApprovalTemplate(route.template),
        document_id=route.document_id,
        number=document.number if document else None,
        deal_number=document.deal_number if document else None,
    )


async def newer_versions(session: AsyncSession, routes: list[ApprovalRoute]) -> dict[uuid.UUID, int]:
    """Маршруты КП, которые заменила более новая версия (D26G-2): {маршрут: новейшая версия}.

    Версия КП — `Quote.version` ERP, сквозная в заявке: новее — маршрут того же КП (доработка после возврата) или той
    же заявки (новая версия после отказа клиента) с большей версией. Считается при чтении — своего статуса у маршрута
    нет.
    """
    quotes = [r for r in routes if r.template == ApprovalTemplate.QUOTE.value and r.quote_version is not None]
    if not quotes:
        return {}
    quote_ids = {r.erp_quote_id for r in quotes if r.erp_quote_id is not None}
    deal_ids = {r.erp_deal_id for r in quotes if r.erp_deal_id is not None}
    top = func.max(ApprovalRoute.quote_version)
    by_quote: dict[int, int] = {}
    by_deal: dict[int, int] = {}
    if quote_ids:
        rows = await session.execute(
            select(ApprovalRoute.erp_quote_id, top)
            .where(ApprovalRoute.erp_quote_id.in_(quote_ids))
            .group_by(ApprovalRoute.erp_quote_id)
        )
        by_quote = {int(k): int(v) for k, v in rows.all() if k is not None and v is not None}
    if deal_ids:
        rows = await session.execute(
            select(ApprovalRoute.erp_deal_id, top)
            .where(ApprovalRoute.erp_deal_id.in_(deal_ids), ApprovalRoute.template == ApprovalTemplate.QUOTE.value)
            .group_by(ApprovalRoute.erp_deal_id)
        )
        by_deal = {int(k): int(v) for k, v in rows.all() if k is not None and v is not None}
    out: dict[uuid.UUID, int] = {}
    for route in quotes:
        newest = max(
            by_quote.get(route.erp_quote_id or 0, 0),
            by_deal.get(route.erp_deal_id, 0) if route.erp_deal_id is not None else 0,
        )
        if route.quote_version is not None and newest > route.quote_version:
            out[route.id] = newest
    return out


def step_of(step: ApprovalStep, directory: Directory) -> StepOut:
    return StepOut(
        index=step.index,
        label=step.label,
        assignee=StepAssignee(crm_user_id=step.assignee_crm_user_id, permission=step.assignee_permission),
        status=step.status,
        decided_by=directory.person_or_none(step.decided_by),
        decided_at=step.decided_at,
        comment=step.comment,
    )


async def get_visible(session: AsyncSession, employee: Employee, route_id: uuid.UUID) -> ApprovalRoute:
    """Маршрут, если сотрудник автор объекта, участник (в т. ч. держатель права шага) или у него `registry.read`."""
    stmt = select(ApprovalRoute).where(ApprovalRoute.id == route_id, access.route_visible(employee))
    route = (await session.execute(stmt)).scalar_one_or_none()
    if route is None:  # SIGN-DEPUTY-3: the replaced signer sees what they may take over
        found = await session.get(ApprovalRoute, route_id)
        if found is not None and await commercial_signing.held_by(session, found, employee) is not None:
            route = found
    if route is None:
        raise not_found("Маршрут не найден.")
    return route


def _hide_margin(items: list[ChecklistItem]) -> list[ChecklistItem]:
    """Тем, кто не решает КП, значение маржи (производное от себестоимости) не показывается."""
    return [item.model_copy(update={"value": None}) if item.code == "margin" else item for item in items]


async def _acting_for(
    session: AsyncSession,
    employee: Employee,
    route: ApprovalRoute,
    step: ApprovalStep,
    directory: Directory,
    covered: list[Employee] | None = None,
) -> PersonRef | None:
    """«За <имя>»: шаг решается за замещаемого, а не по своему праву (`access.acting_on_behalf`)."""
    acting = await access.acting_on_behalf(
        session,
        employee,
        owner=step.assignee_crm_user_id,
        permission=step.assignee_permission,
        template=route.template,
        covered=covered,
    )
    if acting.on_behalf_of is None:
        return None
    return PersonRef(crm_user_id=acting.on_behalf_of.crm_user_id, full_name=acting.on_behalf_of.full_name)


async def present(session: AsyncSession, employee: Employee, route: ApprovalRoute) -> Approval:
    steps = await approvals.load_steps(session, route.id)
    directory = await load_directory(session, (s.decided_by for s in steps))
    document = await session.get(Document, route.document_id) if route.document_id else None
    is_quote = route.template == ApprovalTemplate.QUOTE.value
    decider = access.has(employee, P.APPROVALS_DECIDE)
    items: list[ChecklistItem] = []
    if is_quote:
        items = checklist.build(route.quote_snapshot or {}, await checklist.resolution_threshold(session, route))
    current = next((s for s in steps if s.index == route.current_step), None)
    handed = None
    if route.status == RouteStatus.OPEN.value and current is not None and current.assignee_permission is None:
        handed = await commercial_signing.held_by(session, route, employee)
    can_decide = handed is not None or (
        route.status == RouteStatus.OPEN.value
        and current is not None
        and await approvals.may_decide(session, employee, route.id, current.index)
        # зеркало `Decider`: назначенному лично шаг открыт без права, остальным нужно право или замещение (F9)
        and (current.assignee_crm_user_id == employee.crm_user_id or await access.may_call_decision(session, employee))
    )
    acting_for: PersonRef | None = None
    if can_decide and handed is None and current is not None:
        acting_for = await _acting_for(session, employee, route, current, directory)
    bar = None
    if route.status == RouteStatus.OPEN.value and current is not None:
        bar = await commercial_signing.signature_bar(session, route, current, employee.crm_user_id if handed else None)
    allowed: list[Decision] = []
    if can_decide:
        allowed = [Decision.RETURN, Decision.REJECT]
        # Шаг бухгалтера закрывает «Оплачено» (`POST /documents/{id}/payment`), а не «согласовать».
        payment = current is not None and approvals.is_payment_step(route, current)
        if checklist.is_green(items) and not payment and bar is None:
            allowed.insert(0, Decision.APPROVE)
    return Approval(
        id=route.id,
        template=ApprovalTemplate(route.template),
        title=route.title,
        object=object_of(route, document, await newer_versions(session, [route])),
        status=RouteStatus(route.status),
        round=route.round,
        steps=[step_of(s, directory) for s in steps],
        checklist=items if decider or not is_quote else _hide_margin(items),
        quote=QuoteSnapshot.model_validate(route.quote_snapshot)
        if is_quote and decider and route.quote_snapshot
        else None,
        can_decide=can_decide,
        acting_for=acting_for,
        allowed_decisions=allowed,
        signature_bar=bar,
        held_by=handed,
        visa_bars_signature=acting_for is not None
        and await commercial_signing.visa_bars_signature(session, route, current, employee),
        outgoing_number=route.outgoing_number,
        approved_late=route.approved_late,
        created_at=route.created_at,
        closed_at=route.closed_at,
    )


def _others_signature(
    route: ApprovalRoute, current: dict[tuple[uuid.UUID, int], ApprovalStep], employee: Employee
) -> bool:
    step = None if route.current_step is None else current.get((route.id, route.current_step))
    return (
        route.template == ApprovalTemplate.SIGNING.value
        and step is not None
        and step.assignee_permission is None
        and step.assignee_crm_user_id != employee.crm_user_id
    )


async def list_page(
    session: AsyncSession,
    employee: Employee,
    *,
    mine: bool,
    decided: bool = False,
    statuses: list[RouteStatus] | None,
    templates: list[ApprovalTemplate] | None,
    cursor: str | None,
    limit: int,
    test: str | None = None,
) -> ApprovalPage:
    handed: dict[uuid.UUID, PersonRef] = {}
    stmt = select(ApprovalRoute)
    wanted = test_companies.scope(ApprovalRoute.erp_company_id, test)  # ТЕСТ-1: очередь без тестовых компаний
    if wanted is not None:
        stmt = stmt.where(wanted)
    if mine:
        waiting = exists(
            select(1).where(
                ApprovalStep.approval_id == ApprovalRoute.id,
                ApprovalStep.index == ApprovalRoute.current_step,
                access.step_open_to(employee),
            )
        )
        # SIGN-DEPUTY-2: a signature never passes to the deputy, yet he sees that it stands and what to do
        today = access.deputy_today()
        replaced = select(Employee.crm_user_id).where(
            Employee.deputy_crm_user_id == employee.crm_user_id,
            Employee.deputy_from <= today,
            Employee.deputy_to >= today,
        )
        stalled = and_(
            ApprovalRoute.template == ApprovalTemplate.SIGNING.value,
            exists(
                select(1).where(
                    ApprovalStep.approval_id == ApprovalRoute.id,
                    ApprovalStep.index == ApprovalRoute.current_step,
                    ApprovalStep.assignee_permission.is_(None),
                    ApprovalStep.assignee_crm_user_id.in_(replaced),
                )
            ),
        )
        handed = await commercial_signing.takeable_routes(session, employee)
        taken = ApprovalRoute.id.in_(handed)
        stmt = stmt.where(ApprovalRoute.status == RouteStatus.OPEN.value, or_(waiting, stalled, taken))
    else:
        stmt = stmt.where(access.route_visible(employee))
    if decided:  # SIGN-DEPUTY-1: routes on which the caller has already made a decision
        stmt = stmt.where(
            exists(
                select(1).where(
                    ApprovalStep.approval_id == ApprovalRoute.id, ApprovalStep.decided_by == employee.crm_user_id
                )
            )
        )
    if statuses:
        stmt = stmt.where(ApprovalRoute.status.in_([s.value for s in statuses]))
    if templates:
        stmt = stmt.where(ApprovalRoute.template.in_([t.value for t in templates]))
    stmt = paging.apply(stmt, ApprovalRoute.created_at, ApprovalRoute.id, decode_cursor(cursor), limit)
    rows = list((await session.execute(stmt)).scalars().all())
    page, next_cursor = paging.cut(rows, limit, lambda r: r.created_at, lambda r: r.id)
    documents = {
        d.id: d
        for d in (
            await session.execute(
                select(Document).where(Document.id.in_([r.document_id for r in page if r.document_id]))
            )
        ).scalars()
    }
    current_steps = {
        (s.approval_id, s.index): s
        for s in (
            await session.execute(
                select(ApprovalStep).where(
                    ApprovalStep.approval_id.in_([r.id for r in page]), ApprovalStep.status == "current"
                )
            )
        ).scalars()
    }
    directory = Directory()
    covered = await access.covered_employees(session, employee) if mine else []
    newer = await newer_versions(session, page)
    # SIGN-DEPUTY-1: while a deputy covers the caller, a visa row is the deputy's; the caller may still decide
    covered_today = mine and bool(await access.deputies_of(session, Employee.crm_user_id == employee.crm_user_id))
    handed = handed if mine else {}
    blocks = {
        r.id: await commercial_signing.step_block(session, r, step, employee)
        for r in page
        if mine
        and r.id not in handed
        and r.current_step is not None
        and (step := current_steps.get((r.id, r.current_step))) is not None
    }
    bars = {
        r.id: await commercial_signing.signature_bar(session, r, step, employee.crm_user_id if r.id in handed else None)
        for r in page
        if mine and r.current_step is not None and (step := current_steps.get((r.id, r.current_step))) is not None
    }
    tests = await test_companies.marked(session, test, (r.erp_company_id for r in page))
    acting = {
        r.id: await _acting_for(session, employee, r, current_steps[(r.id, r.current_step)], directory, covered)
        for r in page
        if mine and r.current_step is not None and (r.id, r.current_step) in current_steps
    }
    items = [
        ApprovalListItem(
            id=r.id,
            template=ApprovalTemplate(r.template),
            title=r.title,
            object=object_of(r, documents.get(r.document_id) if r.document_id else None, newer),
            status=RouteStatus(r.status),
            round=r.round,
            current_step=step_of(current_steps[(r.id, r.current_step)], directory)
            if r.current_step is not None and (r.id, r.current_step) in current_steps
            else None,
            acting_for=acting.get(r.id),
            created_at=r.created_at,
            is_test=r.erp_company_id in tests,
            block=blocks.get(r.id),
            signature_bar=bars.get(r.id),
            held_by=handed.get(r.id),
            visa_bars_signature=acting.get(r.id) is not None
            and await commercial_signing.visa_bars_signature(
                session, r, current_steps.get((r.id, r.current_step or 0)), employee
            ),
            # Only one's OWN visa: a row held for somebody else stays, replacement is not transitive
            handed_to_deputy=covered_today
            and acting.get(r.id) is None
            and r.current_step is not None
            and (r.id, r.current_step) in current_steps
            and current_steps[(r.id, r.current_step)].assignee_permission in access.VISA_PERMISSIONS,
        )
        for r in page
        # a replaced holder's signature row is of use to his deputy only while it really stands because of that
        if r.id in handed
        or not (mine and _others_signature(r, current_steps, employee) and blocks.get(r.id) is None)
    ]
    return ApprovalPage(items=items, next_cursor=next_cursor)

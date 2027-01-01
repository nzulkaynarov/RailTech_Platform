"""Подпись официальных коммерческих документов ERP (SIGN-4, ADR-0024 п. 3, 7).

`erp.signing.requested` открывает маршрут с одним шагом «Подписать» на уполномоченного сотрудника: сам запрос ничего не
подписывает. Решение принимает живой сотрудник; перед подписью полномочие проверяется ещё раз на день подписи. Итог —
`eds.signing.decided` (signed или rejected с причиной) и строка журнала.

Одна версия документа подписывается один раз: повтор открытого запроса ничего не делает, запрос уже подписанной версии
отклоняется, новая версия закрывает открытый круг прежней.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import structlog
from rt_bus.sqlalchemy import AsyncBus
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock
from app.bus.erp_snapshots import SigningRequestedEvent, SigningWithdrawnEvent
from app.config import get_settings
from app.db import advisory_xact_lock
from app.errors import conflict
from app.models import ApprovalRoute, ApprovalStep, Employee, JournalEntry
from app.schemas.approvals import ApprovalTemplate, Decision, DecisionIn, RouteStatus
from app.schemas.common import PersonRef
from app.schemas.signing import SignatureBar, SigningBlock, SigningResolution
from app.security.permissions import EdsPermission
from app.services import access, approvals, documents, events, journal, signing_resolve, task_notices
from app.services.people import load_directory
from app.services.visa_names import FINANCE_VISA_NAME, LEGAL_VISA_NAME, step_name

log = structlog.get_logger(__name__)

SIGN_LABEL = "Подписать"
_TITLES = {"quote": "КП", "contract": "Договор", "invoice": "Счёт", "act": "Акт"}

#: ADR-0025: визы перед подписью по виду документа — (подпись шага, право EDS, роль словами для причины отказа).
#: Первая версия данных маршрута; состав настраивается в шаблоне документа (план маршрутов, партия 3).
FINANCE_VISA = (FINANCE_VISA_NAME, EdsPermission.APPROVALS_VISA_FINANCE.value, "Бухгалтер")
LEGAL_VISA = (LEGAL_VISA_NAME, EdsPermission.APPROVALS_VISA_LEGAL.value, "Юрист")
DOCUMENT_VISAS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "contract": (FINANCE_VISA, LEGAL_VISA),
    "invoice": (FINANCE_VISA,),
    "act": (FINANCE_VISA,),
}
VISA_PERMISSIONS = frozenset(permission for _, permission, _ in (FINANCE_VISA, LEGAL_VISA))


async def _missing_visa_role(session: AsyncSession, kind: str) -> str | None:
    """Роль визы, у которой нет ни одного активного держателя права (правило владельца 13): маршрут не стартует."""
    for _, permission, role in DOCUMENT_VISAS.get(kind, ()):
        holder = await session.scalar(select(Employee.crm_user_id).where(access.holds_step(permission)).limit(1))
        if holder is None:
            return role
    return None


async def _holders(session: AsyncSession) -> set[str]:
    """Права виз, у которых есть хотя бы один активный держатель."""
    held: set[str] = set()
    for permission in VISA_PERMISSIONS:
        holder = await session.scalar(select(Employee.crm_user_id).where(access.holds_step(permission)).limit(1))
        if holder is not None:
            held.add(permission)
    return held


_VISA_STEP_STATUS = {"approved": "approved", "returned": "returned", "rejected": "returned"}


async def _publish_visas(
    session: AsyncSession,
    bus: AsyncBus,
    snap: dict[str, Any],
    statuses: dict[str, str],
    by: int | None,
) -> None:
    """Х-1: полный список виз документа после изменения — ERP не отправляет договор клиенту, пока визы не собраны.

    `statuses` — статус каждого права визы документа (`pending`, `approved`, `returned`, `no_holder`); состав и порядок
    виз берутся из `DOCUMENT_VISAS` (данные маршрута), роли в событии — словами, чтобы причина отказа в ERP называла их.
    """
    visas = [
        {"permission": permission, "label": label, "role": role, "status": statuses.get(permission, "pending")}
        for label, permission, role in DOCUMENT_VISAS.get(snap["kind"], ())
    ]
    data = {
        "object": _object_ref(snap),
        "visas": visas,
        "all_approved": all(v["status"] == "approved" for v in visas),
        "changed_at": clock.now().isoformat(),
        "actor": events.actor(by),
    }
    await events.publish(bus, session, "signing.visas_changed", data, subject=snap["number"])


def _object_ref(snap: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": snap["kind"],
        "object_id": snap["object_id"],
        "number": snap["number"],
        "version": snap.get("version"),
    }


def _amount(snap: dict[str, Any]) -> Decimal | None:
    tiyins = snap.get("amount_tiyins")
    return Decimal(tiyins) / Decimal(100) if tiyins is not None else None


async def _publish_rejected(
    session: AsyncSession, bus: AsyncBus, snap: dict[str, Any], signer: dict[str, Any], comment: str, by: int | None
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "object": _object_ref(snap),
        "decision": "rejected",
        "signer": signer,
        "authority_id": None,
        "basis": None,
        "basis_text": None,
        "verification_code": None,
        "verification_url": None,
        "signed_at": None,
        "comment": comment,
        "actor": events.actor(by),
    }
    await events.publish(bus, session, "signing.decided", data, subject=snap["number"])
    await journal.record(
        session,
        "commercial_signing.rejected",
        by=by,
        comment=f"Отказ в подписи {snap['kind']} № {snap['number']}: {comment}",
    )
    log.warning("commercial_signing_rejected", kind=snap["kind"], number=snap["number"], reason=comment)
    return data


async def _routes_of(session: AsyncSession, snap: dict[str, Any]) -> list[ApprovalRoute]:
    rows = await session.execute(
        select(ApprovalRoute)
        .where(
            ApprovalRoute.template == ApprovalTemplate.SIGNING.value,
            ApprovalRoute.signing_snapshot["kind"].astext == snap["kind"],
            ApprovalRoute.signing_snapshot["object_id"].astext == str(snap["object_id"]),
        )
        .with_for_update()
    )
    return list(rows.scalars())


@dataclass(frozen=True)
class Waiting:
    """CONTRACT-SIGN-1: whose turn it is on the open signing route of an ERP document."""

    step: str | None = None  # `visa` or `sign`
    people: tuple[tuple[int, str], ...] = ()  # those who can take the step, by name
    deputies: tuple[tuple[int, str], ...] = ()  # who puts this visa for an absent one of them
    approval_id: uuid.UUID | None = None  # SIGN-NEXT-1: the route the viewer may decide on right now
    block: SigningBlock | None = None  # SIGN-DEPUTY-2: the signature is the replaced holder's alone
    bar: SignatureBar | None = None  # SIGN-DEPUTY-3: the signer may not sign what he put a visa on for another
    visas: tuple[DeputyVisa, ...] = ()  # visas a deputy has put on the latest round


@dataclass(frozen=True)
class DeputyVisa:
    permission: str
    by: tuple[int, str]
    on_behalf_of: tuple[int, str]


async def _deputy_visas(session: AsyncSession, route: ApprovalRoute) -> tuple[DeputyVisa, ...]:
    """Who put a visa for whom. Steps are decided strictly in order, one journal line each: the n-th decision line of
    the route is the n-th decided step."""
    decided = [s for s in await approvals.load_steps(session, route.id) if s.decided_by is not None]
    lines = (
        await session.scalars(
            select(JournalEntry)
            .where(JournalEntry.approval_id == route.id, JournalEntry.action == "approval.decided")
            .order_by(JournalEntry.id)
        )
    ).all()
    pairs = [
        (step, line.on_behalf_of_crm_user_id)
        for step, line in zip(decided, lines, strict=False)
        if step.status == "approved" and step.assignee_permission in VISA_PERMISSIONS
    ]
    people = await load_directory(session, [uid for step, behalf in pairs for uid in (step.decided_by, behalf)])
    return tuple(
        DeputyVisa(
            permission=step.assignee_permission or "",
            by=(step.decided_by or 0, people.name(step.decided_by or 0)),
            on_behalf_of=(behalf, people.name(behalf)),
        )
        for step, behalf in pairs
        if behalf is not None
    )


async def step_block(
    session: AsyncSession, route: ApprovalRoute, step: ApprovalStep, viewer: Employee
) -> SigningBlock | None:
    """Why the «Sign» step of this route will not pass to the deputy of its replaced holder (SIGN-DEPUTY-2). The holder
    himself signs as usual (SIGN-DEPUTY-3), so to him there is nothing to say."""
    if route.template != ApprovalTemplate.SIGNING.value or step.assignee_permission is not None:
        return None
    if step.assignee_crm_user_id is None or step.assignee_crm_user_id == viewer.crm_user_id:
        return None
    snap = route.signing_snapshot or {}
    return await signing_resolve.block_for(
        session,
        step.assignee_crm_user_id,
        kind=snap["kind"],
        amount=_amount(snap),
        currency=snap.get("currency"),
        on_date=clock.company_date(clock.now()),  # the date `decide` checks the authority on
    )


def _signs_instead(
    result: SigningResolution, kind: str, barred_id: int, sits_with: int | None, barred: set[int]
) -> tuple[PersonRef | None, PersonRef | None]:
    """Who can sign the same step when `barred_id` may not: `(the deputy it sits with, the holder that deputy covers)`,
    at most one of them. `sits_with` is the assignee of the step, `None` off the route."""
    step_of = next((c for c in result.candidates if c.signer.crm_user_id == sits_with), None)
    if step_of is None:
        return None, None
    if sits_with != barred_id:
        return (None if sits_with in barred else step_of.signer), None
    if kind != "contract":  # only the contract card lets the holder take the step back
        return None, None
    return None, next((p for p in step_of.acting_for if p.crm_user_id not in barred), None)


async def _bar(
    session: AsyncSession, route: ApprovalRoute, signer_id: int, *, refusable: bool, sits_with: int | None = None
) -> SignatureBar | None:
    visas = await _deputy_visas(session, route)
    replaced = dict(v.on_behalf_of for v in visas if v.by[0] == signer_id)
    if not replaced:
        return None
    snap = route.signing_snapshot or {}
    result = await signing_resolve.resolve(
        session,
        kind=snap["kind"],
        amount=_amount(snap),
        currency=snap.get("currency"),
        on_date=clock.company_date(clock.now()),
    )
    active = set(
        await session.scalars(
            select(Employee.crm_user_id).where(Employee.crm_user_id.in_(replaced), Employee.is_active.is_(True))
        )
    )
    visas_for = [PersonRef(crm_user_id=i, full_name=name) for i, name in replaced.items()]
    holders = [*result.candidates, *result._own_right]
    barred = {v.by[0] for v in visas}  # whoever put a deputy visa here may not sign either
    others = [c.signer for c in holders if c.signer.crm_user_id not in barred]
    # an invoice and an act have no paper path: a person without an account is never a way out there
    off_system = [o.full_name for o in result.off_system] if snap["kind"] == "contract" or not refusable else []
    # on the route a window to choose opens only when several could be taken without asking (ERP `choose_signer`)
    choosable = not (refusable and (others or off_system) and len(result.candidates) + len(result.off_system) < 2)
    deputy, holder = _signs_instead(result, snap["kind"], signer_id, sits_with, barred)
    instead = deputy or holder  # somebody can sign this very step: nothing to refuse or to choose
    if instead is not None:
        choosable = False
    if not choosable:
        others, off_system = [], []
    end_by = [p for c in result.candidates if c.signer.crm_user_id == signer_id for p in c.acting_for]
    directory = await load_directory(session, [signer_id])
    bar = SignatureBar(
        signer=PersonRef(crm_user_id=signer_id, full_name=directory.name(signer_id)),
        visas_for=visas_for,
        own_visa_by=[p for p in visas_for if p.crm_user_id in active and instead is None],
        other_signers=others,
        off_system_signers=off_system,
        end_replacement_by=end_by if refusable and instead is None else [],
        deputy_signs=deputy,
        holder_signs=holder,
        grant_by=[] if others or off_system or not choosable else await signing_resolve.grant_managers(session),
        choosable=choosable,
        refusable=refusable,
        message="",
    )
    return bar.model_copy(update={"message": bar_text(bar, own=False)})


async def signature_bar(
    session: AsyncSession, route: ApprovalRoute, step: ApprovalStep, signer_id: int | None = None
) -> SignatureBar | None:
    """SIGN-DEPUTY-3, the one rule behind the refusal, the card, the queue row and the notice: whoever put a visa of
    this route for an absent holder does not sign it. A visa by one's own right is no bar; a new round starts clean.
    `signer_id`: the replaced holder who takes the step over from the deputy it sits with."""
    signer_id = signer_id or step.assignee_crm_user_id
    if route.template != ApprovalTemplate.SIGNING.value or step.assignee_permission is not None or signer_id is None:
        return None
    return await _bar(session, route, signer_id, refusable=True, sits_with=step.assignee_crm_user_id)


async def _last_route(session: AsyncSession, kind: str, erp_id: int) -> ApprovalRoute | None:
    return await session.scalar(
        select(ApprovalRoute)
        .where(
            ApprovalRoute.template == ApprovalTemplate.SIGNING.value,
            ApprovalRoute.signing_snapshot["kind"].astext == kind,
            ApprovalRoute.signing_snapshot["object_id"].astext == str(erp_id),
        )
        .order_by(ApprovalRoute.round.desc())
        .limit(1)
    )


async def paper_bar(
    session: AsyncSession, kind: str, erp_id: int, version: int | None, signer_id: int
) -> SignatureBar | None:
    """The same rule for a signature recorded outside the route (on paper, by the company before sending): the visas of
    the last round of this edition. Another edition starts clean."""
    route = await _last_route(session, kind, erp_id)
    if route is None or (version is not None and (route.signing_snapshot or {}).get("version") != version):
        return None
    return await _bar(session, route, signer_id, refusable=False)


def bar_text(bar: SignatureBar, *, own: bool) -> str:
    """Why the signature is refused, who can sign and what to do; `own`: said to the barred signer himself."""

    def names(people: list[PersonRef]) -> str:
        return ", ".join(p.full_name for p in people)

    head = (
        f"Вы поставили визу за {names(bar.visas_for)} и подписать этот же документ не можете."
        if own
        else f"{bar.signer.full_name} не может подписать: сам поставил визу за {names(bar.visas_for)}."
    )
    rule = " Визу за замещаемого и подпись ставят разные люди."
    who_else = [*(p.full_name for p in bar.other_signers), *bar.off_system_signers]
    fix = ""
    if bar.deputy_signs is not None:
        return head + rule + f" Подписывает заместитель: {bar.deputy_signs.full_name}."
    if bar.holder_signs is not None:
        return head + rule + f" Подписать может {bar.holder_signs.full_name}."
    if bar.refusable:
        refuse = "Откажите в подписи" if own else f"Пусть {bar.signer.full_name} откажет в подписи"
        ways = []
        if len(bar.own_visa_by) == 1:
            ways.append(f"визу поставит сам {names(bar.own_visa_by)}")
        elif bar.own_visa_by:
            ways.append(f"визы поставят сами {names(bar.own_visa_by)}")
        if who_else:
            ways.append(f"подписантом можно выбрать: {', '.join(who_else)}")
        fix = f" {refuse}, документ отправят на подпись снова"
        fix += f": {' или '.join(ways)}." if ways else "."
        if bar.end_replacement_by:
            verb = "снимет" if len(bar.end_replacement_by) == 1 else "снимут"
            fix += f" Или {names(bar.end_replacement_by)} {verb} замещение в «Профиле»."
    elif who_else:
        fix = f" Подписантом можно выбрать: {', '.join(who_else)}."
    if not who_else and bar.choosable:
        may = f", это может {names(bar.grant_by)}" if bar.grant_by else ""
        fix += f" Другого человека с правом подписи сейчас выбрать нельзя; выдать его можно в «Правах подписи»{may}."
    return head + rule + fix


def _recorded_signer(route: ApprovalRoute, employee: Employee) -> bool:
    return (route.signing_snapshot or {}).get("recorded_signer") == employee.crm_user_id


async def visa_bars_signature(
    session: AsyncSession, route: ApprovalRoute, step: ApprovalStep | None, employee: Employee
) -> bool:
    """SIGN-DEPUTY-3: this visa, put for another, will take the signature of the same document from `employee`."""
    if route.template != ApprovalTemplate.SIGNING.value or step is None:
        return False
    if step.assignee_permission not in VISA_PERMISSIONS or _recorded_signer(route, employee):
        return False  # the recorded signer puts no visa for another, there is nothing to warn about
    snap = route.signing_snapshot or {}
    result = await signing_resolve.resolve(
        session,
        kind=snap["kind"],
        amount=_amount(snap),
        currency=snap.get("currency"),
        on_date=clock.company_date(clock.now()),
    )
    return any(c.signer.crm_user_id == employee.crm_user_id for c in [*result.candidates, *result._own_right])


async def held_by(session: AsyncSession, route: ApprovalRoute, employee: Employee) -> PersonRef | None:
    """SIGN-DEPUTY-3: the «Sign» step sits with a deputy because `employee` is replaced; returns that deputy. The
    replaced holder keeps the right and may take the signature themself."""
    today = clock.company_date(clock.now())
    absent = (
        employee.deputy_crm_user_id is not None
        and employee.deputy_from is not None
        and employee.deputy_to is not None
        and employee.deputy_from <= today <= employee.deputy_to
    )
    if route.template != ApprovalTemplate.SIGNING.value or not absent:
        return None
    steps = await approvals.load_steps(session, route.id)
    step = next((s for s in steps if s.assignee_permission is None), None)
    if step is None or step.assignee_crm_user_id in (None, employee.crm_user_id):
        return None
    snap = route.signing_snapshot or {}
    result = await signing_resolve.resolve(
        session, kind=snap["kind"], amount=_amount(snap), currency=snap.get("currency"), on_date=today
    )
    holder = next((c for c in result.candidates if c.signer.crm_user_id == step.assignee_crm_user_id), None)
    if holder is None or all(p.crm_user_id != employee.crm_user_id for p in holder.acting_for):
        return None
    return holder.signer


async def is_takeable(session: AsyncSession, employee: Employee, route_id: object) -> bool:
    try:
        route = await session.get(ApprovalRoute, uuid.UUID(str(route_id)))
    except ValueError:
        return False
    return route is not None and await held_by(session, route, employee) is not None


async def takeable_routes(session: AsyncSession, employee: Employee) -> dict[uuid.UUID, PersonRef]:
    """Open routes whose signature the replaced `employee` may take from the deputy (the signing window reads them)."""
    holders = await signing_resolve.load_holders(session, {employee.crm_user_id})
    target = signing_resolve.deputy_target(employee.crm_user_id, holders, clock.company_date(clock.now()))
    if target is None:
        return {}
    rows = await session.scalars(
        select(ApprovalRoute)
        .join(ApprovalStep, ApprovalStep.approval_id == ApprovalRoute.id)
        .where(
            ApprovalRoute.template == ApprovalTemplate.SIGNING.value,
            ApprovalRoute.status == RouteStatus.OPEN.value,
            ApprovalStep.index == ApprovalRoute.current_step,
            ApprovalStep.assignee_crm_user_id == target,
        )
    )
    found = {route.id: await held_by(session, route, employee) for route in rows}
    return {route_id: deputy for route_id, deputy in found.items() if deputy is not None}


async def waiting_on(session: AsyncSession, viewer: Employee, kind: str, erp_id: int) -> Waiting:
    """No open route: nobody is expected; the visas a deputy put on the last round stay."""
    route = await _last_route(session, kind, erp_id)
    if route is None:
        return Waiting()
    visas = await _deputy_visas(session, route)
    current = [step for step in await approvals.load_steps(session, route.id) if step.status == "current"]
    if route.status != RouteStatus.OPEN.value or not current:
        return Waiting(visas=visas)
    step = current[0]
    holder = (
        Employee.crm_user_id == step.assignee_crm_user_id
        if step.assignee_crm_user_id is not None
        else access.holds_step(step.assignee_permission or "")
    )
    rows = await session.execute(
        select(Employee.crm_user_id, Employee.full_name)
        .where(holder, Employee.is_service.is_(False))
        .order_by(Employee.full_name, Employee.crm_user_id)
    )
    people = tuple((int(uid), name) for uid, name in rows.all())
    word = "visa" if step.assignee_permission in VISA_PERMISSIONS else "sign"
    deputies: dict[int, str] = {}
    if word == "visa":  # a signature is never handed to a deputy
        for person in (await access.deputies_of(session, holder)).values():
            if person.crm_user_id not in {uid for uid, _ in people}:
                deputies[person.crm_user_id] = person.full_name
    # The same rule as `POST /approvals/{id}/decision` and the approval card (`approvals_read.present`).
    mine = await approvals.may_decide(session, viewer, route.id, step.index) and (
        step.assignee_crm_user_id == viewer.crm_user_id or await access.may_call_decision(session, viewer)
    )
    taken = word == "sign" and await held_by(session, route, viewer) is not None
    return Waiting(
        step=word,
        people=people,
        deputies=tuple(sorted(deputies.items(), key=lambda d: (d[1], d[0]))),
        approval_id=route.id if mine or taken else None,
        block=None if taken else await step_block(session, route, step, viewer),
        bar=await signature_bar(session, route, step, viewer.crm_user_id if taken else None),
        visas=visas,
    )


async def _supersede(session: AsyncSession, bus: AsyncBus, route: ApprovalRoute, version: int | None) -> None:
    for step in await approvals.load_steps(session, route.id):
        if step.status in ("current", "pending"):
            step.status = "skipped"
    route.status, route.current_step, route.closed_at = RouteStatus.RETURNED.value, None, clock.now()
    await task_notices.route_closed(session, bus, route)
    await journal.record(
        session,
        "approval.superseded",
        by=None,
        approval_id=route.id,
        comment=f"заменён версией {version}",
        version=route.round,
    )


#: Final ERP statuses of a project document (`project_documents.source_of`): nobody signs it any more (FR-30).
FINAL_STATUSES: dict[str, frozenset[str]] = {
    "contract": frozenset({"signed", "rejected", "cancelled"}),
    "invoice": frozenset({"cancelled"}),  # a paid invoice may still be signed
    "act": frozenset({"signed", "cancelled"}),
}


def _asked_at(route: ApprovalRoute) -> dt.datetime:
    """When ERP asked for this route (ERP clock); routes opened before the snapshot kept it — when they were opened."""
    asked = (route.signing_snapshot or {}).get("requested_at")
    return dt.datetime.fromisoformat(asked) if asked else route.created_at


async def withdraw_finished(
    session: AsyncSession, kind: str, erp_id: int, status: str, *, moment: dt.datetime, bus: AsyncBus | None = None
) -> int:
    """Plan 0.7 (FR-30): the document was signed, accepted or cancelled in ERP — its open «Sign» route closes.

    Otherwise the signer keeps «Ждут вашей подписи» for a document that is already done. A status speaks about the
    edition that existed at its `moment`: a route ERP asked for later stays open. Idempotent: a closed route is not
    touched; returns how many routes were closed.
    """
    if status not in FINAL_STATUSES.get(kind, frozenset()):
        return 0
    closed = 0
    for route in await _routes_of(session, {"kind": kind, "object_id": erp_id}):
        if route.status != RouteStatus.OPEN.value or _asked_at(route) > moment:
            continue
        comment = f"{_TITLES.get(kind, kind)} уже в статусе «{status}» в ERP — подпись не нужна"
        await _withdraw(session, bus, route, comment)
        closed += 1
    if closed:
        log.info("commercial_signing_withdrawn", kind=kind, erp_id=erp_id, status=status, routes=closed)
    return closed


async def _withdraw(session: AsyncSession, bus: AsyncBus | None, route: ApprovalRoute, comment: str) -> None:
    """Close an open route that nobody has to decide any more: the steps, the task notice and the journal."""
    for step in await approvals.load_steps(session, route.id):
        if step.status in ("current", "pending"):
            step.status = "skipped"
    route.status, route.current_step, route.closed_at = RouteStatus.RETURNED.value, None, clock.now()
    await task_notices.route_closed(session, bus, route)
    await journal.record(
        session, "approval.withdrawn", by=None, approval_id=route.id, comment=comment, version=route.round
    )


#: A withdrawal that came before its request (delivery order is not guaranteed, rt-bus §5) is remembered here.
_WITHDRAWN_EARLY = "signing.withdrawn_early"


def _request_key(kind: str, erp_id: int) -> str:
    return f"{kind}:{erp_id}"


async def _lock_object(session: AsyncSession, kind: str, erp_id: int) -> None:
    """A request and its withdrawal may be processed at once, and `_routes_of` locks only the rows that already exist:
    both take this lock first, so the one that comes second sees what the first has done (SIGN-ORDER-3)."""
    await advisory_xact_lock(session, f"signing:{_request_key(kind, erp_id)}")


async def withdraw_request(session: AsyncSession, data: SigningWithdrawnEvent, *, bus: AsyncBus | None = None) -> int:
    """ERP took back its request: only the route of that edition closes. A newer edition has another version, a signed
    route is not touched, a redelivery finds nothing open. Returns how many routes were closed."""
    obj = data.object
    await _lock_object(session, obj.kind, obj.object_id)
    routes = [
        route
        for route in await _routes_of(session, {"kind": obj.kind, "object_id": obj.object_id})
        if (route.signing_snapshot or {}).get("version") == obj.version
    ]
    if not routes:
        await journal.record(
            session,
            _WITHDRAWN_EARLY,
            by=None,
            comment=_request_key(obj.kind, obj.object_id),
            version=obj.version,
        )
        return 0
    closed = 0
    for route in routes:
        if route.status == RouteStatus.OPEN.value:
            title = _TITLES.get(obj.kind, obj.kind)
            await _withdraw(session, bus, route, f"{title}: запрос подписи отозван в ERP — подпись не нужна")
            closed += 1
    if closed:
        log.info("commercial_signing_withdrawn", kind=obj.kind, erp_id=obj.object_id, reason=data.reason)
    return closed


async def _withdrawn_before(session: AsyncSession, kind: str, erp_id: int, version: int | None) -> bool:
    if version is None:
        return False
    found = await session.execute(
        select(JournalEntry.id)
        .where(
            JournalEntry.action == _WITHDRAWN_EARLY,
            JournalEntry.version == version,
            JournalEntry.comment == _request_key(kind, erp_id),
        )
        .limit(1)
    )
    return found.scalar_one_or_none() is not None


def _overtaken(routes: list[ApprovalRoute], asked_at: dt.datetime) -> bool:
    """Delivery order is not guaranteed (rt-bus §5): a route asked for later than this request already exists.

    Only the stored `requested_at` counts: `created_at` is the time EDS received the request, not when ERP asked."""
    stored = ((route.signing_snapshot or {}).get("requested_at") for route in routes)
    return any(value and dt.datetime.fromisoformat(value) > asked_at for value in stored)


async def handle_signing_request(
    session: AsyncSession,
    bus: AsyncBus,
    data: SigningRequestedEvent,
    *,
    event_time: dt.datetime | None = None,
) -> dict[str, Any]:
    """Запрос подписи от ERP: открыть шаг «Подписать» или сразу отказать, если подписать некому."""
    obj = data.object
    asked_at = event_time or clock.now()
    snap: dict[str, Any] = {
        "kind": obj.kind,
        "object_id": obj.object_id,
        "number": obj.number,
        "version": obj.version,
        "amount_tiyins": obj.amount_tiyins,
        "currency": obj.currency,
        "title": obj.title,
        "deal_id": obj.deal_id,
        "requested_by": data.requested_by.crm_user_id,
        "requested_at": asked_at.isoformat(),
    }
    if data.recorded_signer is not None:
        snap["recorded_signer"] = data.recorded_signer.crm_user_id
    await _lock_object(session, obj.kind, obj.object_id)
    routes = await _routes_of(session, snap)
    if _overtaken(routes, asked_at):
        log.info("commercial_signing_overtaken", kind=obj.kind, number=obj.number, version=obj.version)
        return {"decision": "superseded"}
    if await _withdrawn_before(session, obj.kind, obj.object_id, obj.version):
        log.info("commercial_signing_withdrawn_before", kind=obj.kind, number=obj.number, version=obj.version)
        return {"decision": "withdrawn"}
    same_version = [route for route in routes if (route.signing_snapshot or {}).get("version") == obj.version]
    if any(route.status == RouteStatus.OPEN.value for route in same_version):
        log.info("commercial_signing_duplicate", kind=obj.kind, number=obj.number, version=obj.version)
        return {"decision": "pending"}

    person = data.requested_signer or data.requested_by
    fallback = {"crm_user_id": person.crm_user_id, "full_name": person.name, "position": person.position}
    if any(route.status == RouteStatus.APPROVED.value for route in same_version):
        return await _publish_rejected(session, bus, snap, fallback, "Эта версия документа уже подписана.", None)

    for route in routes:
        if route.status == RouteStatus.OPEN.value:
            await _supersede(session, bus, route, obj.version)

    today = clock.company_date(asked_at)
    amount = _amount(snap)
    resolution = await signing_resolve.resolve(
        session, kind=obj.kind, amount=amount, currency=obj.currency, on_date=today
    )
    if data.requested_signer is not None:
        check = signing_resolve.signer_check(resolution, data.requested_signer.crm_user_id)
        if not (check.allowed and check.candidate):
            words = check.message or "Нет полномочий подписать документ."
            return await _publish_rejected(session, bus, snap, fallback, words, None)
        signer_id = check.candidate.signer.crm_user_id
    elif len(resolution.candidates) + len(resolution.off_system) > 1:
        # OBL-1b: подписанта не выбирает порядок в списке — его называет отправитель (ERP передаёт `requested_signer`).
        # Считаются и держатели вне системы: настоящий подписант может быть именно тем человеком.
        names = ", ".join(
            [c.signer.full_name for c in resolution.candidates] + [o.full_name for o in resolution.off_system]
        )
        return await _publish_rejected(
            session,
            bus,
            snap,
            fallback,
            f"Подписать вправе несколько человек: {names}. Выберите подписанта и отправьте документ на подпись снова.",
            None,
        )
    elif resolution.candidates:
        (only,) = resolution.candidates  # единственный держатель — подписант без выбора
        signer_id = only.signer.crm_user_id
    elif resolution.off_system:
        names = ", ".join(o.full_name for o in resolution.off_system)
        return await _publish_rejected(
            session,
            bus,
            snap,
            fallback,
            f"Подписать вправе только люди без учётной записи ({names}): подпись ставится вне системы, "
            "оригинал вносится на карточке документа.",
            None,
        )
    else:
        words = "Нет сотрудника с полномочием подписать этот документ. Проверьте реестр."
        return await _publish_rejected(session, bus, snap, fallback, words, None)

    missing = await _missing_visa_role(session, obj.kind)
    if missing is not None:
        held = await _holders(session)
        await _publish_visas(
            session,
            bus,
            snap,
            {p: "pending" if p in held else "no_holder" for _, p, _ in DOCUMENT_VISAS.get(obj.kind, ())},
            data.requested_by.crm_user_id,
        )
        return await _publish_rejected(
            session,
            bus,
            snap,
            fallback,
            f"Нет сотрудника с ролью «{missing}»: назначьте её в «Ролях и правах», затем отправьте на подпись снова.",
            None,
        )

    # ADR-0025: визы по должности, затем «Подписать»; виза инициатора — строкой журнала, без шага.
    visas = [
        approvals.StepSpec(label, permission=permission) for label, permission, _ in DOCUMENT_VISAS.get(obj.kind, ())
    ]
    route = await approvals.open_route(
        session,
        bus,
        template=ApprovalTemplate.SIGNING,
        title=f"{_TITLES.get(obj.kind, obj.kind)} {obj.number}",
        steps=[*visas, approvals.StepSpec(SIGN_LABEL, crm_user_id=signer_id)],
        actor_id=data.requested_by.crm_user_id,
        round_no=len(routes) + 1,
        fields={"signing_snapshot": snap, "erp_deal_id": obj.deal_id},
    )
    await _publish_visas(
        session,
        bus,
        snap,
        {p: "pending" for _, p, _ in DOCUMENT_VISAS.get(obj.kind, ())},
        data.requested_by.crm_user_id,
    )
    await journal.record(
        session,
        "approval.initiator_visa",
        by=data.requested_by.crm_user_id,
        approval_id=route.id,
        comment=f"Инициатор {data.requested_by.name} согласовал, отправив на подпись",
        version=route.round,
    )
    log.info("commercial_signing_requested", kind=obj.kind, number=obj.number, route=str(route.id), signer=signer_id)
    return {"decision": "pending", "route": str(route.id)}


async def decide(
    session: AsyncSession,
    bus: AsyncBus,
    employee: Employee,
    route: ApprovalRoute,
    steps: list[ApprovalStep],
    current: ApprovalStep,
    body: DecisionIn,
) -> ApprovalRoute:
    """Виза (ADR-0025) или «Подписать»: подпись — только при действующем полномочии; отказ и возврат уходят автору
    с причиной."""
    snap = route.signing_snapshot or {}
    now = clock.now()
    if current.assignee_permission in VISA_PERMISSIONS:
        acting = await access.acting_on_behalf(
            session, employee, permission=current.assignee_permission, template=route.template
        )
        on_behalf = acting.on_behalf_of.crm_user_id if acting.on_behalf_of else None
        # SIGN-DEPUTY-3, the other order: the recorded signer puts no visa for another
        if acting.on_behalf_of and body.decision is Decision.APPROVE and _recorded_signer(route, employee):
            holder = acting.on_behalf_of.full_name
            raise conflict(
                "recorded_signer_visa",
                f"Вы записаны подписантом этого договора и визу за {holder} поставить не можете. Визу за замещаемого "
                f"и подпись ставят разные люди. Визу поставит сам {holder} или другой заместитель: {holder} "
                "назначает его в «Профиле».",
            )
        result = await approvals.complete_step(session, bus, employee, route, steps, current, body, on_behalf=on_behalf)
        await _publish_visas(
            session,
            bus,
            snap,
            {
                step.assignee_permission: _VISA_STEP_STATUS.get(step.status, "pending")
                for step in steps
                if step.assignee_permission in VISA_PERMISSIONS
            },
            employee.crm_user_id,
        )
        if body.decision is not Decision.APPROVE:
            # Несогласие останавливает круг (правило владельца 7): ERP получает отказ с замечанием визирующего.
            visa = {
                "crm_user_id": employee.crm_user_id,
                "full_name": employee.full_name,
                "position": employee.position or "",
            }
            note = f"{step_name(current)} — {body.comment or 'возвращено с замечанием'}"
            await _publish_rejected(session, bus, snap, visa, note, employee.crm_user_id)
        return result
    if body.decision is not Decision.APPROVE:
        result = await approvals.complete_step(session, bus, employee, route, steps, current, body)
        signer = {
            "crm_user_id": employee.crm_user_id,
            "full_name": employee.full_name,
            "position": employee.position or "",
        }
        await _publish_rejected(session, bus, snap, signer, body.comment or "Отказ", employee.crm_user_id)
        return result

    if (bar := await signature_bar(session, route, current, employee.crm_user_id)) is not None:
        words = bar_text(bar, own=True)
        bar = bar.model_copy(update={"message": words})
        raise conflict(bar.reason, words, signature_bar=bar.model_dump(mode="json"))
    check = await signing_resolve.check_signer(
        session,
        employee.crm_user_id,
        kind=snap["kind"],
        amount=_amount(snap),
        currency=snap.get("currency"),
        on_date=clock.company_date(now),
    )
    if not (check.allowed and check.candidate):
        raise conflict("no_signing_authority", check.message or "Нет действующего полномочия на подпись.")

    result = await approvals.complete_step(session, bus, employee, route, steps, current, body)
    candidate = check.candidate
    code = documents.generate_verification_code()
    data = {
        "object": _object_ref(snap),
        "decision": "signed",
        "signer": {
            "crm_user_id": candidate.signer.crm_user_id,
            "full_name": candidate.signer.full_name,
            "position": candidate.position or employee.position or "",
        },
        "authority_id": str(candidate.authority.id),
        "basis": candidate.authority.basis,
        "basis_text": candidate.basis_text,
        "verification_code": code,
        "verification_url": f"https://{get_settings().cabinet_domain}/v/{code}",
        "signed_at": now.isoformat(),
        "comment": None,
        "actor": events.actor(employee.crm_user_id),
    }
    await events.publish(bus, session, "signing.decided", data, subject=snap["number"])
    await journal.record(
        session,
        "commercial_signing.signed",
        by=employee.crm_user_id,
        approval_id=route.id,
        comment=f"Документ {snap['kind']} № {snap['number']} подписан. Код: {code}",
    )
    log.info("commercial_signing_signed", kind=snap["kind"], number=snap["number"], signer=employee.crm_user_id)
    return result

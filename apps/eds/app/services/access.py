"""Видимость объектов сотруднику (правила eds.yaml): без `registry.read` — свои документы и маршруты, где участник.

Участник маршрута — тот, кого ждёт какой-либо шаг (назначен по `crm_user_id` или держит право шага) либо кто уже
решил шаг. Автор документа видит его всегда. Чужой объект для сотрудника — `404`, существование не раскрывается.
"""

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import ColumnElement, SQLColumnExpression, and_, any_, exists, literal, not_, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app import clock
from app.models import ApprovalRoute, ApprovalStep, Document, Employee, SigningAuthority
from app.security.permissions import EdsPermission, known_permissions

# --- замещение (СЦ-9 P11, решение владельца 2026-11-21 (2)) -----------------------------------------------------------
# Заместитель на период решает шаги замещаемого: служебки, заявления, отчёты, КП, поручения, переносы срока и визы
# маршрута подписи (решение владельца 2026-12-26). Подпись (решение 2026-11-05, ADR-0024 п. 2) и подтверждение оплаты
# не переходят: у них своё полномочие и свой экран.
DEPUTY_TEMPLATE_BLOCKED = "signing"
DEPUTY_PERMISSION_BLOCKED = EdsPermission.PAYMENTS_CONFIRM.value
# Права шагов визы маршрута подписи (ADR-0025): шаг «любой с правом», а не личная подпись.
VISA_PERMISSIONS = (EdsPermission.APPROVALS_VISA_FINANCE.value, EdsPermission.APPROVALS_VISA_LEGAL.value)
DEPUTY_PERMISSIONS = (EdsPermission.MEMOS_APPROVE.value, EdsPermission.APPROVALS_DECIDE.value, *VISA_PERMISSIONS)
# Кто вообще вправе вызвать `POST /approvals/{id}/decision`: права маршрута и заместитель на период.
# Карточка и очередь показывают `can_decide` только им, иначе «Решить» ведёт в 403 (F9).
DECIDER_PERMISSIONS = (
    EdsPermission.MEMOS_APPROVE,
    EdsPermission.APPROVALS_DECIDE,
    EdsPermission.PAYMENTS_CONFIRM,
    EdsPermission.APPROVALS_VISA_FINANCE,
    EdsPermission.APPROVALS_VISA_LEGAL,
)
INSTRUCTION = "instruction"  # вид шага «поручение или перенос срока» для `acting_on_behalf`


def deputy_today() -> date:
    return clock.company_date(clock.now())


@dataclass(frozen=True)
class Acting:
    """Ответ «от чьего имени сотрудник вправе действовать на шаге»: `allowed` и, если не за себя, замещаемый."""

    allowed: bool
    on_behalf_of: Employee | None = None


REFUSED = Acting(False)
SELF = Acting(True)


def _kind_transferable(template: str | None, permission: str | None) -> bool:
    if permission in VISA_PERMISSIONS:  # виза переходит, сама «Подписать» (шаг на человека) — нет
        return True
    return template != DEPUTY_TEMPLATE_BLOCKED and permission != DEPUTY_PERMISSION_BLOCKED


async def covered_employees(session: AsyncSession, employee: Employee, today: date | None = None) -> list[Employee]:
    """Сотрудники, которых `employee` сегодня замещает (период включительно, дата компании). Замещаемый может быть
    отключён (RESP-3b): заместитель продолжает вести его дела, пока период не кончился (одно правило везде)."""
    day = today or deputy_today()
    rows = await session.execute(
        select(Employee)
        .where(
            Employee.deputy_crm_user_id == employee.crm_user_id,
            Employee.deputy_from <= day,
            Employee.deputy_to >= day,
        )
        .order_by(Employee.crm_user_id)
    )
    return list(rows.scalars().all())


async def acting_on_behalf(
    session: AsyncSession,
    employee: Employee,
    *,
    owner: int | None = None,
    permission: str | None = None,
    template: str | None = None,
    today: date | None = None,
    covered: list[Employee] | None = None,
) -> Acting:
    """Единая точка: от чьего имени `employee` вправе решить шаг сегодня.

    Шаг задан исполнителем (`owner`, crm_user_id) или правом (`permission`); `template` — вид маршрута (`signing`) или
    `INSTRUCTION`. Себя — если шаг его; иначе замещаемый, чей шаг это и чей вид шага переходит. Подпись и оплата —
    отказ всегда. `covered` — заранее загруженный список замещаемых (для списков, без запроса на строку).
    """
    if owner == employee.crm_user_id or (
        permission is not None and permission in known_permissions(employee.permissions_eds)
    ):
        return SELF
    if not _kind_transferable(template, permission):
        return REFUSED
    for replaced in covered if covered is not None else await covered_employees(session, employee, today):
        if owner is not None and owner == replaced.crm_user_id:
            return Acting(True, replaced)
        if (  # шаг «любой с правом»: права у отключённого нет — заместитель по праву за него не решает (кроме визы)
            permission is not None
            and (replaced.is_active or permission in VISA_PERMISSIONS)
            and permission in DEPUTY_PERMISSIONS
            and permission in known_permissions(replaced.permissions_eds)
        ):
            return Acting(True, replaced)
    return REFUSED


async def ended_replacement(
    session: AsyncSession, employee: Employee, route_id: object, today: date | None = None
) -> Employee | None:
    """Держатель визы, которую `employee` ставил бы замещающим, но замещение уже кончилось (SIGN-DEPUTY-1):
    отказ называет его. Замещение, снятое досрочно, следа не оставляет — `None`."""
    try:
        route_uuid = route_id if isinstance(route_id, uuid.UUID) else uuid.UUID(str(route_id))
    except ValueError:
        return None
    permission = await session.scalar(
        select(ApprovalStep.assignee_permission)
        .join(ApprovalRoute, ApprovalRoute.id == ApprovalStep.approval_id)
        .where(ApprovalRoute.id == route_uuid, ApprovalRoute.status == "open", ApprovalStep.status == "current")
    )
    if permission is None or permission not in VISA_PERMISSIONS:
        return None
    if (await acting_on_behalf(session, employee, permission=permission, template="signing", today=today)).allowed:
        return None
    former = await session.execute(
        select(Employee)
        .where(
            Employee.deputy_crm_user_id == employee.crm_user_id,
            Employee.deputy_to < (today or deputy_today()),
            Employee.is_active.is_(True),  # a disabled holder puts no visa: do not send the deputy to him
        )
        .order_by(Employee.deputy_to.desc(), Employee.crm_user_id)
    )
    return next((e for e in former.scalars() if permission in known_permissions(e.permissions_eds)), None)


async def may_call_decision(session: AsyncSession, employee: Employee) -> bool:
    """Право вызвать решение (зеркало зависимости `Decider`): одно из `DECIDER_PERMISSIONS` или замещение."""
    if {p.value for p in DECIDER_PERMISSIONS} & set(employee.permissions_eds):
        return True
    return bool(await covered_employees(session, employee))


async def is_step_addressee(session: AsyncSession, employee: Employee, route_id: object) -> bool:
    """Текущий шаг открытого маршрута назначен сотруднику лично (а не «любому с правом»)."""
    try:
        route_uuid = route_id if isinstance(route_id, uuid.UUID) else uuid.UUID(str(route_id))
    except ValueError:
        return False
    found = await session.execute(
        select(ApprovalStep.index)
        .join(ApprovalRoute, ApprovalRoute.id == ApprovalStep.approval_id)
        .where(
            ApprovalRoute.id == route_uuid,
            ApprovalRoute.status == "open",
            ApprovalStep.index == ApprovalRoute.current_step,
            ApprovalStep.assignee_crm_user_id == employee.crm_user_id,
        )
    )
    return found.scalar_one_or_none() is not None


def has(employee: Employee, permission: EdsPermission) -> bool:
    return permission.value in known_permissions(employee.permissions_eds)


def _deputy_step(employee: Employee) -> ColumnElement[bool]:
    """Шаг замещаемого, который решает заместитель (зеркало `acting_on_behalf`): не подпись и не оплата; виза — да."""
    replaced = aliased(Employee)
    today = deputy_today()
    route, document = aliased(ApprovalRoute), aliased(Document)
    foreign_own = (
        select(1)
        .where(document.id == route.document_id, document.author_crm_user_id == replaced.crm_user_id)
        .correlate(route, replaced)
    )
    # документ замещаемого решает он сам или никто: заместитель не решает «свою» служебку за него
    transferable_route = (
        select(route.id).where(route.template != DEPUTY_TEMPLATE_BLOCKED, ~exists(foreign_own)).correlate(replaced)
    )
    return exists(
        select(1).where(
            replaced.deputy_crm_user_id == employee.crm_user_id,
            replaced.deputy_from <= today,
            replaced.deputy_to >= today,
            or_(
                ApprovalStep.approval_id.in_(transferable_route),
                ApprovalStep.assignee_permission.in_(VISA_PERMISSIONS),
            ),
            or_(
                ApprovalStep.assignee_crm_user_id == replaced.crm_user_id,
                and_(
                    or_(replaced.is_active.is_(True), ApprovalStep.assignee_permission.in_(VISA_PERMISSIONS)),
                    ApprovalStep.assignee_permission.in_(DEPUTY_PERMISSIONS),
                    ApprovalStep.assignee_permission == any_(replaced.permissions_eds),
                ),
            ),
        )
    )


def has_deputy_today() -> ColumnElement[bool]:
    """У строки `Employee` сегодня действует замещение, и заместитель может действовать: активен и не служебный."""
    deputy = aliased(Employee)
    today = deputy_today()
    return and_(
        Employee.deputy_from <= today,
        Employee.deputy_to >= today,
        exists(
            select(1).where(
                deputy.crm_user_id == Employee.deputy_crm_user_id,
                deputy.is_active.is_(True),
                deputy.is_service.is_(False),
            )
        ),
    )


def holds_step(permission: str) -> ColumnElement[bool]:
    """Кто держит шаг «любой с правом»: активный держатель, а у визы — и отсутствующий (отключённый) с заместителем."""
    active: ColumnElement[bool] = Employee.is_active.is_(True)
    if permission in VISA_PERMISSIONS:
        active = or_(active, has_deputy_today())
    return and_(active, Employee.is_service.is_(False), literal(permission) == any_(Employee.permissions_eds))


async def deputies_of(session: AsyncSession, holders: ColumnElement[bool]) -> dict[int, Employee]:
    """{держатель: его действующий сегодня заместитель} для сотрудников по условию `holders`."""
    deputy = aliased(Employee)
    rows = await session.execute(
        select(Employee.crm_user_id, deputy)
        .join(deputy, deputy.crm_user_id == Employee.deputy_crm_user_id)
        .where(holders, has_deputy_today())
    )
    return {int(holder): person for holder, person in rows.all()}


def step_is_mine(employee: Employee) -> ColumnElement[bool]:
    """Шаг ждёт этого сотрудника: назначен ему, он держит право шага или он замещает того, кому шаг назначен."""
    return or_(
        ApprovalStep.assignee_crm_user_id == employee.crm_user_id,
        ApprovalStep.assignee_permission.in_(known_permissions(employee.permissions_eds)),
        _deputy_step(employee),
    )


def step_open_to(employee: Employee) -> ColumnElement[bool]:
    """Шаг вправе решить сотрудник: он «мой» и это не разделение обязанностей наоборот.

    Автор документа не решает шаг по своему документу, если есть кому другому: шаг на него самого — никогда;
    шаг «любой с правом X» — пока в проекции есть другой активный держатель X. Единственный держатель (директор
    без заместителя) решает свои документы сам. Для КП автора нет — ограничение не действует.
    """
    own_document = exists(
        select(1).where(Document.id == ApprovalRoute.document_id, Document.author_crm_user_id == employee.crm_user_id)
    )
    other_holder = exists(
        select(1).where(
            Employee.is_active.is_(True),
            Employee.is_service.is_(False),
            Employee.crm_user_id != employee.crm_user_id,
            ApprovalStep.assignee_permission == any_(Employee.permissions_eds),
        )
    )
    blocked = and_(own_document, or_(ApprovalStep.assignee_crm_user_id.is_not(None), other_holder))
    return and_(step_is_mine(employee), not_(blocked))


def participates_in(employee: Employee) -> ColumnElement[bool]:
    """Строка шага связывает сотрудника с маршрутом: ждали его или он решил."""
    return or_(step_is_mine(employee), ApprovalStep.decided_by == employee.crm_user_id)


def holds_letter_authority(
    crm_user_id: SQLColumnExpression[int] | int,
    on_date: date | None = None,
    *,
    amount: SQLColumnExpression[Any] | None = None,
    currency: SQLColumnExpression[Any] | None = None,
) -> ColumnElement[bool]:
    """Действующее на `on_date` (день компании, не БД) полномочие подписи «исходящее письмо» — то же условие, что у
    `signing_resolve._problem`: не отозвано, началось, не кончилось, сумма документа не выше лимита в той же валюте
    (документ без суммы лимит не проверяет). `amount`/`currency` — колонки документа; без них лимит не учитывается."""
    day = on_date or deputy_today()
    conditions: list[ColumnElement[bool]] = [
        SigningAuthority.crm_user_id == crm_user_id,
        SigningAuthority.revoked_at.is_(None),
        SigningAuthority.valid_from <= day,
        or_(SigningAuthority.valid_to.is_(None), SigningAuthority.valid_to >= day),
        literal("letter_out") == any_(SigningAuthority.kinds),
    ]
    if amount is not None and currency is not None:
        conditions.append(
            or_(
                SigningAuthority.limit_amount.is_(None),
                amount.is_(None),
                and_(SigningAuthority.limit_currency == currency, amount <= SigningAuthority.limit_amount),
            )
        )
    return exists(select(1).where(*conditions))


def signer_handed_draft(employee: Employee, on_date: date | None = None) -> ColumnElement[bool]:
    """Письмо, переданное на подпись, видит тот, кому его поручают: действующий для ЭТОГО документа держатель
    полномочия на «исходящее письмо» (включая выбранного подписанта, пока он им остаётся) — даже без `letters.register`
    и `letters.read`. Круг тот же, что у подбора подписанта (`signing_resolve`): отозванное, не начавшееся, истёкшее
    полномочие и сумма выше лимита доступа не дают. Чужие черновики и не переданные на подпись закрыты."""
    return and_(
        Document.kind == "letter_out",
        Document.registration_requested_at.is_not(None),
        Document.status.in_(("draft", "returned")),
        holds_letter_authority(employee.crm_user_id, on_date, amount=Document.amount, currency=Document.currency),
    )


def document_visible(employee: Employee) -> ColumnElement[bool]:
    """Условие видимости для запроса по `Document` — один предикат для реестра, `/documents`, карточки и файлов (D1-10).

    Не шире прав на вид документа, даже у держателя `registry.read`: чужой черновик (`draft`) видит только автор
    (черновик письма, переданный на регистрацию, — ещё держатель `letters.register`), чужое исходящее письмо
    (`letter_out`) — только с `letters.read`. Дальше: `registry.read` — остальное видно, иначе — автор, участник
    маршрута, получатель копии (пункт 1.6) или делопроизводитель переданного ему письма.
    """
    mine = Document.author_crm_user_id == employee.crm_user_id
    # P4, B-P8B-4: черновик письма, переданный на регистрацию, видит держатель `letters.register`.
    handed_over = (
        and_(Document.kind == "letter_out", Document.registration_requested_at.is_not(None))
        if has(employee, EdsPermission.LETTERS_REGISTER)
        else literal(False)
    )
    not_foreign_draft = or_(Document.status != "draft", mine, handed_over)
    # Своё письмо автор видит и без `letters.read` (исполнитель готовит ответ, P4).
    letters_ok = true() if can_read_letters(employee) else or_(Document.kind != "letter_out", mine)
    base = and_(not_foreign_draft, letters_ok)
    signer = signer_handed_draft(employee)
    if has(employee, EdsPermission.REGISTRY_READ):
        return or_(base, signer)
    in_route = exists(
        select(1)
        .select_from(ApprovalStep)
        .join(ApprovalRoute, ApprovalRoute.id == ApprovalStep.approval_id)
        .where(ApprovalRoute.document_id == Document.id, participates_in(employee))
    )
    # Пункт 1.6: получатель копии видит документ (не решает).
    watching = Document.watchers.contains([employee.crm_user_id])
    return or_(and_(base, or_(mine, in_route, handed_over, watching)), signer)


def route_administrator(employee: Employee) -> bool:
    """Держатель права администрирования: единственное административное право EDS — `bus.manage` (раздел `admin`
    уровня `full`). Он видит любой маршрут; отдельного права «администрировать маршруты» в каталоге нет."""
    return has(employee, EdsPermission.BUS_MANAGE)


def route_visible(employee: Employee) -> ColumnElement[bool]:
    """Условие видимости для запроса по `ApprovalRoute` (ACCESS-0, случай A): подробности маршрута — шаги, исполнители,
    визы, снимок КП — получают участник маршрута, автор документа и администратор (`route_administrator`); маршрут КП
    без документа — как прежде, держатель `registry.read` (маржа скрыта). Маршрут подписи документа ERP
    (`signing`, CONTRACT-SIGN-1) открыт участникам и тому, кто отправил документ на подпись: документа EDS у него тоже
    нет, но через него показывают клиента и сам документ, и одного `registry.read` для этого мало.

    Держатель `registry.read` или `letters.read` видит документ и строку реестра (`route_in_registry`), но не маршрут:
    для него это `404`, как и для постороннего.
    """
    if route_administrator(employee):
        return true()
    participant = exists(select(1).where(ApprovalStep.approval_id == ApprovalRoute.id, participates_in(employee)))
    author = exists(
        select(1).where(Document.id == ApprovalRoute.document_id, Document.author_crm_user_id == employee.crm_user_id)
    )
    initiator = and_(
        ApprovalRoute.template == "signing",
        ApprovalRoute.signing_snapshot["requested_by"].astext == str(employee.crm_user_id),
    )
    # КП (маршрут без документа и автора) — как прежде, с `registry.read`; маржа и снимок скрыты от не решающих.
    quote_seen = and_(ApprovalRoute.template == "quote", literal(has(employee, EdsPermission.REGISTRY_READ)))
    return or_(participant, author, initiator, quote_seen)


def route_in_registry(employee: Employee) -> ColumnElement[bool]:
    """Строка маршрута в реестре «Все документы» (только название, статус и объект, без шагов): как раньше, маршрут
    документа — если виден документ. Подробности маршрута открывает `route_visible`."""
    document_seen = exists(
        select(1).where(Document.id == ApprovalRoute.document_id, document_visible(employee)),
    )
    return or_(route_visible(employee), document_seen)


def route_of_document_visible(employee: Employee, document: Document) -> ColumnElement[bool]:
    """Подробности маршрутов этого документа (решения, согласующие, ссылка на маршрут) видит тот же круг, что и сам
    маршрут: автор, участник любого маршрута документа, администратор."""
    if route_administrator(employee) or document.author_crm_user_id == employee.crm_user_id:
        return true()
    return exists(
        select(1)
        .select_from(ApprovalStep)
        .join(ApprovalRoute, ApprovalRoute.id == ApprovalStep.approval_id)
        .where(ApprovalRoute.document_id == document.id, participates_in(employee))
    )


async def can_view_document(session: AsyncSession, employee: Employee, document_id: uuid.UUID) -> bool:
    row = await session.execute(select(Document.id).where(Document.id == document_id, document_visible(employee)))
    return row.scalar_one_or_none() is not None


async def can_view_route(session: AsyncSession, employee: Employee, route_id: uuid.UUID) -> bool:
    row = await session.execute(select(ApprovalRoute.id).where(ApprovalRoute.id == route_id, route_visible(employee)))
    return row.scalar_one_or_none() is not None


def can_read_letters(employee: Employee) -> bool:
    return has(employee, EdsPermission.LETTERS_READ)


def can_read_project_documents(employee: Employee) -> bool:
    """Договоры, счета и акты проектов (проекция ERP, D2-5) видит держатель `registry.read`; остальным их нет совсем."""
    return has(employee, EdsPermission.REGISTRY_READ)


__all__ = [
    "INSTRUCTION",
    "REFUSED",
    "SELF",
    "VISA_PERMISSIONS",
    "Acting",
    "acting_on_behalf",
    "can_read_letters",
    "can_read_project_documents",
    "can_view_document",
    "can_view_route",
    "covered_employees",
    "deputies_of",
    "document_visible",
    "ended_replacement",
    "has",
    "has_deputy_today",
    "holds_step",
    "participates_in",
    "route_administrator",
    "route_in_registry",
    "route_of_document_visible",
    "route_visible",
    "step_is_mine",
    "step_open_to",
]

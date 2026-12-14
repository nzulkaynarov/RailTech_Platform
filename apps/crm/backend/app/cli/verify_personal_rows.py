"""Сверка «личные строки прав = наборы» (ДОСТ-2, ADR-0033 п. 8); только чтение.

    python -m app verify-personal-rows

До переноса: строки системных наборов в базе равны каталогу (иначе casbin и ERP, читающие базу, и
`/me` с шиной, читающие каталог, расходились бы). После переноса: у каждого сотрудника с наборами
личная строка даёт те же действующие права по всем каналам (пары casbin, базовая роль CRM, роль и
права ERP, права EDS, опубликованные разделы, матрица и поля, обязательность второго фактора).
Код возврата 1 — есть расхождения. Годится для копии прода и для прода в режиме чтения.
"""

import sys
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bus import snapshots
from app.container import get_container
from app.domain import second_factor_policy as policy
from app.domain.platform_roles import crm_policies, derive_access, erp_access_for, role_subject
from app.domain.platform_roles_generated import (
    ROLE_ACCESS,
    ROLE_RESTRICTED_FIELDS,
    SYSTEM_ROLE_CODES,
)
from app.models.auth import AuditLog, User
from app.models.platform_roles import PlatformRole
from app.repositories import platform_roles as repo
from app.services.user_platform import grants_of


@dataclass(frozen=True, slots=True)
class Channels:
    """Действующие права сотрудника по каналам (всё, что читают CRM, BFF, ERP и EDS)."""

    casbin: frozenset[tuple[str, str]]
    crm_role: str
    erp_role: str
    erp_permissions: tuple[str, ...]
    eds: tuple[str, ...]
    sections: dict[str, str]
    access: dict[str, str]
    fields: tuple[str, ...]
    second_factor: bool


def channels_of(
    roles: Sequence[PlatformRole],
    casbin: frozenset[tuple[str, str]],
    *,
    is_owner: bool,
    is_active: bool = True,
) -> Channels:
    """Каналы по строкам (`roles` — наборы или личная строка) и их правилам casbin."""
    derived = derive_access(grants_of(roles))
    erp = erp_access_for(grants_of(roles), is_owner=is_owner)
    return Channels(
        casbin=casbin,
        crm_role=derived.crm_role,
        erp_role=erp.role,
        erp_permissions=tuple(erp.permissions),
        eds=tuple(snapshots.eds_permissions(roles, is_active=is_active)),
        sections=snapshots.catalog_sections(roles, is_active=is_active),
        access=dict(derived.access),
        fields=derived.restricted_fields,
        second_factor=policy.factor_required(dict(derived.access), is_active=is_active),
    )


def catalog_drift(system_rows: Sequence[PlatformRole]) -> list[str]:
    """Строки системных наборов, не равные каталогу."""
    problems: list[str] = []
    for role in system_rows:
        if role.code not in SYSTEM_ROLE_CODES:
            continue
        if (dict(role.access), list(role.restricted_fields)) != (
            dict(ROLE_ACCESS[role.code]),
            list(ROLE_RESTRICTED_FIELDS[role.code]),
        ):
            problems.append(f"system role {role.code} differs from the catalog")
    return problems


async def verify(session: AsyncSession) -> list[str]:
    """Расхождения (пусто — всё сходится)."""
    roles = await repo.list_roles(session, include_personal=True)
    problems = catalog_drift([r for r in roles if r.is_system])
    rules = await repo.policy_rows(session)
    users = (await session.scalars(select(User).order_by(User.id))).all()
    set_links_by_user = await repo.set_links_by_user(session)
    # Строки, правленные вручную (`PUT /users/{id}/access`), по замыслу расходятся с наборами:
    # сверка с наборами к ним не применяется (журнал `user.access.update`)
    manual = set(
        (
            await session.scalars(
                select(AuditLog.entity_id).where(
                    AuditLog.action == "user.access.update", AuditLog.entity_type == "user"
                )
            )
        ).all()
    )
    for user in users:
        if str(user.id) in manual:
            continue
        sets = set_links_by_user.get(user.id, [])
        personal_ids = await repo.personal_ids_of_user(session, user.id)
        if not sets:
            if personal_ids:
                problems.append(f"user {user.id}: personal row without sets")
            continue
        if len(personal_ids) != 1:
            problems.append(f"user {user.id}: expected one personal row, got {len(personal_ids)}")
            continue
        personal = next(r for r in roles if r.id == personal_ids[0])
        owner_before = any(r.code == "ADMIN" for r in sets)
        if bool(user.is_platform_owner) != owner_before:
            problems.append(f"user {user.id}: owner mark differs from the ADMIN set")
        before = channels_of(
            sets,
            frozenset(pair for r in sets for pair in rules.get(role_subject(r.id), set())),
            is_owner=owner_before,
            is_active=user.is_active,
        )
        after = channels_of(
            [personal],
            frozenset(rules.get(role_subject(personal.id), set())),
            is_owner=bool(user.is_platform_owner),
            is_active=user.is_active,
        )
        for name in Channels.__slots__:
            if getattr(before, name) != getattr(after, name):
                problems.append(f"user {user.id}: channel {name} differs")
        if before.casbin != crm_policies(before.access):
            problems.append(f"user {user.id}: casbin rules differ from the matrix")
    return problems


async def run() -> int:
    container = get_container()
    try:
        async with container.session_factory() as session:
            problems = await verify(session)
    finally:
        await container.aclose()
    for line in problems:
        sys.stdout.write(line + "\n")
    sys.stdout.write(f"Расхождений: {len(problems)}.\n")
    return 1 if problems else 0

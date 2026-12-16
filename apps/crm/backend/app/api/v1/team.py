"""Сотрудники для выбора (SPEC §10.1; D1-8, B-007): кому передать лида, исполнители раздела.

`GET /team` без параметров — активные менеджеры и админы (базовая роль CRM): кому передать лида и
имена авторов в ленте переписки; право `leads:read` или `chats:read` (B-D18-1).
`GET /team?section=<раздел>&level=full|read` — активные сотрудники, у которых
объединение матриц ролей даёт раздел каталога на уровне (зона резолюции, визы): право — чтение
сотрудников по каталогу (`users:read`, раздел `admin` не ниже чтения), как у директора. Список
раскрывает, у кого какой раздел, поэтому открыт тем, кто и так видит сотрудников; ответ — только id,
имя, инициалы и должность, без почты, телефона и ролей.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from app.api.deps import ContainerDep, PrincipalDep, get_rbac, require
from app.api.v1.me import Settled
from app.domain.errors import ForbiddenError, ValidationFailedError
from app.schemas.leads import TeamMember
from app.security.principal import Principal
from app.security.rbac import Rbac
from app.services import team as team_service

router = APIRouter(prefix="/api/v1", tags=["leads"])

SECTION_DESCRIPTION = (
    "Раздел каталога (`erp.calc.goods`, `eds.payments`, …): сотрудники с этим разделом. "
    "Нужен `level`. "
    "Право — чтение сотрудников (`users:read`, раздел `admin` не ниже чтения); без `section` — "
    "`leads:read` или `chats:read`. Раздела нет в каталоге — 422."
)

_leads_reader = require("leads", "read")
_chats_reader = require("chats", "read")
_directory_reader = require("users", "read")


async def team_reader(
    principal: PrincipalDep,
    rbac: Annotated[Rbac, Depends(get_rbac)],
    section: Annotated[str | None, Query(max_length=64, description=SECTION_DESCRIPTION)] = None,
) -> Principal:
    """Право зависит от режима: список для передачи и имена ленты — `leads:read` или `chats:read`,
    по разделу — `users:read`."""
    if section is not None:
        return await _directory_reader(principal, rbac)
    try:
        return await _leads_reader(principal, rbac)
    except ForbiddenError:
        if not rbac.allowed(principal.rbac_roles, "chats", "read", principal.platform_role_ids):
            raise
    return await _chats_reader(principal, rbac)


@router.get("/team", response_model=list[TeamMember])
async def team(
    principal: Annotated[Principal, Depends(team_reader)],
    container: ContainerDep,
    section: Annotated[str | None, Query(max_length=64, description=SECTION_DESCRIPTION)] = None,
    level: Annotated[
        Literal["full", "read"] | None,
        Query(description="Уровень раздела не ниже: `full` или `read` (`full` ⊇ `read`)."),
    ] = None,
    for_lead: Annotated[
        int | None,
        Query(
            ge=1,
            description="Лид, которого передают (без `section`): держателю зоны, передающему лида "
            "человека своей зоны, — только люди его зон и он сам; остальным — список без него.",
        ),
    ] = None,
) -> list[TeamMember]:
    """Менеджеры и админы (без `section`) либо сотрудники раздела каталога (с `section`)."""
    if (section is None) != (level is None):
        raise ValidationFailedError(
            "section and level are given together", field="level" if section else "section"
        )
    async with container.session_factory() as session:
        if section is None or level is None:
            if for_lead is not None:
                return await team_service.hand_over_candidates(session, principal, for_lead)
            return await team_service.workers(session)
        return await team_service.by_section(session, section, level)


@router.get("/team/granters", response_model=list[TeamMember])
async def granters(_: Settled, container: ContainerDep) -> list[TeamMember]:
    """Кто выдаёт возможности: действующие сотрудники с `admin` на изменение (ДОСТ-1).
    Служебных учётных записей в списке нет.

    Любому сотруднику: имя и должность тех, к кому идти; ролей, почты и телефона нет.
    """
    async with container.session_factory() as session:
        return await team_service.by_section(session, "admin", "full", skip_service=True)


@router.get("/team/holders", response_model=list[TeamMember])
async def holders(
    _: Settled,
    container: ContainerDep,
    section: Annotated[
        str, Query(max_length=64, description="Раздел каталога (`eds.payments`, …).")
    ],
    level: Annotated[
        Literal["full", "read"], Query(description="Уровень раздела не ниже: `full` или `read`.")
    ],
) -> list[TeamMember]:
    """Кто может это сделать (ACCESS-HINT): активные сотрудники с разделом на уровне, без служебных.

    Любому сотруднику: имя и должность тех, к кому идти после отказа; ролей, почты и телефона нет.
    Раздела нет в каталоге — 422; никто не держит — пустой список.
    """
    async with container.session_factory() as session:
        return await team_service.holders(session, section, level)

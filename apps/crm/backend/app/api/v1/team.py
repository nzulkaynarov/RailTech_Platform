"""Сотрудники для выбора (SPEC §10.1; D1-8, B-007): кому передать лида, исполнители раздела.

`GET /team` без параметров — активные менеджеры и админы (базовая роль CRM): кому передать лида и
имена авторов в ленте переписки; право `leads:read` или `chats:read` (B-D18-1).
`GET /team?section=<раздел>&level=full|read` — активные сотрудники, у которых
объединение матриц ролей даёт раздел каталога на уровне (зона резолюции, визы): право — чтение
сотрудников по каталогу (`users:read`, раздел `admin` не ниже чтения), как у директора. Список
раскрывает, у кого какой раздел, поэтому открыт тем, кто и так видит сотрудников; ответ — только id,
имя, инициалы и должность, без почты, телефона и ролей.
`GET /team/holders?section&level` (ACCESS-HINT) — кто может то, в чём отказано. Правило
(решение лида, DECISIONS записывает он): отказанный сотрудник видит имя и должность (без
контактов) тех, кто держит раздел, в котором ему отказано; по разделу, который у него
есть, ответа нет (403) — иначе обход всех
ключей и уровней рисует карту прав компании. В списке нет самого вызывающего, владельца платформы и
служебных учётных записей; широкие администраторы идут последними.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import ContainerDep, PrincipalDep, get_rbac, require
from app.api.v1.me import Settled
from app.domain.errors import ForbiddenError, ValidationFailedError
from app.repositories import leads as leads_repo
from app.schemas.leads import TeamMember
from app.security.principal import Principal
from app.security.rbac import Rbac
from app.services import lead_close_access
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
                lead = await leads_repo.get_lead(session, for_lead)
                zone_only = lead is not None and await lead_close_access.holds_owner_zone(
                    session, lead, principal
                )
                return await team_service.hand_over_candidates(session, principal, zone_only)
            return await team_service.workers(session)
        return await team_service.by_section(session, section, level)


@router.get("/team/granters", response_model=list[TeamMember])
async def granters(
    me: Settled,
    container: ContainerDep,
    section: Annotated[
        str | None,
        Query(max_length=64, description="Раздел, который нужно выдать (вместе с `level`)."),
    ] = None,
    level: Annotated[
        Literal["full", "read"] | None, Query(description="Уровень выдаваемого раздела.")
    ] = None,
) -> list[TeamMember]:
    """Кто выдаёт возможности: действующие сотрудники с `admin` на изменение (ДОСТ-1).
    Служебных учётных записей в списке нет.

    С `section` и `level` (WAY-1a) — только те, кто может выдать именно этот раздел по правилу
    выдачи (ADR-0033 п. 6: не выше своего уровня; владелец платформы выдаёт любое).
    Держателю этого раздела на этом уровне — 403 (правило ACCESS-HINT выше).
    Любому сотруднику: имя и должность тех, к кому идти; ролей, почты и телефона нет.
    """
    if (section is None) != (level is None):
        raise ValidationFailedError(
            "section and level are given together", field="level" if section else "section"
        )
    async with container.session_factory() as session:
        if section is not None and level is not None:
            return await team_service.grantors_of(session, me.user_id, section, level)
        return await team_service.by_section(session, "admin", "full", skip_service=True)


#: WHO-CAN-TRUE-1: «the list is empty» and «nobody can» are different answers
UNNAMED_HOLDERS_HEADER = "X-Unnamed-Holders"


@router.get(
    "/team/holders",
    response_model=list[TeamMember],
    responses={
        200: {
            "headers": {
                UNNAMED_HOLDERS_HEADER: {
                    "description": "`true` — есть тот, кто может это сделать, но по правилу "
                    "ACCESS-HINT в списке не назван: раздел на этом уровне есть у него по своим "
                    "возможностям.",
                    "schema": {"type": "string", "enum": ["true", "false"]},
                }
            }
        }
    },
)
async def holders(
    response: Response,
    me: Settled,
    container: ContainerDep,
    section: Annotated[
        str, Query(max_length=64, description="Раздел каталога (`eds.payments`, …).")
    ],
    level: Annotated[
        Literal["full", "read"], Query(description="Уровень раздела не ниже: `full` или `read`.")
    ],
) -> list[TeamMember]:
    """Кто может это сделать (ACCESS-HINT): тому, у кого раздела на уровне нет.

    Имя и должность тех, к кому идти после отказа; ролей, почты и телефона нет. Раздел у
    вызывающего есть — 403; раздела нет в каталоге — 422; никто не держит — пустой список.
    Вызывающего, владельца и служебных в списке нет; есть ли такой неназванный, говорит заголовок
    `X-Unnamed-Holders`, поэтому пустой список сам по себе не значит «никто не может».
    """
    async with container.session_factory() as session:
        people = await team_service.holders(session, me.user_id, section, level)
        unnamed = await team_service.has_unnamed_holders(session, me.user_id, section, level)
    response.headers[UNNAMED_HOLDERS_HEADER] = "true" if unnamed else "false"
    return people

"""«Что может человек» (ДОСТ-1, tag `admin`): сегодняшние права словами.

Карточка, таблица «Кто что может» и «Мои возможности». Только чтение: BFF ничего не выдаёт и не
решает. Роли и их матрицы — данные CRM, права подписи — EDS, зоны — CRM; здесь они складываются
по каталогу `platform-capabilities.yaml` (`app/capabilities.py`). Доступ: таблица и карточка
человека — раздел `admin` от чтения; «Мои возможности» — любой сотрудник про себя. Зоны и подпись
читаются тем, у кого есть на это раздел; иначе ответ честно говорит `zones_known` /
`signing_known = false`, а не «нет».
"""

from dataclasses import replace
from datetime import UTC, datetime
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Path, Query
from pydantic import ValidationError

from app.calendar_link import COMPANY_TZ
from app.capability_views import (
    Extras,
    GrantReader,
    Person,
    RoleView,
    authorities_by_person,
    card,
    matrix,
    new_warnings,
    prepare,
    zones_by_person,
)
from app.capability_write import NotSettableError, apply_changes, preview, raises_access
from app.clients.crm_users import CrmRoles, CrmUsers
from app.clients.crm_zones import CrmZones
from app.deps import Authed, AuthedDep, StepUpDep, require
from app.eds_documents import API, EdsProxy
from app.errors import PlatformError, from_backend
from app.rbac import Need, allows
from app.rbac_generated import RESOURCE_MODULE
from app.refusal import grantor_rows, holder_rows, not_for_holder, who_can_of
from app.schemas import initials_of
from app.schemas_admin import deputy_of, role_refs, status_of
from app.schemas_capabilities import (
    CapabilityChangePreview,
    CapabilityEffect,
    CapabilityHolders,
    CapabilityMatrix,
    CapabilityPerson,
    EmployeeCapabilities,
    EmployeeCapabilitiesChange,
    EmployeeCapabilitiesUpdate,
)
from app.schemas_eds_signing import to_authority
from app.schemas_profile import avatar_url

router = APIRouter(tags=["admin"])

Reader = Annotated[Authed, Depends(require("admin", "read"))]
Writer = Annotated[Authed, Depends(require("admin", "full"))]
EmployeeId = Annotated[str, Path(pattern=r"^[1-9][0-9]*$")]
SIGNING = f"{API}/signing/authorities"
ZONES = "/api/v1/responsibility-zones"


def _role_views(raw_roles: list[dict[str, Any]]) -> dict[int, RoleView]:
    return {
        int(r["id"]): RoleView(
            id=int(r["id"]),
            name=str(r["name"]),
            system=bool(r.get("is_system")),
            code=r.get("code") or None,
            access=dict(r.get("access") or {}),
            restricted_fields=list(r.get("restricted_fields") or []),
            grants_owner=bool(r.get("grants_owner")),
        )
        for r in raw_roles
    }


def _derived_view(derived: Any) -> RoleView | None:
    """Строки ещё нет: матрица, выведенная CRM из ролей человека (`derived_access`, версия 0)."""
    if not isinstance(derived, dict):
        return None
    return RoleView(
        id=0,
        name="",
        system=False,
        code=None,
        access=dict(derived.get("access") or {}),
        restricted_fields=list(derived.get("restricted_fields") or []),
    )


def _refusal(user: dict[str, Any], own: Any) -> str | None:
    if isinstance(own, dict):
        return None
    reason = user.get("derived_access_refusal")
    return reason if reason in ("admin", "erp_roles") else None


def _adds(user: dict[str, Any], own: Any) -> list[str]:
    if isinstance(own, dict):
        return []
    return [str(k) for k in user.get("derived_adds") or []]


def _matrix_version(own: Any, derived: Any) -> int | None:
    if isinstance(own, dict):
        return int(own["version"]) if own.get("version") else None
    return 0 if isinstance(derived, dict) else None


def _person(user: dict[str, Any], roles: dict[int, RoleView], names: dict[str, str]) -> Person:
    name = str(user.get("full_name") or "")
    held = [roles[int(ref.id)] for ref in role_refs(user) if int(ref.id) in roles]
    own = user.get("personal_access")
    derived = user.get("derived_access") if not isinstance(own, dict) else None
    personal = (
        RoleView(
            id=0,
            name="",
            system=False,
            code=None,
            access=dict(own.get("access") or {}),
            restricted_fields=list(own.get("restricted_fields") or []),
        )
        if isinstance(own, dict)
        else _derived_view(derived)
    )
    version = user.get("avatar_version")
    return Person(
        id=str(user["id"]),
        name=name,
        initials=initials_of(name, str(user["email"])),
        position=str(user.get("position") or "").strip() or None,
        avatar_url=avatar_url(user["id"], version if isinstance(version, int) else None),
        roles=held,
        deputy=deputy_of(user, names),
        is_owner=bool(user.get("is_platform_owner")),
        personal=personal,
        version=_matrix_version(own, derived),
        access_refusal=_refusal(user, own),
        access_adds=_adds(user, own),
    )


async def _extras(authed: Authed, *, mine: bool = False) -> Extras:
    """Зоны (CRM) и подписи (EDS): `mine` — только свои записи, их читает любой сотрудник;
    иначе весь реестр (нужны `admin` и `eds.signing.manage`). Не прочиталось — «не известно»."""
    zones: dict[str, Any] = {}
    zones_known = False
    try:
        if mine:
            response = await authed.call("crm", "GET", f"{ZONES}/mine")
            if response.status_code != 200:
                raise from_backend("crm", response)
            raw_zones = response.json().get("items") or []
        else:
            raw_zones = await CrmZones(authed.call).list_all()
        zones = zones_by_person(raw_zones)
        zones_known = True
    except PlatformError:
        zones_known = False
    signing: dict[str, Any] = {}
    signing_known = False
    try:
        raw = await EdsProxy(authed.call).request(
            "GET",
            f"{API}/signing/mine" if mine else SIGNING,
            params=None if mine else {"status": "all"},
        )
        items = raw.get("items") if isinstance(raw, dict) else None
        if isinstance(items, list):
            signing = authorities_by_person(to_authority(item) for item in items)
            signing_known = True
    except (PlatformError, ValidationError):
        signing_known = False
    return Extras(
        signing_known=signing_known, signing=signing, zones_known=zones_known, zones=zones
    )


async def _grantors(authed: Authed) -> list[CapabilityPerson] | None:
    """Кто выдаёт возможности: действующие сотрудники с разделом `admin` на изменение (CRM, любому
    сотруднику: имя и должность). Не прочиталось — `None`, «не известно»."""
    try:
        response = await authed.call("crm", "GET", "/api/v1/team/granters")
    except PlatformError:
        return None
    if response.status_code != 200:
        return None
    people: list[CapabilityPerson] = []
    for row in response.json():
        name = str(row.get("full_name") or "")
        position = str(row.get("position") or "").strip()
        people.append(
            CapabilityPerson(
                id=str(row["id"]),
                name=name,
                initials=str(row.get("initials") or initials_of(name, name or "?")),
                **({"position": position} if position else {}),
            )
        )
    return people


async def _holders(authed: Authed, resource: str, need: str) -> CapabilityHolders:
    """Кто может это сделать (шов ACCESS-HINT живёт в `app.refusal`); не прочиталось —
    `known=false`."""
    found = await holder_rows(authed.call, resource, need)
    if found is None:
        return CapabilityHolders(known=False, items=[])
    items = [_member(row) for row in _named(found.rows)]
    return CapabilityHolders(known=True, items=items, unnamed_holders=found.unnamed or None)


def _named(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Один фильтр имён на оба шва: без имени (почта, «Сотрудник #N») человека не называем."""
    return [row for row in rows if who_can_of([row])]


def _member(row: dict[str, Any]) -> CapabilityPerson:
    name = str(row.get("full_name") or "")
    position = str(row.get("position") or "").strip()
    return CapabilityPerson(
        id=str(row["id"]),
        name=name,
        initials=str(row.get("initials") or initials_of(name, name or "?")),
        **({"position": position} if position else {}),
        **({"nameless": True} if row.get("nameless") is True else {}),
    )


async def _company(authed: Authed) -> tuple[list[Person], Extras]:
    """Действующие сотрудники с ролями (CRM) и подпись, зоны."""
    users = await CrmUsers(authed.call).list_all()
    roles = _role_views(await CrmRoles(authed.call).list_all())
    names = {str(u["id"]): str(u.get("full_name") or "") for u in users}
    # Служебные записи (ДОСТ-1п) в командных экранах не участвуют.
    people = [
        _person(u, roles, names)
        for u in users
        if status_of(u) != "disabled" and role_refs(u) and not u.get("is_service")
    ]
    people.sort(key=lambda p: (p.name.casefold(), p.id))
    return prepare(people), await _extras(authed)


def _today() -> Any:
    """The company's calendar day: in UTC the authorities of the day are five hours late."""
    return datetime.now(UTC).astimezone(COMPANY_TZ).date()


@router.get(
    "/admin/capabilities",
    response_model=CapabilityMatrix,
    response_model_exclude_none=True,
    operation_id="getCapabilityMatrix",
)
async def get_capability_matrix(authed: Reader) -> CapabilityMatrix:
    people, extras = await _company(authed)
    return matrix(people, extras, _today())


async def _found(authed: Authed, id: str) -> tuple[Person, list[Person], Extras]:
    """Человек, все действующие сотрудники и подпись с зонами."""
    people, extras = await _company(authed)
    found = next((p for p in people if p.id == id), None)
    if found is None:
        # Отключённого сотрудника в таблице нет, но карточка у него есть: считаем его отдельно.
        users = await CrmUsers(authed.call).list_all()
        roles = _role_views(await CrmRoles(authed.call).list_all())
        names = {str(u["id"]): str(u.get("full_name") or "") for u in users}
        user = next((u for u in users if str(u["id"]) == id), None)
        if user is None:
            raise PlatformError("NOT_FOUND", "Сотрудник не найден.", status_code=404)
        found = prepare([_person(user, roles, names)])[0]
    return found, people, extras


def _reader(authed: Authed) -> GrantReader:
    return GrantReader(access=authed.access, fields=authed.fields, owner=authed.data.is_owner)


async def _card(authed: Authed, id: str) -> EmployeeCapabilities:
    found, people, extras = await _found(authed, id)
    return card(found, people, extras, _today(), reader=_reader(authed))


@router.get(
    "/admin/users/{id}/capabilities",
    response_model=EmployeeCapabilities,
    response_model_exclude_none=True,
    operation_id="getEmployeeCapabilities",
)
async def get_employee_capabilities(id: EmployeeId, authed: Reader) -> EmployeeCapabilities:
    return await _card(authed, id)


def _not_settable(exc: NotSettableError) -> PlatformError:
    return PlatformError(
        "VALIDATION_FAILED",
        "Этой возможности нельзя выставить такой уровень.",
        status_code=422,
        details={"fields": ["levels"], "reason": str(exc)},
    )


def _own_matrix(person: Person) -> tuple[dict[str, str], list[str]]:
    """Личная матрица человека; строки ещё нет — выведенная CRM из его ролей (версия 0)."""
    if person.access_refusal is not None:
        raise PlatformError(
            "CONFLICT",
            "Права этого сотрудника меняются набором ролей.",
            status_code=409,
            details={"reason": "access_not_derivable", "kind": person.access_refusal},
        )
    if person.personal is None or person.version is None:
        raise PlatformError(
            "CONFLICT",
            "Права сотрудника ещё нельзя прочитать: обновите страницу.",
            status_code=409,
            details={"reason": "access_not_materialized"},
        )
    return dict(person.personal.access), list(person.personal.restricted_fields)


def _with_matrix(person: Person, access: dict[str, str], fields: list[str]) -> Person:
    """Тот же человек с новой личной матрицей — для расчёта «после»."""
    return replace(
        person,
        personal=RoleView(
            id=0, name="", system=False, code=None, access=access, restricted_fields=fields
        ),
        states={},
    )


@router.post(
    "/admin/users/{id}/capabilities/preview",
    response_model=CapabilityChangePreview,
    response_model_exclude_none=True,
    operation_id="previewEmployeeCapabilities",
)
async def preview_employee_capabilities(
    id: EmployeeId, body: EmployeeCapabilitiesChange, authed: Reader
) -> CapabilityChangePreview:
    person, people, extras = await _found(authed, id)
    access, fields = _own_matrix(person)
    try:
        result = preview(access, fields, body.levels, body.flags, superuser=person.is_owner)
    except NotSettableError as exc:
        raise _not_settable(exc) from exc
    after = prepare([_with_matrix(person, result.access, result.fields)])[0]
    return CapabilityChangePreview(
        reached=result.reached,
        together=[
            CapabilityEffect(
                key=e.row,
                before=e.before,
                after=e.after,
                partial_before=e.partial_before,
                partial_after=e.partial_after,
            )
            for e in result.together
        ],
        raises=raises_access((access, fields), (result.access, result.fields)),
        warnings=new_warnings(people, person.id, after.states, extras, _today()),
    )


STALE_VERSION_SHIFT = 1_000_000  # версия, которой у личной строки не бывает


@router.put(
    "/admin/users/{id}/capabilities",
    response_model=EmployeeCapabilities,
    response_model_exclude_none=True,
    operation_id="setEmployeeCapabilities",
)
async def set_employee_capabilities(
    id: EmployeeId,
    body: EmployeeCapabilitiesUpdate,
    authed: Writer,
    step_up: StepUpDep = None,
) -> EmployeeCapabilities:
    """Уровни строк -> дельта к личной матрице (`apply_changes`) -> одна запись в CRM. Матрицу
    не пересобирают из уровней: разделы вне словаря и ручные правки сохраняются. Право выдать,
    версию, второй фактор и «последнего» решает CRM."""
    found, _, _ = await _found(authed, id)
    access, fields = _own_matrix(found)
    # Дельта накладывается на матрицу, которую BFF прочитал сейчас, поэтому версия клиента должна
    # быть её версией. Не совпала — всё равно спрашиваем CRM, но с заведомо чужой версией: он
    # сначала проверяет право на человека (403), потом версию (409 с текущей), и ничего не пишет.
    stale = found.version != body.version
    version = (found.version or 0) + STALE_VERSION_SHIFT if stale else body.version
    try:
        new_access, new_fields = apply_changes(access, fields, body.levels, body.flags)
    except NotSettableError as exc:
        raise _not_settable(exc) from exc
    await CrmUsers(authed.call).set_access(
        id,
        {"access": new_access, "restricted_fields": new_fields, "version": version},
        step_up,
    )
    return await _card(authed, id)


@router.get(
    "/me/capability-holders",
    response_model=CapabilityHolders,
    response_model_exclude_none=True,
    operation_id="getCapabilityHolders",
)
async def get_capability_holders(
    authed: AuthedDep,
    resource: Annotated[
        str, Query(max_length=64, description="Раздел каталога (`eds.payments`, …)")
    ],
    need: Annotated[
        str, Query(pattern="^(read|full)$", description="Уровень не ниже: `read` или `full`")
    ] = "full",
    grant: Annotated[
        bool,
        Query(
            description="Кто может ВЫДАТЬ раздел (правило выдачи CRM, ADR-0033 п. 6), а не держит"
        ),
    ] = False,
) -> CapabilityHolders:
    """Кто может это сделать (ACCESS-HINT): после отказа сотрудник видит, к кому идти.

    Только тому, кому раздела не хватает (правило CRM, зеркало здесь): держатель раздела и
    владелец платформы получают 403; вызывающего, владельца и служебных в списке нет.
    Раздела нет в каталоге — 422; не прочиталось —
    `known=false`. Имя и должность без контактов (решение лида: отказанный видит, к кому идти).
    """
    if resource not in RESOURCE_MODULE:
        raise PlatformError("VALIDATION_ERROR", "Такого раздела нет в каталоге.", status_code=422)
    if grant:
        given = await grantor_rows(authed.call, resource, need)
        return CapabilityHolders(
            known=given is not None,
            items=[] if given is None else [_member(r) for r in _named(given)],
        )
    # `need` прошёл шаблон запроса `^(read|full)$` — значение одно из двух.
    if authed.data.is_owner or allows(authed.access, resource, cast(Need, need)):
        raise not_for_holder()
    return await _holders(authed, resource, need)


@router.get(
    "/me/capabilities",
    response_model=EmployeeCapabilities,
    response_model_exclude_none=True,
    operation_id="getMyCapabilities",
)
async def get_my_capabilities(authed: AuthedDep) -> EmployeeCapabilities:
    data = authed.data
    roles = [
        RoleView(
            id=r.id,
            name=r.name,
            system=r.system,
            code=r.code,
            access=dict(r.access),
            restricted_fields=list(r.restricted_fields),
            grants_owner=r.grants_owner,
        )
        for r in authed.roles
    ]
    deputy = None
    response = await authed.call("crm", "GET", "/api/v1/me")
    if response.status_code == 200:
        crm_me = response.json()
        who = crm_me.get("deputy_user_id")
        names = {str(who): str(crm_me.get("deputy_name") or "")} if who else {}
        deputy = deputy_of(crm_me, names)
    me = Person(
        id=str(data.user_id),
        name=data.name,
        initials=initials_of(data.name, data.email),
        position=data.position,
        avatar_url=avatar_url(data.user_id, data.avatar_version),
        roles=roles,
        deputy=deputy,
        is_owner=data.is_owner,
        personal=(
            None
            if data.personal is None
            else RoleView(
                id=0,
                name="",
                system=False,
                code=None,
                access=dict(data.personal.access),
                restricted_fields=list(data.personal.restricted_fields),
            )
        ),
    )
    prepare([me])
    extras = await _extras(authed, mine=True)
    # Про себя: «Кто ещё может» и предупреждения по компании — не здесь (их видит администратор).
    return card(me, [me], extras, _today(), with_others=False, grantors=await _grantors(authed))

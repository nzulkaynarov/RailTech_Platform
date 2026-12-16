"""Запись личной строки прав сотрудника (ADR-0033, ACCESS-PERSON-WRITE) на настоящем Postgres.

Владелец платформы выдаёт любое; держатель «вести сотрудников» — в пределах своего уровня;
невладелец не правит владельца; повышение требует свежего второго фактора, понижение нет;
устаревшая версия — 409; «последний» владелец и директор защищены; журнал, casbin, провижининг
ERP и событие identity — по одному разу.
"""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1.users import to_out
from app.config import Settings
from app.domain.errors import (
    AccessNotDerivableError,
    AccessVersionConflictError,
    GrantExceedsError,
    LastAdminError,
    LastDirectorError,
    StepUpRequiredError,
)
from app.domain.platform_roles_generated import ROLE_ACCESS, ROLE_RESTRICTED_FIELDS
from app.repositories import platform_roles as prepo
from app.repositories import users as users_repo
from app.security.audit import Actor
from app.services.platform_roles import PlatformRoleService, RolePatch
from app.services.user_access import AccessWritten, UserAccessService
from app.services.user_platform import _DIRECTOR_MATRIX, above
from app.services.user_views import UserPatch
from app.services.users import UserService
from tests.integration.crm_helpers import PASSWORD, login, make_user
from tests.integration.roles_helpers import audit_rows, make_client
from tests.integration.test_eds_identity import clear_outbox, events
from tests.integration.test_platform_access import Queue

pytestmark = pytest.mark.integration
SYSTEM = Actor.system()
HR_ACCESS = {"admin": "full", "dashboard.queue": "full", "crm.leads": "read"}


class Stand:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions
        self.queue = Queue()
        self.users = UserService(sessions)
        self.roles = PlatformRoleService(sessions)
        self.access = UserAccessService(sessions, erp_sync=self.queue)
        self.asked = 0

    async def step_up(self) -> None:
        self.asked += 1

    async def code_id(self, code: str) -> int:
        async with self.sessions() as session:
            return (await prepo.by_codes(session, [code]))[0].id

    async def person(self, email: str, *role_ids: int) -> tuple[int, Actor]:
        account, _ = await make_user(self.sessions, email, ["viewer"])
        if role_ids:
            await self.users.update(SYSTEM, account.id, UserPatch(platform_role_ids=list(role_ids)))
        return account.id, Actor(account.id, "user")

    async def with_set(self, email: str, access: dict[str, str]) -> tuple[int, Actor]:
        role = await self.roles.create(SYSTEM, f"Набор {email}", "", access, [])
        return await self.person(email, role.id)

    async def owner(self) -> tuple[int, Actor]:
        return await self.person("owner@railtech.uz", await self.code_id("ADMIN"))

    async def hr(self) -> tuple[int, Actor]:
        return await self.with_set("hr@railtech.uz", HR_ACCESS)

    async def row(self, user_id: int) -> tuple[dict[str, str], list[str], int]:
        async with self.sessions() as session:
            (personal,) = await prepo.roles_of_user(session, user_id)
            return dict(personal.access), list(personal.restricted_fields), personal.version

    async def write(
        self,
        actor: Actor,
        user_id: int,
        access: dict[str, str],
        fields: list[str] | None = None,
        version: int | str | None = "read",
    ) -> AccessWritten:
        if version == "read":
            version = (await self.row(user_id))[2]
        assert version is None or isinstance(version, int)
        return await self.access.write(
            actor,
            user_id,
            access=access,
            restricted_fields=fields or [],
            version=version,
            step_up=self.step_up,
        )


@pytest.fixture
async def stand(sessions: async_sessionmaker[AsyncSession]) -> Stand:
    return Stand(sessions)


async def test_the_owner_writes_any_matrix_and_the_row_is_journaled(stand: Stand) -> None:
    _, owner = await stand.owner()
    target, _ = await stand.with_set("target@railtech.uz", {"dashboard.queue": "read"})
    before, _, version = await stand.row(target)
    wanted = {"dashboard.queue": "full", "crm.clients": "full", "admin": "full"}
    written = await stand.write(owner, target, wanted, ["totals_only"])
    assert written.access == wanted
    assert written.version == version + 1
    assert await stand.row(target) == (wanted, ["totals_only"], version + 1)
    (entry,) = await audit_rows(stand.sessions, "user.access.update")
    assert entry.before is not None
    assert entry.after is not None
    assert entry.before["access"] == before
    assert entry.after["access"] == wanted
    assert str(entry.entity_id) == str(target)


async def test_a_staff_manager_writes_within_own_level_and_is_refused_above(stand: Stand) -> None:
    await stand.owner()
    _, hr = await stand.hr()
    target, _ = await stand.with_set("target@railtech.uz", {"dashboard.queue": "read"})
    await stand.write(hr, target, {"dashboard.queue": "full", "crm.leads": "read"})
    with pytest.raises(GrantExceedsError) as denied:
        await stand.write(hr, target, {"dashboard.queue": "full", "crm.clients": "read"})
    assert denied.value.details["sections"] == ["crm.clients"]
    with pytest.raises(GrantExceedsError):  # поле с ограничением, которого нет у выдающего
        await stand.write(hr, target, {"dashboard.queue": "full"}, ["supplier_prices"])
    assert (await stand.row(target))[0] == {"dashboard.queue": "full", "crm.leads": "read"}


async def test_a_non_owner_cannot_write_the_owner_or_someone_above(stand: Stand) -> None:
    owner_id, _ = await stand.owner()
    _, hr = await stand.hr()
    director, _ = await stand.person("dir@railtech.uz", await stand.code_id("DIRECTOR"))
    for target in (owner_id, director):
        with pytest.raises(GrantExceedsError):
            await stand.write(hr, target, {"dashboard.queue": "read"})


async def test_raising_asks_a_fresh_code_and_lowering_does_not(stand: Stand) -> None:
    _, owner = await stand.owner()
    target, _ = await stand.with_set(
        "target@railtech.uz", {"dashboard.queue": "full", "crm.leads": "read"}
    )
    await stand.write(owner, target, {"dashboard.queue": "read", "crm.leads": "read"})
    assert stand.asked == 0  # понижение
    await stand.write(owner, target, {"dashboard.queue": "read", "crm.leads": "read"})
    assert stand.asked == 0  # без изменений
    await stand.write(owner, target, {"dashboard.queue": "read", "crm.leads": "full"})
    assert stand.asked == 1  # повышение
    await stand.write(
        owner, target, {"dashboard.queue": "read", "crm.leads": "full", "crm.mail": "read"}
    )
    assert stand.asked == 2  # новый раздел
    await stand.write(
        owner,
        target,
        {"dashboard.queue": "read", "crm.leads": "full", "crm.mail": "read"},
        ["totals_only"],
    )
    assert stand.asked == 3  # новое поле


async def test_a_refused_code_stops_the_write(stand: Stand) -> None:
    _, owner = await stand.owner()
    target, _ = await stand.with_set("target@railtech.uz", {"dashboard.queue": "read"})

    async def refuse() -> None:
        raise StepUpRequiredError("a fresh second factor code is required")

    version = (await stand.row(target))[2]
    with pytest.raises(StepUpRequiredError):
        await stand.access.write(
            owner,
            target,
            access={"crm.leads": "full"},
            restricted_fields=[],
            version=version,
            step_up=refuse,
        )
    assert (await stand.row(target))[0] == {"dashboard.queue": "read"}


async def test_a_stale_version_is_a_conflict(stand: Stand) -> None:
    _, owner = await stand.owner()
    target, _ = await stand.with_set("target@railtech.uz", {"dashboard.queue": "read"})
    _, _, version = await stand.row(target)
    await stand.write(owner, target, {"dashboard.queue": "full"})
    with pytest.raises(AccessVersionConflictError) as stale:
        await stand.write(owner, target, {"crm.leads": "read"}, version=version)
    assert stale.value.details["current"] == version + 1
    with pytest.raises(AccessVersionConflictError):  # 0 — «строки не было», а она есть
        await stand.write(owner, target, {"crm.leads": "read"}, version=0)
    with pytest.raises(AccessVersionConflictError):
        await stand.write(owner, target, {"crm.leads": "read"}, version=None)


# --- ACCESS-PERSON-ROW: строки нет — запись заводит её, все проверки прежние ---------------------


async def _rows(stand: Stand, user_id: int) -> list[object]:
    async with stand.sessions() as session:
        return list(await prepo.roles_of_user(session, user_id))


async def _bare(stand: Stand, email: str, *roles: str) -> int:
    """Сотрудник с базовыми ролями и без личной строки (создан без набора)."""
    account, _ = await make_user(stand.sessions, email, list(roles))
    assert await _rows(stand, account.id) == []
    return account.id


async def test_a_missing_row_is_created_by_the_write_from_the_current_roles(stand: Stand) -> None:
    _, owner = await stand.owner()
    bare = await _bare(stand, "bare@railtech.uz", "manager")
    written = await stand.write(owner, bare, {"crm.leads": "read"}, version=0)
    access, _, version = await stand.row(bare)
    assert access == {"crm.leads": "read"}
    assert written.version == version == 2
    assert len(await _rows(stand, bare)) == 1
    rows = await audit_rows(stand.sessions, "user.access.update")
    assert [r.entity_id for r in rows] == [str(bare)]


async def test_a_missing_row_accepts_no_version_at_all(stand: Stand) -> None:
    _, owner = await stand.owner()
    bare = await _bare(stand, "bare@railtech.uz", "viewer")
    await stand.write(owner, bare, {"dashboard.queue": "read"}, version=None)
    assert (await stand.row(bare))[0] == {"dashboard.queue": "read"}


async def test_a_missing_row_with_a_real_version_is_a_conflict_and_creates_nothing(
    stand: Stand,
) -> None:
    _, owner = await stand.owner()
    bare = await _bare(stand, "bare@railtech.uz", "viewer")
    with pytest.raises(AccessVersionConflictError) as stale:
        await stand.write(owner, bare, {"dashboard.queue": "read"}, version=3)
    assert stale.value.details["current"] == 0
    assert await _rows(stand, bare) == []


async def test_only_the_owner_can_write_a_person_without_a_row(stand: Stand) -> None:
    """Человека без личной строки правит только владелец: запись строки это правило не снимает."""
    await stand.owner()
    _, hr = await stand.hr()
    bare = await _bare(stand, "bare@railtech.uz", "viewer")
    with pytest.raises(GrantExceedsError) as denied:
        await stand.write(hr, bare, {"crm.leads": "read"}, version=0)
    assert denied.value.details["kind"] == "target"
    assert await _rows(stand, bare) == []  # отказ не оставил строку


async def test_creating_the_row_still_asks_the_second_factor_for_a_raise(stand: Stand) -> None:
    _, owner = await stand.owner()
    bare = await _bare(stand, "bare@railtech.uz", "viewer")

    async def refuse() -> None:
        raise StepUpRequiredError("a fresh second factor code is required")

    with pytest.raises(StepUpRequiredError):
        await stand.access.write(
            owner,
            bare,
            access={"crm.leads": "full"},
            restricted_fields=[],
            version=0,
            step_up=refuse,
        )
    assert await _rows(stand, bare) == []
    assert stand.asked == 0
    await stand.write(owner, bare, {"crm.leads": "full"}, version=0)
    assert stand.asked == 1  # поднять с «ничего» — повышение: код спросили


async def test_two_parallel_writes_on_a_missing_row_create_one_row(stand: Stand) -> None:
    _, owner = await stand.owner()
    bare = await _bare(stand, "bare@railtech.uz", "viewer")
    results = await asyncio.gather(
        stand.write(owner, bare, {"crm.leads": "read"}, version=0),
        stand.write(owner, bare, {"crm.clients": "read"}, version=0),
        return_exceptions=True,
    )
    assert len(await _rows(stand, bare)) == 1
    assert sum(isinstance(r, AccessWritten) for r in results) == 1
    assert sum(isinstance(r, AccessVersionConflictError) for r in results) == 1


async def test_a_user_created_without_a_set_has_no_row_until_the_first_write(
    stand: Stand,
) -> None:
    _, owner = await stand.owner()
    view, _ = await stand.users.create(SYSTEM, "new@railtech.uz", "Новый Сотрудник", ["manager"])
    assert await _rows(stand, view.id) == []
    await stand.write(owner, view.id, {"crm.leads": "read"}, version=0)
    assert len(await _rows(stand, view.id)) == 1


async def test_the_card_of_a_person_without_a_row_carries_the_derived_matrix(
    stand: Stand,
) -> None:
    bare = await _bare(stand, "bare@railtech.uz", "manager")
    view = await stand.users.get(bare)
    assert view.personal_access is None
    assert view.derived_access is not None
    assert view.derived_access.version == 0
    assert view.derived_access.access["crm.leads"] == "full"
    other, _ = await stand.with_set("other@railtech.uz", {"dashboard.queue": "read"})
    assert (await stand.users.get(other)).derived_access is None


async def test_the_card_names_what_the_first_write_will_add(stand: Stand) -> None:
    """«Сохранение заведёт личные права. Добавится: …»: список — в карточке и в ответе API; у
    человека со строкой и у отказанного он пуст."""
    bare = await _bare(stand, "adds@railtech.uz", "manager")
    await _set_state(stand, bare, platform_access=["crm", "erp"], erp_role_codes=[])
    view = await stand.users.get(bare)
    assert view.derived_adds == ["files_upload", "people_read"]
    assert to_out(view).derived_adds == ["files_upload", "people_read"]
    both = await _bare(stand, "both@railtech.uz", "manager", "viewer")
    # у менеджера чтение документов и базы знаний уже есть: наблюдатель их не прибавляет
    assert (await stand.users.get(both)).derived_adds == ["files_upload"]
    refused = await _bare(stand, "adm@railtech.uz", "admin")
    assert (await stand.users.get(refused)).derived_adds == []
    assert to_out(await stand.users.get(refused)).derived_adds == []
    with_row, _ = await stand.with_set("row@railtech.uz", {"dashboard.queue": "read"})
    assert (await stand.users.get(with_row)).derived_adds == []


async def _set_state(
    stand: Stand, user_id: int, *, platform_access: list[str], erp_role_codes: list[str]
) -> None:
    async with stand.sessions() as session, session.begin():
        user = await users_repo.get(session, user_id)
        assert user is not None
        user.platform_access = platform_access
        user.erp_role_codes = erp_role_codes


async def test_creating_the_row_asks_the_second_factor_even_for_a_write_that_only_lowers(
    stand: Stand,
) -> None:
    """P1: менеджер по базовой роли, доступ только к CRM. Запись «меньше MANAGER» всё равно меняет
    права: строка добавляет ERP, EDS и чаты, базовая роль перестаёт действовать. Код спрашивают."""
    _, owner = await stand.owner()
    bare = await _bare(stand, "bare@railtech.uz", "manager")
    await _set_state(stand, bare, platform_access=["crm"], erp_role_codes=[])
    card = await stand.users.get(bare)
    assert card.derived_access is not None
    lower = {k: v for k, v in card.derived_access.access.items() if k != "crm.clients"}

    async def refuse() -> None:
        raise StepUpRequiredError("a fresh second factor code is required")

    with pytest.raises(StepUpRequiredError):
        await stand.access.write(
            owner, bare, access=lower, restricted_fields=[], version=0, step_up=refuse
        )
    assert await _rows(stand, bare) == []
    await stand.write(owner, bare, lower, version=0)
    assert stand.asked == 1


async def test_a_write_equal_to_the_derived_matrix_still_journals_applies_and_publishes(
    stand: Stand, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """P2: короткий путь «ничего не меняется» для заведённой строки закрыт."""
    _, owner = await stand.owner()
    bare = await _bare(stand, "bare@railtech.uz", "viewer")
    await _set_state(stand, bare, platform_access=["crm"], erp_role_codes=[])
    derived = (await stand.users.get(bare)).derived_access
    assert derived is not None
    await clear_outbox(sessions)
    written = await stand.write(owner, bare, dict(derived.access), version=0)
    assert written.version == 2  # строка заведена и записана
    assert stand.asked == 1
    (entry,) = await audit_rows(stand.sessions, "user.access.update")
    assert entry.before == {
        "personal_row": None,
        "base_roles": ["viewer"],
        "erp_role_codes": [],
        "platform_access": ["crm"],
    }
    assert entry.after is not None
    assert entry.after["personal_row"] == "created"
    assert len(await events(sessions)) == 1
    async with sessions() as session:
        user = await users_repo.get(session, bare)
        assert user is not None
        assert sorted(user.platform_access) == [
            "crm"
        ]  # `_apply_derived` отработал, ERP не прибавил


@pytest.mark.parametrize("role", ["manager", "viewer"])
async def test_a_person_without_erp_gets_no_erp_account_from_the_first_write(
    stand: Stand, role: str
) -> None:
    """Заведение строки не выдаёт ERP: ни раздела в матрице, ни системы, ни провижининга."""
    _, owner = await stand.owner()
    bare = await _bare(stand, f"{role}@railtech.uz", role)
    await _set_state(stand, bare, platform_access=["crm"], erp_role_codes=[])
    derived = (await stand.users.get(bare)).derived_access
    assert derived is not None
    assert not [key for key in derived.access if key.startswith("erp.")]
    stand.queue.jobs.clear()
    await stand.write(owner, bare, dict(derived.access), version=0)
    async with stand.sessions() as session:
        user = await users_repo.get(session, bare)
        assert user is not None
        assert sorted(user.platform_access) == ["crm"]  # системы те же
    assert stand.queue.jobs == []  # провижининг ERP не ставили


@pytest.mark.parametrize(("role", "section"), [("manager", "erp.calc"), ("viewer", "erp.stock")])
async def test_a_person_with_erp_keeps_it_and_the_derived_matrix_carries_the_erp_section(
    stand: Stand, role: str, section: str
) -> None:
    _, owner = await stand.owner()
    bare = await _bare(stand, f"{role}-erp@railtech.uz", role)
    await _set_state(stand, bare, platform_access=["crm", "erp"], erp_role_codes=[])
    derived = (await stand.users.get(bare)).derived_access
    assert derived is not None
    assert section in derived.access
    await stand.write(owner, bare, dict(derived.access), version=0)
    async with stand.sessions() as session:
        user = await users_repo.get(session, bare)
        assert user is not None
        assert sorted(user.platform_access) == ["crm", "erp"]


async def test_a_base_admin_is_refused_and_keeps_his_rights(stand: Stand) -> None:
    """Базовая роль `admin` (`*:*`) матрицей не выражается: строка не создаётся."""
    _, owner = await stand.owner()
    bare = await _bare(stand, "boss@railtech.uz", "admin")
    with pytest.raises(AccessNotDerivableError) as refused:
        await stand.write(owner, bare, {"dashboard.queue": "read"}, version=0)
    assert refused.value.details["reason"] == "admin"
    assert await _rows(stand, bare) == []
    card = await stand.users.get(bare)
    assert card.derived_access is None
    assert card.derived_access_refusal == "admin"


async def test_chosen_erp_roles_are_refused_and_kept(stand: Stand) -> None:
    """P6: роли ERP права ведёт ERP, матрицей их не выразить; первая запись их стёрла бы."""
    _, owner = await stand.owner()
    bare = await _bare(stand, "fin@railtech.uz", "manager")
    await _set_state(stand, bare, platform_access=["crm", "erp"], erp_role_codes=["FINANCE"])
    with pytest.raises(AccessNotDerivableError) as refused:
        await stand.write(owner, bare, {"crm.leads": "read"}, version=0)
    assert refused.value.details["reason"] == "erp_roles"
    assert await _rows(stand, bare) == []
    async with stand.sessions() as session:
        user = await users_repo.get(session, bare)
        assert user is not None
        assert user.erp_role_codes == ["FINANCE"]
    assert (await stand.users.get(bare)).derived_access_refusal == "erp_roles"


async def test_a_user_created_with_a_set_returns_the_row_not_a_derived_matrix(
    stand: Stand,
) -> None:
    role = await stand.code_id("DIRECTOR")
    view, _ = await stand.users.create(
        SYSTEM, "set@railtech.uz", "Сотрудник Набора", [], platform_role_ids=[role]
    )
    assert view.personal_access is not None
    assert view.derived_access is None


async def test_the_last_owner_and_the_last_director_are_protected(stand: Stand) -> None:
    owner_id, owner = await stand.owner()
    with pytest.raises(LastAdminError):
        await stand.write(owner, owner_id, {"dashboard.queue": "read"})
    director, _ = await stand.person("dir@railtech.uz", await stand.code_id("DIRECTOR"))
    with pytest.raises(LastDirectorError):
        await stand.write(owner, director, {"dashboard.queue": "read"})
    # второй держатель снимает защиту
    second, _ = await stand.person("dir2@railtech.uz", await stand.code_id("DIRECTOR"))
    await stand.write(owner, director, {"dashboard.queue": "read"})
    assert second


async def test_two_directors_cannot_be_lowered_one_after_another(stand: Stand) -> None:
    _, owner = await stand.owner()
    code = await stand.code_id("DIRECTOR")
    first, _ = await stand.person("dir1@railtech.uz", code)
    second, _ = await stand.person("dir2@railtech.uz", code)
    await stand.write(owner, first, {"dashboard.queue": "read"})
    # the link to the set stays after a manual write, but the first no longer holds the rights
    with pytest.raises(LastDirectorError):
        await stand.write(owner, second, {"dashboard.queue": "read"})


async def test_two_owners_cannot_be_lowered_one_after_another(stand: Stand) -> None:
    first_id, first = await stand.owner()
    second_id, _ = await stand.person("owner2@railtech.uz", await stand.code_id("ADMIN"))
    await stand.write(first, second_id, {"dashboard.queue": "read"})
    with pytest.raises(LastAdminError):
        await stand.write(first, first_id, {"dashboard.queue": "read"})


async def test_an_inactive_second_holder_does_not_count(stand: Stand) -> None:
    _, owner = await stand.owner()
    code = await stand.code_id("DIRECTOR")
    first, _ = await stand.person("dir1@railtech.uz", code)
    second, _ = await stand.person("dir2@railtech.uz", code)
    async with stand.sessions() as session, session.begin():
        (await users_repo.get(session, second)).is_active = False  # type: ignore[union-attr]
    with pytest.raises(LastDirectorError):
        await stand.write(owner, first, {"dashboard.queue": "read"})


async def test_a_manual_write_then_patch_cannot_drop_the_last_director(stand: Stand) -> None:
    _, owner = await stand.owner()
    code = await stand.code_id("DIRECTOR")
    first, _ = await stand.person("dir1@railtech.uz", code)
    second, _ = await stand.person("dir2@railtech.uz", code)
    await stand.write(owner, second, {"dashboard.queue": "read"})  # the link to the set stays
    with pytest.raises(LastDirectorError):
        await stand.users.update(owner, first, UserPatch(is_active=False))
    other = await stand.roles.create(SYSTEM, "Другой набор", "", {"dashboard.queue": "read"}, [])
    with pytest.raises(LastDirectorError):
        await stand.users.update(owner, first, UserPatch(platform_role_ids=[other.id]))


async def test_a_manual_write_then_a_set_change_cannot_drop_the_last_owner(stand: Stand) -> None:
    first_id, first = await stand.owner()
    second_id, _ = await stand.person("owner2@railtech.uz", await stand.code_id("ADMIN"))
    await stand.write(first, second_id, {"admin": "read", "dashboard.queue": "read"})
    own = await stand.roles.create(SYSTEM, "Админ без владения", "", {"admin": "full"}, [])
    with pytest.raises(LastAdminError):
        await stand.users.update(first, first_id, UserPatch(platform_role_ids=[own.id]))


async def test_a_second_owner_lowered_a_little_still_counts_as_lowered(stand: Stand) -> None:
    """`admin: full` у обоих: отказ «последний администратор CRM» не срабатывает, держит только
    счёт владельцев по личной строке."""
    first_id, first = await stand.owner()
    second_id, _ = await stand.person("owner2@railtech.uz", await stand.code_id("ADMIN"))
    little = {"admin": "full", "dashboard.queue": "read"}
    await stand.write(first, second_id, little)
    with pytest.raises(LastAdminError):
        await stand.write(first, first_id, little)


async def test_changed_fields_follow_the_personal_row_after_a_manual_edit(
    stand: Stand, sessions: async_sessionmaker[AsyncSession]
) -> None:
    _, owner = await stand.owner()
    one = await stand.roles.create(SYSTEM, "Один", "", {"eds.inbox": "read"}, [])
    two = await stand.roles.create(SYSTEM, "Два", "", {"eds.inbox": "full"}, [])
    target, _ = await stand.person("target@railtech.uz", one.id)
    await stand.write(owner, target, {"eds.inbox": "full"})  # the row already equals set two
    await clear_outbox(sessions)
    await stand.users.update(owner, target, UserPatch(platform_role_ids=[two.id]))
    for data in await events(sessions):  # без изменений в правах `changed_fields` может не быть
        assert "permissions" not in data.get("changed_fields", []), data


def director_matrix() -> dict[str, str]:
    return dict(ROLE_ACCESS["DIRECTOR"])


DIRECTOR_FIELDS = list(ROLE_RESTRICTED_FIELDS["DIRECTOR"])


PATCHES = {
    "deactivate": lambda other: UserPatch(is_active=False),
    "service": lambda other: UserPatch(is_service=True),
    "same_set": lambda other: UserPatch(platform_role_ids=[other[0]]),
    "other_set": lambda other: UserPatch(platform_role_ids=[other[1]]),
}


@pytest.mark.parametrize("variant", sorted(PATCHES))
async def test_the_director_raised_by_a_write_is_the_last_one_after_the_old_is_lowered(
    stand: Stand, variant: str
) -> None:
    """X стал директором записью матрицы (его набор ниже), D1 понижен — X теперь последний."""
    _, owner = await stand.owner()
    first, _ = await stand.person("dir1@railtech.uz", await stand.code_id("DIRECTOR"))
    low = await stand.roles.create(SYSTEM, "Низкий", "", {"dashboard.queue": "read"}, [])
    other = await stand.roles.create(SYSTEM, "Другой", "", {"crm.leads": "read"}, [])
    x, _ = await stand.person("x@railtech.uz", low.id)
    await stand.write(owner, x, director_matrix(), DIRECTOR_FIELDS)
    await stand.write(owner, first, {"dashboard.queue": "read"})
    with pytest.raises(LastDirectorError):
        await stand.users.update(owner, x, PATCHES[variant]((low.id, other.id)))


@pytest.mark.parametrize("variant", ["deactivate", "service", "other_set"])
async def test_the_director_held_by_an_ordinary_set_is_the_last_one(
    stand: Stand, variant: str
) -> None:
    _, owner = await stand.owner()
    first, _ = await stand.person("dir1@railtech.uz", await stand.code_id("DIRECTOR"))
    held = await stand.roles.create(SYSTEM, "Как директор", "", director_matrix(), DIRECTOR_FIELDS)
    other = await stand.roles.create(SYSTEM, "Другой", "", {"crm.leads": "read"}, [])
    x, _ = await stand.person("x@railtech.uz", held.id)
    await stand.write(owner, first, {"dashboard.queue": "read"})
    with pytest.raises(LastDirectorError):
        await stand.users.update(owner, x, PATCHES[variant]((held.id, other.id)))


@pytest.mark.parametrize("variant", ["deactivate", "service"])
async def test_the_owner_cannot_leave_after_the_other_is_lowered_a_little(
    stand: Stand, variant: str
) -> None:
    first_id, first = await stand.owner()
    second_id, _ = await stand.person("owner2@railtech.uz", await stand.code_id("ADMIN"))
    await stand.write(first, second_id, {"admin": "full", "dashboard.queue": "read"})
    with pytest.raises(LastAdminError):
        await stand.users.update(first, first_id, PATCHES[variant]((0, 0)))


async def test_editing_an_ordinary_set_cannot_drop_the_last_director(stand: Stand) -> None:
    _, owner = await stand.owner()
    held = await stand.roles.create(SYSTEM, "Как директор", "", director_matrix(), DIRECTOR_FIELDS)
    await stand.person("x@railtech.uz", held.id)
    with pytest.raises(LastDirectorError):
        await stand.roles.update(
            owner, held.id, RolePatch(version=held.version, access={"dashboard.queue": "read"})
        )


async def test_an_edit_of_a_set_publishes_the_loss_of_a_manually_raised_right(
    stand: Stand, sessions: async_sessionmaker[AsyncSession]
) -> None:
    _, owner = await stand.owner()
    role = await stand.roles.create(SYSTEM, "Набор", "", {"eds.inbox": "read"}, [])
    target, _ = await stand.person("target@railtech.uz", role.id)
    await stand.write(owner, target, {"eds.inbox": "full"})
    await clear_outbox(sessions)
    await stand.roles.update(
        owner,
        role.id,
        RolePatch(version=role.version, access={"eds.inbox": "read", "crm.leads": "read"}),
    )
    (data,) = await events(sessions)
    assert data["changed_fields"] == ["permissions"]
    assert data["user"]["permissions"]["sections"] == {"eds.inbox": "read"}


async def test_a_non_owner_with_the_full_matrix_is_not_a_second_owner(stand: Stand) -> None:
    """X без пометки с полной матрицей ADMIN не держатель владельца: единственного владельца
    понизить нельзя."""
    owner_id, owner = await stand.owner()
    x, _ = await stand.with_set("x@railtech.uz", {"dashboard.queue": "read"})
    await stand.write(owner, x, dict(ROLE_ACCESS["ADMIN"]), list(ROLE_RESTRICTED_FIELDS["ADMIN"]))
    with pytest.raises(LastAdminError):
        await stand.write(owner, owner_id, {"dashboard.queue": "read"})


async def test_raising_the_trimmed_row_of_the_only_owner_is_not_a_loss(stand: Stand) -> None:
    owner_id, owner = await stand.owner()
    async with stand.sessions() as session, session.begin():
        (personal,) = await prepo.roles_of_user(session, owner_id)
        personal.access = {"admin": "read"}  # урезана в обход записи (старые данные)
    # владелец уже не держатель: повышение (даже не до полной матрицы) ничего не «теряет»
    await stand.write(owner, owner_id, {"admin": "full", "dashboard.queue": "read"})


async def test_restoring_a_lowered_row_by_the_same_set_is_a_raise(stand: Stand) -> None:
    _, owner = await stand.owner()
    role = await stand.roles.create(
        SYSTEM, "Набор", "", {"dashboard.queue": "full", "crm.leads": "read"}, []
    )
    target, _ = await stand.person("target@railtech.uz", role.id)
    patch = UserPatch(platform_role_ids=[role.id])
    asked = stand.asked
    await stand.users.update(SYSTEM, target, patch, step_up=stand.step_up)
    assert stand.asked == asked  # строка равна набору: ничего не поднимается
    await stand.write(owner, target, {"dashboard.queue": "read"})
    # вернуть строку к матрице набора — значит поднять её: нужен второй фактор
    await stand.users.update(SYSTEM, target, patch, step_up=stand.step_up)
    assert stand.asked == asked + 1  # понижение не просило код, возврат к набору просит


async def test_the_right_on_the_person_is_checked_before_the_row_is_read(stand: Stand) -> None:
    bare, _ = await make_user(stand.sessions, "bare@railtech.uz", ["manager"])
    stranger, _ = await make_user(stand.sessions, "stranger@railtech.uz", ["viewer"])
    with pytest.raises(GrantExceedsError):
        await stand.write(Actor(stranger.id, "user"), bare.id, {"crm.leads": "read"}, version=1)


async def test_the_write_queues_one_erp_sync_and_one_identity_event(
    stand: Stand, sessions: async_sessionmaker[AsyncSession]
) -> None:
    _, owner = await stand.owner()
    target, _ = await stand.with_set("target@railtech.uz", {"dashboard.queue": "read"})
    await clear_outbox(sessions)
    stand.queue.jobs.clear()
    await stand.write(owner, target, {"dashboard.queue": "read", "eds.inbox": "read"})
    assert stand.queue.jobs == [("provision", target)]
    data = await events(sessions)
    assert len(data) == 1
    assert data[0]["changed_fields"] == ["permissions"]
    assert data[0]["user"]["permissions"]["sections"] == {"eds.inbox": "read"}
    await clear_outbox(sessions)
    stand.queue.jobs.clear()
    await stand.write(
        owner, target, {"dashboard.queue": "read", "eds.inbox": "read"}
    )  # без изменений
    assert stand.queue.jobs == []
    assert await events(sessions) == []


async def test_the_applied_set_survives_a_manual_edit(stand: Stand) -> None:
    _, owner = await stand.owner()
    role = await stand.roles.create(SYSTEM, "Один набор", "", {"dashboard.queue": "read"}, [])
    target, _ = await stand.person("target@railtech.uz", role.id)
    written = await stand.write(owner, target, {"dashboard.queue": "full"})
    assert written.applied_set_id == role.id


@pytest.fixture
def queue() -> Queue:
    return Queue()


@pytest.fixture
def client(
    sessions: async_sessionmaker[AsyncSession], live_settings: Settings, queue: Queue
) -> Iterator[TestClient]:
    yield from make_client(sessions, live_settings, queue)


async def test_the_api_reloads_casbin_and_asks_a_code_only_for_raising(
    stand: Stand, client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await stand.owner()
    owner_headers = login(client, "owner@railtech.uz", PASSWORD)
    target, _ = await stand.with_set("target@railtech.uz", {"dashboard.queue": "read"})
    target_headers = login(client, "target@railtech.uz", PASSWORD)
    assert client.get("/api/v1/leads", headers=target_headers).status_code == 403
    _, _, version = await stand.row(target)
    body = {
        "access": {"dashboard.queue": "read", "crm.leads": "full"},
        "restricted_fields": [],
        "version": version,
    }
    # вход с кодом включён уже после входа: повышение без токена — отказ
    async with sessions() as session, session.begin():
        owner_row = await users_repo.by_email(session, "owner@railtech.uz")
        assert owner_row is not None
        owner_row.totp_enabled_at = datetime.now(UTC)
    denied = client.put(f"/api/v1/users/{target}/access", json=body, headers=owner_headers)
    assert denied.status_code == 403
    assert denied.json()["code"] == "step_up_required"
    assert client.get("/api/v1/leads", headers=target_headers).status_code == 403
    # понижение — без кода
    low = {"access": {}, "restricted_fields": [], "version": version}
    lowered = client.put(f"/api/v1/users/{target}/access", json=low, headers=owner_headers)
    assert lowered.status_code == 200, lowered.text
    assert lowered.json()["version"] == version + 1
    stale = client.put(f"/api/v1/users/{target}/access", json=low, headers=owner_headers)
    assert stale.status_code == 409
    assert stale.json()["code"] == "access_version_conflict"


async def test_the_right_acts_in_the_same_process_right_after_the_write(
    stand: Stand, client: TestClient
) -> None:
    """Правила casbin перечитаны обработчиком: выдача и снятие действуют сразу, без перезапуска."""
    await stand.owner()
    owner_headers = login(client, "owner@railtech.uz", PASSWORD)
    target, _ = await stand.with_set("target@railtech.uz", {"dashboard.queue": "read"})
    target_headers = login(client, "target@railtech.uz", PASSWORD)
    url = f"/api/v1/users/{target}/access"
    assert client.get("/api/v1/leads", headers=target_headers).status_code == 403
    version = (await stand.row(target))[2]
    given = {"access": {"crm.leads": "read"}, "restricted_fields": [], "version": version}
    granted = client.put(url, json=given, headers=owner_headers)
    assert granted.status_code == 200, granted.text
    assert client.get("/api/v1/leads", headers=target_headers).status_code == 200
    taken = {"access": {}, "restricted_fields": [], "version": version + 1}
    assert client.put(url, json=taken, headers=owner_headers).status_code == 200
    assert client.get("/api/v1/leads", headers=target_headers).status_code == 403


# --- ROUND 5: личная строка — единственный источник прав ---


async def crm_roles(stand: Stand, user_id: int) -> list[str]:
    async with stand.sessions() as session:
        return await users_repo.roles_of(session, user_id)


async def test_a_rename_keeps_the_crm_role_of_a_lowered_row(stand: Stand) -> None:
    _, owner = await stand.owner()
    x, x_actor = await stand.with_set("x@railtech.uz", {"admin": "full", "dashboard.queue": "full"})
    assert await crm_roles(stand, x) == ["admin"]
    await stand.write(owner, x, {"dashboard.queue": "read"})
    assert await crm_roles(stand, x) == ["viewer"]
    await stand.users.update(x_actor, x, UserPatch(full_name="Новое имя"))
    assert await crm_roles(stand, x) == ["viewer"]


async def test_a_rename_keeps_the_crm_role_of_a_raised_row(stand: Stand) -> None:
    _, owner = await stand.owner()
    x, x_actor = await stand.with_set("x@railtech.uz", {"dashboard.queue": "read"})
    await stand.write(owner, x, {"dashboard.queue": "read", "crm.leads": "full"})
    assert await crm_roles(stand, x) == ["manager"]
    await stand.users.update(x_actor, x, UserPatch(full_name="Новое имя"))
    assert await crm_roles(stand, x) == ["manager"]


async def holders_of_director(stand: Stand) -> set[int]:
    async with stand.sessions() as session:
        return {
            u.id
            for u, p in await prepo.active_people_with_personal(session)
            if p is not None and not above((p.access, p.restricted_fields), _DIRECTOR_MATRIX)
        }


async def test_create_admin_cannot_drop_the_last_director(stand: Stand) -> None:
    _, owner = await stand.owner()
    d1, _ = await stand.person("dir1@railtech.uz", await stand.code_id("DIRECTOR"))
    x, _ = await stand.with_set("x@railtech.uz", {"dashboard.queue": "read"})
    await stand.write(owner, x, ROLE_ACCESS["DIRECTOR"], list(ROLE_RESTRICTED_FIELDS["DIRECTOR"]))
    low = await stand.roles.create(SYSTEM, "Низкий", "", {"dashboard.queue": "read"}, [])
    await stand.users.update(owner, d1, UserPatch(platform_role_ids=[low.id]))
    assert await holders_of_director(stand) == {x}
    # ADMIN строки X не ниже директора, но при перезаписи копией «наборы + ADMIN» он остался бы;
    # главное — путь идёт через узкое место и не стирает ручное повышение
    await stand.users.bootstrap_admin("x@railtech.uz", "X", "Very-Long-Pass-12345!")
    assert await holders_of_director(stand) == {x}


async def test_create_admin_raises_the_row_without_overwriting_a_manual_raise(
    stand: Stand,
) -> None:
    _, owner = await stand.owner()
    x, _ = await stand.with_set("x@railtech.uz", {"dashboard.queue": "read"})
    await stand.write(
        owner, x, {"dashboard.queue": "read", "crm.leads": "full", "erp.stock": "full"}
    )
    await stand.users.bootstrap_admin("x@railtech.uz", "X", "Very-Long-Pass-12345!")
    access, _, _ = await stand.row(x)
    assert access["crm.leads"] == "full"
    assert access["erp.stock"] == "full"
    assert access["admin"] == "full"


async def test_a_set_edit_that_raises_a_lowered_row_asks_for_the_code(stand: Stand) -> None:
    _, owner = await stand.owner()
    role = await stand.roles.create(
        SYSTEM, "Продажи", "", {"crm.leads": "full", "dashboard.queue": "read"}, []
    )
    x, _ = await stand.person("x@railtech.uz", role.id)
    await stand.write(owner, x, {"dashboard.queue": "read"})
    current = await stand.roles.get(role.id)
    widen = RolePatch(
        version=current.version, access={"crm.leads": "full", "dashboard.queue": "full"}
    )
    asked = stand.asked
    await stand.roles.update(owner, role.id, widen, step_up=stand.step_up)
    assert stand.asked == asked + 1


async def test_a_set_edit_that_only_narrows_does_not_ask(stand: Stand) -> None:
    _, owner = await stand.owner()
    role = await stand.roles.create(
        SYSTEM, "Продажи", "", {"dashboard.queue": "read", "crm.leads": "read"}, []
    )
    await stand.person("x@railtech.uz", role.id)
    current = await stand.roles.get(role.id)
    asked = stand.asked
    await stand.roles.update(
        owner,
        role.id,
        RolePatch(version=current.version, access={"dashboard.queue": "read"}),
        step_up=stand.step_up,
    )
    assert stand.asked == asked


async def test_me_reports_the_lowered_row_next_to_the_unchanged_sets(
    stand: Stand, client: TestClient
) -> None:
    _, owner = await stand.owner()
    role = await stand.roles.create(
        SYSTEM, "Склад", "", {"erp.stock": "read", "dashboard.queue": "read"}, ["supplier_prices"]
    )
    x_id = (await stand.person("y@railtech.uz", role.id))[0]
    await stand.write(owner, x_id, {"dashboard.queue": "read"}, [])
    me = client.get("/api/v1/me", headers=login(client, "y@railtech.uz", PASSWORD)).json()
    # BFF считает права по `personal_access`, наборы остаются «откуда»: их матрицы как в main
    assert me["personal_access"]["access"] == {"dashboard.queue": "read"}
    assert me["personal_access"]["restricted_fields"] == []
    (ref,) = me["platform_role_refs"]
    assert ref["access"] == {"erp.stock": "read", "dashboard.queue": "read"}
    assert ref["restricted_fields"] == ["supplier_prices"]


async def test_an_admin_clone_set_cannot_take_the_only_owner(stand: Stand) -> None:
    owner_id, owner = await stand.owner()
    clone = await stand.roles.create(
        SYSTEM, "Клон", "", dict(ROLE_ACCESS["ADMIN"]), list(ROLE_RESTRICTED_FIELDS["ADMIN"])
    )
    with pytest.raises(LastAdminError):
        await stand.users.update(owner, owner_id, UserPatch(platform_role_ids=[clone.id]))


async def test_a_granter_with_a_lowered_row_cannot_grant_by_his_set(stand: Stand) -> None:
    _, owner = await stand.owner()
    hr_id, hr = await stand.hr()
    target, _ = await stand.with_set("target@railtech.uz", {"dashboard.queue": "read"})
    # набор HR даёт `crm.leads: read`, но владелец понизил его строку: по набору выдавать нельзя
    await stand.write(owner, hr_id, {"admin": "full", "dashboard.queue": "read"})
    with pytest.raises(GrantExceedsError):
        await stand.write(hr, target, {"dashboard.queue": "read", "crm.leads": "read"})
    await stand.write(hr, target, {"dashboard.queue": "read"})  # в пределах строки — можно


async def test_the_row_check_skips_rows_edited_by_hand(stand: Stand) -> None:
    from app.cli.verify_personal_rows import verify

    _, owner = await stand.owner()
    x, _ = await stand.with_set("x@railtech.uz", {"crm.leads": "full", "dashboard.queue": "full"})
    mark = f"user {x}:"
    async with stand.sessions() as session:
        assert [p for p in await verify(session) if p.startswith(mark)] == []
    await stand.write(owner, x, {"dashboard.queue": "read"})
    async with stand.sessions() as session:
        # ручная правка — не расхождение с наборами
        assert [p for p in await verify(session) if p.startswith(mark)] == []

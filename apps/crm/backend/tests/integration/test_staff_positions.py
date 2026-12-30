"""DM-POSITIONS-1: у сотрудника код должности из справочника ERP рядом с прежней строкой."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bus import snapshots
from app.config import Settings
from app.domain.errors import (
    GrantExceedsError,
    Reason,
    UpstreamUnavailableError,
    ValidationFailedError,
)
from app.domain.signature_sets import LetterFacts
from app.domain.staff_positions import StaffPosition
from app.main import create_app
from app.models.auth import User
from app.repositories import platform_roles as prepo
from app.security.audit import Actor
from app.services.mail_signature import sign_letter
from app.services.platform_roles import PlatformRoleService
from app.services.settings import SettingsService
from app.services.staff_positions import SqlStaffPositionCopyStore, StaffPositionsService
from app.services.user_positions import UserPositionService
from app.services.user_views import UserPatch
from app.services.users import UserService
from tests.integration.crm_helpers import login, make_user

pytestmark = pytest.mark.integration
SYSTEM = Actor.system()

ENGINEER = StaffPosition("engineer", "Инженер", "Muhandis", "Engineer", True, 10)
CHIEF = StaffPosition("chief", "Главный инженер", "", "Chief engineer", True, 20)
DRIVER = StaffPosition("driver", "Водитель", "Haydovçi", "Driver", False, 30)
ALL = [ENGINEER, CHIEF, DRIVER]


class FakePositions:
    def __init__(self, positions: list[StaffPosition] | None = None) -> None:
        self.positions = ALL if positions is None else positions

    async def get(self) -> list[StaffPosition]:
        return list(self.positions)

    async def refresh(self) -> list[StaffPosition]:
        return list(self.positions)


class GrowingClient:
    """ERP, в справочник которого добавляют должности между вызовами (счётчик чтений — `reads`)."""

    def __init__(self, positions: list[StaffPosition]) -> None:
        self.positions = list(positions)
        self.reads = 0

    async def staff_positions(self) -> list[StaffPosition]:
        self.reads += 1
        return list(self.positions)


class DownClient:
    async def staff_positions(self) -> list[StaffPosition]:
        raise UpstreamUnavailableError("down", reason=Reason.ERP_UNAVAILABLE)


async def _user(
    sessions: async_sessionmaker[AsyncSession], email: str, position: str | None = None
) -> int:
    account, _ = await make_user(sessions, email, ["viewer"])
    if position is not None:
        async with sessions() as session, session.begin():
            user = await session.get(User, account.id)
            assert user is not None
            user.position = position
    return account.id


async def _row(
    sessions: async_sessionmaker[AsyncSession], user_id: int
) -> tuple[str | None, str | None]:
    async with sessions() as session:
        user = await session.get(User, user_id)
    assert user is not None
    return user.position, user.position_code


async def _save_copy(
    sessions: async_sessionmaker[AsyncSession], items: list[StaffPosition]
) -> None:
    await SqlStaffPositionCopyStore(sessions).save(items)


async def test_code_is_written_with_the_russian_name_as_a_snapshot(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    service = UserService(sessions, positions=FakePositions())
    user_id = await _user(sessions, "xqa@railtech.uz", "Инженер-проектировщик")
    view = await service.update(SYSTEM, user_id, UserPatch(position_code="engineer"))
    assert (view.position, view.position_code) == ("Инженер", "engineer")
    assert await _row(sessions, user_id) == ("Инженер", "engineer")


async def test_create_with_a_code(sessions: async_sessionmaker[AsyncSession]) -> None:
    service = UserService(sessions, positions=FakePositions())
    view, _ = await service.create(
        SYSTEM, "xqn@railtech.uz", "Новый", ["viewer"], position_code="chief"
    )
    assert (view.position, view.position_code) == ("Главный инженер", "chief")


async def test_unknown_code_is_a_clear_refusal_not_a_server_error(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    user_id = await _user(sessions, "xqb@railtech.uz", "Как было")
    for positions in (
        FakePositions(),
        FakePositions([]),
    ):  # справочник пуст или недоступен без копии
        service = UserService(sessions, positions=positions)
        with pytest.raises(ValidationFailedError) as caught:
            await service.update(SYSTEM, user_id, UserPatch(position_code="nobody"))
        assert caught.value.details["reason"] == Reason.POSITION_UNKNOWN.value
    with pytest.raises(ValidationFailedError):
        await UserService(sessions, positions=FakePositions([])).update(
            SYSTEM, user_id, UserPatch(position_code="engineer")
        )
    assert await _row(sessions, user_id) == ("Как было", None)  # ничего не записано


async def test_disabled_position_is_not_given_to_new_people_but_stays_where_chosen(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    service = UserService(sessions, positions=FakePositions())
    holder = await _user(sessions, "xqc@railtech.uz")
    newcomer = await _user(sessions, "xqd@railtech.uz")
    async with sessions() as session, session.begin():
        user = await session.get(User, holder)
        assert user is not None
        user.position, user.position_code = "Водитель", "driver"  # выбрана до выключения
    with pytest.raises(ValidationFailedError):
        await service.update(SYSTEM, newcomer, UserPatch(position_code="driver"))
    # у того, у кого выбрана, правка карточки с тем же кодом проходит
    view = await service.update(SYSTEM, holder, UserPatch(position_code="driver", full_name="Иван"))
    assert view.position_code == "driver"


async def test_erp_down_card_is_saved_by_the_stored_copy(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await _save_copy(sessions, ALL)
    erp = StaffPositionsService(DownClient(), SqlStaffPositionCopyStore(sessions))
    service = UserService(sessions, positions=erp)
    user_id = await _user(sessions, "xqe@railtech.uz")
    view = await service.update(SYSTEM, user_id, UserPatch(position_code="engineer"))
    assert view.position == "Инженер"
    assert view.position_names == {"ru": "Инженер", "uz": "Muhandis", "en": "Engineer"}
    with pytest.raises(ValidationFailedError):  # такого нет и в копии
        await service.update(SYSTEM, user_id, UserPatch(position_code="ghost"))


async def test_erp_down_and_no_copy_card_still_saves_without_a_code(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    erp = StaffPositionsService(DownClient(), SqlStaffPositionCopyStore(sessions))
    service = UserService(sessions, positions=erp)
    user_id = await _user(sessions, "xqf@railtech.uz")
    view = await service.update(SYSTEM, user_id, UserPatch(full_name="Другое имя"))
    assert view.full_name == "Другое имя"
    assert (await service.get(user_id)).position_code is None


async def test_free_text_drops_the_code_but_the_same_text_keeps_it(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    service = UserService(sessions, positions=FakePositions())
    user_id = await _user(sessions, "xqg@railtech.uz")
    await service.update(SYSTEM, user_id, UserPatch(position_code="engineer"))
    await service.update(SYSTEM, user_id, UserPatch(position=" инженер "))
    assert (await _row(sessions, user_id))[1] == "engineer"
    await service.update(SYSTEM, user_id, UserPatch(position="Директор по продажам"))
    assert await _row(sessions, user_id) == ("Директор по продажам", None)


async def test_clearing_the_code_leaves_the_text(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    service = UserService(sessions, positions=FakePositions())
    user_id = await _user(sessions, "xqh@railtech.uz")
    await service.update(SYSTEM, user_id, UserPatch(position_code="engineer"))
    await service.update(SYSTEM, user_id, UserPatch(position_code=""))
    assert await _row(sessions, user_id) == ("Инженер", None)


async def test_names_by_language_and_fallback_in_the_user_view(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await _save_copy(sessions, ALL)
    service = UserService(sessions, positions=FakePositions())
    chosen = await _user(sessions, "xqi@railtech.uz")
    old = await _user(sessions, "xqj@railtech.uz", "Старая строка")
    await service.update(SYSTEM, chosen, UserPatch(position_code="chief"))
    views = {v.id: v for v in await service.list_all()}
    assert views[chosen].position_names == {
        "ru": "Главный инженер",
        "uz": "",
        "en": "Chief engineer",
    }
    assert views[old].position_names is None  # прежняя строка без кода — как есть
    assert views[old].position == "Старая строка"


async def test_signature_follows_the_letter_language_and_the_bus_snapshot_stays_russian(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await _save_copy(sessions, ALL)
    service = UserService(sessions, positions=FakePositions())
    user_id = await _user(sessions, "xqk@railtech.uz")
    await service.update(SYSTEM, user_id, UserPatch(position_code="engineer", language="uz"))
    async with sessions() as session:
        user = await session.get(User, user_id)
        assert user is not None
        snapshot = await snapshots.user_snapshot(session, user)
        # событие пока не несёт код и названия: в EDS уходит русская строка, не язык интерфейса
        assert snapshot["position"] == "Инженер"
        letters = {}
        for lang in ("ru", "uz", "en"):
            text, _ = await sign_letter(
                session,
                SettingsService(sessions),
                user_id,
                LetterFacts(),
                "short",
                lang,
                "Текст",
                None,
                to=None,
            )
            letters[lang] = text
    assert "Инженер" in letters["ru"]
    assert "Muhandis" in letters["uz"]
    assert "Engineer" in letters["en"]
    # пустой перевод — русский, а не пусто
    await service.update(SYSTEM, user_id, UserPatch(position_code="chief"))
    async with sessions() as session:
        text, _ = await sign_letter(
            session,
            SettingsService(sessions),
            user_id,
            LetterFacts(),
            "short",
            "uz",
            "Т",
            None,
            to=None,
        )
    assert "Главный инженер" in text


async def test_old_string_without_code_goes_to_the_snapshot_as_is(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    user_id = await _user(sessions, "xql@railtech.uz", "Менеджер по закупкам")
    async with sessions() as session:
        user = await session.get(User, user_id)
        assert user is not None
        assert (await snapshots.user_snapshot(session, user))["position"] == "Менеджер по закупкам"


# --- очередь «не из справочника» и привязка ------------------------------------------------------


async def test_queue_groups_texts_ignoring_case_and_edge_spaces(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    for i, text in enumerate(["Инженер", " инженер ", "ИНЖЕНЕР", "Бухгалтер", ""]):
        await _user(sessions, f"xqq{i}@railtech.uz", text)
    service = UserPositionService(sessions, FakePositions())
    assert [(r.text, r.count) for r in await service.unlisted()] == [
        ("Инженер", 3),
        ("Бухгалтер", 1),
    ]


async def test_bind_links_everyone_with_the_text_and_leaves_the_rest(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    a = await _user(sessions, "xqm1@railtech.uz", "Инженер")
    b = await _user(sessions, "xqm2@railtech.uz", "  ИНЖЕНЕР ")
    other = await _user(sessions, "xqm3@railtech.uz", "Инженер-конструктор")
    service = UserPositionService(sessions, FakePositions())
    result = await service.bind(SYSTEM, "инженер", "engineer")
    assert (result.bound, result.skipped) == (2, 0)
    assert await _row(sessions, a) == ("Инженер", "engineer")
    assert await _row(sessions, b) == ("Инженер", "engineer")
    assert await _row(sessions, other) == ("Инженер-конструктор", None)
    assert [r.text for r in await service.unlisted()] == ["Инженер-конструктор"]


async def test_bind_sends_the_new_code_to_erp_for_people_with_erp_access(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """SIGN-POS: ERP печатает должность по коду — привязанным уходит провижининг."""
    with_erp = await _user(sessions, "xqe1@railtech.uz", "Инженер")
    crm_only = await _user(sessions, "xqe2@railtech.uz", "Инженер")
    async with sessions() as session, session.begin():
        user = await session.get(User, with_erp)
        assert user is not None
        user.platform_access = ["crm", "erp"]
    queued: list[tuple[str, int]] = []

    async def enqueue(action: str, user_id: int, transfer_to: int | None = None) -> None:
        queued.append((action, user_id))

    service = UserPositionService(sessions, FakePositions(), erp_sync=enqueue)
    result = await service.bind(SYSTEM, "Инженер", "engineer")
    assert result.bound == 2
    assert queued == [("provision", with_erp)]
    assert crm_only not in [uid for _, uid in queued]


async def test_bind_to_an_unknown_code_is_refused(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    user_id = await _user(sessions, "xqn1@railtech.uz", "Инженер")
    with pytest.raises(ValidationFailedError):
        await UserPositionService(sessions, FakePositions()).bind(SYSTEM, "Инженер", "ghost")
    assert await _row(sessions, user_id) == ("Инженер", None)


async def test_bind_respects_the_level_rule_and_says_how_many_are_left(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    roles = PlatformRoleService(sessions)
    users = UserService(sessions, positions=FakePositions())
    hr_role = await roles.create(
        SYSTEM, "Кадровик", "", {"admin": "full", "dashboard.queue": "full"}, []
    )
    low_role = await roles.create(SYSTEM, "Очередь", "", {"dashboard.queue": "read"}, [])
    async with sessions() as session:
        owner_role = (await prepo.by_codes(session, ["ADMIN"]))[0]
    hr, _ = await make_user(sessions, "xqhr@railtech.uz", ["viewer"])
    await users.update(SYSTEM, hr.id, UserPatch(platform_role_ids=[hr_role.id]))
    low = await _user(sessions, "xqlow@railtech.uz", "Инженер")
    await users.update(SYSTEM, low, UserPatch(platform_role_ids=[low_role.id]))
    boss = await _user(sessions, "xqboss@railtech.uz", "Инженер")
    await users.update(SYSTEM, boss, UserPatch(platform_role_ids=[owner_role.id]))

    result = await UserPositionService(sessions, FakePositions()).bind(
        Actor(hr.id, "user"), "Инженер", "engineer"
    )
    assert (result.bound, result.skipped) == (1, 1)
    assert await _row(sessions, low) == ("Инженер", "engineer")
    assert await _row(sessions, boss) == ("Инженер", None)  # выше уровня: не тронут
    # тот же отказ у обычной правки карточки
    with pytest.raises(GrantExceedsError):
        await users.update(Actor(hr.id, "user"), boss, UserPatch(position_code="engineer"))


# --- API ----------------------------------------------------------------------------------------


@pytest.fixture
def client(
    sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> Iterator[TestClient]:
    app = create_app(live_settings)
    with TestClient(app) as test_client:
        container = app.state.container
        container.__dict__["staff_positions"] = FakePositions()
        for name in ("user_service", "user_positions"):
            container.__dict__.pop(name, None)
        yield test_client


async def test_api_card_queue_and_link(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    admin, password = await make_user(sessions, "xqadm@railtech.uz", ["admin"])
    staff = await _user(sessions, "xqs1@railtech.uz", "Инженер")
    await _user(sessions, "xqs2@railtech.uz", "инженер")
    headers = login(client, admin.email, password)

    queue = client.get("/api/v1/users/positions/unlisted", headers=headers)
    assert queue.status_code == 200
    assert queue.json() == [{"text": "Инженер", "count": 2}]

    bad = client.patch(f"/api/v1/users/{staff}", json={"position_code": "ghost"}, headers=headers)
    assert bad.status_code == 422
    assert bad.json()["details"]["reason"] == "position_unknown"

    ok = client.patch(f"/api/v1/users/{staff}", json={"position_code": "engineer"}, headers=headers)
    assert ok.status_code == 200
    body = ok.json()
    assert (body["position"], body["position_code"]) == ("Инженер", "engineer")

    link = client.post(
        "/api/v1/users/positions/link",
        json={"text": "Инженер", "code": "engineer"},
        headers=headers,
    )
    assert link.json() == {"bound": 1, "skipped": 0}  # первый уже привязан правкой карточки
    assert client.get("/api/v1/users/positions/unlisted", headers=headers).json() == []


# --- справочник пополнили между чтениями (кэш 60 с в памяти) --------------------------------------

MANAGER = StaffPosition("sales_manager", "Менеджер по продажам", "", "", True, 40)
BUYER = StaffPosition("buyer", "Закупщик", "", "", True, 50)


async def test_bind_twice_in_a_row_sees_a_position_added_a_moment_ago(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    client = GrowingClient(ALL)
    erp = StaffPositionsService(client, SqlStaffPositionCopyStore(sessions))
    service = UserPositionService(sessions, erp)
    first = await _user(sessions, "xqr1@railtech.uz", "Менеджер по продажам")
    second = await _user(sessions, "xqr2@railtech.uz", "Закупщик")
    await erp.get()  # память заполнена и свежа
    client.positions.append(MANAGER)  # «Добавить в справочник» из очереди
    assert (await service.bind(SYSTEM, "Менеджер по продажам", "sales_manager")).bound == 1
    client.positions.append(BUYER)  # и сразу второй раз, внутри тех же 60 с
    assert (await service.bind(SYSTEM, "Закупщик", "buyer")).bound == 1
    assert await _row(sessions, first) == ("Менеджер по продажам", "sales_manager")
    assert await _row(sessions, second) == ("Закупщик", "buyer")


async def test_card_accepts_a_position_just_added_to_the_dictionary(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    client = GrowingClient(ALL)
    erp = StaffPositionsService(client, SqlStaffPositionCopyStore(sessions))
    service = UserService(sessions, positions=erp)
    user_id = await _user(sessions, "xqr3@railtech.uz")
    await erp.get()
    client.positions.append(MANAGER)
    view = await service.update(SYSTEM, user_id, UserPatch(position_code="sales_manager"))
    assert view.position_code == "sales_manager"


async def test_unknown_code_rereads_erp_once_and_is_then_refused(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    client = GrowingClient(ALL)
    erp = StaffPositionsService(client, SqlStaffPositionCopyStore(sessions))
    service = UserService(sessions, positions=erp)
    user_id = await _user(sessions, "xqr4@railtech.uz", "Как было")
    await erp.get()
    assert client.reads == 1
    with pytest.raises(ValidationFailedError) as caught:
        await service.update(SYSTEM, user_id, UserPatch(position_code="ghost"))
    assert caught.value.details["reason"] == Reason.POSITION_UNKNOWN.value
    assert client.reads == 2  # одно повторное чтение, не больше
    await service.update(SYSTEM, user_id, UserPatch(position_code="engineer"))
    assert client.reads == 2  # известный код ERP не дёргает


async def test_bind_refuses_a_disabled_position(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    user_id = await _user(sessions, "xqr5@railtech.uz", "Водитель")
    with pytest.raises(ValidationFailedError) as caught:
        await UserPositionService(sessions, FakePositions()).bind(SYSTEM, "Водитель", "driver")
    assert caught.value.details["reason"] == Reason.POSITION_UNKNOWN.value
    assert await _row(sessions, user_id) == ("Водитель", None)


async def test_clearing_code_and_text_together_removes_the_position(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    service = UserService(sessions, positions=FakePositions())
    user_id = await _user(sessions, "xqr6@railtech.uz")
    await service.update(SYSTEM, user_id, UserPatch(position_code="engineer"))
    await service.update(SYSTEM, user_id, UserPatch(position_code="", position=""))
    assert await _row(sessions, user_id) == (None, None)
    assert await UserPositionService(sessions, FakePositions()).unlisted() == []

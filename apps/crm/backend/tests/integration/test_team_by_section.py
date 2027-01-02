"""Сотрудники по разделу каталога: `GET /team?section=&level=` (D1-8, B-007) на настоящем Postgres.

Выбор исполнителя зоны резолюции и виз: активные сотрудники, у которых объединение матриц ролей
даёт раздел на уровне. Отдаются только id, имя, инициалы и должность. Право — чтение сотрудников
(`users:read`, раздел `admin` не ниже чтения); `GET /team` без параметров — прежний список «кому
передать лида» (`leads:read`).
"""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.main import create_app
from app.models.auth import User
from app.repositories import platform_roles as prepo
from app.security.audit import Actor
from app.services.user_views import UserPatch
from app.services.users import UserService
from tests.integration.crm_helpers import PASSWORD, login, make_user

pytestmark = pytest.mark.integration


@pytest.fixture
def client(
    sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> Iterator[TestClient]:
    with TestClient(create_app(live_settings)) as test_client:
        yield test_client


async def staff(
    sessions: async_sessionmaker[AsyncSession],
    email: str,
    name: str,
    codes: list[str],
    position: str | None = None,
) -> int:
    """Сотрудник с ролями каталога по кодам (`ADMIN`, `tpl:SUPPLY`, ...), пароль сменён."""
    account, _ = await make_user(sessions, email, ["viewer"])
    async with sessions() as session:
        ids = [r.id for r in await prepo.by_codes(session, codes)]
    await UserService(sessions).update(
        Actor.system(),
        account.id,
        UserPatch(platform_role_ids=ids, full_name=name, position=position),
    )
    return account.id


@pytest.fixture
async def team(sessions: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    return {
        "director": await staff(sessions, "dir@railtech.uz", "Рустам Директоров", ["DIRECTOR"]),
        "admin": await staff(sessions, "adm@railtech.uz", "Админ Админов", ["ADMIN"]),
        "manager": await staff(
            sessions, "man@railtech.uz", "Алия Каримова", ["tpl:MANAGER"], "Менеджер"
        ),
        "supply": await staff(
            sessions, "sup@railtech.uz", "Сардор Снабженцев", ["tpl:SUPPLY"], "Снабженец"
        ),
        "engineer": await staff(sessions, "eng@railtech.uz", "Ильдар Инженеров", ["tpl:ENGINEER"]),
        "accountant": await staff(
            sessions, "acc@railtech.uz", "Бахтиёр Бухгалтеров", ["tpl:ACCOUNTANT"], "Бухгалтер"
        ),
        "both": await staff(
            sessions, "both@railtech.uz", "Универсал Двоякин", ["tpl:SUPPLY", "tpl:ACCOUNTANT"]
        ),
    }


def ask(client: TestClient, who: str, query: str = "") -> Any:
    return client.get(f"/api/v1/team{query}", headers=login(client, who, PASSWORD))


def names(response: Any) -> list[str]:
    assert response.status_code == 200, response.text
    return [m["full_name"] for m in response.json()]


async def test_zone_sections_list_their_holders_at_full(
    client: TestClient, team: dict[str, int]
) -> None:
    goods = ask(client, "dir@railtech.uz", "?section=erp.calc.goods&level=full")
    services = ask(client, "dir@railtech.uz", "?section=erp.calc.services&level=full")
    payments = ask(client, "dir@railtech.uz", "?section=eds.payments&level=full")

    assert names(goods) == ["Рустам Директоров", "Сардор Снабженцев", "Универсал Двоякин"]
    assert names(services) == ["Ильдар Инженеров", "Рустам Директоров"]
    # D2-4: директор читает «Счета и оплаты» (read), оплату ведёт бухгалтер — на full его нет
    assert names(payments) == ["Бахтиёр Бухгалтеров", "Универсал Двоякин"]


async def test_read_level_includes_full_and_full_excludes_read_only_holders(
    client: TestClient, team: dict[str, int]
) -> None:
    """У менеджера `eds.payments` — чтение: на уровне `read` он есть, на `full` — нет."""
    read = ask(client, "dir@railtech.uz", "?section=eds.payments&level=read")
    full = ask(client, "dir@railtech.uz", "?section=eds.payments&level=full")

    assert "Алия Каримова" in names(read)
    assert {"Бахтиёр Бухгалтеров", "Рустам Директоров"} <= set(names(read))
    assert "Алия Каримова" not in names(full)


async def test_reply_has_only_id_name_initials_and_position(
    client: TestClient, team: dict[str, int]
) -> None:
    body = ask(client, "dir@railtech.uz", "?section=eds.payments&level=full").json()

    accountant = next(m for m in body if m["id"] == team["accountant"])
    assert accountant == {
        "id": team["accountant"],
        "full_name": "Бахтиёр Бухгалтеров",
        "initials": "ББ",
        "position": "Бухгалтер",
    }
    assert team["director"] not in {m["id"] for m in body}, "директор на уровне full не числится"
    on_read = ask(client, "dir@railtech.uz", "?section=eds.payments&level=read").json()
    director = next(m for m in on_read if m["id"] == team["director"])
    assert director["position"] is None
    assert "@" not in str(body), "почты нет"
    for member in body:
        assert set(member) == {"id", "full_name", "initials", "position"}


async def test_inactive_and_legacy_only_staff_are_not_listed(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], team: dict[str, int]
) -> None:
    await make_user(sessions, "legacy@railtech.uz", ["manager"])  # базовая роль без ролей Платформы
    async with sessions() as session, session.begin():
        await session.execute(update(User).where(User.id == team["supply"]).values(is_active=False))

    goods = names(ask(client, "dir@railtech.uz", "?section=erp.calc.goods&level=full"))

    assert goods == [
        "Рустам Директоров",
        "Универсал Двоякин",
    ]  # без отключённого снабженца и legacy
    legacy = names(ask(client, "dir@railtech.uz", "?section=crm.leads&level=read"))
    assert "legacy" not in legacy


async def test_changing_a_role_changes_the_list(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], team: dict[str, int]
) -> None:
    async with sessions() as session:
        (director,) = await prepo.by_codes(session, ["DIRECTOR"])
    await UserService(sessions).update(
        Actor.system(), team["supply"], UserPatch(platform_role_ids=[director.id])
    )

    services = names(ask(client, "dir@railtech.uz", "?section=erp.calc.services&level=full"))

    assert "Сардор Снабженцев" in services  # директорская роль держит все три раздела зон


@pytest.mark.parametrize("who", ["dir@railtech.uz", "adm@railtech.uz"])
async def test_staff_directory_readers_may_ask(
    client: TestClient, team: dict[str, int], who: str
) -> None:
    """Чтение сотрудников по каталогу — `admin` не ниже чтения: директор и администратор."""
    assert ask(client, who, "?section=eds.payments&level=full").status_code == 200


@pytest.mark.parametrize(
    "who", ["man@railtech.uz", "sup@railtech.uz", "eng@railtech.uz", "acc@railtech.uz"]
)
async def test_others_get_403_by_section(
    client: TestClient, team: dict[str, int], who: str
) -> None:
    response = ask(client, who, "?section=eds.payments&level=full")

    assert response.status_code == 403
    assert response.json()["code"] == "forbidden"


async def test_unauthenticated_gets_401(client: TestClient, team: dict[str, int]) -> None:
    assert client.get("/api/v1/team?section=eds.payments&level=full").status_code == 401


@pytest.mark.parametrize(
    "query",
    [
        "?section=erp.nonexistent&level=full",  # раздела нет в каталоге
        "?section=erp.calc.goods",  # уровень обязателен
        "?level=full",  # уровень без раздела
        "?section=erp.calc.goods&level=hidden",  # скрытый — не уровень
        "?section=erp.calc.goods&level=",
    ],
)
async def test_bad_query_is_422(client: TestClient, team: dict[str, int], query: str) -> None:
    response = ask(client, "dir@railtech.uz", query)

    assert response.status_code == 422, response.text


async def test_without_parameters_it_is_still_the_list_for_handing_over_a_lead(
    client: TestClient, team: dict[str, int]
) -> None:
    """Прежнее поведение: менеджеры и админы (базовая роль — признак «ведёт лидов»), `leads:read`.
    Бухгалтера и снабженца в списке нет: признак `manager` ставит матрица (`crm.leads: full`)."""
    listed = names(ask(client, "man@railtech.uz"))

    assert set(listed) == {"Админ Админов", "Алия Каримова"}
    assert ask(client, "sup@railtech.uz").status_code == 403  # у снабженца нет leads:read
    body = ask(client, "man@railtech.uz").json()
    assert {m["initials"] for m in body} == {"АА", "АК"}
    assert next(m for m in body if m["full_name"] == "Алия Каримова")["position"] == "Менеджер"


async def test_granters_are_open_to_everyone_and_only_name_the_holders_of_staff_management(
    client: TestClient, team: dict[str, int]
) -> None:
    """ДОСТ-1: «Нет доступа» называет, кто выдаёт; менеджер видит имена без ролей и почты."""
    response = client.get(
        "/api/v1/team/granters", headers=login(client, "man@railtech.uz", PASSWORD)
    )

    assert names(response) == ["Админ Админов"]
    assert set(response.json()[0]) <= {"id", "full_name", "initials", "position"}


async def test_a_service_account_is_not_named_among_the_granters(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], team: dict[str, int]
) -> None:
    """ДОСТ-1п: служебная запись (тестовый вход) с правом выдачи не попадает в «к кому идти»."""
    service = await staff(sessions, "svc@railtech.uz", "Служебный Проход", ["ADMIN"])
    headers = login(client, "man@railtech.uz", PASSWORD)
    assert "Служебный Проход" in names(client.get("/api/v1/team/granters", headers=headers))

    await UserService(sessions).update(Actor.system(), service, UserPatch(is_service=True))

    assert names(client.get("/api/v1/team/granters", headers=headers)) == ["Админ Админов"]


async def unmark_owner(sessions: async_sessionmaker[AsyncSession], user_id: int) -> None:
    async with sessions() as session, session.begin():
        await session.execute(
            update(User).where(User.id == user_id).values(is_platform_owner=False)
        )


def holders(client: TestClient, who: str, query: str) -> Any:
    return client.get(f"/api/v1/team/holders{query}", headers=login(client, who, PASSWORD))


async def test_holders_name_everyone_who_can_do_it_and_are_open_to_any_staff(
    client: TestClient, team: dict[str, int]
) -> None:
    """ACCESS-HINT: менеджеру, которому отказали в счёте, называют бухгалтера («Счета и оплаты»)."""
    response = holders(client, "man@railtech.uz", "?section=eds.payments&level=full")

    assert names(response) == ["Бахтиёр Бухгалтеров", "Универсал Двоякин"]
    assert all(set(row) <= {"id", "full_name", "initials", "position"} for row in response.json())


async def test_holders_put_the_wide_admin_role_last_so_the_specialist_is_named_first(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], team: dict[str, int]
) -> None:
    """Тот, кто и выдаёт возможности, и держит раздел, идёт в конце, хоть по имени первый."""
    aaron = await staff(sessions, "aaron@railtech.uz", "Аарон Админов", ["ADMIN", "tpl:SUPPLY"])
    await unmark_owner(
        sessions, aaron
    )  # широкая роль без пометки владельца: владельца в списке нет

    listed = names(holders(client, "man@railtech.uz", "?section=erp.calc.goods&level=full"))

    assert "Аарон Админов" in listed
    assert "Сардор Снабженцев" in listed
    assert listed[-1] == "Аарон Админов"


async def test_holders_skip_a_disabled_person_and_a_service_account(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], team: dict[str, int]
) -> None:
    """Отключённый сотрудник и служебная запись — не те, к кому идти."""
    assert "Бахтиёр Бухгалтеров" in names(
        holders(client, "man@railtech.uz", "?section=eds.payments&level=full")
    )
    await UserService(sessions).update(
        Actor.system(), team["accountant"], UserPatch(is_active=False)
    )
    await UserService(sessions).update(Actor.system(), team["both"], UserPatch(is_service=True))

    assert names(holders(client, "man@railtech.uz", "?section=eds.payments&level=full")) == []


UNNAMED = "x-unnamed-holders"


async def set_owner(
    sessions: async_sessionmaker[AsyncSession], user_id: int | None, value: bool = True
) -> None:
    """Make exactly `user_id` the platform owner (`None` — nobody is)."""
    async with sessions() as session, session.begin():
        await session.execute(update(User).values(is_platform_owner=False))
        if user_id is not None:
            await session.execute(
                update(User).where(User.id == user_id).values(is_platform_owner=value)
            )


async def test_holders_say_when_only_the_unnamed_owner_can_do_it(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], team: dict[str, int]
) -> None:
    """WHO-CAN-TRUE-1: the list is empty, yet «nobody can» would be false."""
    await set_owner(sessions, team["admin"])
    query = "?section=admin.system&level=full"

    response = holders(client, "man@railtech.uz", query)

    assert names(response) == []
    assert response.headers[UNNAMED] == "true"

    await set_owner(sessions, None)
    response = holders(client, "man@railtech.uz", query)
    assert response.headers[UNNAMED] == "false"


async def test_holders_do_not_count_an_owner_without_the_section(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], team: dict[str, int]
) -> None:
    """RESP-3: the owner with the `ADMIN` set only gets 403 on payments, so he is not «someone
    who can» either."""
    for who in ("accountant", "both"):
        await UserService(sessions).update(Actor.system(), team[who], UserPatch(is_active=False))
    await set_owner(sessions, team["admin"])

    response = holders(client, "man@railtech.uz", "?section=eds.payments&level=full")

    assert names(response) == []
    assert response.headers[UNNAMED] == "false"


async def test_holders_do_not_count_an_owner_who_holds_the_section_below_the_asked_level(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], team: dict[str, int]
) -> None:
    """WHO-CAN-TRUE-2: the owner only reads payments (the director set), full is asked."""
    for who in ("accountant", "both"):
        await UserService(sessions).update(Actor.system(), team[who], UserPatch(is_active=False))
    await set_owner(sessions, team["director"])

    full = holders(client, "eng@railtech.uz", "?section=eds.payments&level=full")
    read = holders(client, "eng@railtech.uz", "?section=eds.payments&level=read")

    assert names(full) == []
    assert full.headers[UNNAMED] == "false"
    assert read.headers[UNNAMED] == "true"


async def test_holders_still_name_the_holders_and_never_the_owner(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], team: dict[str, int]
) -> None:
    await set_owner(sessions, team["accountant"])

    response = holders(client, "man@railtech.uz", "?section=eds.payments&level=full")

    assert names(response) == ["Универсал Двоякин"]
    assert response.headers[UNNAMED] == "true"


async def test_holders_flag_does_not_count_a_disabled_owner_or_a_service_account(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], team: dict[str, int]
) -> None:
    query = "?section=admin.system&level=full"
    await set_owner(sessions, team["admin"])
    for values in ({"is_service": True}, {"is_service": False, "is_active": False}):
        async with sessions() as session, session.begin():
            await session.execute(update(User).where(User.id == team["admin"]).values(**values))
        assert holders(client, "man@railtech.uz", query).headers[UNNAMED] == "false"


async def test_holders_of_a_section_nobody_holds_is_an_empty_list_and_a_typo_is_422(
    client: TestClient, team: dict[str, int]
) -> None:
    assert (
        holders(client, "man@railtech.uz", "?section=erp.calc.goods&level=full").status_code == 200
    )
    assert holders(client, "man@railtech.uz", "?section=eds.nothing&level=full").status_code == 422
    assert holders(client, "man@railtech.uz", "?level=full").status_code == 422


async def test_holders_refuse_a_caller_who_holds_the_section(
    client: TestClient, team: dict[str, int]
) -> None:
    """ACCESS-HINT, безопасность: у держателя раздела отказа нет — ему 403, а не список; иначе
    перебор ключей и уровней рисует карту прав компании. Чужой раздел — список, свой — 403."""
    own = holders(client, "sup@railtech.uz", "?section=erp.calc.goods&level=full")
    lower = holders(client, "sup@railtech.uz", "?section=erp.calc.goods&level=read")
    foreign = holders(client, "sup@railtech.uz", "?section=eds.payments&level=full")

    assert own.status_code == 403
    assert lower.status_code == 403
    assert foreign.status_code == 200
    assert "Бахтиёр Бухгалтеров" in names(foreign)


async def test_holders_never_list_the_caller(
    client: TestClient, team: dict[str, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Вызывающего в списке нет, даже если проверка раздела выше пропустила (второй рубеж)."""
    from app.services import team as team_service

    async def never_holds(*_args: Any, **_kwargs: Any) -> bool:
        return False

    monkeypatch.setattr(team_service, "holds", never_holds)

    listed = names(holders(client, "sup@railtech.uz", "?section=erp.calc.goods&level=full"))

    assert "Сардор Снабженцев" not in listed
    assert "Универсал Двоякин" in listed


async def test_holders_never_list_the_platform_owner_but_list_a_wide_admin(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], team: dict[str, int]
) -> None:
    """Владелец платформы — не «к кому идти»; широкий администратор без пометки владельца
    называется, последним."""
    owner_only = names(holders(client, "man@railtech.uz", "?section=admin&level=full"))
    wide = await staff(sessions, "wide@railtech.uz", "Широков Админ", ["ADMIN"])
    await unmark_owner(sessions, wide)
    with_wide = names(holders(client, "man@railtech.uz", "?section=admin&level=full"))

    assert "Админ Админов" not in owner_only
    assert "Админ Админов" not in with_wide
    assert with_wide == ["Широков Админ"]


async def test_granters_of_a_section_name_only_those_who_may_give_it(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], team: dict[str, int]
) -> None:
    """WAY-1a, ADR-0033 п. 6: не-владелец выдаёт только то, что есть у него самого. «Администратор»
    с одним `admin: full` раздел расчёта выдать не может; тот, у кого есть и `admin`, и раздел, и
    владелец платформы — могут."""
    narrow = await staff(sessions, "narrow@railtech.uz", "Нарек Узкий", ["ADMIN"])
    wide = await staff(sessions, "wide@railtech.uz", "Аарон Админов", ["ADMIN", "tpl:SUPPLY"])
    await unmark_owner(sessions, narrow)
    await unmark_owner(sessions, wide)
    headers = login(client, "man@railtech.uz", PASSWORD)

    goods = names(
        client.get("/api/v1/team/granters?section=erp.calc.goods&level=full", headers=headers)
    )
    payments = names(
        client.get("/api/v1/team/granters?section=eds.payments&level=full", headers=headers)
    )

    assert "Нарек Узкий" not in goods
    assert "Нарек Узкий" not in payments
    assert "Аарон Админов" in goods
    assert "Аарон Админов" not in payments
    assert "Админ Админов" in goods  # владелец платформы выдаёт любое
    assert "Админ Админов" in payments
    only_one = client.get("/api/v1/team/granters?section=erp.calc.goods", headers=headers)
    assert only_one.status_code == 422


async def test_granters_of_a_section_refuse_a_caller_who_holds_it(
    client: TestClient, team: dict[str, int]
) -> None:
    """WAY-1a, ACCESS-HINT: правило то же, что у `/team/holders`. Держателю раздела на этом
    уровне ответа нет (403), иначе перебор ключей рисует карту прав; не держатель — список."""
    own = client.get(
        "/api/v1/team/granters?section=erp.calc.goods&level=full",
        headers=login(client, "sup@railtech.uz", PASSWORD),
    )
    foreign = client.get(
        "/api/v1/team/granters?section=eds.payments&level=full",
        headers=login(client, "sup@railtech.uz", PASSWORD),
    )

    assert own.status_code == 403
    assert foreign.status_code == 200


async def test_service_account_with_the_section_is_not_offered(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], team: dict[str, int]
) -> None:
    """RESP-2: служебная запись с нужным разделом не предлагается человеком в списках выбора."""
    await UserService(sessions).update(Actor.system(), team["engineer"], UserPatch(is_service=True))
    services = ask(client, "dir@railtech.uz", "?section=erp.calc.services&level=full")
    assert "Ильдар Инженеров" not in names(services)
    assert "Рустам Директоров" in names(services)


async def test_a_service_account_is_not_offered_for_leads_handover(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], team: dict[str, int]
) -> None:
    """RESP-2: `GET /team` без раздела и проверка «ведёт лидов» не называют служебную запись."""
    from app.services import team as team_service

    headers = login(client, "man@railtech.uz", PASSWORD)
    assert "Алия Каримова" in names(client.get("/api/v1/team", headers=headers))
    async with sessions() as session:
        assert await team_service.works_leads(session, team["manager"]) is True

    await UserService(sessions).update(Actor.system(), team["manager"], UserPatch(is_service=True))

    assert "Алия Каримова" not in names(client.get("/api/v1/team", headers=headers))
    async with sessions() as session:
        assert await team_service.works_leads(session, team["manager"]) is False


async def test_the_owner_mark_opens_sections_and_grants_but_not_the_object_rules(
    sessions: async_sessionmaker[AsyncSession], team: dict[str, int]
) -> None:
    """RESP-3 (решение 2026-12-21): владелец без набора директора — в правилах объекта обычный."""
    from app.services import team as team_service

    owner = await staff(sessions, "owner-only@railtech.uz", "Владелец Без Набора", ["ADMIN"])
    director = await staff(
        sessions, "owner-dir@railtech.uz", "Владелец Директор", ["ADMIN", "DIRECTOR"]
    )
    async with sessions() as session, session.begin():
        await session.execute(
            update(User).where(User.id.in_([owner, director])).values(is_platform_owner=True)
        )
    async with sessions() as session:
        # разделы и выдача: пометка владельца открывает всё
        assert await team_service.holds(session, owner, "crm.leads.override", "full") is True
        # правила объекта: только наборы
        assert (
            await team_service.holds(session, owner, "crm.leads.override", "full", by_role=True)
            is False
        )
        assert (
            await team_service.holds(session, director, "crm.leads.override", "full", by_role=True)
            is True
        )

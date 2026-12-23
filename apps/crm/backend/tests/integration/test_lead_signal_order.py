"""LEAD-SIGNAL-1: сигнал о запросе получает один ответственный, а не все, кто ведёт лиды."""

from datetime import date, timedelta
from typing import Any

import pytest
import structlog
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from structlog.testing import capture_logs

from app.models.auth import User, UserRole
from app.models.leads import Lead
from app.services import lead_signal
from app.services.notification_data import mentions
from tests.integration.crm_helpers import make_user, seat_zone
from tests.integration.test_tg_signal_fallback import (
    LINKS,
    Bot,
    Mail,
    bell_of,
    manager,
    new_lead,
    notifier,
)

pytestmark = pytest.mark.integration


async def _set(sessions: async_sessionmaker[AsyncSession], user_id: int, **values: Any) -> None:
    async with sessions() as session, session.begin():
        await session.execute(update(User).where(User.id == user_id).values(**values))


async def _to(sessions: async_sessionmaker[AsyncSession], lead_id: int, **kind: bool) -> list[int]:
    async with sessions() as session:
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        return await lead_signal.recipients(session, lead, **kind)


class Desk:
    """Четверо ведут лиды и заняты в обеих зонах; пятый — владелец платформы."""

    def __init__(self, ids: list[int]) -> None:
        self.first, self.first_deputy, self.sales, self.sales_deputy, self.owner = ids


async def desk(sessions: async_sessionmaker[AsyncSession]) -> Desk:
    ids = [
        await manager(sessions, name, 9100 + i)
        for i, name in enumerate(["first", "firstdep", "sales", "salesdep", "owner"])
    ]
    await _set(sessions, ids[4], is_platform_owner=True)
    await seat_zone(sessions, ids[0], ids[1])
    await seat_zone(sessions, ids[2], ids[3], code="sales")
    return Desk(ids)


async def test_four_lead_workers_one_responsible_exactly_one_signal(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    people = [await manager(sessions, f"m{i}", 9200 + i) for i in range(4)]
    await seat_zone(sessions, people[2])
    bot = Bot()
    mail = Mail()

    assert await notifier(sessions, bot, mail).web_lead(lead_id, LINKS, 15) == 1

    assert [chat for chat, _ in bot.sent] == [9202]
    assert mail.sent == []
    for user_id in people:
        assert await bell_of(sessions, user_id) == []


@pytest.mark.parametrize(
    "broken",
    [
        {"is_active": False},
        {"is_service": True},
        {"notify_leads": False},
        "no_leads",
        "empty_seat",
    ],
    ids=["disabled", "service", "unsubscribed", "cannot-work-leads", "empty"],
)
async def test_a_responsible_who_cannot_receive_is_passed_over_to_the_deputy(
    sessions: async_sessionmaker[AsyncSession], broken: dict[str, bool] | str
) -> None:
    lead_id = await new_lead(sessions)
    team = await desk(sessions)
    if broken == "empty_seat":
        await seat_zone(sessions, None, team.first_deputy)
    elif broken == "no_leads":
        outsider = await manager(sessions, "outsider", 9300)
        await _set_no_leads(sessions, outsider)
        await seat_zone(sessions, outsider, team.first_deputy)
    else:
        assert isinstance(broken, dict)
        await _set(sessions, team.first, **broken)

    assert await _to(sessions, lead_id) == [team.first_deputy]


async def _set_no_leads(sessions: async_sessionmaker[AsyncSession], user_id: int) -> None:
    async with sessions() as session, session.begin():
        await session.execute(delete(UserRole).where(UserRole.user_id == user_id))


async def test_order_goes_on_to_sales_then_its_deputy_then_the_platform_owner(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    team = await desk(sessions)
    assert await _to(sessions, lead_id) == [team.first]
    await _set(sessions, team.first, is_active=False)
    assert await _to(sessions, lead_id) == [team.first_deputy]
    await _set(sessions, team.first_deputy, is_active=False)
    assert await _to(sessions, lead_id) == [team.sales]
    await _set(sessions, team.sales, notify_leads=False)
    assert await _to(sessions, lead_id) == [team.sales_deputy]
    await _set(sessions, team.sales_deputy, is_active=False)
    await _set(sessions, team.owner, notify_leads=False)  # запрос не теряется и тогда
    assert await _to(sessions, lead_id) == [team.owner]


@pytest.mark.parametrize(
    "term",
    [
        {"valid_to": date.today() - timedelta(days=2)},
        {"valid_from": date.today() + timedelta(days=2)},
        {"is_active": False},
    ],
    ids=["ended", "not-started", "switched-off"],
)
async def test_a_zone_outside_its_term_is_skipped_with_its_deputy(
    sessions: async_sessionmaker[AsyncSession], term: dict[str, Any]
) -> None:
    lead_id = await new_lead(sessions)
    team = await desk(sessions)
    await seat_zone(sessions, team.first, team.first_deputy, **term)

    assert await _to(sessions, lead_id) == [team.sales]


async def test_overdue_goes_to_two_people_at_most(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    team = await desk(sessions)
    curator = await manager(sessions, "curator", 9400)
    await seat_zone(sessions, team.first, team.first_deputy, curator)

    assert await _to(sessions, lead_id, overdue=True) == [team.first, team.first_deputy]

    await _set(sessions, team.first_deputy, notify_leads=False)  # заместитель принять не может
    assert await _to(sessions, lead_id, overdue=True) == [team.first, curator]

    await seat_zone(sessions, team.first)  # ни заместителя, ни куратора
    assert await _to(sessions, lead_id, overdue=True) == [team.first]


async def test_repeat_on_a_taken_lead_goes_to_its_owner_and_on_an_untaken_one_to_the_order(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    team = await desk(sessions)
    assert await _to(sessions, lead_id, repeat=True) == [team.first]
    async with sessions() as session, session.begin():
        await session.execute(
            update(Lead)
            .where(Lead.id == lead_id)
            .values(assigned_user_id=team.sales_deputy, owner_mode="human")
        )
    assert await _to(sessions, lead_id, repeat=True) == [team.sales_deputy]
    await _set(sessions, team.sales_deputy, is_active=False)
    assert await _to(sessions, lead_id, repeat=True) == [team.first]


async def test_without_telegram_one_letter_to_one_person(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    people = [await manager(sessions, f"m{i}", None) for i in range(4)]
    await seat_zone(sessions, people[0])
    mail = Mail()

    await notifier(sessions, Bot(), mail).web_lead(lead_id, LINKS, 15)

    assert [to for to, _ in mail.sent] == ["m0@example.com"]
    assert [len(await bell_of(sessions, u)) for u in people] == [1, 0, 0, 0]


async def test_channel_reminder_mentions_the_one_responsible_not_all_managers(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    team = await desk(sessions)

    async with sessions() as session:
        text = await mentions(session, [], lead_id)
        named = await mentions(session, [team.sales], lead_id)  # дежурные названы явно

    assert text.count("tg://user") == 1
    assert "tg://user?id=9100" in text
    assert named.count("tg://user") == 1
    assert "tg://user?id=9102" in named


async def test_state_names_the_missing_first_contact(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    owner = await manager(sessions, "owner", 9001)
    await _set(sessions, owner, is_platform_owner=True)

    state = await notifier(sessions, Bot()).web_lead_signal_state()

    assert (state.recipients, state.no_responsible, state.reaches_nobody) == (1, True, False)
    async with sessions() as session:
        route = (await lead_signal.desk(session)).route
    assert route is not None
    assert route.user_id == owner


async def test_without_zones_and_a_marked_owner_the_request_is_not_lost(
    sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The module logger caches its processors on first use; after another test reconfigures logging
    # `capture_logs` no longer sees it, so this test takes a fresh one.
    monkeypatch.setattr(lead_signal, "logger", structlog.get_logger())
    lead_id = await new_lead(sessions)
    await manager(sessions, "worker", 9001)
    first, _ = await make_user(sessions, "adm1@example.com", ["admin"])
    second, _ = await make_user(sessions, "adm2@example.com", ["admin"])

    with capture_logs() as logs:
        assert await _to(sessions, lead_id) == [first.id]
        assert await _to(sessions, lead_id, overdue=True) == [first.id]

    assert any(e["event"] == "lead_signal_no_platform_owner" for e in logs)
    await _set(sessions, first.id, is_active=False)
    assert await _to(sessions, lead_id) == [second.id]


async def test_an_invited_responsible_and_deputy_are_passed_over(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    team = await desk(sessions)

    await _set(sessions, team.first, must_change_password=True)
    assert await _to(sessions, lead_id) == [team.first_deputy]
    await _set(sessions, team.first_deputy, must_change_password=True)
    assert await _to(sessions, lead_id) == [team.sales]
    await _set(sessions, team.sales, must_change_password=True)
    await _set(sessions, team.sales_deputy, must_change_password=True)
    assert await _to(sessions, lead_id) == [team.owner]

    state = await notifier(sessions, Bot()).web_lead_signal_state()
    assert (state.no_responsible, state.responsible_invited) == (True, True)


async def test_an_invited_curator_is_not_told(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    team = await desk(sessions)
    curator = await manager(sessions, "curator", 9400)
    await _set(sessions, curator, must_change_password=True)
    await seat_zone(sessions, team.first, None, curator)

    assert await _to(sessions, lead_id, overdue=True) == [team.first]


async def test_an_invited_owner_gives_way_to_the_settings_keeper(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    owner = await manager(sessions, "owner", 9001)
    await _set(sessions, owner, is_platform_owner=True, must_change_password=True)
    invited, _ = await make_user(sessions, "adm1@example.com", ["admin"], ready=False)
    keeper, _ = await make_user(sessions, "adm2@example.com", ["admin"])

    assert await _to(sessions, lead_id) == [keeper.id]
    assert invited.id < keeper.id


async def test_an_invited_owner_of_a_taken_lead_does_not_keep_the_signal(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    team = await desk(sessions)
    async with sessions() as session, session.begin():
        await session.execute(
            update(Lead)
            .where(Lead.id == lead_id)
            .values(assigned_user_id=team.sales_deputy, owner_mode="human")
        )
    await _set(sessions, team.sales_deputy, must_change_password=True)

    assert await _to(sessions, lead_id, repeat=True) == [team.first]

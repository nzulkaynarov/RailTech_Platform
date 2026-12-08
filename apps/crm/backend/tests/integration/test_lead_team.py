"""LID-4: the «Team» lead view and a zone holder's right to hand a team member's lead over.

A zone is held by its responsible person or deputy; the team is the people named in the zones
one holds. The list, the counter and the right to hand a lead over follow one rule.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.main import create_app
from app.models.auth import AuditLog
from app.models.leads import Lead
from app.models.responsibility_zones import ResponsibilityZone
from app.services.lead_messenger import LeadMessenger
from tests.integration.crm_helpers import FakeSender, login, make_user

pytestmark = pytest.mark.integration

NOW = datetime.now(UTC)


@pytest.fixture
def sender() -> FakeSender:
    return FakeSender()


@pytest.fixture
def client(
    sessions: async_sessionmaker[AsyncSession], live_settings: Settings, sender: FakeSender
) -> Iterator[TestClient]:
    app = create_app(live_settings)
    with TestClient(app) as test_client:
        container = app.state.container
        container.__dict__["lead_messenger"] = LeadMessenger(sessions, sender)
        container.__dict__.pop("lead_service", None)
        yield test_client


async def add_zone(sessions: async_sessionmaker[AsyncSession], code: str, **fields: Any) -> None:
    async with sessions() as session, session.begin():
        session.add(
            ResponsibilityZone(
                code=code,
                name_ru=code,
                name_uz=code,
                name_en=code,
                sections=["crm.leads"],
                **fields,
            )
        )


async def add_lead(sessions: async_sessionmaker[AsyncSession], **fields: Any) -> int:
    async with sessions() as session, session.begin():
        lead = Lead(
            **{
                "display_name": "Лид",
                "owner_mode": "human",
                "last_lead_msg_at": NOW - timedelta(hours=1),
                **fields,
            }
        )
        session.add(lead)
        await session.flush()
        return lead.id


async def owner_of(sessions: async_sessionmaker[AsyncSession], lead_id: int) -> int | None:
    async with sessions() as session:
        lead = await session.get(Lead, lead_id)
    assert lead is not None
    return lead.assigned_user_id


def listed(client: TestClient, headers: dict[str, str], view: str) -> list[int]:
    response = client.get("/api/v1/leads", params={"view": view, "limit": 200}, headers=headers)
    assert response.status_code == 200, response.text
    return sorted(item["id"] for item in response.json()["items"])


def counts(client: TestClient, headers: dict[str, str]) -> dict[str, int | None]:
    response = client.get("/api/v1/leads/view-counts", headers=headers)
    assert response.status_code == 200, response.text
    result: dict[str, int | None] = response.json()
    return result


def assign(client: TestClient, headers: dict[str, str], lead_id: int, user_id: int) -> Any:
    return client.post(
        f"/api/v1/leads/{lead_id}/actions/assign", json={"user_id": user_id}, headers=headers
    )


async def test_team_view_lists_leads_of_zone_people_and_counts_them(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    boss, password = await make_user(sessions, "team-boss@railtech.uz", ["manager"])
    deputy, _ = await make_user(sessions, "team-deputy@railtech.uz", ["manager"])
    curator, _ = await make_user(sessions, "team-curator@railtech.uz", ["manager"])
    outsider, _ = await make_user(sessions, "team-outsider@railtech.uz", ["manager"])
    await add_zone(
        sessions,
        "sales",
        responsible_user_id=boss.id,
        deputy_user_id=deputy.id,
        curator_user_id=curator.id,
    )
    mine = await add_lead(sessions, assigned_user_id=boss.id)
    deputy_lead = await add_lead(sessions, assigned_user_id=deputy.id)
    curator_lead = await add_lead(sessions, assigned_user_id=curator.id)
    await add_lead(sessions, assigned_user_id=outsider.id)
    await add_lead(sessions)  # nobody owns it
    await add_lead(sessions, assigned_user_id=deputy.id, stage="lost")
    await add_lead(sessions, assigned_user_id=deputy.id, discarded_kind="spam")
    headers = login(client, boss.email, password)

    assert listed(client, headers, "team") == sorted([deputy_lead, curator_lead])
    assert mine not in listed(client, headers, "team")
    assert counts(client, headers)["team"] == 2
    # the zone holder's own work stays in «Мои»
    assert counts(client, headers)["mine"] == 1


async def test_deputy_holds_the_zone_too_and_sees_the_team_without_himself(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    boss, _ = await make_user(sessions, "team-boss2@railtech.uz", ["manager"])
    deputy, password = await make_user(sessions, "team-deputy2@railtech.uz", ["manager"])
    await add_zone(sessions, "sales", responsible_user_id=boss.id, deputy_user_id=deputy.id)
    boss_lead = await add_lead(sessions, assigned_user_id=boss.id)
    await add_lead(sessions, assigned_user_id=deputy.id)
    headers = login(client, deputy.email, password)

    assert listed(client, headers, "team") == [boss_lead]
    assert counts(client, headers)["team"] == 1


async def test_without_a_zone_there_is_no_team_view(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    boss, _ = await make_user(sessions, "team-boss3@railtech.uz", ["manager"])
    member, password = await make_user(sessions, "team-member3@railtech.uz", ["manager"])
    other, _ = await make_user(sessions, "team-other3@railtech.uz", ["manager"])
    # `member` is only a curator: a person of the zone, not its holder
    await add_zone(sessions, "sales", responsible_user_id=boss.id, curator_user_id=member.id)
    await add_lead(sessions, assigned_user_id=boss.id)
    await add_lead(sessions, assigned_user_id=other.id)
    headers = login(client, member.email, password)

    assert counts(client, headers)["team"] is None
    assert listed(client, headers, "team") == []


async def test_inactive_or_expired_zone_gives_no_team(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    boss, password = await make_user(sessions, "team-boss4@railtech.uz", ["manager"])
    member, _ = await make_user(sessions, "team-member4@railtech.uz", ["manager"])
    yesterday = date.today() - timedelta(days=2)
    await add_zone(
        sessions, "sales", responsible_user_id=boss.id, deputy_user_id=member.id, is_active=False
    )
    await add_zone(
        sessions,
        "first_contact",
        responsible_user_id=boss.id,
        deputy_user_id=member.id,
        valid_to=yesterday,
    )
    await add_lead(sessions, assigned_user_id=member.id)
    headers = login(client, boss.email, password)

    assert counts(client, headers)["team"] is None
    assert listed(client, headers, "team") == []


async def test_zone_holder_hands_a_team_members_lead_to_another_member(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], sender: FakeSender
) -> None:
    boss, password = await make_user(sessions, "hand-boss@railtech.uz", ["manager"])
    one, _ = await make_user(sessions, "hand-one@railtech.uz", ["manager"])
    two, _ = await make_user(sessions, "hand-two@railtech.uz", ["manager"])
    await add_zone(
        sessions,
        "sales",
        responsible_user_id=boss.id,
        deputy_user_id=one.id,
        curator_user_id=two.id,
    )
    lead_id = await add_lead(sessions, assigned_user_id=one.id)
    headers = login(client, boss.email, password)

    card = client.get(f"/api/v1/leads/{lead_id}", headers=headers).json()
    assert card["my_access"]["reassign"] is True
    assert assign(client, headers, lead_id, two.id).status_code == 200

    assert await owner_of(sessions, lead_id) == two.id
    async with sessions() as session:
        entry = (
            await session.scalars(select(AuditLog).where(AuditLog.action == "lead.assign"))
        ).one()
    assert (entry.after or {})["on_behalf_of_user_id"] == one.id


async def test_zone_holder_cannot_hand_a_lead_to_or_from_outside_his_zones(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    boss, password = await make_user(sessions, "deny-boss@railtech.uz", ["manager"])
    member, _ = await make_user(sessions, "deny-member@railtech.uz", ["manager"])
    outsider, _ = await make_user(sessions, "deny-outsider@railtech.uz", ["manager"])
    await add_zone(sessions, "sales", responsible_user_id=boss.id, deputy_user_id=member.id)
    team_lead = await add_lead(sessions, assigned_user_id=member.id)
    foreign_lead = await add_lead(sessions, assigned_user_id=outsider.id)
    headers = login(client, boss.email, password)

    # to a person outside the zones
    to_outsider = assign(client, headers, team_lead, outsider.id)
    assert to_outsider.status_code == 422
    assert await owner_of(sessions, team_lead) == member.id
    # a lead of a person outside the zones
    from_outsider = assign(client, headers, foreign_lead, member.id)
    assert from_outsider.status_code == 403
    assert await owner_of(sessions, foreign_lead) == outsider.id
    card = client.get(f"/api/v1/leads/{foreign_lead}", headers=headers).json()
    assert card["my_access"]["reassign"] is False


async def test_a_colleague_without_a_zone_cannot_hand_a_team_members_lead(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    boss, _ = await make_user(sessions, "nozone-boss@railtech.uz", ["manager"])
    member, _ = await make_user(sessions, "nozone-member@railtech.uz", ["manager"])
    stranger, password = await make_user(sessions, "nozone-stranger@railtech.uz", ["manager"])
    await add_zone(sessions, "sales", responsible_user_id=boss.id, deputy_user_id=member.id)
    lead_id = await add_lead(sessions, assigned_user_id=member.id)
    headers = login(client, stranger.email, password)

    assert assign(client, headers, lead_id, boss.id).status_code == 403
    assert await owner_of(sessions, lead_id) == member.id
    card = client.get(f"/api/v1/leads/{lead_id}", headers=headers).json()
    assert card["my_access"]["reassign"] is False


async def test_lead_not_yet_taken_by_the_member_moves_quietly(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], sender: FakeSender
) -> None:
    boss, password = await make_user(sessions, "quiet-boss@railtech.uz", ["manager"])
    one, _ = await make_user(sessions, "quiet-one@railtech.uz", ["manager"])
    two, _ = await make_user(sessions, "quiet-two@railtech.uz", ["manager"])
    await add_zone(
        sessions,
        "sales",
        responsible_user_id=boss.id,
        deputy_user_id=one.id,
        curator_user_id=two.id,
    )
    lead_id = await add_lead(sessions, assigned_user_id=one.id, owner_mode="paused")
    headers = login(client, boss.email, password)

    assert assign(client, headers, lead_id, two.id).status_code == 200
    assert await owner_of(sessions, lead_id) == two.id
    assert sender.sent == []


async def test_a_zone_not_about_leads_gives_no_team_and_no_hand_over(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    boss, _ = await make_user(sessions, "stock-boss@railtech.uz", ["manager"])
    keeper, password = await make_user(sessions, "stock-keeper@railtech.uz", ["manager"])
    # the keeper holds a warehouse zone only; the lead desk person is its curator
    await add_zone(sessions, "warehouse", responsible_user_id=keeper.id, curator_user_id=boss.id)
    lead_id = await add_lead(sessions, assigned_user_id=boss.id)
    headers = login(client, keeper.email, password)

    assert counts(client, headers)["team"] is None
    assert listed(client, headers, "team") == []
    assert assign(client, headers, lead_id, keeper.id).status_code == 403
    assert await owner_of(sessions, lead_id) == boss.id
    card = client.get(f"/api/v1/leads/{lead_id}", headers=headers).json()
    assert card["my_access"]["reassign"] is False


async def test_hand_over_list_of_a_zone_holder_is_his_zones_and_himself(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    boss, password = await make_user(sessions, "cand-boss@railtech.uz", ["manager"])
    member, _ = await make_user(sessions, "cand-member@railtech.uz", ["manager"])
    mate, _ = await make_user(sessions, "cand-mate@railtech.uz", ["manager"])
    outsider, _ = await make_user(sessions, "cand-outsider@railtech.uz", ["manager"])
    await add_zone(
        sessions,
        "sales",
        responsible_user_id=boss.id,
        deputy_user_id=member.id,
        curator_user_id=mate.id,
    )
    team_lead = await add_lead(sessions, assigned_user_id=member.id)
    own_lead = await add_lead(sessions, assigned_user_id=boss.id)
    headers = login(client, boss.email, password)

    def ids(lead_id: int) -> set[int]:
        rows = client.get("/api/v1/team", params={"for_lead": lead_id}, headers=headers).json()
        return {row["id"] for row in rows}

    # a team member's lead: his zones and the holder; the outsider is not offered
    assert ids(team_lead) == {boss.id, member.id, mate.id}
    # the holder's own lead: ordinary hand-over to any active manager
    assert outsider.id in ids(own_lead)

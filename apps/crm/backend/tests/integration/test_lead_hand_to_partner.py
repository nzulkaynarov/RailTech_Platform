"""LEAD-CLOSE-2: the lead handed to a partner — an outcome that is neither won nor lost."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.main import create_app
from app.models.deals import Deal
from app.models.leads import Lead, LeadNote, Message
from app.services import dashboard
from app.services import deals as deals_service
from app.services.lead_messenger import LeadMessenger
from app.services.mail import MailService
from tests.integration.crm_helpers import (
    FakeSender,
    escalated_lead,
    login,
    make_override_holder,
    make_user,
)
from tests.integration.roles_helpers import audit_rows

pytestmark = pytest.mark.integration

PARTNER: dict[str, Any] = {
    "partner_company_id": 77,
    "partner_name": "Партнёр-Юг",
    "comment": "Их регион",
}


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


def url(lead_id: int, path: str) -> str:
    return f"/api/v1/leads/{lead_id}/{path}"


async def owned_lead(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], tg: int = 6001
) -> tuple[int, dict[str, str]]:
    """A lead led by an employee; returns (lead id, the owner's headers)."""
    lead_id = await escalated_lead(sessions, tg)
    owner, password = await make_user(sessions, f"own{tg}@railtech.uz", ["manager"])
    headers = login(client, owner.email, password)
    assert client.post(url(lead_id, "actions/take"), headers=headers).status_code == 200
    return lead_id, headers


async def lead_row(sessions: async_sessionmaker[AsyncSession], lead_id: int) -> Lead:
    async with sessions() as session:
        lead = await session.get(Lead, lead_id)
    assert lead is not None
    return lead


def hand(client: TestClient, lead_id: int, headers: dict[str, str], **body: Any) -> Any:
    return client.post(
        url(lead_id, "actions/hand_to_partner"), json={**PARTNER, **body}, headers=headers
    )


async def test_owner_hands_the_lead_to_a_partner(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id, headers = await owned_lead(client, sessions)
    res = hand(client, lead_id, headers)
    assert res.status_code == 200, res.text
    row = await lead_row(sessions, lead_id)
    assert (row.stage, row.discarded_kind) == ("lost", "handed_partner")
    assert (row.handed_partner_company_id, row.handed_partner_name) == (77, "Партнёр-Юг")
    assert row.handed_partner_comment == "Их регион"
    card = client.get(f"/api/v1/leads/{lead_id}", headers=headers).json()
    assert card["handed_to_partner"] == {
        "company_id": 77,
        "name": "Партнёр-Юг",
        "comment": "Их регион",
    }
    assert card["discarded_kind"] is None  # the spam/test/duplicate field stays for those
    audit = await audit_rows(sessions, "lead.hand_to_partner")
    assert len(audit) == 1
    assert (audit[0].after or {}).get("partner_company_id") == 77
    async with sessions() as session:
        notes = list(
            await session.scalars(select(LeadNote.text).where(LeadNote.lead_id == lead_id))
        )
    assert any("Партнёр-Юг" in n and "Их регион" in n for n in notes), "history note"


async def test_comment_is_optional(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id, headers = await owned_lead(client, sessions)
    res = client.post(
        url(lead_id, "actions/hand_to_partner"),
        json={"partner_company_id": 5, "partner_name": "Север"},
        headers=headers,
    )
    assert res.status_code == 200, res.text
    row = await lead_row(sessions, lead_id)
    assert row.handed_partner_comment is None


@pytest.mark.parametrize(
    "body",
    [
        {"partner_name": "Партнёр"},
        {"partner_company_id": None, "partner_name": "Партнёр"},
        {"partner_company_id": 0, "partner_name": "Партнёр"},
        {"partner_company_id": "abc", "partner_name": "Партнёр"},
        {"partner_company_id": 5, "partner_name": "   "},
        {"partner_company_id": 5},
    ],
)
async def test_partner_is_required_and_valid(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], body: dict[str, Any]
) -> None:
    lead_id, headers = await owned_lead(client, sessions)
    res = client.post(url(lead_id, "actions/hand_to_partner"), json=body, headers=headers)
    assert res.status_code == 422, res.text
    assert "partner_" in res.text, "the response names the field"
    row = await lead_row(sessions, lead_id)
    assert (row.stage, row.discarded_kind) == ("in_progress", None)
    assert await audit_rows(sessions, "lead.hand_to_partner") == []


async def test_only_who_may_close_can_hand_over(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id, _ = await owned_lead(client, sessions)
    other, password = await make_user(sessions, "other6@railtech.uz", ["manager"])
    res = hand(client, lead_id, login(client, other.email, password))
    assert res.status_code == 403
    assert (await lead_row(sessions, lead_id)).discarded_kind is None


async def test_a_closed_lead_is_not_handed_over_again(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id, headers = await owned_lead(client, sessions)
    assert hand(client, lead_id, headers).status_code == 200
    again = hand(client, lead_id, headers, partner_company_id=88, partner_name="Другой")
    assert again.status_code == 409, again.text
    assert (await lead_row(sessions, lead_id)).handed_partner_company_id == 77


async def test_the_lead_is_closed_and_nowhere_open(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id, headers = await owned_lead(client, sessions)
    before = client.get("/api/v1/leads/view-counts", headers=headers).json()
    assert hand(client, lead_id, headers).status_code == 200
    after = client.get("/api/v1/leads/view-counts", headers=headers).json()
    assert after["closed"] == before["closed"] + 1
    for view in ("all", "mine", "unassigned", "waiting", "overdue"):
        assert after[view] <= before[view]
        ids = [
            row["id"]
            for row in client.get(
                "/api/v1/leads", params={"view": view, "page_size": 100}, headers=headers
            ).json()["items"]
        ]
        assert lead_id not in ids, view
    closed = client.get(
        "/api/v1/leads", params={"view": "closed", "page_size": 100}, headers=headers
    ).json()["items"]
    assert lead_id in [row["id"] for row in closed]


async def test_the_list_shows_the_outcome_not_a_refusal(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    handed, headers = await owned_lead(client, sessions, 6201)
    refused, _ = await owned_lead(client, sessions, 6202)
    assert hand(client, handed, headers).status_code == 200
    other, password = await make_override_holder(client, sessions, "lost62@railtech.uz")
    res = client.post(
        url(refused, "actions/close_lost"), json={}, headers=login(client, other.email, password)
    )
    assert res.status_code == 200, res.text

    def listed(**params: Any) -> dict[int, str]:
        res = client.get(
            "/api/v1/leads", params={"page_size": 100, **params}, headers=headers
        ).json()
        return {row["id"]: row["platform_status"] for row in res["items"]}

    closed = listed(view="closed")
    assert closed[handed] == "handed_partner"
    assert closed[refused] == "lost"
    assert handed not in listed(view="closed", platform_status="lost")
    assert refused in listed(view="closed", platform_status="lost")
    assert set(listed(view="closed", platform_status="handed_partner")) == {handed}
    card = client.get(f"/api/v1/leads/{handed}", headers=headers).json()
    assert card["platform_status"] == "handed_partner"


async def test_it_is_neither_a_won_nor_a_lost_sale(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    handed, headers = await owned_lead(client, sessions, 6101)
    lost, _ = await owned_lead(client, sessions, 6102)
    async with sessions() as session, session.begin():
        for lead_id in (handed, lost):
            lead = await session.get(Lead, lead_id)
            assert lead is not None
            await deals_service.ensure_open_deal(session, lead)
    assert hand(client, handed, headers).status_code == 200
    other, password = await make_override_holder(client, sessions, "lost6@railtech.uz")
    res = client.post(
        url(lost, "actions/close_lost"),
        json={},
        headers=login(client, other.email, password),
    )
    assert res.status_code == 200, res.text
    async with sessions() as session:
        deal_stage = {d.lead_id: d.stage for d in (await session.scalars(select(Deal))).all()}
        report = await deals_service.summary(session, 30, datetime.now(UTC))
    assert deal_stage[handed] == "open", "the deal is not closed as lost"
    assert report.lost_count == 1, "only the refused lead is a lost sale"
    assert report.won_count == 0
    assert report.open_count == 0, "the handed lead's deal is not pipeline"
    async with sessions() as session, session.begin():
        await dashboard.refresh(session)
    async with sessions() as session:
        lost_days = await session.scalar(text("SELECT coalesce(sum(lost), 0) FROM mv_daily_stats"))
        won_days = await session.scalar(text("SELECT coalesce(sum(won), 0) FROM mv_daily_stats"))
    assert (lost_days, won_days) == (1, 0), "the dashboard counts the refusal only"


async def test_nothing_is_sent_to_the_client_or_the_partner(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    sender: FakeSender,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def forbidden(*_: Any, **__: Any) -> Any:
        raise AssertionError("handing a lead to a partner must not send mail")

    monkeypatch.setattr(MailService, "send", forbidden)
    lead_id, headers = await owned_lead(client, sessions)
    sender.sent.clear()
    async with sessions() as session:
        before = await session.scalar(select(func.count()).select_from(Message))
    assert hand(client, lead_id, headers).status_code == 200
    async with sessions() as session:
        after = await session.scalar(select(func.count()).select_from(Message))
    assert sender.sent == [], "no Telegram message to the client"
    assert after == before, "no message row (bot, manager or system) was written"


async def test_taking_the_lead_again_clears_the_outcome(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id, headers = await owned_lead(client, sessions)
    assert hand(client, lead_id, headers).status_code == 200
    assert client.post(url(lead_id, "actions/take"), headers=headers).status_code == 200
    row = await lead_row(sessions, lead_id)
    assert row.discarded_kind is None
    assert (row.handed_partner_company_id, row.handed_partner_name) == (None, None)
    assert row.handed_partner_comment is None


async def test_company_history_lists_the_leads_handed_to_it(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    first, first_headers = await owned_lead(client, sessions, 6201)
    second, second_headers = await owned_lead(client, sessions, 6202)
    elsewhere, elsewhere_headers = await owned_lead(client, sessions, 6203)
    assert hand(client, first, first_headers).status_code == 200
    assert hand(client, second, second_headers).status_code == 200
    other = hand(client, elsewhere, elsewhere_headers, partner_company_id=99)
    assert other.status_code == 200
    res = client.get("/api/v1/partners/77/leads", headers=first_headers)
    assert res.status_code == 200, res.text
    assert [row["lead_id"] for row in res.json()["items"]] == [second, first]
    assert res.json()["items"][0]["comment"] == "Их регион"
    empty = client.get("/api/v1/partners/12345/leads", headers=first_headers)
    assert empty.json() == {"items": []}

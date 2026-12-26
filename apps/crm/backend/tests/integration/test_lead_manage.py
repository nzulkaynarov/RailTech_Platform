"""LH-1: ручки лида — закрыть с причиной, переназначить, «Спам/Тест/Дубль», правка контактов."""

from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bus import events as bus_events
from app.config import Settings
from app.domain.close_reasons import CloseReason
from app.domain.errors import Reason, UpstreamUnavailableError
from app.main import create_app
from app.models.auth import AuditLog
from app.models.deals import Deal
from app.models.leads import Lead, LeadNote, Message, Setting
from app.models.qualification import Escalation
from app.services import deals as deals_service
from app.services.close_reasons import COPY_KEY, CloseReasonsService, SqlCloseReasonCopyStore
from app.services.lead_messenger import LeadMessenger
from app.services.settings import UnknownSettingError
from tests.integration.crm_helpers import (
    ERP_CLOSE_REASONS,
    FakeCloseReasons,
    FakeSender,
    escalated_lead,
    login,
    make_user,
)

pytestmark = pytest.mark.integration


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
        container.__dict__["close_reasons"] = FakeCloseReasons()
        container.__dict__.pop("lead_service", None)
        yield test_client


async def lead_row(sessions: async_sessionmaker[AsyncSession], lead_id: int) -> Lead:
    async with sessions() as session:
        lead = await session.get(Lead, lead_id)
    assert lead is not None
    return lead


async def audited(sessions: async_sessionmaker[AsyncSession], action: str) -> list[AuditLog]:
    async with sessions() as session:
        rows = await session.scalars(select(AuditLog).where(AuditLog.action == action))
        return list(rows.all())


def url(lead_id: int, path: str) -> str:
    return f"/api/v1/leads/{lead_id}/{path}"


async def test_close_lost_with_reason_and_options(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id = await escalated_lead(sessions)
    manager, password = await make_user(sessions, "close@railtech.uz", ["manager"])
    headers = login(client, manager.email, password)
    options = client.get("/api/v1/leads/close_options", headers=headers)
    assert options.status_code == 200
    assert options.json()["won_by_erp"] is False
    # справочник ERP: действующие значения «для лида» по порядку показа, с подписями на трёх языках
    codes = [r["code"] for r in options.json()["reasons"]]
    assert codes == ["OTHER", "PRICE", "COMPETITOR", "NO_BUDGET", "NOT_RELEVANT", "NO_CONTACT"]
    assert options.json()["reasons"][1]["name"] == {
        "ru": "Дорого",
        "uz": "Qimmat",
        "en": "Too expensive",
    }
    assert options.json()["lost_reasons"][1] == "Дорого"  # устаревшее поле — подписи ru
    reason = "PRICE"
    assert client.post(url(lead_id, "actions/take"), headers=headers).status_code == 200
    lost = client.post(
        url(lead_id, "actions/close_lost"),
        json={"lost_reason": reason, "reason": "дорого"},
        headers=headers,
    )
    assert lost.status_code == 200
    assert (await lead_row(sessions, lead_id)).stage == "lost"
    async with sessions() as session:
        deal = (await session.scalars(select(Deal).where(Deal.lead_id == lead_id))).one()
    assert (deal.stage, deal.lost_reason, deal.lost_reason_code) == ("lost", "Дорого", "PRICE")
    assert len(await audited(sessions, "lead.close_lost")) == 1


async def test_assign_taken_lead_to_colleague(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], sender: FakeSender
) -> None:
    lead_id = await escalated_lead(sessions)
    owner, password = await make_user(sessions, "owner@railtech.uz", ["manager"])
    colleague, _ = await make_user(sessions, "colleague@railtech.uz", ["manager"])
    stranger, _ = await make_user(sessions, "stranger@railtech.uz", ["manager"])
    me = login(client, owner.email, password)
    assert client.post(url(lead_id, "actions/take"), headers=me).status_code == 200
    foreign = client.post(
        url(lead_id, "actions/assign"),
        json={"user_id": colleague.id},
        headers=login(client, stranger.email, password),
    )
    assert foreign.status_code == 403
    done = client.post(url(lead_id, "actions/assign"), json={"user_id": colleague.id}, headers=me)
    assert done.status_code == 200
    assert (await lead_row(sessions, lead_id)).assigned_user_id == colleague.id
    assert len(await audited(sessions, "lead.assign")) == 1


@pytest.mark.parametrize("kind", ["spam", "test"])
async def test_discard_hides_lead_and_closes_escalation(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], kind: str
) -> None:
    lead_id = await escalated_lead(sessions)
    manager, password = await make_user(sessions, f"{kind}@railtech.uz", ["manager"])
    headers = login(client, manager.email, password)
    assert client.get("/api/v1/leads", headers=headers).json()["total"] == 1
    done = client.post(url(lead_id, "actions/discard"), json={"kind": kind}, headers=headers)
    assert done.status_code == 200, done.text
    lead = await lead_row(sessions, lead_id)
    assert (lead.stage, lead.discarded_kind, lead.owner_mode) == ("lost", kind, "bot")
    async with sessions() as session:
        escalation = (await session.scalars(select(Escalation))).one()
    assert (escalation.status, escalation.outcome) == ("closed", f"discarded_{kind}")
    assert client.get("/api/v1/leads", headers=headers).json()["total"] == 0
    inbox = client.get("/api/v1/inbox", headers=headers).json()
    assert inbox["escalations"] == inbox["mine"] == inbox["unassigned"] == []
    assert len(await audited(sessions, f"lead.discard_{kind}")) == 1
    again = client.post(url(lead_id, "actions/discard"), json={"kind": kind}, headers=headers)
    assert again.status_code in (404, 409, 422)


@pytest.mark.parametrize(
    ("kind", "text"), [("spam", "Спам"), ("test", "Тест"), ("duplicate", "Дубль")]
)
async def test_discarding_a_lead_with_an_open_deal_keeps_the_text_and_no_code(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], kind: str, text: str
) -> None:
    """Причина отбрасывания — не значение справочника: текст как был, код пуст (не OTHER)."""
    first = await escalated_lead(sessions, 5001)
    second = await escalated_lead(sessions, 5002)
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, first)
        assert lead is not None
        await deals_service.ensure_open_deal(session, lead)
    manager, password = await make_user(sessions, f"drop-{kind}@railtech.uz", ["manager"])
    headers = login(client, manager.email, password)
    body: dict[str, Any] = {"kind": kind}
    if kind == "duplicate":
        body["duplicate_of"] = second
    done = client.post(url(first, "actions/discard"), json=body, headers=headers)
    assert done.status_code == 200, done.text
    deal = await _deal_of(sessions, first)
    assert (deal.stage, deal.lost_reason, deal.lost_reason_code) == ("lost", text, None)


async def test_discard_test_anonymises_lead(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id = await escalated_lead(sessions)
    manager, password = await make_user(sessions, "erase@railtech.uz", ["manager"])
    headers = login(client, manager.email, password)
    async with sessions() as session, session.begin():
        row = await session.get(Lead, lead_id)
        assert row is not None
        row.phone_e164, row.email, row.company_name = "+998901230001", "t@example.com", "ООО Т"
        row.source_page, row.source_referrer = "/contacts/", "t.me/x"
        row.source_utm = {"utm_source": "tg"}
    assert client.post(url(lead_id, "actions/discard"), json={"kind": "test"}, headers=headers)
    lead = await lead_row(sessions, lead_id)
    assert lead.erased_at is not None
    assert lead.display_name == ""
    # contacts and origin facts are personal data too: the card is no longer found by them
    assert (lead.phone_e164, lead.email, lead.company_name) == (None, None, None)
    assert (lead.source_page, lead.source_referrer, lead.source_utm) == (None, None, None)
    async with sessions() as session:
        texts = (await session.scalars(select(Message.text))).all()
        notes = (await session.scalars(select(LeadNote.text))).all()
    assert "Сколько стоит?" not in texts
    assert "Сколько стоит?" not in notes
    # an erased lead is gone for the API, like after /delete in the bot
    assert client.get(f"/api/v1/leads/{lead_id}", headers=headers).status_code == 404


async def test_spam_keeps_messages_but_test_erases_only_test(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id = await escalated_lead(sessions)
    manager, password = await make_user(sessions, "spamkeeps@railtech.uz", ["manager"])
    headers = login(client, manager.email, password)
    assert client.post(url(lead_id, "actions/discard"), json={"kind": "spam"}, headers=headers)
    lead = await lead_row(sessions, lead_id)
    assert lead.erased_at is None
    assert lead.display_name == "Азиз"


async def test_discard_duplicate_links_to_target(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    first = await escalated_lead(sessions, 5001)
    second = await escalated_lead(sessions, 5002)
    manager, password = await make_user(sessions, "dup@railtech.uz", ["manager"])
    headers = login(client, manager.email, password)
    bare = client.post(url(second, "actions/discard"), json={"kind": "duplicate"}, headers=headers)
    assert bare.status_code == 422
    assert bare.json()["details"]["field"] == "duplicate_of"
    itself = client.post(
        url(second, "actions/discard"),
        json={"kind": "duplicate", "duplicate_of": second},
        headers=headers,
    )
    assert itself.status_code == 422
    done = client.post(
        url(second, "actions/discard"),
        json={"kind": "duplicate", "duplicate_of": first},
        headers=headers,
    )
    assert done.status_code == 200, done.text
    lead = await lead_row(sessions, second)
    assert (lead.discarded_kind, lead.duplicate_of_lead_id) == ("duplicate", first)
    card = client.get(f"/api/v1/leads/{second}", headers=headers).json()
    assert (card["discarded_kind"], card["duplicate_of_lead_id"]) == ("duplicate", first)
    # the lead it points to cannot itself be a discarded one
    third = await escalated_lead(sessions, 5003)
    chained = client.post(
        url(third, "actions/discard"),
        json={"kind": "duplicate", "duplicate_of": second},
        headers=headers,
    )
    assert chained.status_code == 422


async def test_discard_not_for_a_client_and_not_for_a_foreign_lead(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id = await escalated_lead(sessions)
    owner, password = await make_user(sessions, "own2@railtech.uz", ["manager"])
    other, _ = await make_user(sessions, "oth2@railtech.uz", ["manager"])
    assert (
        client.post(
            url(lead_id, "actions/take"), headers=login(client, owner.email, password)
        ).status_code
        == 200
    )
    foreign = client.post(
        url(lead_id, "actions/discard"),
        json={"kind": "spam"},
        headers=login(client, other.email, password),
    )
    assert foreign.status_code == 403
    assert (await lead_row(sessions, lead_id)).discarded_kind is None


async def test_reopen_discarded_lead_by_take(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id = await escalated_lead(sessions)
    manager, password = await make_user(sessions, "reopen@railtech.uz", ["manager"])
    headers = login(client, manager.email, password)
    assert client.post(url(lead_id, "actions/discard"), json={"kind": "spam"}, headers=headers)
    assert client.post(url(lead_id, "actions/take"), headers=headers).status_code == 200
    lead = await lead_row(sessions, lead_id)
    assert (lead.stage, lead.discarded_kind) == ("in_progress", None)
    assert client.get("/api/v1/leads", headers=headers).json()["total"] == 1


def patch(client: TestClient, lead_id: int, headers: dict[str, str], body: dict[str, Any]) -> Any:
    return client.patch(f"/api/v1/leads/{lead_id}", json=body, headers=headers)


async def test_update_contacts_normalises_and_audits(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent_fields: list[list[str]] = []

    async def spy(session: Any, lead: Any, actor: Any, changed: Any = ()) -> None:
        sent_fields.append(list(changed))

    monkeypatch.setattr(bus_events, "lead_updated", spy)
    lead_id = await escalated_lead(sessions)
    manager, password = await make_user(sessions, "edit@railtech.uz", ["manager"])
    headers = login(client, manager.email, password)
    done = patch(
        client,
        lead_id,
        headers,
        {
            "name": "  Азиз Каримов ",
            "phone": "90 123-45-67",
            "email": " Aziz@Example.COM ",
            "company": "ООО Ромашка",
        },
    )
    assert done.status_code == 200, done.text
    assert done.json()["duplicates"] == []
    lead = await lead_row(sessions, lead_id)
    assert (lead.display_name, lead.phone_e164, lead.email, lead.company_name) == (
        "Азиз Каримов",
        "+998901234567",
        "aziz@example.com",
        "ООО Ромашка",
    )
    journal = await audited(sessions, "lead.update_contacts")
    assert len(journal) == 1
    assert journal[0].after is not None
    assert journal[0].after["fields"] == ["company", "email", "name", "phone"]
    assert sent_fields == [["company_name", "display_name", "email", "phone"]]
    cleared = patch(client, lead_id, headers, {"company": ""})
    assert cleared.status_code == 200
    assert (await lead_row(sessions, lead_id)).company_name is None


async def test_update_contacts_rejects_bad_values(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id = await escalated_lead(sessions)
    manager, password = await make_user(sessions, "bad@railtech.uz", ["manager"])
    headers = login(client, manager.email, password)
    phone = patch(client, lead_id, headers, {"phone": "12-34"})
    assert phone.status_code == 422
    assert (phone.json()["details"]["field"], phone.json()["details"]["reason"]) == (
        "phone",
        "invalid_phone",
    )
    email = patch(client, lead_id, headers, {"email": "not-an-email"})
    assert (email.status_code, email.json()["details"]["field"]) == (422, "email")
    name = patch(client, lead_id, headers, {"name": "  "})
    assert (name.status_code, name.json()["details"]["field"]) == (422, "name")
    lead = await lead_row(sessions, lead_id)
    assert (lead.display_name, lead.phone_e164, lead.email) == ("Азиз", None, None)


async def test_update_contacts_warns_about_duplicates(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    first = await escalated_lead(sessions, 5001)
    second = await escalated_lead(sessions, 5002)
    manager, password = await make_user(sessions, "warn@railtech.uz", ["manager"])
    headers = login(client, manager.email, password)
    assert (
        patch(
            client, first, headers, {"phone": "+998901234567", "email": "a@example.com"}
        ).status_code
        == 200
    )
    answer = patch(
        client, second, headers, {"phone": "+998 90 123 45 67", "email": "A@example.com"}
    )
    assert answer.status_code == 200
    found = answer.json()["duplicates"]
    assert {(d["kind"], d["id"], d["field"]) for d in found} == {
        ("lead", first, "phone"),
        ("lead", first, "email"),
    }
    # warning only: the edit is saved
    assert (await lead_row(sessions, second)).phone_e164 == "+998901234567"


async def test_update_contacts_of_a_foreign_lead_is_forbidden(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id = await escalated_lead(sessions)
    owner, password = await make_user(sessions, "own3@railtech.uz", ["manager"])
    other, _ = await make_user(sessions, "oth3@railtech.uz", ["manager"])
    assert (
        client.post(
            url(lead_id, "actions/take"), headers=login(client, owner.email, password)
        ).status_code
        == 200
    )
    answer = patch(client, lead_id, login(client, other.email, password), {"company": "Чужая"})
    assert answer.status_code == 403
    assert (await lead_row(sessions, lead_id)).company_name is None


async def test_lead_search_finds_by_number_and_phone_in_any_form(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    first = await escalated_lead(sessions, 5001)
    await escalated_lead(sessions, 5002)
    manager, password = await make_user(sessions, "search@railtech.uz", ["manager"])
    headers = login(client, manager.email, password)
    assert patch(client, first, headers, {"phone": "+998901234567"}).status_code == 200

    def found(q: str) -> list[int]:
        body = client.get("/api/v1/leads", params={"q": q}, headers=headers).json()
        return [item["id"] for item in body["items"]]

    assert found(f"L-{first}") == [first]
    assert found(f"l{first}") == [first]
    assert found("90 123-45-67") == [first]
    assert found("+998901234567") == [first]


async def test_closed_lead_view_carries_reason_and_discard_kind(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id = await escalated_lead(sessions)
    manager, password = await make_user(sessions, "reasonview@railtech.uz", ["manager"])
    headers = login(client, manager.email, password)
    reason = "NO_BUDGET"
    assert client.get(f"/api/v1/leads/{lead_id}", headers=headers).json()["lost_reason"] is None
    assert client.post(url(lead_id, "actions/take"), headers=headers).status_code == 200
    body = {"lost_reason": reason}
    assert (
        client.post(url(lead_id, "actions/close_lost"), json=body, headers=headers).status_code
        == 200
    )
    card = client.get(f"/api/v1/leads/{lead_id}", headers=headers).json()
    assert (card["lost_reason"], card["lost_reason_code"], card["discarded_kind"]) == (
        "Нет бюджета",
        "NO_BUDGET",
        None,
    )
    assert card["lost_reason_names"] == {
        "ru": "Нет бюджета",
        "uz": "Byudjet yöq",
        "en": "No budget",
    }
    listed = client.get("/api/v1/leads", params={"view": "closed"}, headers=headers).json()
    assert [(i["id"], i["discarded_kind"], i["lost_reason_code"]) for i in listed["items"]] == [
        (lead_id, None, "NO_BUDGET")
    ]
    assert listed["items"][0]["lost_reason_names"]["en"] == "No budget"


async def test_spam_in_closed_view_has_kind_and_no_reason(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id = await escalated_lead(sessions)
    manager, password = await make_user(sessions, "spamview@railtech.uz", ["manager"])
    headers = login(client, manager.email, password)
    assert client.post(url(lead_id, "actions/discard"), json={"kind": "spam"}, headers=headers)
    card = client.get(f"/api/v1/leads/{lead_id}", headers=headers).json()
    assert (card["discarded_kind"], card["lost_reason"]) == ("spam", None)
    listed = client.get("/api/v1/leads", params={"view": "closed"}, headers=headers).json()
    assert [(i["id"], i["discarded_kind"]) for i in listed["items"]] == [(lead_id, "spam")]


@pytest.mark.parametrize("kind", ["spam", "duplicate", None])
async def test_reopen_sends_the_client_nothing(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    sender: FakeSender,
    kind: str | None,
) -> None:
    """Taking a closed lead back is an internal decision (OUT-TIMER-1)."""
    lead_id = await escalated_lead(sessions)
    other = await escalated_lead(sessions, 5002)
    manager, password = await make_user(sessions, f"reopen{kind}@railtech.uz", ["manager"])
    headers = login(client, manager.email, password)
    if kind is None:
        assert client.post(url(lead_id, "actions/take"), headers=headers).status_code == 200
        done = client.post(url(lead_id, "actions/close_lost"), json={}, headers=headers)
    else:
        body = {"kind": kind, **({"duplicate_of": other} if kind == "duplicate" else {})}
        done = client.post(url(lead_id, "actions/discard"), json=body, headers=headers)
    assert done.status_code == 200, done.text
    sender.sent.clear()
    assert client.post(url(lead_id, "actions/take"), headers=headers).status_code == 200
    assert sender.sent == []
    assert (await lead_row(sessions, lead_id)).discarded_kind is None


async def _close_lost(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], email: str, value: str | None
) -> Deal:
    lead_id = await escalated_lead(sessions)
    manager, password = await make_user(sessions, email, ["manager"])
    headers = login(client, manager.email, password)
    assert client.post(url(lead_id, "actions/take"), headers=headers).status_code == 200
    body = {"lost_reason": value} if value is not None else {}
    res = client.post(url(lead_id, "actions/close_lost"), json=body, headers=headers)
    assert res.status_code == 200, res.text
    return await _deal_of(sessions, lead_id)


async def _deal_of(sessions: async_sessionmaker[AsyncSession], lead_id: int) -> Deal:
    async with sessions() as session:
        return (await session.scalars(select(Deal).where(Deal.lead_id == lead_id))).one()


@pytest.mark.parametrize(
    ("value", "text", "code"),
    [
        ("COMPETITOR", "Выбрали конкурента", "COMPETITOR"),
        ("competitor", "Выбрали конкурента", "COMPETITOR"),
        (
            "Выбрали конкурента",
            "Выбрали конкурента",
            "COMPETITOR",
        ),  # подпись прежней версии клиента
        ("Chose a competitor", "Выбрали конкурента", "COMPETITOR"),
        ("ERROR", "Другое — комментарий", "OTHER"),  # значение только для заявки лиду не подходит
        ("что-то своё", "Другое — комментарий", "OTHER"),
        (None, "Другое — комментарий", "OTHER"),  # причина не выбрана: код всегда OTHER
    ],
)
async def test_close_lost_stores_the_code_and_only_lead_values_are_accepted(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    value: str | None,
    text: str,
    code: str,
) -> None:
    deal = await _close_lost(client, sessions, f"code-{abs(hash(value))}@railtech.uz", value)
    assert (deal.lost_reason, deal.lost_reason_code) == (text, code)


async def test_code_missing_from_the_dictionary_is_shown_by_the_saved_text(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """Код, которого в списке ERP нет (значение переименовано или заведено под другим кодом)."""
    lead_id = await escalated_lead(sessions)
    manager, password = await make_user(sessions, "nocode@railtech.uz", ["manager"])
    headers = login(client, manager.email, password)
    assert client.post(url(lead_id, "actions/take"), headers=headers).status_code == 200
    assert (
        client.post(
            url(lead_id, "actions/close_lost"), json={"lost_reason": "PRICE"}, headers=headers
        ).status_code
        == 200
    )
    async with sessions() as session, session.begin():
        deal = (await session.scalars(select(Deal).where(Deal.lead_id == lead_id))).one()
        deal.lost_reason, deal.lost_reason_code = "Цена не устроила", "PRICE"
    client.app.state.container.__dict__["close_reasons"] = FakeCloseReasons(  # type: ignore[attr-defined]
        [r for r in ERP_CLOSE_REASONS if r.code != "PRICE"]
    )
    card = client.get(f"/api/v1/leads/{lead_id}", headers=headers).json()
    assert (card["lost_reason"], card["lost_reason_code"], card["lost_reason_names"]) == (
        "Цена не устроила",
        "PRICE",
        None,
    )


async def test_old_text_reason_is_shown_as_is_and_a_deactivated_value_keeps_its_label(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """Старая запись без кода — текст как есть; выключенное в ERP значение подписано по коду."""
    lead_id = await escalated_lead(sessions)
    manager, password = await make_user(sessions, "legacy@railtech.uz", ["manager"])
    headers = login(client, manager.email, password)
    assert client.post(url(lead_id, "actions/take"), headers=headers).status_code == 200
    assert (
        client.post(
            url(lead_id, "actions/close_lost"), json={"lost_reason": "PRICE"}, headers=headers
        ).status_code
        == 200
    )
    async with sessions() as session, session.begin():
        deal = (await session.scalars(select(Deal).where(Deal.lead_id == lead_id))).one()
        deal.lost_reason, deal.lost_reason_code = "Выбрал другого поставщика", None
    card = client.get(f"/api/v1/leads/{lead_id}", headers=headers).json()
    assert (card["lost_reason"], card["lost_reason_code"], card["lost_reason_names"]) == (
        "Выбрал другого поставщика",
        None,
        None,
    )
    async with sessions() as session, session.begin():
        deal = (await session.scalars(select(Deal).where(Deal.lead_id == lead_id))).one()
        deal.lost_reason, deal.lost_reason_code = "Дорого", "PRICE"
    client.app.state.container.__dict__["close_reasons"] = FakeCloseReasons(  # type: ignore[attr-defined]
        [r for r in ERP_CLOSE_REASONS if r.code != "PRICE"]
        + [replace(next(r for r in ERP_CLOSE_REASONS if r.code == "PRICE"), is_active=False)]
    )
    card = client.get(f"/api/v1/leads/{lead_id}", headers=headers).json()
    assert card["lost_reason_names"]["en"] == "Too expensive"
    options = client.get("/api/v1/leads/close_options", headers=headers).json()
    assert "PRICE" not in [r["code"] for r in options["reasons"]]


class _ErpDown:
    """Клиент справочника ERP: связи нет."""

    calls = 0

    async def close_reasons(self) -> list[CloseReason]:
        self.calls += 1
        raise UpstreamUnavailableError("down", reason=Reason.ERP_UNAVAILABLE)


class _ErpUp:
    async def close_reasons(self) -> list[CloseReason]:
        return list(ERP_CLOSE_REASONS)


async def _manager_with_lead(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], email: str
) -> tuple[int, dict[str, str]]:
    lead_id = await escalated_lead(sessions)
    manager, password = await make_user(sessions, email, ["manager"])
    headers = login(client, manager.email, password)
    assert client.post(url(lead_id, "actions/take"), headers=headers).status_code == 200
    return lead_id, headers


def _use_reasons(client: TestClient, service: CloseReasonsService) -> None:
    container = client.app.state.container  # type: ignore[attr-defined]
    container.__dict__["close_reasons"] = service
    container.__dict__.pop("lead_service", None)


async def test_erp_down_with_empty_memory_still_closes_from_the_saved_copy(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """Память пуста (перезапуск CRM), ERP лежит, копия есть: окно и закрытие работают."""
    store = SqlCloseReasonCopyStore(sessions)
    await store.save(ERP_CLOSE_REASONS)
    erp = _ErpDown()
    _use_reasons(client, CloseReasonsService(erp, store))
    lead_id, headers = await _manager_with_lead(client, sessions, "copy@railtech.uz")
    options = client.get("/api/v1/leads/close_options", headers=headers)
    assert options.status_code == 200, options.text
    assert "PRICE" in [r["code"] for r in options.json()["reasons"]]
    res = client.post(
        url(lead_id, "actions/close_lost"), json={"lost_reason": "PRICE"}, headers=headers
    )
    assert res.status_code == 200, res.text
    deal = await _deal_of(sessions, lead_id)
    assert (deal.lost_reason, deal.lost_reason_code) == ("Дорого", "PRICE")
    assert erp.calls == 1  # сбой запомнен: второй запрос в ERP не ходил


@pytest.mark.parametrize("foreign", [False, True])
async def test_erp_down_and_no_usable_copy_means_no_list_but_closing_still_works(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], foreign: bool
) -> None:
    """Копии нет или она чужого формата: «списка нет» — окно пустое, закрытие с кодом OTHER."""
    if foreign:
        async with sessions() as session, session.begin():
            session.add(Setting(key=COPY_KEY, value={"items": "что-то чужое"}))
    _use_reasons(client, CloseReasonsService(_ErpDown(), SqlCloseReasonCopyStore(sessions)))
    lead_id, headers = await _manager_with_lead(client, sessions, f"nocopy{foreign}@railtech.uz")
    options = client.get("/api/v1/leads/close_options", headers=headers)
    assert options.status_code == 200, options.text
    assert options.json()["reasons"] == []
    res = client.post(
        url(lead_id, "actions/close_lost"), json={"lost_reason": "PRICE"}, headers=headers
    )
    assert res.status_code == 200, res.text
    deal = await _deal_of(sessions, lead_id)
    assert (deal.lost_reason, deal.lost_reason_code) == ("OTHER", "OTHER")  # подписи нет — сам код


async def test_a_successful_read_saves_the_copy_and_it_is_not_a_setting_of_the_screen(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    store = SqlCloseReasonCopyStore(sessions)
    service = CloseReasonsService(_ErpUp(), store)
    assert [r.code for r in await service.get()] == [r.code for r in ERP_CLOSE_REASONS]
    saved = await store.load()
    assert saved is not None
    assert [r.code for r in saved] == [r.code for r in ERP_CLOSE_REASONS]
    container = client.app.state.container  # type: ignore[attr-defined]
    assert COPY_KEY not in await container.settings_service.raw()
    with pytest.raises(UnknownSettingError):
        await container.settings_service.update(COPY_KEY, {}, None)

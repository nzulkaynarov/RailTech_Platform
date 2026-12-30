# ruff: noqa: F811 - `client` is the fixture imported from the reply channel tests
"""SIG-3: the line «Подпись» - what a letter will carry, the switch and what goes out."""

import asyncio
from hashlib import sha256
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.models.auth import AuditLog, User
from app.models.leads import Lead, Setting
from app.repositories import mail_signature_choices as choices
from tests.integration.test_ch1_reply_channel import (
    client,  # noqa: F401 - fixture
    send_html,
    sig_lead,
)

pytestmark = pytest.mark.integration

MAILBOX = "E: info@demo.example"
OWN = "E: sig-line@railtech.uz"


def hashed(address: str) -> str:
    return choices.key_of(address)


async def stored(sessions: async_sessionmaker[AsyncSession]) -> dict[str, str]:
    """The stored choices: hash of the address -> set."""
    async with sessions() as session:
        row = await session.get(Setting, choices.KEY)
    return {key: value["set"] for key, value in row.value.items()} if row else {}


def show(client: TestClient, lead_id: int, me: dict[str, str]) -> dict[str, Any]:
    response = client.get(f"/api/v1/leads/{lead_id}/signature", headers=me)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def choose(
    client: TestClient,
    me: dict[str, str],
    sig_set: str,
    *to: str,
) -> int:
    about = {"kind": "lead", "id": "1"}
    body = {"to": list(to), "signature_set": sig_set, "about": about}
    return client.put("/api/v1/mail-signature", json=body, headers=me).status_code


def lines_of(preview: dict[str, Any], sig_set: str) -> list[str]:
    option = next(o for o in preview["options"] if o["signature_set"] == sig_set)
    return [option["name"], *option["lines"]] if option["name"] else option["lines"]


async def test_the_preview_is_what_the_letter_carries_and_the_choice_is_remembered(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
) -> None:
    lead_id, me, spy = await sig_lead(client, sessions, live_settings, "sig-line", language="ru")
    before = show(client, lead_id, me)
    assert (before["selected"], before["by_rule"]) == ("company", "company")
    assert MAILBOX in "\n".join(lines_of(before, "company"))
    assert OWN in "\n".join(lines_of(before, "direct"))

    send_html(client, lead_id, me)
    for line in lines_of(before, "company"):
        assert line in spy.letters[-1].body  # one builder: the preview lines are the letter's

    # another case of the same address: the address is stored lower-cased
    assert choose(client, me, "direct", " A@Rail.UZ ") == 204
    after = show(client, lead_id, me)
    assert (after["selected"], after["by_rule"]) == ("direct", "company")

    send_html(client, lead_id, me)  # no signature_set in the request: the remembered one goes
    for line in lines_of(after, "direct"):
        assert line in spy.letters[-1].body
    assert MAILBOX not in spy.letters[-1].body

    async with sessions() as session:
        entry = await session.scalar(
            select(AuditLog).where(AuditLog.action == "mail_signature.choose")
        )
    assert await stored(sessions) == {hashed("a@rail.uz"): "direct"}  # no address is stored
    assert entry is not None
    assert "rail.uz" not in str(entry.after)


async def test_a_remembered_choice_outlives_a_change_of_the_rule(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
) -> None:
    lead_id, me, _ = await sig_lead(client, sessions, live_settings, "sig-line")
    assert choose(client, me, "company", "a@rail.uz") == 204
    saved = client.put(
        "/api/v1/settings/mail_signature",
        json={"rules": {"lead_plain": "direct", "other": "direct"}},
        headers=await boss(client, sessions),
    )
    assert saved.status_code == 200, saved.text
    found = show(client, lead_id, me)
    assert (found["selected"], found["by_rule"]) == ("company", "direct")


async def boss(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
) -> dict[str, str]:
    from tests.integration.crm_helpers import login, make_user

    _, password = await make_user(sessions, "sig-line-boss@railtech.uz", ["admin"])
    return login(client, "sig-line-boss@railtech.uz", password)


async def test_a_person_without_a_phone_and_position_signs_with_the_company_phone(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
) -> None:
    lead_id, me, _ = await sig_lead(client, sessions, live_settings, "sig-line")
    async with sessions() as session, session.begin():
        user = await session.scalar(select(User).where(User.email == "sig-line@railtech.uz"))
        assert user is not None
        user.phone, user.position, user.position_code = None, None, None
    text = "\n".join(lines_of(show(client, lead_id, me), "direct"))
    assert "T: +998 71 200-00-00" in text
    assert OWN in text
    assert "Менеджер" not in text


async def test_the_document_letter_preview_is_signed_by_the_executor_or_the_company(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
) -> None:
    _, me, _ = await sig_lead(client, sessions, live_settings, "sig-line")
    async with sessions() as session:
        user_id = await session.scalar(select(User.id).where(User.email == "sig-line@railtech.uz"))

    def document(*to: str, **extra: Any) -> dict[str, Any]:
        response = client.get(
            "/api/v1/mail-signature",
            params={"to": list(to), "language": "ru", **extra},
            headers=me,
        )
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    signed = document("buyer@demo.example", executor_id=user_id)
    assert (signed["selected"], signed["by_rule"]) == ("direct", "direct")
    assert OWN in "\n".join(lines_of(signed, "direct"))
    bare = document("buyer@demo.example")
    assert all(o["name"] == "" for o in bare["options"])
    assert OWN not in "\n".join(lines_of(bare, "direct"))

    # several recipients: one letter each, so the set of each address is named
    assert choose(client, me, "direct", "one@demo.example") == 204
    assert choose(client, me, "company", "two@demo.example") == 204
    mixed = document("one@demo.example", "two@demo.example")
    assert mixed["selected"] is None
    assert {r["address"]: r["selected"] for r in mixed["by_address"]} == {
        "one@demo.example": "direct",
        "two@demo.example": "company",
    }
    assert choose(client, me, "direct", "one@demo.example", "two@demo.example") == 204
    assert document("two@demo.example", "new@demo.example")["selected"] == "direct"


async def test_contacts_of_another_employee_come_only_with_a_journal_record(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
) -> None:
    _, me, _ = await sig_lead(client, sessions, live_settings, "sig-line")
    async with sessions() as session:
        owner = await session.scalar(select(User.id).where(User.email == "sig-line@railtech.uz"))
    from tests.integration.crm_helpers import login, make_user

    _, password = await make_user(sessions, "sig-line-other@railtech.uz", ["viewer"])
    other = login(client, "sig-line-other@railtech.uz", password)
    params = {"to": ["buyer@demo.example"], "executor_id": owner}
    body = {"to": ["buyer@demo.example"], "executor_id": owner}

    async def journal() -> list[AuditLog]:
        async with sessions() as session:
            found = select(AuditLog).where(AuditLog.action == "contact.reveal")
            return list((await session.scalars(found)).all())

    closed = client.get("/api/v1/mail-signature", params=params, headers=other)
    assert closed.status_code == 200, closed.text
    assert (closed.json()["selected"], closed.json()["by_rule"]) == ("direct", "direct")
    direct = next(o for o in closed.json()["options"] if o["signature_set"] == "direct")
    assert (direct["hidden"], direct["lines"]) == (True, [])
    assert "sig-line@railtech.uz" not in closed.text
    company = next(o for o in closed.json()["options"] if o["signature_set"] == "company")
    assert company["hidden"] is False
    assert MAILBOX in "\n".join(company["lines"])
    assert await journal() == []

    opened = client.post("/api/v1/mail-signature/reveal", json=body, headers=other)
    assert opened.status_code == 200, opened.text
    assert OWN in "\n".join(lines_of(opened.json(), "direct"))
    (entry,) = await journal()
    assert (entry.entity_type, entry.entity_id) == ("staff", str(owner))

    # one's own signature and the company signature need no record
    mine = client.get("/api/v1/mail-signature", params=params, headers=me).json()
    assert OWN in "\n".join(lines_of(mine, "direct"))
    assert client.post("/api/v1/mail-signature/reveal", json=body, headers=me).status_code == 200
    nobody = {"to": ["buyer@demo.example"]}
    assert (
        client.post("/api/v1/mail-signature/reveal", json=nobody, headers=other).status_code == 200
    )
    assert len(await journal()) == 1


@pytest.mark.parametrize(
    "address", ["x" * 100_000, "not an address", "a@b", "x" * 250 + "@demo.example"]
)
async def test_only_an_address_is_remembered(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    address: str,
) -> None:
    _, me, _ = await sig_lead(client, sessions, live_settings, "sig-line")
    assert choose(client, me, "direct", address) == 422
    assert await stored(sessions) == {}


async def test_the_journal_names_what_the_switch_was_about(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
) -> None:
    lead_id, me, _ = await sig_lead(client, sessions, live_settings, "sig-line")
    body = {
        "to": ["a@rail.uz"],
        "signature_set": "direct",
        "about": {"kind": "lead", "id": str(lead_id)},
    }
    assert client.put("/api/v1/mail-signature", json=body, headers=me).status_code == 204
    named_address = {**body, "about": {"kind": "outgoing_document", "id": "a@rail.uz"}}
    assert client.put("/api/v1/mail-signature", json=named_address, headers=me).status_code == 422
    async with sessions() as session:
        entry = await session.scalar(
            select(AuditLog).where(AuditLog.action == "mail_signature.choose")
        )
    assert entry is not None
    assert (entry.entity_type, entry.entity_id) == ("lead", str(lead_id))
    # the key is keyed: a plain hash of a guessed address finds nothing
    assert sha256(b"a@rail.uz").hexdigest() not in await stored(sessions)
    assert list(await stored(sessions)) == [choices.key_of("a@rail.uz")]


async def test_an_unknown_set_is_refused_and_a_stranger_reads_nothing(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
) -> None:
    lead_id, me, _ = await sig_lead(client, sessions, live_settings, "sig-line")
    assert choose(client, me, "personal", "a@rail.uz") == 422
    assert client.get(f"/api/v1/leads/{lead_id}/signature").status_code == 401
    assert client.put("/api/v1/mail-signature", json={}).status_code == 401


async def test_erasing_the_lead_forgets_the_choice_for_its_address(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
) -> None:
    from datetime import UTC, datetime

    from app.security.audit import Actor
    from app.services.lead_erase import erase_in_session

    lead_id, me, _ = await sig_lead(client, sessions, live_settings, "sig-line")
    assert choose(client, me, "direct", "a@rail.uz", "other@demo.example") == 204
    cfg = await client.app.state.container.settings_service.get()  # type: ignore[attr-defined]
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, lead_id, with_for_update=True)
        assert lead is not None
        await erase_in_session(session, lead, cfg, Actor.system(), datetime.now(UTC))
    assert list(await stored(sessions)) == [hashed("other@demo.example")]


async def test_two_people_switching_at_once_keep_both_choices(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with sessions() as session, session.begin():
        await choices.remember(session, ["seed@demo.example"], "company", None)
    async with sessions() as first, sessions() as second:
        await first.begin()
        await second.begin()
        await choices.remember(first, ["one@demo.example"], "direct", None)
        other = asyncio.create_task(choices.remember(second, ["two@demo.example"], "company", None))
        await asyncio.sleep(0.3)
        assert not other.done()  # the row is locked by the first writer
        await first.commit()
        await other
        await second.commit()
    assert await stored(sessions) == {
        hashed("seed@demo.example"): "company",
        hashed("one@demo.example"): "direct",
        hashed("two@demo.example"): "company",
    }

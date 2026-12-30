"""MAIL-SIG-1: the letterhead of the own company arrives by the bus and signs the letters.

ERP publishes `uz.railtech.erp.letterhead.updated.v1`; CRM keeps the last snapshot and builds the
signature and the footer of the letter from it, at send time, in the language of the recipient.
A repeat changes nothing, an older snapshot does not roll the newer one back, an unknown field in
`data` is accepted, and before the first event the person still signs with the name.
"""

import copy
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.signature_sets import LetterFacts
from app.models.letterhead import CompanyLetterhead
from app.services import company_letterhead
from app.services.company_letterhead import LETTERHEAD_UPDATED, blank_for
from app.services.mail_signature import sign_letter
from app.services.settings import SettingsService
from tests.bus_events import example_data
from tests.integration.bus_harness import Harness
from tests.integration.crm_helpers import make_user

pytestmark = pytest.mark.integration


@pytest.fixture
async def harness(sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[Harness]:
    async with sessions() as session, session.begin():
        await session.execute(delete(CompanyLetterhead))  # one projection row: tests start empty
    h = Harness(sessions)
    yield h
    h.close()


def snapshot(**head: Any) -> dict[str, Any]:
    data = copy.deepcopy(example_data(LETTERHEAD_UPDATED))
    data["letterhead"].update(head)
    return data


async def deliver(harness: Harness, data: dict[str, Any], at: datetime) -> None:
    event_id = await harness.receive(LETTERHEAD_UPDATED, data, time=at)
    assert await harness.process(event_id) == "processed"


async def stored(sessions: async_sessionmaker[AsyncSession]) -> CompanyLetterhead | None:
    async with sessions() as session:
        return (await session.scalars(select(CompanyLetterhead))).first()


T1 = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
T2 = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)


async def test_snapshot_is_stored_without_the_logo(
    harness: Harness, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await deliver(harness, snapshot(company_name="ООО «Один»"), T1)

    row = await stored(sessions)
    assert row is not None
    assert row.letterhead["company_name"] == "ООО «Один»"
    assert row.letterhead["contacts"]["phone"] == "+998 71 200-00-00"
    assert "logo" not in row.letterhead
    assert "bank_details" not in row.letterhead


async def test_repeat_is_one_row_and_an_older_snapshot_does_not_roll_back_the_newer(
    harness: Harness, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await deliver(harness, snapshot(company_name="Новое"), T2)
    await deliver(harness, snapshot(company_name="Новое"), T2)
    await deliver(harness, snapshot(company_name="Старое"), T1)  # arrived late

    async with sessions() as session:
        rows = (await session.scalars(select(CompanyLetterhead))).all()
    assert [r.letterhead["company_name"] for r in rows] == ["Новое"]


async def test_unknown_field_is_tolerated_and_a_newer_snapshot_replaces_the_stored_one(
    harness: Harness, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await deliver(harness, snapshot(company_name="Первое"), T1)
    await deliver(harness, snapshot(company_name="Второе", future_field={"x": 1}), T2)

    row = await stored(sessions)
    assert row is not None
    assert row.letterhead["company_name"] == "Второе"


async def test_language_picks_translation_and_country_with_russian_fallback(
    harness: Harness, sessions: async_sessionmaker[AsyncSession]
) -> None:
    data = snapshot(
        company_name="ООО «Ромашка»",
        footer_text="Русский текст",
        translations={"en": {"company_name": "Romashka LLC"}},
    )
    data["letterhead"]["contacts"].update(country="Узбекистан", country_en="Uzbekistan")
    await deliver(harness, data, T1)

    async with sessions() as session:
        snap = await company_letterhead.current(session)
    en, uz = blank_for(snap, "en"), blank_for(snap, "uz")
    assert (en.name, en.country, en.footer_text) == ("Romashka LLC", "Uzbekistan", "Русский текст")
    assert (uz.name, uz.country) == ("ООО «Ромашка»", "Узбекистан")  # nothing translated: Russian


async def test_letter_is_signed_from_the_base_and_without_the_letterhead_by_name_only(
    harness: Harness, sessions: async_sessionmaker[AsyncSession]
) -> None:
    account, _ = await make_user(sessions, "signer@railtech.uz", ["manager"])
    settings = SettingsService(sessions)
    async with sessions() as session:
        before = await sign_letter(
            session, settings, account.id, LetterFacts(), "short", "ru", "Текст", None, to=None
        )
    assert before[0].startswith("Текст\n\n-- \nsigner")  # no letterhead yet: the name is enough

    await deliver(harness, snapshot(company_name="ООО «Ромашка»", brand_name="ООО «Ромашка»"), T1)
    async with sessions() as session:
        text, html = await sign_letter(
            session, settings, account.id, LetterFacts(), "full", "en", "Hi", "<p>Hi</p>", to=None
        )
    assert "ООО «Ромашка»" in text
    assert "T: +998 71 200-00-00" in text
    assert html is not None
    assert html.startswith('<table role="presentation" width="100%"')  # the section 8 shell
    assert 'width="600"' in html
    assert (
        html.index("ООО «Ромашка»") < html.index("<p>Hi</p>") < html.index("signer")
    )  # header, body


async def test_readers_get_name_and_contacts_from_the_letterhead_and_settings_have_no_copy(
    harness: Harness, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """The bot, greetings and mails read the ERP values; the settings section keeps no copy."""
    settings = SettingsService(sessions)
    assert (await settings.get()).operator.name == "RailTech"  # no snapshot yet: the default

    await deliver(harness, snapshot(company_name="ООО «Ромашка»", brand_name="ООО «Ромашка»"), T1)
    settings.invalidate()
    cfg = await settings.get()
    assert cfg.operator.name == "ООО «Ромашка»"
    assert cfg.operator.phone == "+998 71 200-00-00"
    contacts = cfg.company_contacts("ru")
    assert contacts is not None
    assert "ООО «Ромашка»" in contacts
    assert "+998 71 200-00-00" in contacts
    # what the form reads and writes back has no name, phone, site or address: one owner - ERP
    company = (await settings.raw())["company"]
    assert not {"name", "phone", "site", "address"} & set(company)

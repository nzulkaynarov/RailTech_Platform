"""Лид из письма получает организацию отправителя (MAIL-COMPANY) на Postgres.

Подпись, имя отправителя, налоговый номер, домен контактов известной компании. Запись компании
лидом не выбирается и не создаётся (`client_id` пуст). Названия и адреса вымышленные.
"""

from collections.abc import Iterator
from email.message import EmailMessage

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.clients import Client, ClientContact
from app.models.leads import Lead
from tests.fake_imap import FakeImapServer
from tests.integration.test_inbound_mail import Stand

pytestmark = pytest.mark.integration


@pytest.fixture
def server() -> Iterator[FakeImapServer]:
    with FakeImapServer() as running:
        yield running


@pytest.fixture
def stand(sessions: async_sessionmaker[AsyncSession], server: FakeImapServer) -> Stand:
    return Stand(sessions, server)


def _letter(n: int, sender: str, body: str, name: str = "Покупатель") -> bytes:
    msg = EmailMessage()
    msg["From"] = f"{name} <{sender}>"
    msg["To"] = "inbox@company.test"
    msg["Subject"] = f"Заявка {n}"
    msg["Message-ID"] = f"<company-{n}@example.test>"
    msg.set_content(body)
    return msg.as_bytes().replace(b"\n", b"\r\n")


async def _lead(stand: Stand, sender: str, body: str, n: int = 1) -> Lead:
    await stand.configure()
    stand.server.box.add(n, _letter(n, sender, body))
    await stand.ingest.poll()
    mail_id = (await stand.mails())[-1].id
    result = await stand.service().create_lead(await stand.principal(), mail_id)
    async with stand.sessions() as session:
        lead = await session.get(Lead, result.lead_id)
    assert lead is not None
    return lead


async def _client(
    stand: Stand, name: str, *, inn: str | None = None, email: str | None = None
) -> int:
    async with stand.sessions() as session, session.begin():
        row = Client(name=name, inn=inn)
        session.add(row)
        await session.flush()
        if email:
            session.add(ClientContact(client_id=row.id, full_name="Контакт", email=email))
        return row.id


async def test_company_from_signature_is_a_hint_not_a_record(stand: Stand) -> None:
    lead = await _lead(
        stand,
        "buyer@unknown-firm.example",
        'Нужны шпалы.\n\n-- \nИван\nООО "Ромашка Трейд"\nИНН 123456789',
    )
    assert lead.company_name == "ООО «Ромашка Трейд»"
    assert lead.client_id is None


async def test_unique_tax_id_gives_the_known_company_name_without_linking(stand: Stand) -> None:
    await _client(stand, "Ромашка Трейд", inn="123456789")
    lead = await _lead(stand, "buyer@gmail.com", "Нужны шпалы. ИНН: 123456789")
    assert lead.company_name == "Ромашка Трейд"
    assert lead.client_id is None


async def test_domain_of_known_contacts_gives_the_company(stand: Stand) -> None:
    await _client(stand, "Лотос", email="boss@lotos.example")
    lead = await _lead(stand, "new.person@lotos.example", "Здравствуйте, нужна цена.")
    assert lead.company_name == "Лотос"


async def test_two_companies_on_one_domain_are_not_guessed(stand: Stand) -> None:
    await _client(stand, "Лотос Север", email="a@group.example")
    await _client(stand, "Лотос Юг", email="b@group.example")
    lead = await _lead(stand, "x@group.example", "Здравствуйте.")
    assert lead.company_name == "group.example", "только домен как получено"


async def test_public_mail_without_signature_leaves_company_empty(stand: Stand) -> None:
    lead = await _lead(stand, "person@gmail.com", "Нужна цена на шпалы.")
    assert lead.company_name is None


async def test_note_to_existing_lead_fills_empty_company_only(stand: Stand) -> None:
    first = await _lead(stand, "same@gmail.com", "Нужна цена.", 1)
    assert first.company_name is None
    second = await _lead(stand, "same@gmail.com", 'Уточняю.\n\n-- \nООО "Альфа"', 2)
    assert second.id == first.id
    assert second.company_name == "ООО «Альфа»"

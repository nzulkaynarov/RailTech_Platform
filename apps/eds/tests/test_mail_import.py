"""Письмо из почты CRM → импорт (ADR-0034 §4 п. 5, ИМП-4; L2, pg): событие `crm.import.submitted` доставлено по шине.

CRM здесь — подставной читатель: письмо и вложения вымышленные. Проверяется то, что делает EDS: один импорт на
`import_id`, оригиналы и части, главный файл для ERP, пропуск вложения, которое нельзя принять, и отказ без возможности
«Импорт» или без письма.
"""

import asyncio
import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, text

from app.container import Container
from app.models import Import, ImportPart
from app.services import mail_import
from app.services.crm_mail import AttachmentFile, CrmUnavailableError, MailLetter
from tests.conftest import BUS_SECRET_CRM_EDS, ERP_SERVICE_TOKEN
from tests.domain import Person, outbox
from tests.helpers import example, signed
from tests.test_files import PDF

pytestmark = pytest.mark.pg

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
NOW = datetime(2026, 12, 3, 5, 0, tzinfo=UTC)


class FakeMail:
    """Читатель CRM: письма по `import_id`; считает обращения (повтор не должен читать CRM второй раз)."""

    def __init__(self) -> None:
        self.letters: dict[uuid.UUID, tuple[MailLetter, list[AttachmentFile]]] = {}
        self.reads = 0
        self.down = False

    def put(self, import_id: uuid.UUID, mail_id: int, files: list[AttachmentFile]) -> None:
        letter = MailLetter(
            mail_id=mail_id,
            message_id=f"<req-{mail_id}@client.example>",
            from_email="buyer@client.example",
            from_name="Закупки Клиента",
            to=["inbox@company.example"],
            subject="Запрос на поставку шпал",
            received_at=NOW,
            text="Просим выставить предложение на 200 шпал. ИНН 301234567.",
            attachments=[
                {"index": i, "name": f.name, "content_type": f.content_type, "size": len(f.data)}
                for i, f in enumerate(files)
            ],
        )
        self.letters[import_id] = (letter, files)

    async def letter(self, import_id: uuid.UUID) -> MailLetter | None:
        self.reads += 1
        if self.down:
            raise CrmUnavailableError("HTTP 503")
        found = self.letters.get(import_id)
        return found[0] if found else None

    async def attachment(self, import_id: uuid.UUID, index: int) -> AttachmentFile | None:
        return self.letters[import_id][1][index]


@pytest.fixture
def mail(container: Container) -> FakeMail:
    fake = FakeMail()
    container.__dict__["mail_reader"] = fake  # до первого обращения к шине: обработчик возьмёт подставного
    return fake


def inventory(files: list[AttachmentFile]) -> list[dict[str, Any]]:
    """Опись вложений, как её публикует CRM: индекс, имя, тип, размер, sha256 байтов."""
    return [
        {
            "index": i,
            "name": f.name,
            "content_type": f.content_type,
            "size": len(f.data),
            "sha256": hashlib.sha256(f.data).hexdigest(),
        }
        for i, f in enumerate(files)
    ]


async def _submit(
    client: httpx.AsyncClient,
    container: Container,
    import_id: uuid.UUID,
    *,
    mail_id: int = 41,
    author: int = 5,
    announced: list[dict[str, Any]] | None = None,
) -> str:
    envelope = example("crm/import.submitted.v1")
    envelope["id"] = str(uuid.uuid4())
    envelope["data"].update(import_id=str(import_id), author={"kind": "employee", "ref": author})
    if announced is None:  # опись по тем вложениям, что отдаёт подставной CRM
        fake = container.__dict__.get("mail_reader")
        found = fake.letters.get(import_id) if fake is not None else None
        announced = inventory(found[1]) if found else []
    envelope["data"]["attachments"] = announced
    envelope["data"]["mail"]["id"] = mail_id
    headers, body = signed(envelope, publisher="crm", secret=BUS_SECRET_CRM_EDS)
    response = await client.post("/bus/v1/events", headers=headers, content=body)
    assert response.status_code == 200, response.text
    await container.bus.process_inbox(envelope["id"])
    return str(envelope["id"])


async def _imports(container: Container) -> list[Import]:
    async with container.session_factory() as session:
        return list((await session.scalars(select(Import))).all())


async def test_submitted_letter_becomes_one_import_with_original_and_parts(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container, mail: FakeMail
) -> None:
    import_id = uuid.uuid4()
    mail.put(
        import_id,
        41,
        [AttachmentFile("заявка.pdf", "application/pdf", PDF), AttachmentFile("схема.png", "image/png", PNG)],
    )
    await _submit(client, container, import_id)

    (row,) = await _imports(container)
    assert row.id == import_id, "import_id назначила CRM и он не меняется"
    assert (row.source_kind, row.source_ref, row.type_code, row.author_ref) == ("mail", "mail:41", "letter_in", 5)
    (event,) = await outbox(container, "import.registered")
    data = event["data"]
    assert data["import_id"] == str(import_id) and data["type_hint"] == "letter_in"
    assert data["source"] == {"kind": "mail", "ref": "mail:41"}
    assert [(p["position"], p["number"], p["file"]["name"]) for p in data["parts"]] == [
        (1, f"{row.number}/1", "заявка.pdf"),
        (2, f"{row.number}/2", "схема.png"),
    ]
    assert data["file"]["name"].endswith(".txt") and data["file"]["content_type"] == "text/plain"

    # ERP читает главный файл — письмо с заголовком, а не вложение
    got = await client.get(
        f"/api/v1/service/imports/{import_id}/file", headers={"Authorization": f"Bearer {ERP_SERVICE_TOKEN}"}
    )
    assert got.status_code == 200
    text = got.content.decode()
    assert "From: Закупки Клиента <buyer@client.example>" in text
    assert "Subject: Запрос на поставку шпал" in text and "200 шпал" in text

    card = (await client.get(f"/api/v1/imports/{import_id}", headers=staff["manager"].headers)).json()
    assert [p["file"]["name"] for p in card["parts"]] == ["заявка.pdf", "схема.png"]
    assert card["file"]["name"] == data["file"]["name"], "главный файл карточки — письмо, не вложение"


async def test_repeated_delivery_gives_one_import_one_event_and_no_second_read(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container, mail: FakeMail
) -> None:
    import_id = uuid.uuid4()
    mail.put(import_id, 41, [AttachmentFile("заявка.pdf", "application/pdf", PDF)])
    await _submit(client, container, import_id)
    await _submit(client, container, import_id)  # другое событие с тем же import_id

    assert len(await _imports(container)) == 1
    assert len(await outbox(container, "import.registered")) == 1
    assert mail.reads == 1, "повтор не ходит в CRM"
    async with container.session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(ImportPart)) == 1


async def test_parallel_deliveries_of_one_import_id_give_one_number(
    staff: dict[str, Person], container: Container, mail: FakeMail
) -> None:
    import_id = uuid.uuid4()
    mail.put(import_id, 41, [AttachmentFile("заявка.pdf", "application/pdf", PDF)])
    data: dict[str, Any] = {
        "import_id": str(import_id),
        "mail": {"id": 41},
        "author": {"kind": "employee", "ref": 5},
        "type_hint": "letter_in",
        "attachments": inventory(mail.letters[import_id][1]),
    }

    async def deliver() -> bool:
        async with container.session_factory() as session, session.begin():
            return await mail_import.register_from_mail(session, container.bus, container.storage, mail, data)

    results = await asyncio.gather(*(deliver() for _ in range(4)))
    assert results.count(True) == 1
    assert len(await _imports(container)) == 1
    assert len(await outbox(container, "import.registered")) == 1


async def test_attachment_that_cannot_be_accepted_is_skipped_not_the_letter(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container, mail: FakeMail
) -> None:
    import_id = uuid.uuid4()
    mail.put(
        import_id,
        41,
        [
            AttachmentFile("setup.exe", "application/octet-stream", b"MZ" + b"0" * 10),
            AttachmentFile("заявка.pdf", "application/pdf", PDF),
        ],
    )
    await _submit(client, container, import_id)
    (event,) = await outbox(container, "import.registered")
    assert [p["file"]["name"] for p in event["data"]["parts"]] == ["заявка.pdf"]
    assert event["data"]["parts"][0]["number"].endswith("/1"), "пропущенное не занимает номера"


async def test_author_without_the_import_capability_gets_nothing(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container, mail: FakeMail
) -> None:
    import_id = uuid.uuid4()
    mail.put(import_id, 41, [])
    await _submit(client, container, import_id, author=staff["nobody"].id)  # нет возможности «Импорт»
    await _submit(client, container, uuid.uuid4(), author=9999)  # нет такого сотрудника
    assert await _imports(container) == []
    assert await outbox(container, "import.registered") == []
    # номер не потрачен: следующий импорт получает первый
    other = uuid.uuid4()
    mail.put(other, 42, [])
    await _submit(client, container, other, mail_id=42)
    (row,) = await _imports(container)
    assert row.number.endswith("-0001")


async def test_letter_the_crm_does_not_give_is_skipped_and_crm_outage_is_retried(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container, mail: FakeMail
) -> None:
    await _submit(client, container, uuid.uuid4())  # CRM письма не знает (404)
    assert await _imports(container) == []

    import_id = uuid.uuid4()
    mail.put(import_id, 41, [])
    mail.down = True
    event_id = await _submit(client, container, import_id)  # шина не роняет приём: событие остаётся на повтор
    assert await _imports(container) == [], "сбой CRM — ничего не записано"
    async with container.session_factory() as session:
        status = await session.scalar(
            text("SELECT status FROM rt_bus_inbox WHERE event_id = :id"), {"id": uuid.UUID(event_id)}
        )
    assert status != "processed", "событие не подтверждено: повторится, когда CRM ответит"


async def test_attachment_whose_bytes_differ_from_the_announced_sha256_is_skipped(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container, mail: FakeMail
) -> None:
    """EDS сверяет полученные от CRM байты с описью события: подмена или расхождение — вложение не принимается."""
    import_id = uuid.uuid4()
    files = [AttachmentFile("заявка.pdf", "application/pdf", PDF), AttachmentFile("схема.png", "image/png", PNG)]
    mail.put(import_id, 41, files)
    announced = inventory(files)
    announced[0]["sha256"] = hashlib.sha256(b"other bytes").hexdigest()
    await _submit(client, container, import_id, announced=announced)

    (event,) = await outbox(container, "import.registered")
    assert [p["file"]["name"] for p in event["data"]["parts"]] == ["схема.png"]
    assert event["data"]["parts"][0]["file"]["sha256"] == announced[1]["sha256"]


async def test_attachment_missing_from_the_inventory_is_skipped(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container, mail: FakeMail
) -> None:
    import_id = uuid.uuid4()
    files = [AttachmentFile("заявка.pdf", "application/pdf", PDF), AttachmentFile("схема.png", "image/png", PNG)]
    mail.put(import_id, 41, files)
    await _submit(client, container, import_id, announced=inventory(files)[1:])
    (event,) = await outbox(container, "import.registered")
    assert [p["file"]["name"] for p in event["data"]["parts"]] == ["схема.png"]


async def test_same_attachment_is_stored_once_and_parts_refer_to_the_original(
    client: httpx.AsyncClient, staff: dict[str, Person], container: Container, mail: FakeMail
) -> None:
    """ADR-0034 §1–2: дубль по sha256 — часть ссылается на оригинал, второй записи файла и объекта нет."""
    first, second = uuid.uuid4(), uuid.uuid4()
    twin = [AttachmentFile("заявка.pdf", "application/pdf", PDF), AttachmentFile("копия.pdf", "application/pdf", PDF)]
    mail.put(first, 41, twin)  # дубль внутри одного письма
    mail.put(second, 42, [AttachmentFile("пересылка.pdf", "application/pdf", PDF)])  # то же в другом письме
    await _submit(client, container, first)
    await _submit(client, container, second, mail_id=42)

    async with container.session_factory() as session:
        parts = list((await session.scalars(select(ImportPart).order_by(ImportPart.position))).all())
        assert len(parts) == 3
        assert len({p.file_id for p in parts}) == 1, "все части — ссылки на один оригинал"
        versions = await session.scalar(
            text("SELECT count(*) FROM file_versions WHERE sha256 = :s"), {"s": hashlib.sha256(PDF).hexdigest()}
        )
        assert versions == 1, "второй копии файла нет"
    first_event, second_event = await outbox(container, "import.registered")
    ids = {p["file"]["eds_file_id"] for e in (first_event, second_event) for p in e["data"]["parts"]}
    assert len(ids) == 1
    assert [p["number"] for p in second_event["data"]["parts"]] == [f"{second_event['data']['number']}/1"]

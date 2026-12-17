"""DOC-REPLY-TO: письмо документа просит ответ у исполнителя и на адрес отправителя."""

from typing import Any

import pytest
from structlog.testing import capture_logs

from app.config import Settings
from app.container import Container
from app.integrations.smtp import SmtpCheck, SmtpConnection
from app.models.email import EmailLog
from app.services.mail_outgoing import clean_address, merge_reply_to
from tests.unit.services.test_mail import CIPHER, build

SENDER = "crm@example.com"  # публичный адрес отправителя карточки «Почта» в `FakeSettings`
MANAGER = "manager@company.example"


class Capture:
    def __init__(self) -> None:
        self.reply_to: list[Any] = []

    async def check(self, connection: SmtpConnection) -> SmtpCheck:
        return SmtpCheck("fake", True, 1)

    async def send(
        self, connection: SmtpConnection, to: str, subject: str, body: str, **extra: Any
    ) -> None:
        self.reply_to.append(extra.get("reply_to"))


async def _deliver(
    *,
    own: str | None,
    ref: str | None = "quote",
    receiving: Any = True,
    template: str = "quote_sent",
    source: str = "erp",
) -> Any:
    transport = Capture()
    service, db, _, _ = build(transport=transport)  # type: ignore[arg-type]

    async def configured() -> bool:
        if isinstance(receiving, Exception):
            raise receiving
        return bool(receiving)

    service._receiving = None if receiving is None else configured
    db.rows[1] = EmailLog(
        id=1,
        to_email="client@buyer.example",
        subject="КП",
        template=template,
        lang="ru",
        status="queued",
        attempts=0,
        source=source,
        ref_kind=ref,
        ref_id="5" if ref else None,
        reply_to=own,
        body_ciphertext=CIPHER.encrypt("текст"),
    )
    assert await service.deliver(1) is True
    return transport.reply_to[0]


async def test_document_mail_asks_the_executor_and_the_sender_address() -> None:
    assert await _deliver(own=MANAGER) == f"{MANAGER}, {SENDER}"


async def test_executor_without_mail_gives_only_the_sender_address() -> None:
    assert await _deliver(own=None) == SENDER


async def test_without_receiving_there_is_no_mailbox_and_only_the_executor() -> None:
    assert await _deliver(own=MANAGER, receiving=False) == MANAGER
    assert await _deliver(own=None, receiving=False) is None
    assert await _deliver(own=MANAGER, receiving=None) == MANAGER


async def test_unreadable_settings_are_logged_not_swallowed() -> None:
    with capture_logs() as logs:
        reply_to = await _deliver(own=MANAGER, receiving=RuntimeError("settings down"))
    assert reply_to == MANAGER
    assert any(log["event"] == "reply_mailbox_unavailable" for log in logs)


async def test_a_mail_that_is_not_a_document_keeps_its_own_reply_to() -> None:
    assert await _deliver(own=MANAGER, ref="invitation", template="invitation") == MANAGER
    assert await _deliver(own=None, ref="invitation", template="invitation") is None


async def test_reply_to_a_lead_asks_the_shared_mailbox_so_the_answer_joins_the_lead() -> None:
    """CONV-1: a manager's letter to a lead is not a document, but the same rule builds Reply-To."""
    reply = await _deliver(own=None, ref="lead", template="lead_reply", source="crm")
    assert reply == SENDER
    assert (
        await _deliver(own=None, ref="lead", template="lead_reply", source="crm", receiving=False)
        is None
    )


async def test_hostile_reply_to_from_the_bus_never_reaches_the_header() -> None:
    assert await _deliver(own="m@own.example\r\nBcc: spy@evil.example") == SENDER
    assert await _deliver(own="a@b.example, c@d.example") == SENDER


@pytest.mark.parametrize(
    ("own", "mailbox", "expected"),
    [
        (MANAGER, SENDER, f"{MANAGER}, {SENDER}"),
        (None, SENDER, SENDER),
        (MANAGER, None, MANAGER),
        (SENDER.upper(), SENDER, SENDER.upper()),  # тот же адрес в другом регистре — один раз
        ("user@corp.example\\shared@corp.example", None, None),  # логин вида домен\логин
        ("a@b@c", "a@b@c", None),
        ("ivan", "ivan", None),  # голый логин — не адрес
        ("m@own.example\r\nBcc: x@y.example", None, None),
        ("a@b.example, c@d.example", None, None),  # список адресов — не адрес
        ("Иван <ivan@own.example>", None, None),
        (None, None, None),
    ],
)
def test_merge_reply_to_is_strict(
    own: str | None, mailbox: str | None, expected: str | None
) -> None:
    assert merge_reply_to(own, mailbox) == expected


def test_clean_address_accepts_a_plain_address_only() -> None:
    assert (
        clean_address(" Ivan.Petrov+tag@Own-Company.example ")
        == "Ivan.Petrov+tag@Own-Company.example"
    )
    for bad in (
        "a@b",
        "@b.example",
        "a@.example",
        "a@b..example",
        "a b@c.example",
        "a;b@c.example",
    ):
        assert clean_address(bad) is None


def test_container_gives_the_mail_service_the_real_receiving_check() -> None:
    container = Container(Settings(_env_file=None, app_env="test"))
    receiving = container.mail_service._receiving
    assert receiving is not None
    assert receiving.__self__ is container.imap_connector  # type: ignore[attr-defined]
    assert receiving.__name__ == "configured"

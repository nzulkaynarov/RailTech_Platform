"""DOC-REPLY-TO: письмо документа контрагенту просит ответ у исполнителя и в общий ящик."""

from typing import Any

import pytest

from app.integrations.smtp import SmtpCheck, SmtpConnection
from app.models.email import EmailLog
from app.services.mail_outgoing import merge_reply_to
from tests.unit.services.test_mail import CIPHER, build

BOX = "inbox@company.example"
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
    *, own: str | None, source: str, ref: str | None, box: str | None, template: str = "quote_sent"
) -> Any:
    transport = Capture()
    service, db, _, _ = build(transport=transport)  # type: ignore[arg-type]

    async def mailbox() -> str | None:
        return box

    service._mailbox_address = mailbox
    row = EmailLog(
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
    db.rows[1] = row
    assert await service.deliver(1) is True
    return transport.reply_to[0]


async def test_document_mail_asks_the_executor_and_the_company_mailbox() -> None:
    assert await _deliver(own=MANAGER, source="erp", ref="quote", box=BOX) == f"{MANAGER}, {BOX}"


async def test_document_mail_of_an_executor_without_mail_asks_only_the_mailbox() -> None:
    assert await _deliver(own=None, source="erp", ref="quote", box=BOX) == BOX


async def test_a_mail_that_is_not_a_document_keeps_its_own_reply_to() -> None:
    assert (
        await _deliver(own=MANAGER, source="erp", ref="invitation", box=BOX, template="invitation")
        == MANAGER
    )
    assert (
        await _deliver(own=None, source="erp", ref="invitation", box=BOX, template="invitation")
        is None
    )


async def test_without_a_mailbox_document_mail_keeps_the_executor() -> None:
    assert await _deliver(own=MANAGER, source="erp", ref="quote", box=None) == MANAGER


@pytest.mark.parametrize(
    ("own", "box", "expected"),
    [
        (MANAGER, BOX, f"{MANAGER}, {BOX}"),
        (None, BOX, BOX),
        (MANAGER, None, MANAGER),
        (BOX.upper(), BOX, BOX.upper()),  # тот же адрес — один раз
        ("not-an-address", "login-without-domain", None),  # логин приёма не обязан быть адресом
        (None, None, None),
    ],
)
def test_merge_reply_to(own: str | None, box: str | None, expected: str | None) -> None:
    assert merge_reply_to(own, box) == expected

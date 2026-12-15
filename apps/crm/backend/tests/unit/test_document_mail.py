"""Отбор писем документов для пачки «Отправить»: каждый признак проверен отдельно (`ref_kind`,
шаблон, вложение), отключение любого краснит тест."""

import pytest

from app.models.email import EmailLog
from app.services.mail import is_document_mail


def _row(
    *,
    source: str = "erp",
    template: str = "payment_received",
    ref_kind: str | None = None,
    links: bytes | None = None,
) -> EmailLog:
    return EmailLog(
        to_email="client@example.test",
        subject="Тема",
        template=template,
        lang="ru",
        status="skipped_no_smtp",
        attempts=0,
        source=source,
        purpose=template,
        ref_kind=ref_kind,
        ref_id="1" if ref_kind else None,
        links_ciphertext=links,
    )


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        pytest.param(_row(template="plain_notice", ref_kind="quote"), True, id="only-ref-kind"),
        pytest.param(_row(template="quote_sent"), True, id="only-template"),
        pytest.param(_row(template="plain_notice", links=b"x"), True, id="only-attachment"),
        pytest.param(
            _row(template="portal_invitation", ref_kind="invitation"), False, id="invitation"
        ),
        pytest.param(_row(template="payment_received"), False, id="ordinary-notice"),
        pytest.param(
            _row(source="crm", template="plain_notice", ref_kind="quote"), False, id="not-erp"
        ),
    ],
)
def test_each_feature_alone_decides(row: EmailLog, expected: bool) -> None:
    assert is_document_mail(row) is expected

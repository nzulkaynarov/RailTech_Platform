"""Расчёт: слово состояния КП после отправки клиенту — то же, что в реестре и карточке КП EDS (LIST 80)."""

from types import SimpleNamespace

import pytest

from crm.constants import QuoteStatusCode
from crm.services.calculation import _quote_lifecycle


def _quote(code: str) -> SimpleNamespace:
    return SimpleNamespace(status_id=1, status=SimpleNamespace(code=code), director_decision="approve")


@pytest.mark.parametrize(
    ("code", "word"),
    [
        (QuoteStatusCode.READY_TO_SEND, None),
        (QuoteStatusCode.SENT, "sent"),
        (QuoteStatusCode.APPROVED, "accepted"),
        ("EXPIRED", "expired"),
        (QuoteStatusCode.CLOSED, "closed"),
        (QuoteStatusCode.PENDING_APPROVAL, None),
        (QuoteStatusCode.REJECTED, None),
        (QuoteStatusCode.DRAFT, None),
    ],
)
def test_quote_lifecycle_word(code, word):
    assert _quote_lifecycle(_quote(code)) == word


def test_no_quote_has_no_lifecycle():
    assert _quote_lifecycle(None) is None

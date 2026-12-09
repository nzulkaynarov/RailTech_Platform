"""Строка здоровья приёма почты (W18A-P2): итог опроса ящика словами."""

from datetime import UTC, datetime, timedelta

import pytest

from app.domain.external_mail_inbound import InboundFacts, mail_inbound

NOW = datetime(2026, 11, 2, 10, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("facts", "status", "cause"),
    [
        (InboundFacts(configured=False), "off", "not_configured"),
        (
            InboundFacts(True, NOW, None, "auth_failed", "LOGIN rejected"),
            "fail",
            "imap_auth_failed",
        ),
        (
            InboundFacts(True, NOW - timedelta(minutes=30), NOW - timedelta(minutes=30)),
            "warn",
            "queue_stuck",
        ),
        (InboundFacts(True, NOW, NOW, waiting=3), "ok", None),
    ],
)
def test_mail_inbound_row(facts: InboundFacts, status: str, cause: str | None) -> None:
    result = mail_inbound(facts, NOW)
    assert (result.status, result.cause) == (status, cause)
    if status == "fail":
        assert result.hint is not None
        assert "пароль приложения" in result.hint


def _unavailable(ok_ago: timedelta | None) -> InboundFacts:
    return InboundFacts(
        True, NOW, NOW - ok_ago if ok_ago is not None else None, "unavailable", "abort"
    )


def test_single_failed_poll_between_successes_is_not_a_warning() -> None:
    result = mail_inbound(_unavailable(timedelta(minutes=4)), NOW)
    assert (result.status, result.cause) == ("ok", None)


def test_unavailable_longer_than_threshold_warns_since_last_success() -> None:
    result = mail_inbound(_unavailable(timedelta(minutes=16)), NOW)
    assert (result.status, result.cause) == ("fail", "imap_unavailable")
    assert "02.11 09:44 UTC" in result.summary


def test_threshold_is_configurable() -> None:
    facts = InboundFacts(
        True, NOW, NOW - timedelta(minutes=20), "unavailable", warn_after=timedelta(minutes=30)
    )
    assert mail_inbound(facts, NOW).status == "ok"


def test_unavailable_without_any_success_warns() -> None:
    assert mail_inbound(_unavailable(None), NOW).status == "fail"


def test_auth_failure_is_shown_at_once_even_after_recent_success() -> None:
    facts = InboundFacts(True, NOW, NOW - timedelta(minutes=2), "auth_failed", "LOGIN rejected")
    assert mail_inbound(facts, NOW).status == "fail"


def test_failing_folder_is_not_hidden_by_healthy_folder() -> None:
    from app.models.inbound_mail import InboundMailbox
    from app.services.imap_connector import summary

    inbox = InboundMailbox(mailbox="INBOX", last_poll_at=NOW, last_ok_at=NOW)
    spam = InboundMailbox(
        mailbox="Spam",
        last_poll_at=NOW,
        last_ok_at=NOW - timedelta(hours=6),
        last_error_kind="unavailable",
        last_error="FETCH failed",
    )
    state = summary([inbox, spam])
    assert state is not None
    facts = InboundFacts(
        True, state.last_poll_at, state.last_ok_at, state.last_error_kind, state.last_error
    )
    assert mail_inbound(facts, NOW).status == "fail"
    # A recent failure of one folder stays within the window.
    spam.last_ok_at = NOW - timedelta(minutes=3)
    state = summary([inbox, spam])
    assert state is not None
    facts = InboundFacts(
        True, state.last_poll_at, state.last_ok_at, state.last_error_kind, state.last_error
    )
    assert mail_inbound(facts, NOW).status == "ok"

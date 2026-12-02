"""Строка «Журнал ИИ» (ADR-0035, ИИ-1): обработчик и ключи у шлюза, записи не отстают от вызовов."""

from datetime import UTC, datetime, timedelta

from app.domain.external_ai_journal import AiJournalFacts, ai_journal

NOW = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
CALL = NOW - timedelta(minutes=5)


def test_gateway_not_answering_is_unknown_not_a_failure() -> None:
    assert ai_journal(AiJournalFacts(gateway_known=False), NOW).status == "unknown"


def test_missing_handler_or_keys_is_a_failure_with_hosting_cause() -> None:
    no_handler = ai_journal(AiJournalFacts(handler=False, keys=True), NOW)
    no_keys = ai_journal(AiJournalFacts(handler=True, keys=False), NOW)
    for result in (no_handler, no_keys):
        assert (result.status, result.cause) == ("fail", "ai_journal_off")
        assert result.summary.startswith("Журнал ИИ не ведётся")
    assert "обработчика" in no_handler.summary
    assert "ключей" in no_keys.summary


def test_calls_without_journal_writes_is_a_failure() -> None:
    result = ai_journal(
        AiJournalFacts(handler=True, keys=True, last_call_at=CALL, written_since_call=False), NOW
    )
    assert result.status == "fail"
    assert result.cause == "ai_journal_stale"
    assert "02.12 09:55" in result.summary


def test_journal_is_alive_when_connected_and_writes_follow_calls() -> None:
    ok = ai_journal(
        AiJournalFacts(handler=True, keys=True, last_call_at=CALL, written_since_call=True), NOW
    )
    idle = ai_journal(AiJournalFacts(handler=True, keys=True), NOW)
    blind = ai_journal(
        AiJournalFacts(handler=True, keys=True, last_call_at=CALL, written_since_call=None), NOW
    )
    assert (ok.status, idle.status, blind.status) == ("ok", "ok", "ok")
    assert ok.summary == "Журнал ИИ ведётся"
    assert "не проверена" in blind.summary

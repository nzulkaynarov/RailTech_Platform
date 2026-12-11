"""«Дойдёт ли оповещение о сбое сервиса»: одна функция для отправки и для API; честное событие."""

from typing import Any

import pytest
import structlog
from structlog.testing import capture_logs

from app.domain.external_incidents import AlertText
from app.schemas.settings_alerts import ServiceAlertsSettings
from app.services.external_services.alerts import AlertSender, Reach, alert_reach


def reach(
    rules: ServiceAlertsSettings, tg: int = 0, channel: bool = False, mails: int = 0
) -> Reach:
    return alert_reach(rules, telegram_admins=tg, channel_set=channel, admin_emails=mails)


def rules(**kw: Any) -> ServiceAlertsSettings:
    base: dict[str, Any] = {
        "telegram_admins": False,
        "telegram_channel": "never",
        "email_admins": False,
        "extra_emails": [],
    }
    return ServiceAlertsSettings(**{**base, **kw})


def test_all_paths_off_is_no_paths_even_with_people_around() -> None:
    assert reach(rules(), tg=3, channel=True, mails=3) == Reach(False, "no_paths")


def test_paths_on_but_nobody_is_no_recipients() -> None:
    on = rules(telegram_admins=True, telegram_channel="fallback", email_admins=True)
    assert reach(on) == Reach(False, "no_recipients")


@pytest.mark.parametrize(
    ("kw", "args"),
    [
        ({"telegram_admins": True}, {"tg": 1}),
        ({"email_admins": True}, {"mails": 1}),
        ({"extra_emails": ["a@example.com"]}, {}),
        ({"telegram_channel": "fallback"}, {"channel": True}),
        ({"telegram_channel": "always"}, {"channel": True}),
    ],
)
def test_one_working_path_is_reachable(kw: dict[str, Any], args: dict[str, Any]) -> None:
    assert reach(rules(**kw), **args) == Reach(True)


def test_channel_never_does_not_count_even_with_a_channel() -> None:
    assert reach(rules(telegram_admins=True), tg=0, channel=True) == Reach(False, "no_recipients")


def test_path_on_without_its_own_recipient_does_not_count() -> None:
    # admins-by-Telegram on, but only the e-mail list is non-empty and e-mail path is off
    assert reach(rules(telegram_admins=True), tg=0, mails=5) == Reach(False, "no_recipients")


class _Sender(AlertSender):
    def __init__(self, telegram: bool, email: bool, unreachable: Reach) -> None:
        self._t, self._e, self._reach = telegram, email, unreachable

    async def _telegram(self, alert: AlertText, key: str) -> bool:
        return self._t

    async def _email(self, alert: AlertText, key: str) -> bool:
        return self._e

    async def reach(self) -> Reach:
        return self._reach


ALERT = AlertText("subject", ("line",))


@pytest.mark.parametrize(
    ("tg", "mail", "state", "outcome", "event"),
    [
        (True, False, Reach(True), "sent", "external_alert_sent"),
        (False, True, Reach(False, "no_paths"), "sent", "external_alert_sent"),
        (False, False, Reach(False, "no_paths"), "no_paths", "external_alert_undelivered"),
        (
            False,
            False,
            Reach(False, "no_recipients"),
            "no_recipients",
            "external_alert_undelivered",
        ),
        (False, False, Reach(True), "all_failed", "external_alert_undelivered"),
    ],
)
async def test_event_name_and_reason_tell_the_truth(
    tg: bool, mail: bool, state: Reach, outcome: str, event: str
) -> None:
    structlog.reset_defaults()
    with capture_logs() as logs:
        got = await _Sender(tg, mail, state).send(ALERT, "docling:server_down")
    assert got == outcome
    assert [e["event"] for e in logs] == [event]
    if event == "external_alert_undelivered":
        assert logs[0]["reason"] == outcome
        assert logs[0]["service"] == "docling:server_down"
        assert "external_alert_sent" not in [e["event"] for e in logs]

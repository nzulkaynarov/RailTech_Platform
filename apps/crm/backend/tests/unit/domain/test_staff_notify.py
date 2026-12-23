"""Личные уведомления сотрудникам (Q-010): кому писать, троттлинг, текст."""

from datetime import UTC, datetime, timedelta

import pytest

from app.domain.platform_roles import RoleGrant, handles_leads
from app.domain.staff_notify import (
    PREVIEW_CHARS,
    Staff,
    alert_recipients,
    lead_dm_due,
    lead_dm_target,
    lead_dm_text,
    refusal_reason,
    web_lead_dm_text,
)
from app.services import channel_texts as tx

NOW = datetime(2026, 10, 12, 9, 0, tzinfo=UTC)
WINDOW = timedelta(minutes=5)


def staff(
    uid: int = 1,
    roles: tuple[str, ...] = ("admin",),
    *,
    active: bool = True,
    tg: int | None = 100,
    system: bool = True,
    leads: bool = True,
) -> Staff:
    return Staff(uid, roles, active, tg, system, leads)


@pytest.mark.parametrize(
    ("people", "expected"),
    [
        ([staff()], [100]),
        ([staff(roles=("manager",))], []),
        ([staff(active=False)], []),
        ([staff(tg=None)], []),
        ([staff(system=False)], []),
        ([staff(1, tg=100), staff(2, ("admin", "manager"), tg=200)], [100, 200]),
        ([staff(1, tg=100), staff(2, tg=100)], [100]),
        ([], []),
    ],
    ids=[
        "admin",
        "manager-not-alerted",
        "inactive",
        "no-telegram",
        "unsubscribed",
        "two-admins",
        "dedupe",
        "nobody",
    ],
)
def test_alert_recipients(people: list[Staff], expected: list[int]) -> None:
    assert alert_recipients(people) == expected


@pytest.mark.parametrize(
    ("mode", "manager", "expected"),
    [
        ("human", staff(roles=("manager",), tg=7), 7),
        ("bot", staff(roles=("manager",), tg=7), None),
        ("paused", staff(roles=("manager",), tg=7), None),
        ("human", None, None),
        ("human", staff(roles=("manager",), tg=None), None),
        ("human", staff(roles=("manager",), tg=7, leads=False), None),
        ("human", staff(roles=("manager",), tg=7, active=False), None),
    ],
    ids=["owner", "bot-mode", "paused", "no-owner", "no-telegram", "unsubscribed", "inactive"],
)
def test_lead_dm_target(mode: str, manager: Staff | None, expected: int | None) -> None:
    assert lead_dm_target(mode, manager) == expected


@pytest.mark.parametrize(
    ("last", "expected"),
    [
        (None, True),
        (NOW - timedelta(minutes=1), False),
        (NOW - timedelta(minutes=4, seconds=59), False),
        (NOW - WINDOW, True),
        (NOW - timedelta(hours=1), True),
    ],
    ids=["first", "1-min-ago", "just-inside", "boundary", "long-ago"],
)
def test_lead_dm_due(last: datetime | None, expected: bool) -> None:
    assert lead_dm_due(last, NOW, WINDOW) is expected


def test_lead_dm_text_has_preview_and_link() -> None:
    url = "https://platform.example.com/crm/leads?lead=L-0042&panel=open&tab=card"
    text = lead_dm_text("Иван", "Когда  будет\nпоставка?", url, 42)
    assert text == (
        "💬 Новое сообщение от лида L-0042 Иван: «Когда будет поставка?» — "
        f'<a href="{url.replace("&", "&amp;")}">открыть</a>'
    )


def test_lead_dm_text_escapes_html() -> None:
    text = lead_dm_text("<b>", "a < b", "https://x", 1)
    assert "&lt;b&gt;" in text
    assert "a &lt; b" in text


def test_lead_dm_text_truncates_and_names_unnamed() -> None:
    text = lead_dm_text("", "a" * 500, "http://localhost", 5)
    assert "лида L-0005:" in text
    preview = text.split("«", 1)[1].split("»", 1)[0]
    assert len(preview) == PREVIEW_CHARS
    assert preview.endswith("…")


def test_lead_dm_text_attachment_only() -> None:
    assert "(вложение)" in lead_dm_text("Иван", "  ", "http://x", 1)


@pytest.mark.parametrize(
    ("message", "reason"),
    [
        ("Bad Request: chat not found", "not_started"),
        ("Forbidden: bot can't initiate conversation with a user", "not_started"),
        ("Forbidden: bot was blocked by the user", "blocked"),
        ("Forbidden: user is deactivated", "other"),
        ("Bad Request: something new", "other"),
    ],
)
def test_refusal_reason(message: str, reason: str) -> None:
    assert refusal_reason(message) == reason


def test_web_lead_text_escapes_the_form_input_and_links_to_the_card() -> None:
    text = web_lead_dm_text(
        "{who}|{need}|{minutes}|{link}|{number}",
        name="<b>Али</b>",
        company="ООО & Ко",
        need="Нужен <script>расчёт</script>",
        minutes=15,
        lead_url="https://platform.example.com/crm/leads?lead=L-0007&panel=open&tab=card",
        lead_id=7,
    )
    assert "<b>" not in text
    assert "<script>" not in text
    assert "&lt;b&gt;Али&lt;/b&gt; (ООО &amp; Ко)" in text
    assert (
        'href="https://platform.example.com/crm/leads?lead=L-0007&amp;panel=open&amp;tab=card"'
        in text
    )
    assert "|15|" in text


def test_web_lead_text_without_name_and_need() -> None:
    text = web_lead_dm_text(
        "{who}|{need}", name="", company=None, need=None, minutes=5, lead_url="https://c", lead_id=9
    )
    assert text == "L-0009|без описания"


def test_handles_leads_follows_the_role_matrices_not_the_base_role() -> None:
    admin = RoleGrant({"admin": "full", "company.settings": "full"})
    manager = RoleGrant({"crm.leads": "full", "crm.clients": "full"})
    director = RoleGrant({"crm.leads": "read", "admin": "read"})
    assert handles_leads([admin]) is False
    assert handles_leads([director]) is False
    assert handles_leads([manager]) is True
    assert (
        handles_leads([admin, manager]) is True
    )  # старшая базовая роль — admin, но лиды ему поручены


def test_leads_handled_is_the_definition_behind_the_profile_switch() -> None:
    from app.models.platform_roles import PlatformRole
    from app.services.user_platform import leads_handled

    def role(access: dict[str, str]) -> PlatformRole:
        return PlatformRole(name="r", access=access, restricted_fields=[])

    manager = role({"crm.leads": "full"})
    reader = role({"crm.leads": "read", "admin": "read"})
    assert leads_handled([manager], ["viewer"]) is True
    assert leads_handled([reader], ["manager"]) is False  # матрицы решают, а не базовая роль
    assert leads_handled(None, ["manager"]) is True  # старая запись без ролей Платформы
    assert leads_handled(None, ["viewer"]) is False


@pytest.mark.parametrize(
    "template",
    [tx.NEW_WEB_LEAD_DM, tx.REPEAT_WEB_LEAD_DM, tx.WEB_LEAD_OVERDUE_DM],
    ids=["new", "repeat", "overdue"],
)
def test_web_lead_signals_name_the_lead_by_its_number_not_the_id(template: str) -> None:
    text = web_lead_dm_text(
        template,
        name="Али",
        company=None,
        need="расчёт",
        minutes=15,
        lead_url="https://platform.example.com/x",
        lead_id=68,
    )
    assert "L-0068" in text
    assert "#68" not in text


def test_handover_signal_and_card_links_use_the_lead_number() -> None:
    assert "#" not in tx.HANDOVER_DM.format(number="L-0068", name="n", link="l")
    assert "L-0068" in tx.HANDOVER_DM.format(number="L-0068", name="n", link="l")
    assert tx.LEAD_TITLE.format(number="L-0068") == "Лид L-0068"
    assert tx.LEAD_LINK.format(url="u", number="L-0068") == '<a href="u">лид L-0068</a>'
    assert "{lead_id}" not in tx.LEAD_LINK + tx.LEAD_TITLE + tx.HANDOVER_DM

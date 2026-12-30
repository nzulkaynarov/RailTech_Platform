"""OUT-A2: реестр сообщений контрагенту из CRM и проверка его полноты."""

import re
from collections import Counter
from pathlib import Path

from app.domain.auto_messages import REGISTRY, SENDS

APP = Path(__file__).resolve().parents[2] / "app"

#: Любой вызов отправки наружу у любого получателя вызова (бот под любым именем, мессенджер лида,
#: почта). Ответы `message.answer` — не сюда.
CALL = re.compile(
    r"([A-Za-z_]\w*|[\)\]])\s*\.\s*("
    r"send_(?:message|document|photo|media_group|video_note|video|voice|audio|animation|sticker|"
    r"location|venue|contact|poll|dice|rendered|once)|copy_message|forward_message)\("
    r"|\b_?(messenger|notice_mail|mail_outgoing|mail)\.(send)\("
)

#: Сколько одинаковых вызовов в файле; не названные здесь — по одному.
COUNTS = {
    ("bot/handlers.py", "bot.send_message"): 2,
    ("services/clients.py", "messenger.send"): 2,
    ("services/lead_messenger.py", "sender.send_message"): 2,
    ("services/notifications.py", "bot.send_message"): 2,
    ("services/staff_notifier.py", "bot.send_message"): 3,
}

#: `"notice": …` в коде: литерал — код реестра, остальное — по этому списку (и по счёту).
NOTICE_VALUES: dict[tuple[str, str], str] = {
    ("services/client_notices.py", "WEB_CONFIRMATION"): "web_confirmation",
    ("services/phone_request.py", "MAIL_TEMPLATE"): "phone_request",
    ("services/conversation.py", "notice"): "reply: ответ бота в разговоре",
    ("services/conversation_support.py", "notice"): "reply: ответ бота в разговоре",
    ("services/assist.py", "result.notice"): "не сообщение: пометка помощника сотруднику",
    ("services/portal_invites.py", "notice.id"): "не сообщение: запись журнала действий",
}

LITERAL_ALIASES = {"escalation": "escalation_notice"}


def _sends() -> Counter[tuple[str, str]]:
    found: Counter[tuple[str, str]] = Counter()
    for path in APP.rglob("*.py"):
        rel = path.relative_to(APP).as_posix()
        if rel == "domain/auto_messages.py":
            continue
        for match in CALL.finditer(path.read_text(encoding="utf-8")):
            receiver, method = match.group(1) or match.group(3), match.group(2) or match.group(4)
            found[(rel, f"{receiver.lstrip('_')}.{method}")] += 1
    return found


def test_every_send_in_crm_is_in_the_registry() -> None:
    found = _sends()
    assert set(found) - set(SENDS) == set(), "новая отправка: сначала строка в domain/auto_messages"
    assert set(SENDS) - set(found) == set(), "запись SENDS без отправки в коде — уберите"
    assert {k: n for k, n in found.items() if n != COUNTS.get(k, 1)} == {}, (
        "ещё одна отправка в файле: опишите её в реестре и поправьте COUNTS"
    )


def test_counterparty_sends_point_at_registry_rows_and_every_row_is_used() -> None:
    used: set[str] = set()
    for where, target in SENDS.items():
        if target.startswith(("erp:", "reply:", "staff:", "transport:")):
            continue
        for code in target.split(","):
            assert code in REGISTRY, f"{where}: нет строки реестра {code}"
            used.add(code)
    # «ждёт ответа сотрудника» идёт через общий `messenger.send` фонового слоя
    assert set(REGISTRY) - used == {"waiting_for_manager"}


def test_every_notice_value_is_a_registry_row_or_declared() -> None:
    """Вид сообщения (`meta["notice"]`) — строка реестра; не литерал — только из списка выше."""
    value = re.compile(r"""["']notice["']\s*:\s*([^,}\n]+)""")
    declared: Counter[tuple[str, str]] = Counter()
    for path in APP.rglob("*.py"):
        rel = path.relative_to(APP).as_posix()
        for match in value.finditer(path.read_text(encoding="utf-8")):
            expr = match.group(1).strip()
            if expr[0] in "\"'":
                kind = expr.strip("\"'")
                assert LITERAL_ALIASES.get(kind, kind) in REGISTRY, f"{rel}: нет строки {kind}"
            else:
                declared[(rel, expr)] += 1
    assert declared == Counter(dict.fromkeys(NOTICE_VALUES, 1)), "новый нелитеральный notice"


def test_every_row_says_how_the_employee_learns_about_it() -> None:
    for row in REGISTRY.values():
        assert all((row.trigger, row.channel, row.warned, row.journal)), row.code

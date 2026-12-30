"""OUT-A2: реестр сообщений контрагенту из CRM и проверка его полноты."""

import re
from pathlib import Path

from app.domain.auto_messages import REGISTRY, SENDS

APP = Path(__file__).resolve().parents[2] / "app"

#: Любой вызов отправки наружу: бот, мессенджер лида, почта. Ответы `message.answer` — не сюда.
CALL = re.compile(
    r"(?<!def )(?:\b|_)(bot\.send_message|bot\.send_document|bot\.send_photo|bot\.copy_message|"
    r"sender\.send_message|client\.send_message|messenger\.send_once|messenger\.send|"
    r"notice_mail\.send|mail_outgoing\.send|mail\.send_rendered|mail\.send)\("
)


def _sends() -> set[tuple[str, str]]:
    return {
        (path.relative_to(APP).as_posix(), match.group(1))
        for path in APP.rglob("*.py")
        for match in CALL.finditer(path.read_text(encoding="utf-8"))
    }


def test_every_send_in_crm_is_in_the_registry() -> None:
    found = _sends()
    assert found - set(SENDS) == set(), "новая отправка: сначала строка в domain/auto_messages.py"
    assert set(SENDS) - found == set(), "запись SENDS без отправки в коде — уберите"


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


def test_every_notice_sent_to_the_lead_chat_is_a_registry_row() -> None:
    """`messenger.send(..., {"notice": ...})`: вид сообщения — строка реестра, не только файл."""
    literal = re.compile(r'\{"notice": "([a-z_]+)"\}')
    kinds = {
        match.group(1)
        for path in APP.rglob("*.py")
        for match in literal.finditer(path.read_text(encoding="utf-8"))
    }
    aliases = {"escalation": "escalation_notice"}
    assert {aliases.get(kind, kind) for kind in kinds} <= set(REGISTRY)


def test_every_row_says_how_the_employee_learns_about_it() -> None:
    for row in REGISTRY.values():
        assert all((row.trigger, row.channel, row.warned, row.journal)), row.code

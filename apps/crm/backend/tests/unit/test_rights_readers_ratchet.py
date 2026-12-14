"""Храповик: права человека читают только по личной строке (ADR-0033 п. 2).

Связь «человек — набор» (`set_links_of_user`, `set_links_by_user`, `set_link_ids_of_user`) нужна
только тем, кто пишет саму связь или показывает «какие наборы назначены»; прочие читатели прав
берут `roles_of_user` / `roles_by_user`. Новый вызов вне списка — красный тест."""

import re
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
LINK_READERS = re.compile(r"\b(set_links_of_user|set_links_by_user|set_link_ids_of_user)\b")
ALLOWED = {
    # владелец функций
    "repositories/platform_roles.py",
    # материализация, превью правки набора, держатели набора
    "services/platform_roles.py",
    # назначение наборов в карточке и «какие наборы назначены» (показ)
    "services/users.py",
    "services/user_positions.py",
    # коды наборов в событии и снимке (показ, не права)
    "bus/snapshots.py",
    "services/user_access.py",
    "services/user_platform.py",
    # сверка строк с наборами
    "cli/verify_personal_rows.py",
}


def test_set_links_are_read_only_where_the_link_itself_is_needed() -> None:
    offenders = sorted(
        str(path.relative_to(APP))
        for path in APP.rglob("*.py")
        if str(path.relative_to(APP)) not in ALLOWED and LINK_READERS.search(path.read_text())
    )
    assert offenders == []

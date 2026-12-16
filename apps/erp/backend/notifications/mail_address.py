"""Один адрес электронной почты — строгая проверка для заголовка письма (`Reply-To`).

Адрес из карточки сотрудника или настроек попадает в заголовок письма клиенту, поэтому здесь жёстче формы: ровно одна `@`,
без пробелов и управляющих знаков (CR/LF — подмена заголовков), без запятой, точки с запятой, скобок, кавычек, угловых
скобок и обратной косой черты (список адресов и «Имя <адрес>» — не адрес). Та же проверка есть в почтовом сервисе CRM
(`mail_outgoing.clean_address`): письмо с плохим адресом уходит без него, а не с искажённым заголовком."""

from __future__ import annotations

import re

_ADDRESS = re.compile(r"[^\s@<>,;:\"'()\[\]\\]+@[^\s@<>,;:\"'()\[\]\\]+\.[^\s@<>,;:\"'()\[\]\\]+")


def clean_address(value) -> str | None:
    """Адрес без краевых пробелов или `None`, если это не один обычный адрес."""
    text = str(value or "").strip()
    if len(text) > 255 or text.count("@") != 1 or not _ADDRESS.fullmatch(text):
        return None
    domain = text.rpartition("@")[2]
    if domain.startswith(".") or domain.endswith(".") or ".." in domain:
        return None
    return text

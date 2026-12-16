"""Строгая проверка адреса для заголовка `Reply-To` (DOC-REPLY-TO)."""

import pytest

from notifications.mail_address import clean_address


@pytest.mark.parametrize("value", ["m@own.example", " Ivan.Petrov+tag@Own-Company.example "])
def test_a_plain_address_passes(value):
    assert clean_address(value) == value.strip()


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "ivan",
        "a@b",
        "a@b@c",
        "@own.example",
        "a@.example",
        "a@own..example",
        "user@corp.example\\shared@corp.example",
        "m@own.example\r\nBcc: spy@evil.example",
        "a@own.example, b@own.example",
        "a@own.example;b@own.example",
        "Иван <ivan@own.example>",
        '"ivan"@own.example',
        "a b@own.example",
        "a@" + "b" * 260 + ".example",
    ],
)
def test_anything_else_is_not_an_address(value):
    assert clean_address(value) is None

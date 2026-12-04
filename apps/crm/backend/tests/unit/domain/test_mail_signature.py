"""MAIL-SIG-1: signature and footer of a letter - two kinds, three languages, data only."""

import pytest

from app.domain.mail_signature import Blank, Staff, attach, footer, sign_off, signature

STAFF = Staff(
    name="Иван Петров", position="Менеджер", phone="+998 90 111-22-33", email="ip@co.test"
)
BLANK = Blank(
    name="ООО «Ромашка»",
    inn="305123456",
    legal_address="г. Ташкент, ул. Мирабад, 1",
    footer_text="Письмо конфиденциально.",
    phone="+998 71 200-00-00",
    email="info@co.test",
    website="https://co.test/",
    country="Узбекистан",
)
CABINET = "https://cabinet.co.test"


def test_full_signature_has_every_line_of_the_standard() -> None:
    block = signature("full", "ru", STAFF, BLANK, CABINET)
    assert block.text.splitlines() == [
        "-- ",
        "Иван Петров",
        "Менеджер · ООО «Ромашка»",
        "Т: +998 90 111-22-33 · E: ip@co.test",
        "W: co.test · Узбекистан",
        "Кабинет клиента: https://cabinet.co.test",
    ]
    assert 'href="https://co.test/"' in block.html
    assert "font-size:14px;font-weight:bold" in block.html


def test_short_signature_is_name_position_phone_only() -> None:
    block = signature("short", "ru", STAFF, BLANK, CABINET)
    assert block.text.splitlines() == ["-- ", "Иван Петров", "Менеджер", "Т: +998 90 111-22-33"]
    assert "ip@co.test" not in block.html
    assert "co.test" not in block.text


def test_staff_without_a_phone_signs_with_the_company_phone() -> None:
    block = signature("short", "ru", Staff(name="Иван", position="Менеджер"), BLANK)
    assert block.text.splitlines()[-1] == "Т: +998 71 200-00-00"


def test_full_footer_is_text_requisites_and_links() -> None:
    block = footer("full", "ru", BLANK, CABINET)
    assert block.text.splitlines() == [
        "Письмо конфиденциально.",
        "ООО «Ромашка» · ИНН 305123456 · г. Ташкент, ул. Мирабад, 1",
        "co.test · Кабинет клиента: https://cabinet.co.test",
    ]


def test_short_footer_is_one_line() -> None:
    block = footer("short", "ru", BLANK, CABINET)
    assert block.text == "ООО «Ромашка» · co.test · Кабинет клиента: https://cabinet.co.test"


@pytest.mark.parametrize(
    ("lang", "cabinet", "tin"),
    [("uz", "Mijoz kabineti", "STIR"), ("en", "Client portal", "TIN")],
)
def test_labels_follow_the_language_of_the_recipient(lang: str, cabinet: str, tin: str) -> None:
    assert cabinet in signature("full", lang, STAFF, BLANK, CABINET).text
    assert f"{tin} 305123456" in footer("full", lang, BLANK, CABINET).text


def test_everything_is_escaped_and_a_bad_link_is_not_a_link() -> None:
    evil = Blank(name="<b>X</b>", website="javascript:alert(1)")
    block = sign_off("full", "ru", Staff(name="<i>A</i>"), evil, "")
    assert "<b>X</b>" not in block.html
    assert "<i>A</i>" not in block.html
    assert "&lt;b&gt;X&lt;/b&gt;" in block.html
    assert 'href="javascript' not in block.html


def test_nothing_known_means_no_block_and_the_body_is_untouched() -> None:
    block = sign_off("full", "ru", Staff(), Blank())
    assert not block
    assert attach("Текст", "<p>Текст</p>", block) == ("Текст", "<p>Текст</p>")


def test_a_plain_letter_stays_plain_and_html_gets_the_html_block() -> None:
    block = sign_off("short", "ru", STAFF, BLANK)
    text, html = attach("Текст", None, block)
    assert html is None
    assert text.startswith("Текст\n\n-- \nИван Петров")
    text, html = attach("Текст", "<p>Текст</p>", block)
    assert html is not None
    assert html.startswith("<p>Текст</p><div")

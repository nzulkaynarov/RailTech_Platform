"""MAIL-SIG-1: signature and footer of a letter - two kinds, three languages, data only."""

from dataclasses import replace
from pathlib import Path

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
        "T: +998 90 111-22-33 · E: ip@co.test",
        "W: co.test · Узбекистан",
        "Кабинет клиента: https://cabinet.co.test",
    ]
    assert 'href="https://co.test/"' in block.html
    assert "font-size:14px;font-weight:bold" in block.html


def test_short_signature_is_name_position_phone_only() -> None:
    block = signature("short", "ru", STAFF, BLANK, CABINET)
    assert block.text.splitlines() == ["-- ", "Иван Петров", "Менеджер · T: +998 90 111-22-33"]
    assert "ip@co.test" not in block.html
    assert "co.test" not in block.text
    assert "Менеджер&nbsp;&middot;&nbsp;" in block.html


@pytest.mark.parametrize("lang", ["ru", "uz", "en"])
def test_phone_label_is_latin_t_in_every_language(lang: str) -> None:
    text = signature("short", lang, STAFF, BLANK, CABINET).text
    assert "Менеджер · T: +998" in text
    assert "\u0422" not in text


def test_staff_without_a_phone_signs_with_the_company_phone() -> None:
    block = signature("short", "ru", Staff(name="Иван", position="Менеджер"), BLANK)
    assert block.text.splitlines()[-1] == "Менеджер · T: +998 71 200-00-00"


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
    html = attach("t", "<p>t</p>", block, evil)[1] or ""
    assert "<b>X</b>" not in html
    assert "<i>A</i>" not in html
    assert "&lt;b&gt;X&lt;/b&gt;" in html
    assert 'href="javascript' not in html


def test_nothing_known_means_no_block_and_the_body_is_untouched() -> None:
    block = sign_off("full", "ru", Staff(), Blank())
    assert not block
    assert attach("Текст", "<p>Текст</p>", block) == ("Текст", "<p>Текст</p>")


def test_a_plain_letter_stays_plain_and_html_goes_out_in_the_shell() -> None:
    block = sign_off("short", "ru", STAFF, BLANK)
    text, html = attach("Текст", None, block)
    assert html is None
    assert text.startswith("Текст\n\n-- \nИван Петров")
    text, html = attach("Текст", "<p>Текст</p>", block, BLANK)
    assert html is not None
    assert "<p>Текст</p>" in html


# --- section 8: the shell of the letter, golden HTML --------------------------------------------

GOLDEN = Path(__file__).parent.parent.parent / "golden"
BODY = "<p>Добрый день! Высылаем расчёт.</p>"
LOGO_BLANK = replace(BLANK, logo_version="ab12cd34ef")


def _letter(kind: str, blank: Blank, reference: str) -> str:
    block = sign_off(kind, "ru", STAFF, blank, CABINET)  # type: ignore[arg-type]
    html = attach("Текст", BODY, block, blank, CABINET, reference)[1]
    assert html is not None
    return html


@pytest.mark.parametrize(
    ("name", "kind", "reference"),
    [("mail_new_letter", "full", "L-0042"), ("mail_reply", "short", "")],
)
def test_the_letter_html_matches_the_golden_snippet(name: str, kind: str, reference: str) -> None:
    html = _letter(kind, LOGO_BLANK, reference)
    golden = (GOLDEN / f"{name}.html").read_text(encoding="utf-8").rstrip("\n")
    assert html == golden


@pytest.mark.parametrize("kind", ["full", "short"])
def test_the_shell_follows_section_8(kind: str) -> None:
    html = _letter(kind, LOGO_BLANK, "L-0042")
    assert html.count('width="600"') == 1  # one 600 px table
    assert "background:#F8FAFC" in html  # backing
    assert "border:1px solid #E2E8F0;border-radius:8px" in html  # card
    assert "padding:24px 32px 0 32px" in html  # 32 px inset
    assert "box-shadow" not in html  # no shadow
    assert "border-top:4px" not in html  # no colour bar
    assert 'height="28"' in html
    assert "/api/portal/v1/operator/logo?size=row&amp;v=ab12cd34ef" in html
    assert "Consolas,monospace" in html  # number: mono, right
    assert "L-0042" in html
    assert (
        html.index("<img") < html.index(BODY) < html.index("Иван Петров")
    )  # header, body, signature


def test_without_a_logo_the_header_is_the_company_name() -> None:
    html = _letter("full", BLANK, "")
    assert "<img" not in html
    assert ">ООО «Ромашка»</span>" in html


def test_the_logo_needs_a_cabinet_address_and_a_clean_version() -> None:
    block = sign_off("full", "ru", STAFF, LOGO_BLANK, "")
    html = attach("t", "<p>t</p>", block, LOGO_BLANK, "", "")[1] or ""
    assert "<img" not in html  # no address to load it from: the name instead
    odd = Blank(name="X", logo_version='a"><script>')
    html = (
        attach("t", "<p>t</p>", sign_off("full", "ru", STAFF, odd, CABINET), odd, CABINET)[1] or ""
    )
    assert "<script>" not in html

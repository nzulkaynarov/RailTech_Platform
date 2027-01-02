"""MAIL-SIG-1, SIG-1: signature (two sets) and footer (two kinds) of a letter, three languages."""

import re
from dataclasses import replace
from pathlib import Path

import pytest

from app.domain.mail_signature import (
    SIGNATURE_MARK_HTML,
    SIGNATURE_MARK_TEXT,
    Blank,
    Signed,
    Staff,
    attach,
    footer,
    place_signature,
    sign_off,
    signature,
)
from app.domain.signature_sets import Row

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


def test_direct_signature_has_the_person_phone_and_mail_and_the_cabinet() -> None:
    block = signature("direct", "ru", STAFF, BLANK, CABINET)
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


def test_company_signature_has_the_company_phone_and_mailbox_and_no_person_mail() -> None:
    block = signature("company", "ru", STAFF, BLANK, CABINET)
    assert block.text.splitlines() == [
        "-- ",
        "Иван Петров",
        "Менеджер · ООО «Ромашка»",
        "T: +998 71 200-00-00 · E: info@co.test",
        "W: co.test · Узбекистан",
    ]
    assert "ip@co.test" not in block.text + block.html
    assert "+998 90 111-22-33" not in block.text + block.html
    assert "cabinet.co.test" not in block.text + block.html


def test_a_row_that_is_off_is_not_printed() -> None:
    rows: list[Row] = ["name", "company", "staff_phone", "site"]
    block = signature("direct", "ru", STAFF, BLANK, CABINET, rows)
    assert block.text.splitlines() == [
        "-- ",
        "Иван Петров",
        "ООО «Ромашка»",
        "T: +998 90 111-22-33",
        "W: co.test",
    ]
    assert "Менеджер" not in block.html
    assert "ip@co.test" not in block.html


def test_all_rows_off_means_no_signature() -> None:
    assert not signature("direct", "ru", STAFF, BLANK, CABINET, [])


@pytest.mark.parametrize("lang", ["ru", "uz", "en"])
@pytest.mark.parametrize("sig_set", ["company", "direct"])
def test_phone_label_is_latin_t_in_every_language(lang: str, sig_set: str) -> None:
    text = signature(sig_set, lang, STAFF, BLANK, CABINET).text  # type: ignore[arg-type]
    assert "T: +998" in text
    assert "\u0422" not in text


def test_staff_without_a_phone_signs_with_the_company_phone() -> None:
    block = signature("direct", "ru", Staff(name="Иван", position="Менеджер"), BLANK)
    assert "T: +998 71 200-00-00" in block.text


def test_the_same_number_is_printed_once() -> None:
    both: list[Row] = ["staff_phone", "company_phone"]
    block = signature("direct", "ru", Staff(name="Иван"), BLANK, rows=both)
    assert block.text.count("+998 71 200-00-00") == 1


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
    assert cabinet in signature("direct", lang, STAFF, BLANK, CABINET).text
    assert f"{tin} 305123456" in footer("full", lang, BLANK, CABINET).text


def test_everything_is_escaped_and_a_bad_link_is_not_a_link() -> None:
    evil = Blank(name="<b>X</b>", website="javascript:alert(1)")
    block = sign_off("direct", "full", "ru", Staff(name="<i>A</i>"), evil, "")
    html = attach("t", "<p>t</p>", block, evil)[1] or ""
    assert "<b>X</b>" not in html
    assert "<i>A</i>" not in html
    assert "&lt;b&gt;X&lt;/b&gt;" in html
    assert 'href="javascript' not in html


def test_nothing_known_means_no_block_and_the_body_is_untouched() -> None:
    block = sign_off("direct", "full", "ru", Staff(), Blank())
    assert not block
    assert attach("Текст", "<p>Текст</p>", block) == ("Текст", "<p>Текст</p>")


def test_a_plain_letter_stays_plain_and_html_goes_out_in_the_shell() -> None:
    block = sign_off("direct", "short", "ru", STAFF, BLANK)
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


def _letter(kind: str, blank: Blank, reference: str, sig_set: str = "direct") -> str:
    block = sign_off(sig_set, kind, "ru", STAFF, blank, CABINET)  # type: ignore[arg-type]
    html = attach("Текст", BODY, block, blank, CABINET, reference)[1]
    assert html is not None
    return html


@pytest.mark.parametrize(
    ("name", "sig_set", "kind", "reference"),
    [
        # a letter with a document: a direct contact, the full footer, the number of the document
        ("mail_new_letter", "direct", "full", "КП-0042"),
        # a reply to a lead inside a thread: the face of the company, one footer line, no number
        ("mail_reply", "company", "short", ""),
    ],
)
def test_the_letter_html_matches_the_golden_snippet(
    name: str, sig_set: str, kind: str, reference: str
) -> None:
    html = _letter(kind, LOGO_BLANK, reference, sig_set)
    golden = (GOLDEN / f"{name}.html").read_text(encoding="utf-8").rstrip("\n")
    assert html == golden


@pytest.mark.parametrize("kind", ["full", "short"])
def test_the_shell_follows_section_8(kind: str) -> None:
    html = _letter(kind, LOGO_BLANK, "L-0042")
    seen_by_all = re.sub(r"<!--\[if mso\]>.*?<!\[endif\]-->", "", html)
    assert seen_by_all.count('width="600"') == 1  # one 600 px table; Outlook's wrapper aside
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
    block = sign_off("direct", "full", "ru", STAFF, LOGO_BLANK, "")
    html = attach("t", "<p>t</p>", block, LOGO_BLANK, "", "")[1] or ""
    assert "<img" not in html  # no address to load it from: the name instead
    odd = Blank(name="X", logo_version='a"><script>')
    html = (
        attach(
            "t", "<p>t</p>", sign_off("direct", "full", "ru", STAFF, odd, CABINET), odd, CABINET
        )[1]
        or ""
    )
    assert "<script>" not in html


def _wrapped(text: str, html: str) -> tuple[str, str]:
    """What ERP renders: the fallback signature (the company without a name) between the marks."""
    open_text, close_text = SIGNATURE_MARK_TEXT
    open_html, close_html = SIGNATURE_MARK_HTML
    return f"{open_text}{text}{close_text}", f"{open_html}{html}{close_html}"


def test_the_whole_area_between_the_marks_is_replaced_by_the_signature() -> None:
    sig = signature("direct", "ru", STAFF, BLANK, CABINET)
    fallback_text, fallback_html = _wrapped("Ромашка", "<p>Ромашка</p>")
    text, html = place_signature(
        f"Текст\n\n{fallback_text}\nКонец", f"<p>x</p>{fallback_html}", sig
    )
    assert "Иван Петров" in text
    assert text.endswith("\nКонец")
    assert html is not None
    assert "Иван Петров" in html
    assert "<p>Ромашка</p>" not in html
    for mark in (*SIGNATURE_MARK_TEXT, *SIGNATURE_MARK_HTML):
        assert mark not in text + html


def test_the_visible_spelling_of_the_marks_is_replaced_too() -> None:
    sig = signature("direct", "ru", STAFF, BLANK, CABINET)
    text, _ = place_signature("a\n[[rt-signature]]FALLBACK[[/rt-signature]]\nb", None, sig)
    assert "[[" not in text
    assert "FALLBACK" not in text


def test_marks_without_a_signature_leave_the_fallback_and_no_marks() -> None:
    """(c) ERP's marks but no signature request: the fallback stays, the marks are gone."""
    fallback_text, fallback_html = _wrapped("Ромашка", "<p>Ромашка</p>")
    text, html = place_signature(
        f"Текст\n{fallback_text}", f"<p>x</p>{fallback_html}", Signed("", "")
    )
    assert text == "Текст\nРомашка"
    assert html == "<p>x</p><p>Ромашка</p>"

"""Б1–Б3 стандарта документов и типографика бланка (§4, §4а): адресат под «Кому», QR в подвале каждой страницы,
подпись одним рядом, кавычки, неразрывные пробелы, телефон одним видом. Проверка — по HTML листа."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import pytest

from rt_docs import format_phone
from rt_docs.contracts import load_catalog
from rt_docs.css import page_setup
from rt_docs.html import HtmlOptions, build_html
from rt_docs.model import DocumentMeta, Layout, Tuning
from rt_docs.resolve import resolve
from rt_docs.typography import NBSP, address, quotes, tidy
from tests import samples

URL = "https://cabinet.test.uz/v/AB12CD34"
META = replace(
    samples.GRID_META,
    verification_code="AB12CD34",
    verification_url=URL,
    closing="С уважением,",
)


def sheet(
    meta: DocumentMeta = META,
    *,
    draft: bool = False,
    parties: list[dict[str, Any]] | None = None,
    lang: str = "ru",
    sign_place: bool = False,
) -> str:
    party = parties if parties is not None else [{"position": "Директор", "name": "А. Подписантов"}]
    body = samples.body([samples.para("Текст"), samples.signature(*party, sign_place=sign_place)], lang=lang)
    resolved = resolve(body, values={}, blocks={}, catalog=load_catalog())
    return build_html(
        resolved.content,
        lang=lang,  # type: ignore[arg-type]
        letterhead=samples.GRID_LETTERHEAD,
        meta=meta,
        setup=page_setup(Layout.COMMERCIAL, __import__("rt_docs").Orientation.PORTRAIT, None, Tuning()),
        options=HtmlOptions(page_numbers=True, highlight_missing=False, draft=draft),
    )


def test_b3_qr_and_check_line_are_in_the_footer_not_the_body() -> None:
    html = sheet().split("</style>", 1)[1]
    foot = html[html.index('class="rt-idfoot"') :]
    body = html[html.index('<main class="rt-body">') : html.index("</main>")]
    assert 'class="rt-foot-qr"' in html and "<svg" in html[html.index('class="rt-foot-qr"') :]
    assert "Проверка: " in html and "cabinet.test.uz/v/AB12CD34" in html
    assert "<svg" not in body and "rt-verify-block" not in html and "rt-sign-qrbox" not in html
    assert foot.index("rt-fcols") < foot.index("rt-foot-verify"), "строка проверки — под колонками подвала"


def test_b3_footer_check_line_gets_the_code_when_the_address_lacks_it() -> None:
    html = sheet(replace(META, verification_url="https://cabinet.test.uz/check"))
    assert "cabinet.test.uz/check / AB12CD34" in html


def test_b3_draft_has_no_qr_and_no_check_line() -> None:
    html = sheet(draft=True)
    assert "rt-foot-qr" not in html.replace("td.rt-foot-qr", "") and 'class="rt-foot-verify"' not in html


def _row(html: str) -> str:
    return html[html.index('<div class="rt-sign-wrap">') : html.index("</main>")]


def test_b3_default_is_no_sign_place_closing_position_name_tight() -> None:
    row = _row(sheet())
    assert row.index("С уважением,") < row.index("Директор") < row.index("А. Подписантов")
    assert '<div class="rt-strong">А. Подписантов</div>' in row, "имя полужирным"
    assert "rt-sign-row" not in row and "rt-sign-mark" not in row and "rt-stamp-mark" not in row
    assert "М. П." not in row and "<td" not in row, "ни пустой середины, ни «М. П.»"
    assert "ООО" not in row, "название компании в подписи не печатается"


def test_b3_attribute_absent_means_no_sign_place_even_with_stamp_set() -> None:
    node = {
        "type": "signature",
        "attrs": {"parties": [{"position": "Директор", "name": "А. Подписантов"}], "stamp": True},
    }
    body = samples.body([samples.para("Текст"), node])
    resolved = resolve(body, values={}, blocks={}, catalog=load_catalog())
    html = build_html(
        resolved.content,
        lang="ru",
        letterhead=samples.GRID_LETTERHEAD,
        meta=META,
        setup=page_setup(Layout.COMMERCIAL, __import__("rt_docs").Orientation.PORTRAIT, None, Tuning()),
        options=HtmlOptions(page_numbers=True, highlight_missing=False, draft=False),
    )
    row = _row(html)
    assert "rt-sign-compact" in row and "rt-stamp-mark" not in row and "М. П." not in row


def test_b3_sign_place_true_gives_the_former_row_position_place_name() -> None:
    row = _row(sheet(sign_place=True))
    assert row.index("С уважением,") < row.index("Директор") < row.index("М. П.") < row.index("А. Подписантов")
    assert row.count("<tr>") == 1, "один ряд"
    assert 'class="rt-sign-mark"' in row and "ООО" not in row


def test_b3_signed_state_is_a_thin_frame_with_moment_and_no_seal_mark() -> None:
    html = sheet(replace(META, signed_text="14.12.2026 15:49"))
    assert '<div class="rt-sign-stamp">' in html and "Подписано электронно" in html and "14.12.2026 15:49" in html
    assert "М. П." not in html[html.index('<div class="rt-sign-wrap">') :]
    assert "<img" not in html[html.index('<div class="rt-sign-wrap">') :], "картинки подписи нет"


def test_b3_without_signer_default_keeps_only_the_closing() -> None:
    row = _row(sheet(parties=[{}]))
    assert "С уважением," in row and "<td" not in row and "rt-strong" not in row


def test_b3_without_signer_with_sign_place_the_place_remains() -> None:
    row = _row(sheet(parties=[{}], sign_place=True))
    assert "С уважением," in row and '<td class="rt-sign-who"></td>' in row and '<td class="rt-sign-name"></td>' in row


def test_b3_name_alone_prints_without_a_position() -> None:
    row = _row(sheet(parties=[{"name": "А. Подписантов"}]))
    assert "А. Подписантов" in row and "Директор" not in row
    place = _row(sheet(parties=[{"name": "А. Подписантов"}], sign_place=True))
    assert '<td class="rt-sign-who"></td>' in place and "А. Подписантов" in place


def test_b3_no_closing_means_no_closing_line() -> None:
    assert "rt-regards" not in sheet(replace(META, closing=None)).split("</style>")[1]


def test_b1_no_contact_pair_and_the_person_sits_under_to() -> None:
    html = sheet()
    window = html[html.index('class="rt-id-window"') : html.index('class="rt-id-right"')]
    assert window.index("rt-id-to") < window.index("Р. Ахмедов") and "Контактное лицо" not in html
    assert "Почта" not in window


@pytest.mark.parametrize(("lang", "label"), [("ru", "Кому"), ("uz", "Kimga"), ("en", "To")])
def test_b1_to_label_in_the_document_language(lang: str, label: str) -> None:
    assert f'<div class="rt-id-to">{label}</div>' in sheet(lang=lang)


def test_quotes_become_guillemets_in_ru_and_uz_only() -> None:
    assert quotes('ООО "Ромашка" и "Вася"', "ru") == "ООО «Ромашка» и «Вася»"
    assert quotes('"А "Б" В"', "uz") == "«А „Б“ В»"
    assert quotes('the "Name"', "en") == 'the "Name"'


def test_nbsp_after_abbreviations_numbers_and_units_and_dash() -> None:
    assert tidy("г. Ташкент, д. 46", "ru") == f"г.{NBSP}Ташкент, д.{NBSP}46"
    assert tidy("Счёт № 12", "ru") == f"Счёт №{NBSP}12"
    assert tidy("100 % предоплата, 5 мес.", "ru") == f"100{NBSP}% предоплата, 5{NBSP}мес."
    assert tidy("a - b", "ru") == f"a{NBSP}— b"


def test_address_does_not_break_inside_an_element() -> None:
    text = address("г. Ташкент, ул. Образцовая, 46", "ru")
    assert text == f"г.{NBSP}Ташкент, ул.{NBSP}Образцовая, 46"
    assert " " not in text.split(", ")[1], "элемент между запятыми склеен"


def test_no_automatic_hyphenation_in_headings_addresses_and_footer() -> None:
    html = sheet()
    assert re.search(r"header\.rt-id[^{]*\{ hyphens: manual", html)


def test_phone_one_form() -> None:
    assert format_phone("+998711234567") == "+998 71 123 45 67"
    assert format_phone("+998 90 123-45-67") == "+998 90 123 45 67"
    assert format_phone("(71) 123-45-67") == "71 123 45 67"
    assert format_phone("") == ""


def test_footer_numbers_are_glued_and_long_emails_break_after_separators() -> None:
    from rt_docs import FooterColumn

    letterhead = replace(
        samples.GRID_LETTERHEAD,
        footer_columns=(
            FooterColumn(title="ООО «Демо-Поставка»", lines=("г. Ташкент, ул. Образцовая, 46",)),
            FooterColumn(lines=("info@very-long-demo-supply.example", "+998 71 123 45 67", "demo-supply.example")),
            FooterColumn(
                title="АКБ «Банк-Образец»",
                lines=("МФО 00421", "р/с 2020 8000 9001 2345 6001 в АКБ «Банк-Образец», МФО 00421"),
            ),
            FooterColumn(lines=("ИНН 300 000 001", "Код НДС 3260 1000 0001")),
        ),
    )
    body = samples.body([samples.para("Текст")])
    resolved = resolve(body, values={}, blocks={}, catalog=load_catalog())
    html = build_html(
        resolved.content,
        lang="ru",
        letterhead=letterhead,
        meta=META,
        setup=page_setup(Layout.COMMERCIAL, __import__("rt_docs").Orientation.PORTRAIT, None, Tuning()),
        options=HtmlOptions(page_numbers=True, highlight_missing=False, draft=False),
    ).split("</style>", 1)[1]
    for number in (
        "+998 71 123 45 67",
        "МФО 00421",
        "р/с 2020 8000 9001 2345 6001",
        "ИНН 300 000 001",
        "Код НДС 3260 1000 0001",
    ):
        assert number.replace(" ", NBSP) in html, f"номер склеен неразрывными пробелами: {number}"
    chunked = (
        '<span class="rt-nw">info@</span><wbr><span class="rt-nw">very-long-demo-supply.</span><wbr>'
        '<span class="rt-nw">example</span>'
    )
    whole = '<span class="rt-nw">info@very-long-demo-supply.example</span>'
    assert whole in html or chunked in html, "почта целиком, если помещается, иначе рвётся после @ и точки"
    assert "<wbr>-" not in html and "-<wbr>" not in html
    assert '<span class="rt-nw">«Демо-Поставка»</span>' in html, "название с дефисом не рвётся по дефису"
    assert f"<div>г.{NBSP}Ташкент" in html, "адрес первой колонки переносится по запятой"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('1/2" латунный', '1/2" латунный'),
        ('3/4" x 2"', '3/4" x 2"'),
        ('27" для ООО "Альфа"', '27" для ООО «Альфа»'),
        ('ООО "Альфа" и "Бета"', "ООО «Альфа» и «Бета»"),
    ],
)
def test_inch_sign_after_a_digit_is_not_a_quote(source: str, expected: str) -> None:
    assert quotes(source, "ru") == expected


def _uz_strings(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "uz" and isinstance(value, str):
                yield value
            else:
                yield from _uz_strings(value)
    elif isinstance(node, (list, tuple)):
        for value in node:
            yield from _uz_strings(value)


def test_uzbek_strings_of_the_sheet_use_the_new_latin_alphabet() -> None:
    """Узбекский — латиница нового алфавита (Ö Ğ Ş Ç): ни sh, ch, oʻ, gʻ, ни кириллицы (владелец 2026-11-17)."""
    from rt_docs import commercial, labels

    old = re.compile(r"sh|ch|o[ʻ'’`]|g[ʻ'’`]|[Ѐ-ӿ]", re.IGNORECASE)
    checked = 0
    for module in (labels, commercial):
        for name, value in vars(module).items():
            if name.startswith("_") or not isinstance(value, (dict, list, tuple)):
                continue
            for text in _uz_strings(value):
                checked += 1
                assert not old.search(text), f"{module.__name__}.{name}: {text!r}"
    assert checked > 40


def test_footer_house_number_is_glued_to_the_street() -> None:
    from rt_docs import FooterColumn

    letterhead = replace(
        samples.GRID_LETTERHEAD,
        footer_columns=(FooterColumn(title="ООО «Тест»", lines=("г. Ташкент, ул. Образцовая, 46, офис 12",)),),
    )
    body = samples.body([samples.para("Текст")])
    resolved = resolve(body, values={}, blocks={}, catalog=load_catalog())
    html = build_html(
        resolved.content,
        lang="ru",
        letterhead=letterhead,
        meta=META,
        setup=page_setup(Layout.COMMERCIAL, __import__("rt_docs").Orientation.PORTRAIT, None, Tuning()),
        options=HtmlOptions(page_numbers=True, highlight_missing=False, draft=False),
    )
    assert f"Образцовая,{NBSP}46" in html, "номер дома не отрывается от улицы"

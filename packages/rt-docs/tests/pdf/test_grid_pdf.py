"""Сетка документа в PDF (ДОК-2): окно адресата на первой странице, шапка со 2-й, подвал на каждой странице."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from weasyprint.formatting_structure import boxes

from rt_docs.model import FooterColumn, Layout, RenderResult
from rt_docs.pdf import FOOTER_EDGE_MM, _layout, footer_overflow_mm, render_pdf
from rt_docs.prepare import document_html, prepare
from tests import samples
from tests.pdf.pdfcheck import MM, fonts, pages


def flat(text: str) -> str:
    """Текст страницы одной строкой: неразрывные пробелы и переносы строк — обычными пробелами."""
    return " ".join(text.replace("\u00a0", " ").split())


@pytest.fixture(scope="module")
def quote() -> RenderResult:
    body = samples.body([samples.para(sentence) for sentence in samples.SENTENCES * 6])
    return render_pdf(body, letterhead=samples.GRID_LETTERHEAD, layout=Layout.COMMERCIAL, meta=samples.GRID_META)


def test_two_pages_without_warnings(quote: RenderResult) -> None:
    assert quote.stats.pages == 2
    assert quote.warnings == ()


def test_first_page_window_and_info(quote: RenderResult) -> None:
    first = flat(pages(quote.pdf)[0].text)
    assert "Коммерческое предложение" in first
    assert "ООО «Тест» · ул. Садыка Азимова, 47/33 · 100000 Ташкент" in first
    assert "Контактное лицо" not in first, "человек — в адресате под «Кому», пары «Контактное лицо / Почта» нет"
    assert "Кому" in first and "Действует до" in first
    assert "Стр. 1 из 2" in first


def test_running_head_from_the_second_page_and_footer_on_each(quote: RenderResult) -> None:
    first, second = (page.text for page in pages(quote.pdf))
    assert first.count("QT-2026-104") == 2, "номер — в инфоблоке и заголовке, без шапки второй страницы"
    assert "КП №" in second and "QT-2026-104" in second and "Стр. 2 из 2" in second
    assert "Коммерческое предложение" not in second
    for text in (first, second):
        assert "Руководство" in text and "Код НДС 3260 1000 0001" in flat(text)


def test_only_package_fonts(quote: RenderResult) -> None:
    used = fonts(quote.pdf)
    assert used and all("RT-Doc-Sans" in name or "RT-Doc-Mono" in name for name in used), used
    assert any("RT-Doc-Mono" in name for name in used), "номер в инфоблоке — моноширинным"


FOOT_META = replace(
    samples.GRID_META, verification_code="AB12CD34", verification_url="https://cabinet.test.uz/v/AB12CD34"
)
LONG_ADDRESS = "ул. Образцовая-Новостроительная, 46, корпус 3, офис 112, 100000 г. Ташкент, Республика Узбекистан"
LONG_FOOTER = replace(
    samples.GRID_LETTERHEAD,
    footer_columns=(
        FooterColumn(title="ООО «Тест»", lines=(LONG_ADDRESS,)),
        FooterColumn(title="Руководство", lines=("Генеральный директор: Абдурахмонов-Каримов А. Б.", "Рег. № 1234567")),
        FooterColumn(
            lines=("Тел.: +998 71 200-00-00", "Тел.: +998 71 200-00-01", "info@test-company.example", "test.uz")
        ),
        FooterColumn(
            title="АКБ «Банк-образец-инвест»",
            lines=("МФО 00000", "р/с 2020 8000 0000 0000 0001", "р/с 2020 8000 0000 0000 0002"),
        ),
        FooterColumn(lines=("ИНН 300 000 001", "ОКЭД 46.90", "Код НДС 3260 1000 0001")),
    ),
)


PX_MM = 25.4 / 96
PAGE_W_MM, PAGE_H_MM, RIGHT_MARGIN_MM = 210.0, 297.0, 15.0
FULL_NAME = ("Генеральный директор", "Абдурахмонов Алишер Бахтиярович")
LONG_CONTACTS = replace(
    samples.GRID_LETTERHEAD,
    footer_columns=(
        FooterColumn(
            title="ООО «Демо-Поставка»", lines=("Республика Узбекистан, г. Ташкент, Мирзо-Улугбекский район",)
        ),
        FooterColumn(title="Руководство", lines=FULL_NAME),
        FooterColumn(
            lines=(
                "Тел.: +998 71 200 00 00 / факс +998 71 200 00 01",
                "sales.department@demo-supply-company.uz",
                "www.demo-supply-company.example",
            )
        ),
        FooterColumn(
            title="Акционерный коммерческий банк «Национальный Образцовый банк Республики»",
            lines=("МФО 00421", "р/с 2020 8000 9001 2345 6001 в АКБ «Национальный Образцовый банк»"),
        ),
        FooterColumn(lines=("ИНН 300 000 001", "Код НДС 3260 1000 0001")),
    ),
)


def with_bank(title: str, *lines: str) -> Any:
    """Обычный подвал из пяти колонок, в четвёртой — банк с названием и строками, заданными тестом."""
    columns = list(samples.GRID_LETTERHEAD.footer_columns)
    columns[3] = FooterColumn(title=title, lines=("МФО 00421", "р/с 2020 8000 9001 2345 6001", *lines))
    return replace(samples.GRID_LETTERHEAD, footer_columns=tuple(columns))


_LATIN = ("XalqaroInvestitsiyaTijoratBanki" * 4)[:120]
LATIN_BANK = with_bank(_LATIN)  # банк из 120 латинских знаков без пробелов
LATIN_HYPHEN_BANK = with_bank(("Xalqaro-Investitsiya-Tijorat-Banki-" * 4)[:120])  # то же с дефисами
LATIN_LINE_BANK = with_bank("Bank", _LATIN)  # длинное слово в строке, не в названии


def geometry(document: Any) -> list[dict[str, float]]:
    """Независимая от пакета геометрия по боксам WeasyPrint: на каждой странице правый край и низ листьев подвала
    (текст, QR), верх подвала, низ тела — всё в мм, размер листа."""
    out = []
    for page in document.pages:
        box = page._page_box
        foot, body = [], []
        for child in box.children:
            leaves = [d for d in child.descendants() if not getattr(d, "children", None)]
            if isinstance(child, boxes.MarginBox):
                if child.at_keyword == "@bottom-center":
                    foot += leaves
            else:
                body += leaves
        assert foot, "подвал есть на каждой странице"
        out.append(
            {
                "width": box.margin_width() * PX_MM,
                "height": box.margin_height() * PX_MM,
                "foot_right": max((f.position_x + f.margin_width()) * PX_MM for f in foot),
                "foot_bottom": max((f.position_y + f.margin_height()) * PX_MM for f in foot),
                "foot_top": min(f.position_y * PX_MM for f in foot),
                "body_bottom": max((b.position_y + b.margin_height()) * PX_MM for b in body if b.margin_height() > 0),
            }
        )
    return out


def laid_out(letterhead: Any, paragraphs: int, numbers: bool = True, lang: Any = "ru") -> Any:
    body = samples.body([samples.para(sentence) for sentence in samples.SENTENCES * paragraphs], lang=lang)
    prepared = prepare(body, letterhead=letterhead, layout=Layout.COMMERCIAL, meta=FOOT_META)
    return _layout(prepared, prepared.tuning, page_numbers=numbers)[0]


@pytest.mark.parametrize(
    ("letterhead", "paragraphs", "min_pages"),
    [
        (LONG_FOOTER, 12, 2),  # самый длинный адрес
        (LONG_CONTACTS, 1, 1),  # длинная почта и полная ФИО
        (LONG_CONTACTS, 22, 3),  # три страницы
        (LATIN_BANK, 1, 1),  # банк из 120 латинских знаков без пробелов
        (LATIN_HYPHEN_BANK, 1, 1),  # то же с дефисами
        (LATIN_LINE_BANK, 1, 1),  # то же в строке
    ],
)
def test_footer_stays_inside_the_sheet_and_below_the_body(letterhead: Any, paragraphs: int, min_pages: int) -> None:
    assert_inside_the_sheet(laid_out(letterhead, paragraphs), min_pages)


def assert_inside_the_sheet(document: Any, min_pages: int) -> None:
    pages_geo = geometry(document)
    assert len(pages_geo) >= min_pages
    for number, g in enumerate(pages_geo, 1):
        where = f"страница {number}: {g}"
        assert g["foot_bottom"] <= PAGE_H_MM - FOOTER_EDGE_MM + 0.1, f"низ подвала и QR выше края на 4 мм; {where}"
        assert g["foot_right"] <= PAGE_W_MM - RIGHT_MARGIN_MM + 0.3, f"правый край QR и «Проверка:» в поле; {where}"
        assert g["body_bottom"] <= g["foot_top"] + 0.1, f"тело выше верха подвала; {where}"


def four_nowrap_columns(mail: bool) -> Any:
    """Четыре колонки (3, 2, 1, 4), в каждой одно латинское слово 37-40 знаков: все куски влезают в `nowrap`."""
    word = "XalqaroInvestitsiyaTijoratBankiOzsanoatq"
    columns = list(samples.GRID_LETTERHEAD.footer_columns)
    for n, index in enumerate((3, 2, 1, 4)):
        columns[index] = FooterColumn(title="X", lines=(word[: 40 - n],))
    if mail:
        columns[2] = FooterColumn(lines=("salesdepartmentoftheregionalofficeabc@demosupplygroupcompanyxyz.uz",))
    return replace(samples.GRID_LETTERHEAD, footer_columns=tuple(columns))


@pytest.mark.parametrize("mail", [False, True])
def test_four_columns_of_long_latin_words_stay_inside_the_sheet(mail: bool) -> None:
    assert_inside_the_sheet(laid_out(four_nowrap_columns(mail), 1, lang="uz"), 1)


def test_long_footer_is_never_cut_and_words_survive() -> None:
    body = samples.body([samples.para(sentence) for sentence in samples.SENTENCES * 12])
    result = render_pdf(body, letterhead=LONG_FOOTER, layout=Layout.COMMERCIAL, meta=FOOT_META)
    assert result.stats.pages >= 2 and result.warnings == ()
    for page in pages(result.pdf):
        text = flat(page.text)
        assert "Проверка:" in text, "адрес и код проверки — на каждой странице"
        assert all(word in text for word in LONG_ADDRESS.replace("-", " ").replace(",", "").split()), "адрес не обрезан"
        assert "р/с 2020 8000 0000 0000 0002" in text and "Код НДС 3260 1000 0001" in text


def test_long_numbers_and_company_names_are_not_broken() -> None:
    body = samples.body([samples.para("Текст")])
    result = render_pdf(body, letterhead=LONG_CONTACTS, layout=Layout.COMMERCIAL, meta=FOOT_META)
    text = flat(pages(result.pdf)[0].text)
    for kept in (
        "+998 71 200 00 00",
        "+998 71 200 00 01",
        "р/с 2020 8000 9001 2345 6001",
        "ИНН 300 000 001",
        "Код НДС 3260 1000 0001",
    ):
        assert kept in text, kept
    assert all(word in text for word in ("Генеральный", "директор", "Абдурахмонов", "Алишер", "Бахтиярович"))
    assert "ООО «Демо-Поставка»" in text, "название с дефисом в одну строку"
    assert text.count("demo-supply-company.") >= 2, "дефис в почте и сайте не рвётся: кусок до точки цел"
    assert "demo- " not in text and "supply- " not in text
    assert result.warnings == ()


def test_extreme_footer_hits_the_ceiling_with_a_warning_and_stays_a4() -> None:
    lines = tuple(f"Очень длинная строка подвала номер {n} с адресом и реквизитами компании" for n in range(60))
    extreme = replace(samples.GRID_LETTERHEAD, footer_columns=(FooterColumn(lines=lines),))
    body = samples.body([samples.para("Текст")])
    result = render_pdf(body, letterhead=extreme, layout=Layout.COMMERCIAL, meta=FOOT_META)
    assert any("Подвал не помещается" in warning for warning in result.warnings), result.warnings
    for page in pages(result.pdf):
        assert (round(page.width / MM), round(page.height / MM)) == (210, 297), "лист остаётся A4"


def test_a_really_short_footer_keeps_the_standard_margin() -> None:
    short = replace(
        samples.GRID_LETTERHEAD,
        footer_columns=(FooterColumn(title="ООО «Тест»", lines=("ИНН 300 000 001",)),),
    )
    meta = replace(samples.GRID_META, verification_code=None, verification_url=None)
    prepared = prepare(samples.body([samples.para("x")]), letterhead=short, layout=Layout.COMMERCIAL, meta=meta)
    document, _, _ = _layout(prepared, prepared.tuning, page_numbers=False)
    assert footer_overflow_mm(document) == 0
    assert "margin: 20mm 15mm 20mm 20mm" in document_html(prepared, prepared.tuning, page_numbers=False)


def footer_lines(document: Any) -> list[str]:
    """Строки подвала первой страницы как их уложил WeasyPrint (NBSP в обычные пробелы)."""
    out = []
    for child in document.pages[0]._page_box.children:
        if isinstance(child, boxes.MarginBox) and child.at_keyword == "@bottom-center":
            for d in child.descendants():
                if isinstance(d, boxes.LineBox):
                    text = "".join(t.text for t in d.descendants() if isinstance(t, boxes.TextBox))
                    out.append(text.replace("\u00a0", " "))
    return out


@pytest.mark.parametrize("lang", ["ru", "uz", "en"])
def test_a_label_is_never_torn_from_its_number_in_any_language(lang: Any) -> None:
    from rt_docs.labels import footer_label as label

    columns = (
        FooterColumn(title="ООО «Демо-Поставка»", lines=("г. Ташкент,", "ул. Образцовая, 46")),
        FooterColumn(title="Руководство", lines=("Директор", f"{label('registration', lang)} 1234567")),
        FooterColumn(lines=(f"{label('phone', lang)} +998 71 123 45 67", "info@demo-supply.example")),
        FooterColumn(
            title="АКБ «Банк-Образец»",
            lines=(f"{label('mfo', lang)} 00421", f"{label('account', lang)} 2020 8000 2053 7430 2001"),
        ),
        FooterColumn(lines=(f"{label('inn', lang)} 3000000001", f"{label('vat', lang)} 3260 1000 0001")),
    )
    letterhead = replace(samples.GRID_LETTERHEAD, footer_columns=columns)
    prepared = prepare(
        samples.body([samples.para("x")], lang=lang), letterhead=letterhead, layout=Layout.COMMERCIAL, meta=FOOT_META
    )
    lines = footer_lines(_layout(prepared, prepared.tuning, page_numbers=True)[0])
    for key, number in (
        ("registration", "1234567"),
        ("phone", "+998 71 123 45 67"),
        ("mfo", "00421"),
        ("account", "2020 8000 2053 7430 2001"),
        ("inn", "3000000001"),
        ("vat", "3260 1000 0001"),
    ):
        assert any(f"{label(key, lang)} {number}" in line for line in lines), (lang, key, "|".join(lines))


@pytest.mark.parametrize(
    "kept",
    [
        "Ş. Karimov",  # узбекские прописные в инициалах
        "Ö. Şukurova",
        "ул. Садыка Азимова, 47/33",  # дробный номер дома
        "бухгалтер: Э. Ю. Шукурова",
    ],
)
def test_initials_and_fractional_house_do_not_break(kept: str) -> None:
    lines = footer_lines(laid_out(replace(samples.GRID_LETTERHEAD, footer_columns=(FooterColumn(lines=(kept,)),)), 1))
    joined = " | ".join(lines)
    expected = [part for part in kept.replace(": ", ": ").split(" ") if part]
    # инициал и фамилия, дом и номер — на одной строке (номер дома после запятой не отрывается)
    tail = {"Ş. Karimov": "Ş. Karimov", "Ö. Şukurova": "Ö. Şukurova", "ул. Садыка Азимова, 47/33": "47/33"}.get(kept)
    if tail == "47/33":
        assert any("Азимова, 47/33" in line for line in lines), joined
    elif tail:
        assert any(tail in line for line in lines), joined
    else:
        assert any("Э. Ю. Шукурова" in line for line in lines), joined
        assert expected


def test_a_colon_does_not_glue_the_initials_to_the_word_before() -> None:
    from rt_docs.html import _FOOT_INITIALS

    assert _FOOT_INITIALS.sub("_", "бухгалтер: Э. Ю. Шукурова") == "бухгалтер: Э._Ю._Шукурова"
    assert _FOOT_INITIALS.sub("_", "Директор А. Каримов") == "Директор_А._Каримов"


@pytest.mark.parametrize("lang", ["ru", "uz", "en"])
def test_house_number_of_the_package_sample_is_never_cut_in_the_digits(lang: Any) -> None:
    """Образец пакета как есть (пять колонок): «Азимова, 47/33» остаётся одним куском на строке."""
    lines = footer_lines(laid_out(samples.GRID_LETTERHEAD, 1, lang=lang))
    assert any("47/33" in line and "Азимова" in line for line in lines), lines
    assert not any(line.endswith(("4", "10")) and "Азимова" in line for line in lines), lines

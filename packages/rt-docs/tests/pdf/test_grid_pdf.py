"""Сетка документа в PDF (ДОК-2): окно адресата на первой странице, шапка со 2-й, подвал на каждой странице."""

from __future__ import annotations

from dataclasses import replace

import pytest

from rt_docs.model import FooterColumn, Layout, RenderResult
from rt_docs.pdf import _layout, footer_overflow_mm, render_pdf
from rt_docs.prepare import document_html, prepare
from tests import samples
from tests.pdf.pdfcheck import fonts, pages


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
        assert "Руководство" in text and "Код НДС 3260 1000 0001" in text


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


def test_long_footer_is_never_cut_and_body_yields_the_room() -> None:
    body = samples.body([samples.para(sentence) for sentence in samples.SENTENCES * 12])
    prepared = prepare(body, letterhead=LONG_FOOTER, layout=Layout.COMMERCIAL, meta=FOOT_META)
    document, _ = _layout(prepared, prepared.tuning, page_numbers=True)
    assert footer_overflow_mm(document) == 0, "подвал целиком в нижнем поле"
    result = render_pdf(body, letterhead=LONG_FOOTER, layout=Layout.COMMERCIAL, meta=FOOT_META)
    assert result.stats.pages >= 2
    for page in pages(result.pdf):
        text = flat(page.text)
        assert "Проверка:" in text, "адрес и код проверки — на каждой странице"
        assert all(word in text for word in LONG_ADDRESS.replace("-", " ").split()), "адрес не обрезан: все слова"
        assert "р/с 2020 8000 0000 0000 0002" in text and "Код НДС 3260 1000 0001" in text


def test_a_short_footer_keeps_the_standard_margin() -> None:
    prepared = prepare(
        samples.body([samples.para("x")]),
        letterhead=samples.GRID_LETTERHEAD,
        layout=Layout.COMMERCIAL,
        meta=samples.GRID_META,
    )
    document, _ = _layout(prepared, prepared.tuning, page_numbers=False)
    assert footer_overflow_mm(document) == 0
    assert "margin: 20mm 15mm 20mm 20mm" in document_html(prepared, prepared.tuning, page_numbers=False)

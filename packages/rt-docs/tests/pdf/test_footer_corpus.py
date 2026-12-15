"""Корпус подвала: сценарии ревью раундов 6-9 одним набором, по настоящей вёрстке WeasyPrint.

Каждый случай — подвал листа целиком (колонки, QR, строка проверки), геометрия — боксы WeasyPrint, а не код пакета;
разрывы проверяются по строкам исходного текста. Языки: полный набор на русском, ключевые случаи — на узбекском и
английском (язык меняет только метки и строку проверки); колонка 18 мм — на русском.

Правило для всех: слово не рвётся посреди букв и цифр, метка держится с номером, «ул.» и «г.» — со следующим словом,
слово с дефисом, которое помещается, не рвётся по дефису, ничто не выходит за ячейку; в колонке 18 мм — то же, кроме
слов, которые заведомо шире колонки.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from typing import Any, get_args
from unittest import mock

import pytest
from weasyprint import HTML
from weasyprint.formatting_structure import boxes

from rt_docs import html as footer_html
from rt_docs.labels import footer_label
from rt_docs.model import FooterColumn, Lang, Layout
from rt_docs.pdf import IsolatedFontConfiguration, _layout
from rt_docs.prepare import document_html, prepare
from tests import samples
from tests.pdf.test_grid_pdf import footer_cells

PX_MM = 25.4 / 96
META = replace(samples.GRID_META, verification_code="AB12CD34", verification_url="https://cabinet.test.uz/v/AB12CD34")
BASE = list(samples.GRID_LETTERHEAD.footer_columns)
FIXED_MM = [18.0, 30.0, 36.0, 40.0, 34.0]  # колонки, сжатые до 18 мм в первой
ZERO_WIDTH = re.compile("[​⁠]")
LANGS = ("ru", "uz", "en")


def cols(*columns: FooterColumn) -> tuple[FooterColumn, ...]:
    return columns


HEAVY = list(BASE)
HEAVY[2] = FooterColumn(
    lines=(
        "Тел.: +998 71 200-00-00",
        "sales.department@demo-supply-company-group.uz",
        "www.demo-supply-company-group.uz",
    )
)
HEAVY[3] = FooterColumn(
    title="АКБ «Национальный Образцовый банк Республики Узбекистан»",
    lines=("МФО 00421", "р/с 2020 8000 9001 2345 6001"),
)
ATOMS = [
    FooterColumn(
        title="Руководство", lines=("Генеральный директор: Абдурахмонов-Каримов А. Б.", "Главный бухгалтер Ö. Şukurova")
    ),
    FooterColumn(
        lines=(
            "Тел.: +998 71 200 00 00",
            "sales.department.of.the.company@demo-supply-company-group.uz",
            "www.demo-supply-company-group.example.uz",
        )
    ),
    FooterColumn(
        title="АКБ «Национальный Образцовый банк Республики Узбекистан»",
        lines=("МФО 00421", "р/с 2020 8000 9001 2345 6001"),
    ),
    FooterColumn(lines=("ИНН 300 000 001", "Код НДС 3260 1000 0001")),
]


@dataclass(frozen=True)
class Case:
    name: str
    columns: tuple[FooterColumn, ...]
    whole: tuple[str, ...] = ()  # куски, которые должны уместиться в одной строке (проверка на естественных ширинах)
    languages: tuple[str, ...] = ("ru",)
    notes: str = field(default="", compare=False)


def first(
    address: list[str], rest: list[FooterColumn] | None = None, title: str = "ООО «Тест»"
) -> tuple[FooterColumn, ...]:
    return (FooterColumn(title=title, lines=tuple(address)), *(rest or BASE)[1:])


def house_cases() -> Iterator[Case]:
    """Адреса из ревью раунда 7: дом остаётся целым и стоит со словом слева, если оба помещаются в колонку."""
    addresses = [
        ("ул. Навои, 108/2", ["108/2"]),
        ("ул. Навои, 47/33, 100000 Ташкент", ["47/33"]),
        ("ул. Навои, 12А корп. 3", ["12А корп. 3"]),
        ("ул. Навои, д. 12А, корп. 3", ["д. 12А", "корп. 3"]),
        ("ул. Навои, 12Б", ["12Б"]),
        ("ул. Образцовая-Новостроительная, 46", []),
        ("ул. Имени Двадцатипятилетия Независимости Республики, 47/33", ["47/33"]),
        ("Amir Temur ko'chasi, 108/2, 100084 Toshkent", ["108/2"]),
        ("Amir Temur Avenue, 108/2B, Tashkent 100084", ["108/2B"]),
        ("Mustaqillik shoh ko'chasi, 47/33", ["47/33"]),
        ("Buyuk Ipak Yo'li ko'chasi, 1024/1024", ["1024/1024"]),
        ("Yunusobod tumani, 19-mavze, 12-uy", ["19-mavze", "12-uy"]),
        ("Independence Avenue, 12a", ["12a"]),
        ("Ташкентская кольцевая автомобильная дорога, 108/2", ["108/2"]),
    ]
    for index, (address, atoms) in enumerate(addresses):
        if index not in {0, 1, 2, 3, 6, 7, 10, 11}:
            continue
        for heavy in (True,):
            rest = HEAVY if heavy else BASE
            yield Case(
                f"house{index}_{'heavy' if heavy else 'base'}",
                first([address, "Uzbekistan"], rest),
                tuple(atoms),
            )


def corpus() -> list[Case]:
    mail = "salesdepartmentofthedemosupplycompanygroupuzbekistan@localhost"
    out = [
        # уже встречавшиеся в ревью раундов 6-8 адреса и числа
        Case("base_novostr", first(["ул. Новостроительная, 46", "100000 Ташкент"])),
        Case(
            "atoms_hyphen",
            (
                FooterColumn(
                    title="ООО «Демо-Поставка»", lines=("ул. Образцовая-Новостроительная, 46, корпус 3, офис 112",)
                ),
                *ATOMS,
            ),
        ),
        Case(
            "heavy_mail_overlap",
            (
                FooterColumn(title="ООО «Тест»", lines=("Buyuk Ipak Yo'li ko'chasi, 1024/1024", "Uzbekistan")),
                BASE[1],
                HEAVY[2],
                HEAVY[3],
                BASE[4],
            ),
            ("1024/1024",),
        ),
        Case(
            "real_ones",
            (
                *BASE[:2],
                FooterColumn(lines=("Тел.: +998 71 211 11 21", "info@test.uz", "test.uz")),
                FooterColumn(title="АКБ «Банк-образец»", lines=("МФО 01071", "р/с 2020 8000 1051 1122 1001")),
                FooterColumn(lines=("ИНН 301 151 117", "ОКЭД 46.90", "Код НДС 3260 1011 0121")),
            ),
            (
                "+998 71 211 11 21",
                "р/с 2020 8000 1051 1122 1001",
                "Код НДС 3260 1011 0121",
                "МФО 01071",
                "ИНН 301 151 117",
            ),
            languages=LANGS,
        ),
        Case(
            "longfooter",
            (
                FooterColumn(
                    title="ООО «Демо-Поставка»",
                    lines=("Республика Узбекистан, г. Ташкент, Мирзо-Улугбекский район, ул. Образцовая, 46, офис 12",),
                ),
                FooterColumn(title="Руководство", lines=("Директор", "А. Директорова")),
                FooterColumn(
                    lines=(
                        "Тел.: +998 71 123 45 67",
                        "sales.department.long@demo-supply-company.example",
                        "www.demo-supply-company.example",
                    )
                ),
                FooterColumn(
                    title="Акционерный коммерческий банк «Национальный Образцовый Банк Республики»",
                    lines=("МФО 00421", "р/с 2020 8000 2053 7430 2001"),
                ),
                FooterColumn(lines=("ИНН 3000000001",)),
            ),
            ("Мирзо-Улугбекский", "+998 71 123 45 67", "р/с 2020 8000 2053 7430 2001"),
            languages=LANGS,
        ),
        # «ул.» и «г.» со следующим словом при длинной части адреса
        Case(
            "abbr_long_part",
            first(["ул. Двадцатипятилетия Независимости, 5", "100000 г. Ташкент"], HEAVY),
            languages=LANGS,
        ),
        Case("abbr_nocomma_long", first(["ул. Двадцатипятилетия Независимости 47/33 100000 г. Ташкент"], HEAVY)),
        Case("abbr_dense", first(["ул. Ока, 11/11 корп. 111", "100000 г. Ташкент"], HEAVY)),
        # сжатый подвал: сумма минимумов больше листа
        Case(
            "sq_house_korp",
            (FooterColumn(title="ООО «Ок»", lines=("ул. Навои, 1024/1024 корп. 123", "Ташкент")), *ATOMS),
        ),
        Case("sq_house_d", (FooterColumn(title="ООО «Ок»", lines=("ул. Ока, д. 1024/1024", "Ташкент")), *ATOMS)),
        Case("sq_house_uz", (FooterColumn(title="ООО «Ок»", lines=("Ok yo'l, 1024/1024 uy 12", "Toshkent")), *ATOMS)),
        Case(
            "sq_house_frac",
            (FooterColumn(title="ООО «Ок»", lines=("ул. Ока, 47/33 корп. 2", "Ташкент")), *ATOMS),
            languages=LANGS,
        ),
        Case("sq_title_hyphen", (FooterColumn(title="MChJ «Xalqaro-Investitsiya»", lines=("ул. Ока, 5",)), *ATOMS)),
        # узбекский: апострофы четырёх видов, новый алфавит
        *(
            Case(
                f"uz_apostrophe_{ord(ap):x}",
                first([f"Mirzo Ulug{ap}bek tumani, Buyuk Ipak Yo{ap}li ko{ap}chasi, 47/33", "100084 Toshkent"], HEAVY),
                ("47/33",),
            )
            for ap in ("'", "ʻ", "ʼ", "‘")
        ),
        Case(
            "uz_new_alphabet",
            first(["Amir Temur köçasi, 108/2B", "Toşkent şahri"], HEAVY),
            ("108/2B",),
            languages=LANGS,
        ),
        Case("nocomma_short", first(["ул. Навои 108/2", "100000 Ташкент"])),
        Case("nocomma_uz", first(["Amir Temur shoh ko'chasi 108 uy Toshkent"], HEAVY)),
        Case(
            "frac_korpus",
            first(["ул. Новостроительная, 47/33 корп. 2", "100000 Ташкент"], HEAVY),
            ("47/33 корп. 2",),
            languages=LANGS,
        ),
        Case("frac_dkv", first(["ул. Навои, д. 12/3, корп. 2, кв. 45"], HEAVY), ("д. 12/3", "корп. 2", "кв. 45")),
        Case("frac_letter", first(["ул. Новостроительная, 108/2Б корпус 3А"], HEAVY), ("108/2Б",)),
        Case(
            "house_letter_fraction_uz", first(["Navoiy ko'chasi, 12A/3 korpus 2"], HEAVY), ("12A/3",), languages=LANGS
        ),
        # почта и сайт
        Case(
            "mail_hyphen",
            (
                *BASE[:2],
                FooterColumn(
                    lines=("sales-department-of-the-demo-supply-company-group@demo-supply-company-group-uzbekistan.uz",)
                ),
                HEAVY[3],
                BASE[4],
            ),
        ),
        Case(
            "mail_no_dots",
            (*BASE[:2], FooterColumn(lines=(mail, "www.demo-supply-company-group.uz")), HEAVY[3], BASE[4]),
        ),
        # слова шире колонки: рвутся где придётся, но в пределах ячейки
        Case("bank120_latin", with_bank(("XalqaroInvestitsiyaTijoratBanki" * 4)[:120])),
        Case("bank120_cyrillic", with_bank(("НациональныйОбразцовыйБанк" * 5)[:120])),
        Case("bank120_hyphens", with_bank(("Xalqaro-Investitsiya-Tijorat-Banki-" * 4)[:120])),
        Case("nowrap40", with_bank("Xalqaro" + "InvestitsiyaTijoratBanki" + "Ozsanoatq")),
        # шесть колонок: подвал не обрезает шестую
        # шесть колонок: подвал поддерживает любое число колонок и не теряет шестую (обычные и тяжёлые реквизиты)
        Case(
            "six_columns", (*BASE, FooterColumn(title="Склад", lines=("ул. Складская, 7", "Тел.: +998 71 200-00-09")))
        ),
        Case(
            "six_columns_heavy",
            (*HEAVY, FooterColumn(title="Склад", lines=("ул. Складская, 7", "Тел.: +998 71 200-00-09"))),
        ),
        Case(
            "one_column",
            (FooterColumn(lines=("ул. Навои, 108/2", "Тел.: +998 71 200-00-00")),),
        ),
        Case(
            "empty_columns",
            (FooterColumn(lines=()), FooterColumn(title="", lines=()), FooterColumn(lines=("ИНН 300 000 001",))),
        ),
    ]
    for lang in get_args(Lang):  # метки из `labels.py` на языке документа: метка держится со своим номером

        def label(key: str, lang: Lang = lang) -> str:
            return footer_label(key, lang)

        account = f"{label('account')} 2020 8000 2053 7430 2001"
        out.append(
            Case(
                f"labels_{lang}",
                (
                    FooterColumn(title="ООО «Демо-Поставка»", lines=("г. Ташкент,", "ул. Образцовая, 46")),
                    FooterColumn(
                        title="Руководство", lines=("Директор", "А. Директорова", f"{label('registration')} 1234567")
                    ),
                    FooterColumn(
                        lines=(f"{label('phone')} +998 71 123 45 67", "info@demo-supply.example", "demo-supply.example")
                    ),
                    FooterColumn(title="АКБ «Банк-Образец»", lines=(f"{label('mfo')} 00421", account)),
                    FooterColumn(lines=(f"{label('inn')} 3000000001", f"{label('vat')} 3260 1000 0001")),
                ),
                (
                    account,
                    f"{label('mfo')} 00421",
                    f"{label('inn')} 3000000001",
                    f"{label('registration')} 1234567",
                    f"{label('vat')} 3260 1000 0001",
                ),
                languages=(lang,),
            )
        )
    return [*out, *house_cases()]


def with_bank(title: str) -> tuple[FooterColumn, ...]:
    return (*BASE[:3], FooterColumn(title=title, lines=("МФО 00421", "р/с 2020 8000 9001 2345 6001")), BASE[4])


# ---------------------------------------------------------------------------------------------------- вёрстка


def rendered(lang: str, case: Case, forced: bool, prepared: Any) -> list[Any]:
    """Ячейки колонок подвала настоящего листа; в форсированном режиме ширины колонок заданы в `FIXED_MM`."""
    prepared = replace(prepared, letterhead=replace(samples.GRID_LETTERHEAD, footer_columns=case.columns))
    if forced:

        def widths(columns: Any) -> list[float]:
            return [mm / 158 * 100 for mm in FIXED_MM[: len(columns)]]

        with mock.patch.object(footer_html, "_foot_widths", widths):
            document = _layout(prepared, prepared.tuning, page_numbers=True)[0]
    else:
        document = _layout(prepared, prepared.tuning, page_numbers=True)[0]
    return footer_cells(document)


def base_prepared(lang: str) -> Any:
    return prepare(
        samples.body([samples.para("Текст")], lang=lang),
        letterhead=samples.GRID_LETTERHEAD,
        layout=Layout.COMMERCIAL,
        meta=META,
    )


def laid_out_corpus(lang: str, cases: list[Case], forced: bool) -> list[list[Any]]:
    prepared = base_prepared(lang)
    return [rendered(lang, case, forced, prepared) for case in cases]


# ------------------------------------------------------------------------------------------------- проверки


def norm(text: str) -> str:
    return ZERO_WIDTH.sub("", text).replace(" ", " ")


def blocks_of(cell: Any) -> list[list[str]]:
    """Строки ячейки по блокам-источникам (заголовок и строки колонки): визуальные строки каждого, с неразрывными
    пробелами (нужны, чтобы знать, из чего склеено слово)."""
    out = []
    for block in cell.descendants():
        children = getattr(block, "children", None)
        if children and all(isinstance(child, boxes.LineBox) for child in children):
            out.append(
                [
                    ZERO_WIDTH.sub(
                        "", "".join(t.text for t in line.descendants() if isinstance(t, boxes.TextBox))
                    ).strip(" ")
                    for line in children
                ]
            )
    return out


def sources(column: FooterColumn) -> list[str]:
    return [norm(s) for s in ([column.title] if column.title else []) + list(column.lines)]


def beyond(cell: Any) -> list[tuple[str, float]]:
    right = (cell.position_x + cell.border_width()) * PX_MM
    return [
        (t.text[:20], round((t.position_x + t.width) * PX_MM - right, 2))
        for t in cell.descendants()
        if isinstance(t, boxes.TextBox) and (t.position_x + t.width) * PX_MM > right + 0.15
    ]


# Случаи, которые проверяются ещё и в колонке 18 мм (подвал с пятью колонками, русский)
NARROW = {
    "longfooter",
    "abbr_long_part",
    "abbr_nocomma_long",
    "abbr_dense",
    "sq_house_korp",
    "sq_house_uz",
    "frac_letter",
    "house_letter_fraction_uz",
    "labels_ru",
    "bank120_latin",
    "real_ones",
}
ABBREVIATIONS = {
    "ул.",
    "г.",
    "д.",
    "пр.",
    "кв.",
    "корп.",
    "оф.",
    "стр.",
    "пер.",
    "пл.",
    "мкр.",
    "обл.",
    "р-н",
    "St.",
    "Rd.",
    "Bldg.",
}
ALNUM = re.compile(r"[^\W_]")


@dataclass(frozen=True)
class Tear:
    where: str  # «слева|справа» — части слова с обеих сторон разрыва
    unit: str  # кусок между обычными пробелами с неразрывными пробелами внутри: всё, что обязано было стоять вместе
    bold: bool
    content_mm: float  # ширина содержимого ячейки
    lines: list[str]


def tears(source: str, lines: list[str], *, bold: bool, content_mm: float) -> list[Tear]:
    """Разрывы строки не по пробелу исходного текста. Допустимы только после «@», «.», «/», «-» в почте и сайте и после
    «-» между буквами слова; остальные возвращаются. Потерянный или переставленный текст — ошибка."""
    position, found = 0, []
    plain = [norm(line) for line in lines]
    for index, line in enumerate(plain):
        position += len(source[position:]) - len(source[position:].lstrip())
        assert source.startswith(line, position), ("текст потерян или переставлен", source, plain)
        position += len(line)
        if index == len(plain) - 1 or source[position : position + 1].isspace():
            continue
        before, after = source[position - 1], source[position]
        left, right = source[:position].split(" ")[-1], source[position:].split(" ")[0]
        urlish = ("@" in left + right or "." in (left + right).strip(".")) and before in "@./-"
        hyphenated = before == "-" and left[-2:-1].isalpha() and after.isalpha()
        if not (urlish or hyphenated):
            unit = lines[index].split(" ")[-1] + lines[index + 1].split(" ")[0]
            found.append(Tear(f"{left}|{right}", unit, bold, content_mm, lines))
    assert not source[position:].strip(), ("хвост потерян", source, plain)
    return found


def check_cell(case: Case, column: FooterColumn, cell: Any, *, lang: str) -> tuple[list[str], list[tuple[str, Tear]]]:
    """Проблемы ячейки и её разрывы слов (дефект ли разрыв, решает `torn_words`)."""
    problems = [f"{case.name} {lang}: выходит за ячейку {item}" for item in beyond(cell)]
    blocks = blocks_of(cell)
    texts = sources(column)
    if len(blocks) != len(texts):
        return [*problems, f"{case.name} {lang}: блоков {len(blocks)}, исходных строк {len(texts)}"], []
    found: list[tuple[str, Tear]] = []
    content_mm = cell.width * PX_MM
    for index, (source, lines) in enumerate(zip(texts, blocks, strict=True)):
        for line in lines:
            if line.startswith(","):
                problems.append(f"{case.name} {lang}: строка с запятой в начале {line!r}")
        for upper in lines[:-1]:
            if norm(upper).split(" ")[-1] in ABBREVIATIONS:
                problems.append(f"{case.name} {lang}: «{norm(upper).split(' ')[-1]}» одно в конце строки {lines}")
        try:
            torn = tears(source, lines, bold=bool(column.title) and index == 0, content_mm=content_mm)
        except AssertionError as error:  # потерян текст
            problems.append(f"{case.name} {lang}: {error}")
            continue
        found += [(f"{case.name} {lang}", tear) for tear in torn]
    return problems, found


def widths_of(lang: str, units: list[tuple[str, bool]]) -> list[float]:
    """Ширина (мм) каждого куска шрифтом подвала: одной вёрсткой WeasyPrint, куски в `nowrap`."""
    prepared = base_prepared(lang)
    bare = replace(prepared, letterhead=replace(samples.GRID_LETTERHEAD, footer_columns=(), footer=()))
    source = document_html(bare, bare.tuning, page_numbers=False)
    head, rest = source.split("<body", 1)
    rows = "".join(
        f'<div class="{"rt-strong" if bold else ""}"><span style="white-space: nowrap">{html.escape(unit)}</span></div>'
        for unit, bold in units
    )
    page = (
        f'{head}<body{rest.split(">", 1)[0]}><div class="rt-idfoot" style="position: static">{rows}</div></body></html>'
    )
    document = HTML(string=page, base_url=None).render(font_config=IsolatedFontConfiguration())
    spans = [
        box.width * PX_MM
        for pg in document.pages
        for child in pg._page_box.children
        if not isinstance(child, boxes.MarginBox)
        for box in child.descendants()
        if isinstance(box, boxes.TextBox) and box.text.strip()
    ]
    assert len(spans) == len(units), (len(spans), len(units))
    return spans


def torn_words(lang: str, found: list[tuple[str, Tear]]) -> list[str]:
    """Разорванные слова, которые уместились бы в ячейке; слово шире ячейки рвётся где придётся — не дефект."""
    if not found:
        return []
    measured = widths_of(lang, [(tear.unit, tear.bold) for _, tear in found])
    return [
        f"{label}: {tear.where} разорвано при ширине {width:.1f} мм в ячейке {tear.content_mm:.1f} мм: {tear.lines}"
        for (label, tear), width in zip(found, measured, strict=True)
        if width <= tear.content_mm - 0.1
    ]


def check_whole(case: Case, cells: list[Any], lang: str) -> list[str]:
    visual = [norm(line) for cell in cells for lines in blocks_of(cell) for line in lines]
    return [
        f"{case.name} {lang}: {atom!r} не на одной строке {visual}"
        for atom in case.whole
        if not any(atom in line for line in visual)
    ]


@pytest.fixture(scope="module", params=LANGS)
def corpus_run(request: pytest.FixtureRequest) -> tuple[str, list[Case], list[list[Any]]]:
    lang = request.param
    cases = [c for c in corpus() if lang in c.languages]
    return lang, cases, laid_out_corpus(lang, cases, forced=False)


def test_footer_corpus_natural_widths(corpus_run: tuple[str, list[Case], list[list[Any]]]) -> None:
    """Ширины колонок считает пакет: ни одного разорванного слова, которое уместилось бы в ячейке, метка с номером,
    «ул.» со словом, дефисное слово целиком, ничего за ячейкой — в каждом языке, на пяти колонках, на одной, шести и
    пустых."""
    lang, cases, laid = corpus_run
    problems: list[str] = []
    found: list[tuple[str, Tear]] = []
    for case, cells in zip(cases, laid, strict=True):
        assert len(cells) == len(case.columns), (
            f"{case.name}: колонок в подвале {len(cells)}, задано {len(case.columns)}"
        )
        for column, cell in zip(case.columns, cells, strict=True):
            more, torn = check_cell(case, column, cell, lang=lang)
            problems += more
            found += torn
        problems += check_whole(case, cells, lang)
    problems += torn_words(lang, found)
    assert not problems, "\n".join(problems)


def test_footer_corpus_in_an_18_mm_column() -> None:
    """Первая колонка принудительно 18 мм: ничто не выходит за ячейку, текст не теряется, «ул.» не остаётся одно,
    рвутся только слова, которые в колонку не помещаются."""
    cases = [c for c in corpus() if c.name in NARROW]
    problems: list[str] = []
    found: list[tuple[str, Tear]] = []
    for case, cells in zip(cases, laid_out_corpus("ru", cases, forced=True), strict=True):
        for column, cell in zip(case.columns, cells, strict=True):
            more, torn = check_cell(case, column, cell, lang="ru/18mm")
            problems += more
            found += torn
    problems += torn_words("ru", found)
    assert not problems, "\n".join(problems)

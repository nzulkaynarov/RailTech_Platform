"""Корпус подвала: сценарии ревью раундов 6-10 одним набором, по настоящей вёрстке WeasyPrint.

Правило подвала (стандарт §14 п. 7) простое, поэтому и проверка простая и не зависит от кода пакета, только от боксов
WeasyPrint: каждая строка реквизита («метка значение»), название и часть адреса до запятой — один неразрывный кусок
(`rt-fu`) и стоит ровно на одной строке; строка не начинается с запятой; ничто не выходит за область подвала; текст не
теряется. Куски длиннее всей области (`rt-fu-long`) рвутся — это единственное исключение.

Подвалы всех случаев верстаются одним листом на язык (шрифты пакета, та же выборка ресурсов, что в настоящем
рендере): ширина области — как у колонок подвала в бегущем элементе (158 мм), поэтому геометрия та же.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from typing import Any, get_args

import pytest
from weasyprint import HTML
from weasyprint.formatting_structure import boxes

from rt_docs.fetcher import ResourcePolicy
from rt_docs.labels import footer_label, grid_label
from rt_docs.model import FooterColumn, Lang, Layout
from rt_docs.pdf import IsolatedFontConfiguration, SafeURLFetcher
from rt_docs.prepare import document_html, prepare
from tests import samples

PX_MM = 25.4 / 96
META = replace(samples.GRID_META, verification_code="AB12CD34", verification_url="https://cabinet.test.uz/v/AB12CD34")
BASE = list(samples.GRID_LETTERHEAD.footer_columns)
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
    languages: tuple[str, ...] = LANGS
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
        for heavy in (False, True):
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
                        title=grid_label("management", lang),
                        lines=("Директор", "А. Директорова", f"{label('registration')} 1234567"),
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


def more_cases() -> Iterator[Case]:
    """Входы ревью раунда 9: числа из единиц и четвёрок, длинные узбекские адреса, адреса без запятых, почта с цифрами,
    названия с дефисом, шесть колонок."""
    for digit in "14":
        q = digit * 4
        bank = FooterColumn(title="АКБ «Банк-образец»", lines=(f"МФО {digit * 5}", f"р/с {q} {q} {q} {q} {q}"))
        inn = FooterColumn(
            lines=(f"ИНН {digit * 3} {digit * 3} {digit * 3}", f"ОКЭД {digit * 2}.{digit * 2}", f"Код НДС {q} {q} {q}")
        )
        tel = FooterColumn(
            lines=(
                f"Тел.: +998 {digit * 2} {digit * 3} {digit * 2} {digit * 2}",
                f"info{q}@test{digit * 3}.uz",
                "test.uz",
            )
        )
        yield Case(f"digits_{digit}", (BASE[0], BASE[1], tel, bank, inn))
        yield Case(
            f"digits_{digit}_heavy",
            (first([f"Buyuk Ipak Yöli köçasi, {digit * 2}14/4141", "Toşkent"], HEAVY)[0], BASE[1], HEAVY[2], bank, inn),
        )
        yield Case(
            f"digits_{digit}_atoms",
            (
                FooterColumn(title="ООО «Ок»", lines=(f"ул. Ока, {q}/{q} корп. {digit * 3}", "Ташкент")),
                *ATOMS[:2],
                bank,
                inn,
            ),
        )
    uz = [
        "Toşkent şahri, Mirzo Ulugbek tumani, Buyuk Ipak Yöli köçasi, 147/12, 100084",
        "Qoraqalpoğiston Respublikasi, Nukus şahri, Ğarezsizlik köçasi, 12A/3 korpus 2",
        "Samarqand viloyati, Urgut tumani, Çorvoq MFY, Mustaqillik köçasi, 1024-uy",
        "Toşkent viloyati, Qibray tumani, Ğalaba şoh köçasi, 108/2B, 111200",
        "Farğona viloyati, Marğilon şahri, Xöjand köçasi, 7-uy, 7-xonadon",
    ]
    for index, address in enumerate(uz):
        for heavy in (False, True):
            yield Case(
                f"uz{index}_{'heavy' if heavy else 'base'}",
                first([address, "Özbekiston"], HEAVY if heavy else BASE, "MChJ «Xalqaro-Investitsiya Kompaniyasi»"),
            )
    one_line = [
        "ул. Навои 108/2 100000 Ташкент",
        "Toşkent şahri Yunusobod tumani 19-mavze 12-uy 100084",
        "ул Навои 12А корп 3 кв 45 г Ташкент",
        "ул. Двадцатипятилетия Независимости 47/33 100000 г. Ташкент",
        "Amir Temur Avenue 108/2B Tashkent 100084 Uzbekistan",
    ]
    for index, address in enumerate(one_line):
        for heavy in (False, True):
            yield Case(f"nocomma{index}_{'heavy' if heavy else 'base'}", first([address], HEAVY if heavy else BASE))
    mails = [
        "info2024@railtech123.uz",
        "sales.dept.2025@demo-supply-company-group-2025.uz",
        "a1b2c3d4e5f6g7h8i9j0k1l2@x1.uz",
        "1234567890123456@1234567890.uz",
        "office-2025.tashkent-branch-01@company-group-international-2025.example.uz",
    ]
    for index, mail in enumerate(mails):
        yield Case(
            f"mail{index}",
            (
                BASE[0],
                BASE[1],
                FooterColumn(lines=("Тел.: +998 71 200-00-00", mail, "www.company-2025.uz")),
                HEAVY[3],
                BASE[4],
            ),
        )
    for index, title in enumerate(
        [
            "ООО «Демо-Поставка-Образцовая»",
            "MChJ «Xalqaro-Investitsiya»",
            "ООО «Ташкентский-Металлургический»",
            "Toşkent-Investitsiya-Kompaniyasi",
        ]
    ):
        yield Case(f"bold{index}", (FooterColumn(title=title, lines=("ул. Ока, 5",)), *BASE[1:]))
        yield Case(f"bold{index}_crowded", (FooterColumn(title=title, lines=("ул. Ока, 5",)), *ATOMS))
    long_address = ", ".join(
        [
            "ул. Образцовая-Новостроительная, 46",
            "корпус 3",
            "офис 112",
            "Мирзо-Улугбекский район",
            "массив Буюк Ипак Йули",
        ]
        * 2
    )
    yield Case("address_wider_than_the_area", first([long_address, "Uzbekistan"], HEAVY))
    yield Case("address_part_wider_than_the_area", first([" ".join(["Республика-Узбекистан"] * 12) + ", 46"], BASE))
    bank_line = (
        "АКБ «Национальный Образцовый банк Республики Узбекистан», г. Ташкент, ул. Образцовая, 46, МФО 00450, "
        "р/с 2020 8000 9001 2345 6001, ИНН 300 000 001, Код НДС 3260 1000 0001"
    )
    phones = "Тел.: +998 71 200-00-01, +998 71 200-00-02, +998 71 200-00-03, +998 71 200-00-04, +998 71 200-00-05"
    near_area = (
        "р/с 2020 8000 9001 2345 6001 в АКБ «Национальный Образцовый"
        " банк Республики Узбекистан» МФО 00450 ИНН 300 000 001"
    )
    yield Case(
        "eds_bank_in_one_line",
        (*BASE[:3], FooterColumn(lines=(bank_line,)), BASE[4]),
        ("р/с 2020 8000 9001 2345 6001,", "МФО 00450,", "ИНН 300 000 001,"),
    )
    yield Case(
        "eds_bank_in_one_line_alone",
        (FooterColumn(lines=(bank_line,)),),
        ("р/с 2020 8000 9001 2345 6001,", "МФО 00450,", "ИНН 300 000 001,"),
    )
    yield Case(
        "many_phones_in_one_line", (*BASE[:2], FooterColumn(lines=(phones,)), *BASE[3:]), ("+998 71 200-00-04,",)
    )
    yield Case(
        "account_line_near_the_area",
        (*BASE[:3], FooterColumn(lines=(near_area,)), BASE[4]),
        ("р/с 2020 8000 9001 2345 6001",),
    )
    storage = FooterColumn(title="Склад", lines=("ул. Складская, 7", "Тел.: +998 71 200-00-09"))
    yield Case("six_base", (*BASE, storage))
    yield Case(
        "six_light", (*BASE[:2], FooterColumn(lines=("info@test.uz",)), *BASE[3:], FooterColumn(lines=("Склад",)))
    )


def all_cases() -> list[Case]:
    return [*corpus(), *more_cases()]


# ---------------------------------------------------------------------------------------------------- вёрстка

AREA_MM = 158.0  # область колонок подвала книжного листа
NARROW_MM = 100.0  # узкая область: колонки обязаны уйти на второй ряд
SENTINEL = '<div class="rt-fcols">'


def footer_markup(prepared: Any, case: Case) -> str:
    """Колонки подвала настоящего документа (`rt-fcols`) для случая."""
    source = document_html(
        replace(prepared, letterhead=replace(samples.GRID_LETTERHEAD, footer_columns=case.columns)),
        prepared.tuning,
        page_numbers=True,
    )
    start = source.index(SENTINEL)
    return source[start : source.index('<div class="rt-foot-verify">', start)]


def laid_out(lang: str, cases: list[Case], width_mm: float) -> list[Any]:
    """Один лист на язык: подвалы случаев друг под другом в области заданной ширины, шрифты и выборка ресурсов — как в
    настоящем рендере. Возвращает блок `rt-fcols` каждого случая."""
    prepared = prepare(
        samples.body([samples.para("Текст")], lang=lang),
        letterhead=samples.GRID_LETTERHEAD,
        layout=Layout.COMMERCIAL,
        meta=META,
    )
    bare = replace(prepared, letterhead=replace(samples.GRID_LETTERHEAD, footer_columns=(), footer=()))
    source = document_html(bare, bare.tuning, page_numbers=False)
    head, rest = source.split("<body", 1)
    sheet = "".join(
        f'<div class="rt-idfoot" style="position: static; width: {width_mm}mm; margin: 0 0 4mm">'
        f"{footer_markup(prepared, case)}</div>"
        for case in cases
    )
    page = f"{head}<body{rest.split('>', 1)[0]}>{sheet}</body></html>"
    document = HTML(string=page, base_url=None, url_fetcher=SafeURLFetcher(ResourcePolicy(logo=None))).render(
        font_config=IsolatedFontConfiguration()
    )
    found = [
        box
        for page_ in document.pages
        for child in page_._page_box.children
        if not isinstance(child, boxes.MarginBox)
        for box in child.descendants()
        if getattr(box, "element", None) is not None
        and box.element.get("class") == "rt-fcols"
        and isinstance(box, boxes.BlockBox)
    ]
    assert len(found) == len(cases), (len(found), len(cases))
    return found


# ------------------------------------------------------------------------------------------------- проверки


def texts(block: Any) -> list[Any]:
    return [b for b in block.descendants() if isinstance(b, boxes.TextBox) and b.text.strip()]


def squeeze(text: str) -> str:
    return re.sub(r"[\s\u00a0\u200b\u2060]", "", text)


def squeeze_spaces(text: str) -> str:
    return re.sub(r"[\s\u00a0]+", " ", text.replace("\u200b", "")).strip()


def sources(case: Case) -> str:
    return squeeze(
        "".join(
            part for column in case.columns for part in ([column.title] if column.title else []) + list(column.lines)
        )
    )


def defects(case: Case, block: Any, width_mm: float) -> list[str]:
    """Нарушения правила подвала в одном случае (пустой список — подвал в порядке)."""
    problems: list[str] = []
    right = (block.position_x + block.border_width()) * PX_MM
    assert abs(block.border_width() * PX_MM - width_mm) < 0.5, "область подвала не той ширины"
    lines: dict[int, list[float]] = {}
    for box in texts(block):
        end = (box.position_x + box.width) * PX_MM
        if end > right + 0.15:
            problems.append(f"{case.name}: «{box.text.strip()[:25]}» выходит из области на {end - right:.2f} мм")
        element = box.element
        if "rt-fu" in (element.get("class") or "").split() and "rt-fu-long" not in (element.get("class") or "").split():
            lines.setdefault(id(element), []).append(round(box.position_y, 1))
    for ys in lines.values():
        if len(set(ys)) > 1:
            problems.append(f"{case.name}: неразрывный кусок на нескольких строках (y={sorted(set(ys))})")
    for line in (b for b in block.descendants() if isinstance(b, boxes.LineBox)):
        words = [b for b in line.descendants() if isinstance(b, boxes.TextBox) and b.text.strip()]
        if words and words[0].text.lstrip().startswith(","):
            problems.append(f"{case.name}: строка начинается с запятой «{words[0].text.strip()[:20]}»")
    visible = [
        squeeze_spaces("".join(t.text for t in line.descendants() if isinstance(t, boxes.TextBox)))
        for line in block.descendants()
        if isinstance(line, boxes.LineBox)
    ]
    for atom in case.whole:
        if not any(squeeze_spaces(atom) in line for line in visible):
            problems.append(f"{case.name}: «{atom}» не на одной строке {visible}")
    if squeeze("".join(b.text for b in texts(block))) != sources(case):
        problems.append(f"{case.name}: текст подвала потерян или переставлен")
    return problems


def rows(block: Any) -> int:
    return len(
        {
            round(b.position_y)
            for b in block.descendants()
            if getattr(b, "element", None) is not None and b.element.get("class") == "rt-fc"
        }
    )


@pytest.fixture(scope="module", params=LANGS)
def corpus_run(request: pytest.FixtureRequest) -> tuple[str, list[Case], list[Any]]:
    cases = [case for case in all_cases() if request.param in case.languages]
    return request.param, cases, laid_out(request.param, cases, AREA_MM)


def test_every_footer_unit_is_on_one_line_and_inside_the_area(corpus_run: tuple[str, list[Case], list[Any]]) -> None:
    """Ru/uz/en, пять и шесть колонок, лёгкие и тяжёлые реквизиты, все адреса ревью: кусок цел, запятая не начинает
    строку, ничто не выходит из области, текст не теряется."""
    _, cases, blocks = corpus_run
    problems = [p for case, block in zip(cases, blocks, strict=True) for p in defects(case, block, AREA_MM)]
    assert not problems, "\n".join(problems[:40])


def test_columns_that_do_not_fit_side_by_side_move_to_the_next_row() -> None:
    """В узкой области колонки не сжимаются: целые колонки уходят на следующий ряд, куски остаются целыми."""
    cases = [
        case
        for case in all_cases()
        if case.name
        in {"real_ones", "labels_ru", "six_base", "longfooter", "house0_heavy", "address_wider_than_the_area"}
    ]
    blocks = laid_out("ru", cases, NARROW_MM)
    problems = [p for case, block in zip(cases, blocks, strict=True) for p in defects(case, block, NARROW_MM)]
    assert not problems, "\n".join(problems)
    assert all(rows(block) >= 2 for block in blocks), [rows(block) for block in blocks]


def test_the_package_sample_fits_without_wrapping_text_inside_a_unit(
    corpus_run: tuple[str, list[Case], list[Any]],
) -> None:
    """Контроль самого теста: образец пакета (пять колонок) верстается, число рядов — один или два."""
    _, cases, blocks = corpus_run
    sample = next(block for case, block in zip(cases, blocks, strict=True) if case.name == "real_ones")
    assert rows(sample) in {1, 2}


def test_the_address_is_split_into_units_after_its_commas_with_the_comma_attached() -> None:
    """Разметка адреса: часть до запятой — один кусок вместе с запятой; строка реквизита — один кусок целиком."""
    prepared = prepare(
        samples.body([samples.para("Текст")], lang="ru"),
        letterhead=samples.GRID_LETTERHEAD,
        layout=Layout.COMMERCIAL,
        meta=META,
    )
    case = Case("markup", (FooterColumn(lines=("ул. Ока, 5, Ташкент", "Тел.: +998 71 200 00 00")),))
    markup = footer_markup(prepared, case)
    nb = " "
    assert (
        f'<span class="rt-fu">ул.{nb}Ока,</span> <span class="rt-fu">5,</span> <span class="rt-fu">Ташкент</span>'
        in markup
    )
    assert '<span class="rt-fu">Тел.: +998 71 200 00 00</span>' in markup
    assert 'class="rt-fu">,' not in markup and " ,<" not in markup

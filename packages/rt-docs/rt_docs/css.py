"""Стили документа: CSS Paged Media для WeasyPrint — макеты бланка, плотность, колонтитулы, правила разрывов.

База — `apps/erp/backend/crm/templates/crm/_document_base.html` (поля ГОСТ Р 7.0.97, подвал running element,
повтор шапки таблицы, строки без разрыва), плюс правила исследования шаблонов §3.2. Все числа и цвет генерируются
из проверенных значений (Letterhead.accent — #rrggbb, плотность — перечисление); пользовательского CSS нет.
"""

from __future__ import annotations

from dataclasses import dataclass

from .labels import PAGE_OF
from .model import Density, Lang, Layout, Letterhead, Orientation, Tuning

#: Плотность: кегль основного текста (pt) и межстрочный (исследование §3.2).
DENSITY: dict[Density, tuple[float, float]] = {
    Density.COMPACT: (9.5, 1.35),
    Density.NORMAL: (11.0, 1.45),
    Density.SPACIOUS: (12.0, 1.5),
}
DEFAULT_DENSITY: dict[Layout, Density] = {
    Layout.LETTER: Density.NORMAL,
    Layout.INTERNAL: Density.NORMAL,
    Layout.COMMERCIAL: Density.COMPACT,
}
#: Поля страницы, мм: верх, право, низ, лево (ГОСТ Р 7.0.97: левое ≥ 20, правое ≥ 10, верх и низ ≥ 20).
MARGINS: dict[Orientation, tuple[int, int, int, int]] = {
    Orientation.PORTRAIT: (20, 15, 20, 20),
    Orientation.LANDSCAPE: (15, 20, 15, 20),
}
FONT_FILES: dict[str, tuple[tuple[str, int, str], ...]] = {
    "sans": (
        ("Inter-Regular.ttf", 400, "normal"),
        ("Inter-SemiBold.ttf", 600, "normal"),
        ("Inter-Bold.ttf", 700, "normal"),
        ("Inter-Italic.ttf", 400, "italic"),
        ("Inter-BoldItalic.ttf", 700, "italic"),
    ),
    "serif": (
        ("NotoSerif-Regular.ttf", 400, "normal"),
        ("NotoSerif-Bold.ttf", 700, "normal"),
        ("NotoSerif-Italic.ttf", 400, "italic"),
        ("NotoSerif-BoldItalic.ttf", 700, "italic"),
    ),
    # Коды: номер документа, код проверки, ИНН, МФО, счёт, артикул (стандарт документов §3). В JetBrains Mono нет `ʻ` и
    # `Ҳҳ` — в CSS за ним стоит основной шрифт, поэтому «тофу» не бывает.
    "mono": (
        ("JetBrainsMono-Regular.ttf", 400, "normal"),
        ("JetBrainsMono-SemiBold.ttf", 600, "normal"),
    ),
}
FAMILY = {"sans": "RT Doc Sans", "serif": "RT Doc Serif", "mono": "RT Doc Mono"}
#: Стек шрифта кодов: моноширинный, недостающие знаки — из основного.
MONO_STACK = '"RT Doc Mono", "RT Doc Sans"'
#: Цвет знака «ПРОЕКТ» и надписи в колонтитуле проекта (не из бланка: знак должен читаться на любом бланке).
DRAFT_COLOR = "#b42318"
SIGNING_COLOR = "#475569"


@dataclass(frozen=True)
class PageSetup:
    """Итоговые параметры вёрстки одного рендера."""

    layout: Layout
    orientation: Orientation
    density: Density
    font_pt: float
    line_height: float
    margins_mm: tuple[float, float, float, float]
    lead_mm: int


def page_setup(layout: Layout, orientation: Orientation, density: Density | None, tuning: Tuning) -> PageSetup:
    chosen = tuning.density or density or DEFAULT_DENSITY[layout]
    font_pt, line_height = DENSITY[chosen]
    top, right, bottom, left = MARGINS[orientation]
    delta = tuning.margin_delta_mm
    return PageSetup(
        layout=layout,
        orientation=orientation,
        density=chosen,
        font_pt=font_pt,
        line_height=tuning.line_height or line_height,
        margins_mm=(top + delta, right, bottom + delta, left),
        lead_mm=tuning.lead_mm,
    )


def _font_faces() -> str:
    rules = []
    for key, files in FONT_FILES.items():
        for name, weight, style in files:
            rules.append(
                f'@font-face {{ font-family: "{FAMILY[key]}"; src: url("rtdocs:fonts/{name}"); '
                f"font-weight: {weight}; font-style: {style}; }}"
            )
    return "\n".join(rules)


def stylesheet(
    setup: PageSetup,
    letterhead: Letterhead,
    lang: Lang,
    *,
    page_numbers: bool,
    grid: bool = False,
) -> str:
    top, right, bottom, left = setup.margins_mm
    size = "A4 landscape" if setup.orientation is Orientation.LANDSCAPE else "A4"
    family = FAMILY[letterhead.font]
    accent = letterhead.accent
    before, middle, after = PAGE_OF[lang]
    numbers = (
        f'content: "{before}" counter(page) "{middle}" counter(pages) "{after}";' if page_numbers else "content: none;"
    )
    bottom_left = {
        Layout.LETTER: "content: element(rtexec);",
        Layout.INTERNAL: "content: element(rtexec);",
        Layout.COMMERCIAL: "content: element(rtfooter);",
    }[setup.layout]
    status = _status_css(setup, FAMILY[letterhead.font])
    if grid:
        return _grid_stylesheet(setup, letterhead, lang, page_numbers=page_numbers) + status
    return f"""
{_font_faces()}
@page {{
  size: {size};
  margin: {top}mm {right}mm {bottom}mm {left}mm;
  @bottom-left {{ {bottom_left} vertical-align: top; padding-top: 3mm; }}
  @bottom-right {{ {numbers} vertical-align: top; padding-top: 3mm; font-family: "{family}"; font-size: 7.5pt;
                   color: #7a828f; white-space: nowrap; }}
  @top-right {{ content: string(rtdocref); vertical-align: bottom; padding-bottom: 3mm; font-family: "{family}";
                font-size: 7.5pt; color: #7a828f; }}
}}
@page :first {{ @top-right {{ content: none; }} }}
{BASE_CSS}
html {{ font-family: "{family}"; font-size: {setup.font_pt:g}pt; line-height: {setup.line_height:g}; }}
.rt-accent, h1.rt-title, .rt-company, table.rt-grid th {{ color: {accent}; }}
.rt-rule {{ border-top: 1.5pt solid {accent}; }}
table.rt-grid th {{ border-bottom: 1.2pt solid {accent}; }}
table.rt-totals tr.rt-em td {{ border-top: 1pt solid {accent}; color: {accent}; }}
main.rt-body {{ padding-top: {setup.lead_mm}mm; }}
{status}"""


#: Status line (draft, on signing): its centre from the right edge of the sheet and its length before rotation, mm.
_STATUS_EDGE_MM = 7.0
_STATUS_LENGTH_MM = 150.0
_STATUS_HEIGHT_MM = 4.0


def _status_css(setup: PageSetup, family: str) -> str:
    """The one reserved place of the status line: the right margin, read bottom-up, on every page.

    Headers, running heads and footers are as wide as the text area, so none of them ever reaches that strip; the line
    is out of flow and moves nothing. `position: fixed` is measured from the text area, hence the arithmetic."""
    top, right, bottom, left = setup.margins_mm
    landscape = setup.orientation is Orientation.LANDSCAPE
    width = (297 if landscape else 210) - left - right
    height = (210 if landscape else 297) - top - bottom
    x = width + right - _STATUS_EDGE_MM - _STATUS_LENGTH_MM / 2
    y = (height - _STATUS_HEIGHT_MM) / 2
    return f""".rt-status {{ position: fixed; left: {x:g}mm; top: {y:g}mm; width: {_STATUS_LENGTH_MM:g}mm;
  height: {_STATUS_HEIGHT_MM:g}mm; line-height: {_STATUS_HEIGHT_MM:g}mm; text-align: center; white-space: nowrap;
  transform: rotate(-90deg); font-family: "{family}"; font-size: 7.5pt; font-weight: 700; color: {SIGNING_COLOR}; }}
.rt-status-draft {{ color: {DRAFT_COLOR}; }}
"""


def _grid_stylesheet(setup: PageSetup, letterhead: Letterhead, lang: Lang, *, page_numbers: bool) -> str:
    """Сетка документа (стандарт документов §4): шапка со 2-й страницы и подвал из колонок — бегущие элементы."""
    top, right, bottom, left = setup.margins_mm
    size = "A4 landscape" if setup.orientation is Orientation.LANDSCAPE else "A4"
    width = (297 if setup.orientation is Orientation.LANDSCAPE else 210) - left - right
    family = FAMILY[letterhead.font]
    before, middle, after = PAGE_OF[lang]
    numbers = f'content: "{before}" counter(page) "{middle}" counter(pages) "{after}";' if page_numbers else ""
    return f"""
{_font_faces()}
@page {{
  size: {size};
  margin: {top}mm {right}mm {bottom}mm {left}mm;
  @top-center {{ content: element(rtrunhead); vertical-align: bottom; padding-bottom: 3mm; width: {width}mm; }}
  @bottom-center {{ content: element(rtidfoot); vertical-align: top; padding-top: 1mm; width: {width}mm; }}
}}
@page :first {{ @top-center {{ content: none; }} }}
{BASE_CSS}
{GRID_CSS}
html {{ font-family: "{family}"; font-size: {setup.font_pt:g}pt; line-height: {setup.line_height:g}; }}
.rt-runhead, .rt-idfoot {{ width: {width}mm; font-family: "{family}"; }}
.rt-pn::before {{ {numbers} }}
.rt-accent {{ color: {letterhead.accent}; }}
table.rt-totals tr.rt-em td {{ border-top: 1.5pt solid {letterhead.accent}; }}
main.rt-body {{ padding-top: {setup.lead_mm}mm; }}
"""


#: Сетка документа (стандарт документов §4): зоны первой страницы, инфоблок, окно адресата, метки сгиба, подвал.
GRID_CSS = """
.rt-code { font-family: "RT Doc Mono", "RT Doc Sans"; font-size: 0.92em; }
.rt-strong { font-weight: 700; color: #0f172a; }
table.rt-id-top, table.rt-id-main { width: 100%; border-collapse: collapse; table-layout: fixed; }
table.rt-id-top td, table.rt-id-main td { padding: 0; vertical-align: top; }
td.rt-id-brand { height: 9mm; vertical-align: middle; }
img.rt-id-logo { max-height: 12mm; max-width: 60mm; }
td.rt-id-kind, td.rt-id-rhinfo, td.rt-id-right { width: 79mm; }
td.rt-id-kind { font-size: 15pt; font-weight: 600; color: #475569; line-height: 1.1; vertical-align: bottom;
                padding-bottom: 1.5mm; white-space: nowrap; letter-spacing: -0.1pt; }
td.rt-id-left { padding-right: 11mm; }
.rt-id-window { padding-top: 16mm; width: 85mm; }
.rt-id-return { font-size: 6pt; color: #475569; border-bottom: 0.75pt solid #94a3b8; padding-bottom: 0.5mm;
                margin-bottom: 1.5mm; white-space: nowrap; overflow: hidden; }
.rt-id-addr { font-size: 9pt; line-height: 1.4; }
table.rt-info { width: 100%; border-collapse: collapse; font-size: 8.25pt; line-height: 1.38; }
table.rt-info-box { border-top: 1.5pt solid #475569; border-bottom: 0.75pt solid #cbd5e1; }
table.rt-info-box tr:first-child > * { padding-top: 1.6mm; }
table.rt-info-box tr:last-child > * { padding-bottom: 1.8mm; }
table.rt-info th { text-align: left; font-weight: 600; width: 30mm; padding: 0 2mm 0 0; vertical-align: top; }
table.rt-info td { padding: 0; vertical-align: top; }
table.rt-info tr.rt-info-gap > * { padding-top: 1.6mm; }
.rt-framed { border: 0.75pt solid #cbd5e1; padding: 2.5mm 3.5mm; margin: 0.8em 0; break-inside: avoid; }
.rt-framed h3 { margin-top: 0; }
header.rt-id { margin-bottom: 7mm; }
h1.rt-title { font-size: 13pt; font-weight: 600; color: #475569; margin: 0 0 3mm; }
.rt-fold { position: fixed; left: -20mm; width: 4mm; height: 0; border-top: 0.75pt solid #94a3b8; }
.rt-fold-1 { top: 85mm; }
.rt-hole { top: 128.5mm; width: 2.5mm; }
.rt-fold-2 { top: 190mm; }
.rt-runhead { position: running(rtrunhead); }
.rt-idfoot { position: running(rtidfoot); color: #475569; font-size: 6.5pt; line-height: 1.3; }
.rt-pn { text-align: right; height: 3mm; font-size: 7pt; }
.rt-fcols { border-top: 0.75pt solid #cbd5e1; }
.rt-fc { display: inline-block; vertical-align: top; max-width: 100%; padding: 1.2mm 2.5mm 0 0; }
.rt-fu { white-space: nowrap; }
.rt-fu-long { white-space: normal; overflow-wrap: anywhere; }
main.rt-body ol, main.rt-body ol li { break-inside: avoid; }
.rt-id-note { border-top: 0.75pt solid #cbd5e1; padding-top: 1.2mm; font-size: 7pt; }
.rt-sign-wrap { margin: 1.6em 0 0; break-inside: avoid; break-before: avoid; }
.rt-regards { margin-bottom: 1.2em; break-after: avoid; }
.rt-sign-compact { line-height: 1.35; break-inside: avoid; }
table.rt-sign-row { width: 100%; border-collapse: collapse; table-layout: fixed; break-inside: avoid; }
table.rt-sign-row td { vertical-align: bottom; padding: 0; line-height: 1.35; height: 13mm; }
table.rt-sign-row td.rt-sign-who { width: 36%; padding-right: 3mm; }
table.rt-sign-row td.rt-sign-mark { width: 45mm; font-size: 7.5pt; color: #475569; }
table.rt-sign-row td.rt-sign-name { padding-left: 3mm; }
.rt-stamp-mark { padding-left: 3mm; }
.rt-sign-stamp { border: 0.75pt solid #cbd5e1; padding: 1mm 2mm; font-size: 7pt; line-height: 1.3; text-align: center; }
.rt-id-to { font-size: 7.5pt; color: #475569; margin-bottom: 0.6mm; }
table.rt-foot { width: 100%; border-collapse: collapse; table-layout: fixed; }
table.rt-foot > tbody > tr > td, table.rt-foot > tr > td { padding: 0; vertical-align: top; }
td.rt-foot-qr { width: 17mm; padding-left: 3mm; }
td.rt-foot-qr svg { width: 14mm; height: 14mm; display: block; }
.rt-foot-verify { text-align: right; padding-top: 0.8mm; font-size: 6.5pt; overflow-wrap: anywhere; }
/* Без автопереноса слов с дефисом в заголовках, адресах, подвале и инфоблоке (стандарт §4а). */
header.rt-id, .rt-idfoot, .rt-runhead, h1, h2, h3, table.rt-table th, table.rt-table td { hyphens: manual; }
.rt-id-executor { margin-top: 8mm; font-size: 7.5pt; color: #475569; }

/* Таблицы и итоги сетки (стандарт документов §6): без вертикальных линий, шапка — прописные на подложке. */
p.rt-note { font-size: 0.85em; color: #475569; margin: 0.15em 0 0; line-height: 1.35; }
code.rt-code { font-family: "RT Doc Mono", "RT Doc Sans"; font-size: 0.92em; }
table.rt-grid th { font-size: 7.5pt; font-weight: 600; text-transform: uppercase; letter-spacing: 0.4pt; color: #475569;
                   background: #f8fafc; border-top: 0.75pt solid #cbd5e1; border-bottom: 0.75pt solid #cbd5e1;
                   padding: 4pt 5pt; vertical-align: bottom; }
table.rt-grid td { padding: 5pt 5pt; border-bottom: 0.75pt solid #e2e8f0; }
table.rt-totals { width: 75mm; margin: 0.4em 0 0.8em auto; table-layout: fixed; }
table.rt-totals td { padding: 2.5pt 6pt; }
table.rt-totals td:first-child { color: #475569; }
table.rt-totals tr.rt-em td { background: #f8fafc; font-size: 10.5pt; font-weight: 700; color: #0f172a;
                              padding: 5pt 6pt; }
table.rt-totals tr:last-child td { color: #475569; }
table.rt-plain { margin-top: 0.6em; }
table.rt-plain td { padding: 1pt 10pt 1.5pt 0; }
.rt-verify-block { border: 0.75pt solid #cbd5e1; border-radius: 2pt; padding: 8pt 10pt; flex-direction: row-reverse;
                   justify-content: space-between; }
"""


BASE_CSS = """
* { box-sizing: border-box; }
html { color: #20242b; font-variant-numeric: tabular-nums; }
body { margin: 0; }
p { margin: 0 0 0.55em; orphans: 2; widows: 2; }
p:empty::before { content: "\\00a0"; }
h1, h2, h3 { break-after: avoid; break-inside: avoid; line-height: 1.25; margin: 0.9em 0 0.45em; font-weight: 700; }
h1 { font-size: 1.4em; }
h2 { font-size: 1.18em; }
h3 { font-size: 1.04em; }
h1.rt-title { margin: 0 0 0.8em; }
ul, ol { margin: 0 0 0.55em; padding-left: 1.5em; }
li { margin: 0 0 0.15em; }
li > p { margin: 0; }
a { color: inherit; text-decoration: underline; }
.rt-al-left { text-align: left; }
.rt-al-center { text-align: center; }
.rt-al-right { text-align: right; }
.rt-al-justify { text-align: justify; }
.rt-pb { break-before: page; height: 0; margin: 0; }

/* Таблицы: повтор шапки на каждой странице, строка не рвётся, ширины колонок из тела (table-layout: fixed). */
table.rt-table { width: 100%; border-collapse: collapse; table-layout: fixed; margin: 0.3em 0 0.8em;
                 font-size: 0.92em; }
table.rt-table thead { display: table-header-group; }
table.rt-table tr { break-inside: avoid; }
table.rt-table td, table.rt-table th { vertical-align: top; text-align: left; hyphens: auto;
                                       overflow-wrap: break-word; }
table.rt-table td p, table.rt-table th p { margin: 0; }
table.rt-grid th { font-weight: 700; padding: 3pt 5pt; border-top: 0.5pt solid #d7dbe3; font-size: 0.92em; }
table.rt-grid td { padding: 3pt 5pt; border-bottom: 0.5pt solid #e1e5ec; }
table.rt-plain td, table.rt-plain th { padding: 1pt 10pt 1pt 0; }
table.rt-totals { width: 55%; margin-left: 45%; margin-top: 0; }
table.rt-totals td { padding: 2pt 5pt; }
table.rt-totals tr.rt-em td { font-weight: 700; }
table.rt-grid tr.rt-em td { font-weight: 700; }
table.rt-table .rt-num { text-align: right; white-space: nowrap; hyphens: manual; }
table.rt-table .rt-al-center { text-align: center; }
table.rt-table .rt-al-right { text-align: right; }

/* Блоки с замком; keep — не отрывать от предыдущего (итоги — от таблицы позиций). */
.rt-block { margin: 0; }
.rt-keep { break-before: avoid; }
.rt-block-missing { border: 0.75pt dashed #c9a227; color: #7a5d00; padding: 5pt 7pt; margin: 0.4em 0 0.8em; }
.rt-var-missing { background: #fff1b8; color: #6b5300; }

/* Подписи: не рвутся и не уходят на новую страницу одни — только вместе с предыдущим абзацем. */
table.rt-signature { width: 100%; border-collapse: collapse; margin: 1.6em 0 0; table-layout: fixed;
                     break-inside: avoid; break-before: avoid; }
table.rt-signature td { vertical-align: bottom; width: 50%; padding: 0 16pt 0 0; }
table.rt-signature td + td { padding: 0 0 0 16pt; }
.rt-sign-role { font-weight: 700; margin-bottom: 0.2em; }
.rt-sign-line { border-bottom: 0.75pt solid #6b7280; height: 2.2em; margin-bottom: 1pt; }
.rt-sign-caption { font-size: 0.72em; color: #475569; }
.rt-stamp { font-size: 0.8em; color: #475569; margin-top: 0.35em; }

/* Проект (ADR-0024 п. 4): знак по диагонали на каждой странице — fixed повторяется WeasyPrint на всех страницах. */
.rt-draft-mark { position: fixed; top: 40%; left: -10%; right: -10%; text-align: center; white-space: nowrap;
                 transform: rotate(-35deg); transform-origin: center; font-size: 96pt; font-weight: 700;
                 letter-spacing: 6pt; color: #b42318; opacity: 0.13; }
.rt-docno-draft { font-weight: 700; font-size: 1.05em; color: #b42318; }

/* Шапка бланка (только первая страница — она в потоке) и реквизиты. */
table.rt-brand { width: 100%; border-collapse: collapse; margin-bottom: 6pt; }
table.rt-brand td { vertical-align: top; padding: 0; }
table.rt-brand td.rt-logo { width: 1%; padding-right: 10pt; vertical-align: middle; }
td.rt-logo img { max-height: 46pt; max-width: 120pt; }
.rt-company { font-size: 1.35em; font-weight: 700; line-height: 1.2; }
.rt-req { font-size: 0.74em; color: #5a6270; line-height: 1.35; margin-top: 2pt; }
table.rt-brand td.rt-docid { text-align: right; font-size: 0.85em; color: #5a6270; white-space: nowrap;
                             padding-left: 12pt; }
.rt-docno { font-weight: 700; font-size: 1.15em; string-set: rtdocref content(); }
.rt-rule { margin: 0 0 12pt; height: 0; }
table.rt-letter-meta { width: 100%; border-collapse: collapse; margin: 0 0 14pt; font-size: 0.92em; }
table.rt-letter-meta td { vertical-align: top; padding: 0; width: 50%; }
td.rt-addressee { padding-left: 18pt; }
.rt-int-head { font-size: 0.85em; color: #5a6270; margin-bottom: 10pt; }
.rt-int-head .rt-company { font-size: 1.1em; }

/* Колонтитулы: подвал бланка на каждой странице (коммерческий), «Исполнитель» — на последней (письмо). */
.rt-footer { position: running(rtfooter); font-size: 6.5pt; color: #8a909b; line-height: 1.35;
             border-top: 0.5pt solid #e1e5ec; padding-top: 2pt; width: 140mm; }
.rt-executor { position: running(rtexec); font-size: 7pt; color: #5a6270; line-height: 1.3; width: 120mm; }

/* Основание подписи и проверка подлинности (SIGN-3, ADR-0024 п. 5). */
.rt-sign-basis { font-size: 0.8em; color: #5a6270; margin-top: 2pt; margin-bottom: 4pt; font-style: italic;
                 line-height: 1.25; }
.rt-verify-code-inline { font-size: 0.8em; color: #5a6270; margin-top: 3pt; }
.rt-verify-code-inline strong { font-family: "RT Doc Mono", "RT Doc Sans"; font-size: 0.95em; color: #20242b;
                                letter-spacing: 0.5pt; }
.rt-running-docref { position: absolute; left: -9999px; font-size: 0; string-set: rtdocref content(); }
.rt-verify-block { display: flex; align-items: center; gap: 12pt; margin-top: 18pt; padding-top: 8pt;
                   border-top: 0.5pt solid #e1e5ec; break-inside: avoid; }
.rt-verify-qr svg { width: 22mm; height: 22mm; display: block; }
.rt-verify-info { font-size: 7.5pt; color: #5a6270; line-height: 1.4; }
.rt-verify-title { font-weight: 700; color: #20242b; margin-bottom: 2pt; }
.rt-verify-code { margin-bottom: 2pt; }
.rt-verify-code strong { font-family: "RT Doc Mono", "RT Doc Sans"; font-size: 8.5pt; color: #15294d;
                         letter-spacing: 0.5pt; }
.rt-verify-url { color: #7a828f; font-size: 7pt; word-break: break-all; }
"""

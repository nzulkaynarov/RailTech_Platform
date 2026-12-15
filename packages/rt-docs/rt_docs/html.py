"""Тело JSON → HTML документа (для WeasyPrint и предпросмотра).

Безопасность по построению (ADR-0020 п. 2): рендерятся только известные узлы контракта, весь текст экранируется
(`html.escape`), сырого HTML из тела нет; атрибуты — только классы из фиксированного набора, числа и ссылки по белому
списку схем. Ресурсы (шрифты, логотип) — адреса `rtdocs:` для безопасного fetcher'а (rt_docs.fetcher).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from html import escape
from pathlib import Path
from typing import Any

import qrcode  # type: ignore[import-untyped]
import qrcode.image.svg  # type: ignore[import-untyped]

from .contracts import clean_text
from .css import PageSetup, stylesheet
from .formatters import format_date
from .labels import (
    DRAFT_MARK,
    EXECUTOR,
    FOOTER_LABELS,
    MISSING_BLOCK,
    NO_NUMBER,
    REPLY_TO,
    SIGN,
    STAMP,
    VERIFY_CODE,
    VERIFY_QR_NOTE,
    grid_label,
    number_line,
)
from .model import DocumentMeta, FooterColumn, InfoRow, Lang, Layout, Letterhead, Orientation
from .resolve import Node
from .typography import NBSP, address, tidy

LOGO_URL = "rtdocs:logo"
_SAFE_HREF = re.compile(r"^(https?://|mailto:|tel:)[^\s<>\"']+$")
_BLANK = "_______________"


def generate_qr_svg(url: str) -> str:
    """Генерация чистого векторного SVG QR-кода для встраивания в HTML печатной формы."""
    img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=6)
    res: Any = img.to_string()
    if isinstance(res, bytes):
        return res.decode("utf-8")
    return str(res)


_LAYOUT_CLASS = {
    Layout.LETTER: "rt-layout-letter",
    Layout.INTERNAL: "rt-layout-internal",
    Layout.COMMERCIAL: "rt-layout-commercial",
}
_LANG_ATTR = {"ru": "ru", "uz": "uz", "en": "en"}


def e(text: str) -> str:
    """Экранирование всего, что попадает в HTML из данных; управляющие символы вычищаются."""
    return escape(clean_text(str(text)), quote=True)


@dataclass(frozen=True)
class HtmlOptions:
    page_numbers: bool
    highlight_missing: bool = True
    draft: bool = False  # проект (ADR-0024 п. 4): знак, «без номера», подпись без печати


class _Writer:
    def __init__(self, lang: Lang, options: HtmlOptions, meta: DocumentMeta | None = None) -> None:
        self.lang = lang
        self.options = options
        self.meta = meta or DocumentMeta()
        self.out: list[str] = []
        self.grid_sign = False  # сетка документа: подпись одной стороны — одним рядом (стандарт §4, Б3)

    def w(self, *parts: str) -> None:
        self.out.extend(parts)

    def t(self, text: str) -> str:
        """Текст бланка с типографикой языка документа (кавычки, тире, неразрывные пробелы), экранированный."""
        return e(tidy(text, self.lang))

    def addr(self, text: str) -> str:
        """Адрес: типографика и склейка внутри элементов между запятыми (строка рвётся только по запятой)."""
        return e(address(text, self.lang))

    # ─── inline ──────────────────────────────────────────────────────────────────────────────────

    def inline(self, nodes: Sequence[Mapping[str, Any]]) -> None:
        for node in nodes:
            kind = node["type"]
            if kind == "hardBreak":
                self.w("<br>")
            elif kind == "text":
                self.text(node)

    def text(self, node: Mapping[str, Any]) -> None:
        if node.get("_missing"):
            body = f"[{e(node['text'])}]" if self.options.highlight_missing else _BLANK
            cls = "rt-var rt-var-missing" if self.options.highlight_missing else "rt-var"
            content = f'<span class="{cls}">{body}</span>'
        elif node.get("_var"):
            content = f'<span class="rt-var">{e(node["text"])}</span>'
        elif any(m.get("type") == "code" for m in node.get("marks") or ()):
            content = e(node["text"])
        else:
            content = self.t(node["text"])
        for mark in reversed(node.get("marks") or ()):
            content = self.mark(mark, content)
        self.w(content)

    def mark(self, mark: Mapping[str, Any], content: str) -> str:
        kind = mark["type"]
        if kind == "bold":
            return f"<strong>{content}</strong>"
        if kind == "italic":
            return f"<em>{content}</em>"
        if kind == "underline":
            return f"<u>{content}</u>"
        if kind == "code":
            return f'<code class="rt-code">{content}</code>'
        if kind == "link":
            href = str(mark.get("attrs", {}).get("href", ""))
            return f'<a href="{e(href)}">{content}</a>' if _SAFE_HREF.match(href) else content
        return content

    # ─── блоки ───────────────────────────────────────────────────────────────────────────────────

    def blocks(self, nodes: Sequence[Mapping[str, Any]]) -> None:
        for node in nodes:
            self.block(node)

    def block(self, node: Mapping[str, Any]) -> None:
        kind = node["type"]
        attrs = node.get("attrs") or {}
        if kind == "paragraph":
            note = ' class="rt-note"' if attrs.get("variant") == "note" else ""
            align = _align(attrs)
            if note and align:
                align = align.replace('class="', 'class="rt-note ', 1)
                note = ""
            self.w(f"<p{note}{align}>")
            self.inline(node.get("content", ()))
            self.w("</p>")
        elif kind == "heading":
            level = int(attrs["level"])
            self.w(f"<h{level}{_align(attrs)}>")
            self.inline(node.get("content", ()))
            self.w(f"</h{level}>")
        elif kind in ("bulletList", "orderedList"):
            tag = "ul" if kind == "bulletList" else "ol"
            start = int(attrs.get("start", 1))
            self.w(f'<{tag} start="{start}">' if tag == "ol" and start != 1 else f"<{tag}>")
            for item in node["content"]:
                self.w("<li>")
                self.blocks(item["content"])
                self.w("</li>")
            self.w(f"</{tag}>")
        elif kind == "table":
            self.table(node)
        elif kind == "pageBreak":
            self.w('<div class="rt-pb"></div>')
        elif kind == "signature":
            self.signature(node)
        elif kind == "_block":
            self.locked_block(node)

    def table(self, node: Mapping[str, Any]) -> None:
        attrs = node.get("attrs") or {}
        variant = attrs.get("variant", "grid")
        if variant not in ("grid", "plain", "totals"):
            variant = "grid"
        rows: list[Mapping[str, Any]] = list(node["content"])
        head = 0
        for row in rows:
            if all(cell["type"] == "tableHeader" for cell in row["content"]):
                head += 1
            else:
                break
        if head == len(rows):
            head = 0  # таблица из одних заголовков — без повторяемой шапки
        self.w(f'<table class="rt-table rt-{variant}">')
        widths = attrs.get("columnWidths")
        if widths:
            total = sum(float(x) for x in widths) or 1.0
            self.w("<colgroup>")
            for width in widths:
                self.w(f'<col style="width: {float(width) * 100 / total:.3f}%">')
            self.w("</colgroup>")
        if head:
            self.w("<thead>")
            for row in rows[:head]:
                self.row(row)
            self.w("</thead>")
        self.w("<tbody>")
        for row in rows[head:]:
            self.row(row)
        self.w("</tbody></table>")

    def row(self, row: Mapping[str, Any]) -> None:
        emphasis = bool((row.get("attrs") or {}).get("emphasis"))
        self.w('<tr class="rt-em">' if emphasis else "<tr>")
        for cell in row["content"]:
            tag = "th" if cell["type"] == "tableHeader" else "td"
            attrs = cell.get("attrs") or {}
            classes = []
            if attrs.get("numeric"):
                classes.append("rt-num")
            if attrs.get("align") in ("center", "right"):
                classes.append(f"rt-al-{attrs['align']}")
            span = ""
            if int(attrs.get("colspan", 1)) > 1:
                span += f' colspan="{int(attrs["colspan"])}"'
            if int(attrs.get("rowspan", 1)) > 1:
                span += f' rowspan="{int(attrs["rowspan"])}"'
            cls = f' class="{" ".join(classes)}"' if classes else ""
            self.w(f"<{tag}{cls}{span}>")
            self.blocks(cell["content"])
            self.w(f"</{tag}>")
        self.w("</tr>")

    def signature(self, node: Mapping[str, Any]) -> None:
        parties: list[Mapping[str, Any]] = list(node["parties"])
        if self.grid_sign and len(parties) == 1:
            self.signature_row(node, parties[0])
            return
        self.w('<table class="rt-signature"><tr>')
        for i, party in enumerate([*parties, *([{}] if len(parties) == 1 else [])]):
            self.w("<td>")
            if party:
                if party.get("role"):
                    self.w(f'<div class="rt-sign-role">{self.field(party["role"])}</div>')
                if party.get("position"):
                    self.w(f"<div>{self.field(party['position'])}</div>")
                # Основание полномочия подписи (SIGN-3, ADR-0024 п. 5): устав — без отметки
                basis = party.get("basis") or (self.meta.basis_text if i == 0 else None)
                if basis:
                    basis_html = self.field(basis) if isinstance(basis, tuple) else e(basis)
                    self.w(f'<div class="rt-sign-basis">{basis_html}</div>')
                self.w('<div class="rt-sign-line"></div>')
                name = self.field(party["name"]) if party.get("name") else ""
                self.w(f'<div class="rt-sign-caption">{e(SIGN[self.lang])}{" · " + name if name else ""}</div>')
                if node.get("stamp") and not self.options.draft:
                    self.w(f'<div class="rt-stamp">{e(STAMP[self.lang])}</div>')
            self.w("</td>")
        self.w("</tr></table>")

    def signature_row(self, node: Mapping[str, Any], party: Mapping[str, Any]) -> None:
        """Подпись одной стороны (стандарт §4 п. 4, три состояния): строка-обращение (`meta.closing`) и
        1. «без места подписи» — умолчание: ниже должность, ниже имя полужирным, слева, плотно; ни места, ни «М. П.»;
        2. «место для подписи и печати» — только если вызывающий просит (`sign_place`): в одну строку должность · место
           подписи (~45 мм) · имя, «М. П.», если тело его просит (`stamp`);
        3. «подписано в системе» — отметка в тонкой рамке без картинки (состояние 2 с рамкой вместо места).
        Должность и имя — как записаны у подписанта, без названия компании. QR проверки здесь нет — он в подвале."""
        lang, meta, draft = self.lang, self.meta, self.options.draft
        signed = not draft and bool(meta.signed_text)
        self.w('<div class="rt-sign-wrap">')
        if meta.closing:
            self.w(f'<div class="rt-regards">{self.t(meta.closing)}</div>')
        if not signed and not node.get("sign_place"):
            self.w('<div class="rt-sign-compact">')
            if party.get("position"):
                self.w(f"<div>{self.field(party['position'])}</div>")
            if party.get("name"):
                self.w(f'<div class="rt-strong">{self.field(party["name"])}</div>')
            self.w("</div></div>")
            return
        self.w('<table class="rt-sign-row"><tr><td class="rt-sign-who">')
        if party.get("position"):
            self.w(self.field(party["position"]))
        self.w('</td><td class="rt-sign-mark">')
        if signed:
            self.w(
                f'<div class="rt-sign-stamp"><div class="rt-strong">{e(grid_label("signed", lang))}</div>'
                f"<div>{e(meta.signed_text or '')}</div></div>"
            )
            basis = party.get("basis") or meta.basis_text
            if basis:
                self.w(
                    f'<div class="rt-sign-basis">{self.field(basis) if isinstance(basis, tuple) else e(basis)}</div>'
                )
        elif node.get("stamp") and not draft:
            self.w(f'<div class="rt-stamp-mark">{e(STAMP[lang])}</div>')
        self.w('</td><td class="rt-sign-name">')
        if party.get("name"):
            self.w(f'<span class="rt-strong">{self.field(party["name"])}</span>')
        self.w("</td></tr></table></div>")

    def field(self, value: tuple[str, bool]) -> str:
        text, missing = value
        if missing:
            return f'<span class="rt-var-missing">[{e(text)}]</span>' if self.options.highlight_missing else _BLANK
        return e(text)

    def locked_block(self, node: Mapping[str, Any]) -> None:
        # Класс — только из фиксированного набора: код блока в разметку не попадает.
        classes = ["rt-block"]
        if node.get("keep"):
            classes.append("rt-keep")
        if node.get("missing"):
            classes.append("rt-block-missing")
            self.w(f'<div class="{" ".join(classes)}">{e(MISSING_BLOCK[self.lang].format(label=node["label"]))}</div>')
            return
        self.w(f'<div class="{" ".join(classes)}">')
        self.blocks(node["content"])
        self.w("</div>")


def _align(attrs: Mapping[str, Any]) -> str:
    align = attrs.get("textAlign")
    return f' class="rt-al-{align}"' if align in ("left", "center", "right", "justify") else ""


def _letterhead(w: _Writer, letterhead: Letterhead, meta: DocumentMeta, layout: Layout) -> None:
    lang = w.lang
    if layout is Layout.INTERNAL:
        w.w('<div class="rt-int-head">')
        w.w(f'<div class="rt-company">{e(letterhead.company_name)}</div>')
        w.w("</div>")
        return
    w.w('<header><table class="rt-brand"><tr>')
    if letterhead.logo is not None:
        w.w(f'<td class="rt-logo"><img src="{LOGO_URL}" alt=""></td>')
    w.w(f'<td><div class="rt-company">{e(letterhead.company_name)}</div>')
    if letterhead.requisites:
        w.w(f'<div class="rt-req">{"<br>".join(e(line) for line in letterhead.requisites)}</div>')
    w.w("</td>")
    if layout is Layout.COMMERCIAL and w.options.draft:
        w.w(f'<td class="rt-docid"><div class="rt-docno-draft">{e(NO_NUMBER[lang])}</div></td>')
    elif layout is Layout.COMMERCIAL and (meta.number or meta.date):
        w.w('<td class="rt-docid">')
        if meta.number:
            w.w(f'<div class="rt-docno">{e(meta.number)}</div>')
        if meta.date:
            w.w(f"<div>{e(format_date(meta.date, lang))}</div>")
        w.w("</td>")
    w.w('</tr></table><div class="rt-rule"></div></header>')


def _letter_meta(w: _Writer, meta: DocumentMeta, layout: Layout) -> None:
    if layout is Layout.COMMERCIAL:
        return
    lang = w.lang
    draft = w.options.draft
    left = (
        NO_NUMBER[lang]
        if draft
        else number_line(lang, meta.number, format_date(meta.date, lang, long=False) if meta.date else None)
    )
    if not (left or meta.reply_to or meta.addressee):
        return
    w.w('<table class="rt-letter-meta"><tr><td>')
    if left:
        number_html = e(left)
        if draft:
            number_html = f'<span class="rt-docno-draft">{number_html}</span>'
        elif meta.number:
            # Номер документа — бегущий колонтитул со 2-й страницы (string-set на .rt-docno)
            ref_label = meta.number
            if meta.verification_code:
                ref_label = f"{meta.number} · {VERIFY_CODE[lang]}{meta.verification_code}"
            number_html = number_html.replace(
                e(meta.number), f'<span class="rt-docno-inline">{e(meta.number)}</span>', 1
            )
            number_html += f'<span class="rt-running-docref">{e(ref_label)}</span>'
        w.w(f"<div>{number_html}</div>")
    if not draft and meta.verification_code:
        code_html = f"<strong>{e(meta.verification_code)}</strong>"
        w.w(f'<div class="rt-verify-code-inline">{e(VERIFY_CODE[lang])}{code_html}</div>')
    if meta.reply_to:
        w.w(f"<div>{e(REPLY_TO[lang] + meta.reply_to)}</div>")
    w.w('</td><td class="rt-addressee">')
    w.w("<br>".join(e(line) for line in meta.addressee))
    w.w("</td></tr></table>")


def identity_grid(meta: DocumentMeta, layout: Layout) -> bool:
    """Сетка документа (стандарт документов §4) — у письма, служебной записки и коммерческих документов, когда задан
    вид документа. Служебная записка (`internal`) — тот же лист, но компактный: без окна, без подвала из колонок."""
    return bool(meta.kind_label)


def _info_rows(w: _Writer, rows: Sequence[InfoRow], css_class: str = "rt-info") -> None:
    w.w(f'<table class="{css_class}">')
    for row in rows:
        value = f'<span class="rt-code">{e(row.value)}</span>' if row.code else w.t(row.value)
        w.w(f'<tr><th scope="row">{w.t(row.label)}</th><td>{value}</td></tr>')
    w.w("</table>")


def _brand(w: _Writer, letterhead: Letterhead) -> None:
    if letterhead.logo is not None:
        w.w(f'<img class="rt-id-logo" src="{LOGO_URL}" alt="">')
    else:
        w.w(f'<div class="rt-company">{w.t(letterhead.company_name)}</div>')


def _identity_head(w: _Writer, letterhead: Letterhead, meta: DocumentMeta, layout: Layout) -> None:
    """Первая страница: знак слева и вид документа справа; ниже — окно адресата слева, инфоблок справа."""
    w.w('<header class="rt-id"><table class="rt-id-top"><tr><td class="rt-id-brand">')
    _brand(w, letterhead)
    w.w(f'</td><td class="rt-id-kind">{w.t(meta.kind_label or "")}</td></tr></table>')
    w.w('<table class="rt-id-main"><tr><td class="rt-id-left">')
    internal = layout is Layout.INTERNAL
    if meta.window and not internal and (meta.addressee or letterhead.return_address):
        w.w('<div class="rt-id-window">')
        if letterhead.return_address:
            w.w(f'<div class="rt-id-return">{w.addr(letterhead.return_address)}</div>')
        if meta.addressee:
            w.w(f'<div class="rt-id-to">{e(grid_label("to", w.lang))}</div>')
        for index, line in enumerate(meta.addressee):
            if index == meta.addressee_strong:
                w.w(f'<div class="rt-id-addr rt-strong">{w.t(line)}</div>')
            else:
                w.w(f'<div class="rt-id-addr">{w.addr(line)}</div>')
        w.w("</div>")
    w.w('</td><td class="rt-id-right">')
    if meta.info:
        _info_rows(w, meta.info, "rt-info rt-info-box")
    w.w("</td></tr></table></header>")


def _identity_running(w: _Writer, letterhead: Letterhead, meta: DocumentMeta, layout: Layout) -> None:
    """Бегущие элементы сетки: шапка со 2-й страницы (знак и первые две строки инфоблока) и подвал из колонок."""
    w.w('<div class="rt-runhead"><table class="rt-id-top"><tr><td class="rt-id-brand">')
    _brand(w, letterhead)
    w.w('</td><td class="rt-id-rhinfo">')
    _info_rows(w, meta.info[:2], "rt-info rt-info-box")
    w.w("</td></tr></table></div>")
    internal = layout is Layout.INTERNAL
    columns = [] if internal else list(letterhead.footer_columns)
    if not columns and letterhead.footer and not internal:
        columns = [FooterColumn(lines=tuple(letterhead.footer))]
    url = _verify_url(meta)
    qr = bool(url) and not w.options.draft
    w.w('<div class="rt-idfoot">')
    if w.options.page_numbers:
        w.w('<div class="rt-pn"></div>')
    w.w('<table class="rt-foot"><tr><td class="rt-foot-main">')
    if internal:
        # Служебная записка: без реквизитов компании — «Внутренний документ · код проверки» (стандарт §4)
        note = grid_label("internal_note", w.lang)
        if meta.verification_code and not w.options.draft:
            note += f" · {grid_label('verify', w.lang)} {meta.verification_code}"
        w.w(f'<div class="rt-id-note">{w.t(note)}</div>')
    if columns:
        sized = [_foot_column(w, column, index) for index, column in enumerate(columns)]
        widths = _foot_widths([(need, wish, longest) for _, need, wish, longest in sized])
        # второй проход: склейки ставятся по настоящей ширине колонки
        rendered = [_foot_column(w, column, index, widths[index]) for index, column in enumerate(columns)]
        w.w('<table class="rt-fcols"><colgroup>')
        w.w("".join(f'<col style="width: {width:.2f}%">' for width in widths))
        w.w("</colgroup><tr>")
        for html, *_ in rendered:
            w.w(f"<td>{html}</td>")
        w.w("</tr></table>")
    if qr:
        w.w(f'<div class="rt-foot-verify">{e(grid_label("verify_line", w.lang))}: ')
        w.w(f'<span class="rt-code">{e(_verify_line(url, meta.verification_code))}</span></div>')
    w.w("</td>")
    if qr:
        # Подлинность (Б3): QR 14 мм в подвале каждой страницы; адрес и код проверки — те же, что выдавались прежде.
        w.w(f'<td class="rt-foot-qr">{generate_qr_svg(url)}</td>')
    w.w("</tr></table></div>")


# Метка перед номером («ИНН», «STIR», «Acc.», «Reg. No.») — из подписей подвала всех языков, второго списка нет.
_FOOT_LABEL_NUMBER = re.compile(
    r"(?<![\w.])("
    + "|".join(
        re.escape(label).replace(r"\ ", "[  ]")
        for label in sorted(
            {value for names in FOOTER_LABELS.values() for value in names.values()}, key=len, reverse=True
        )
    )
    + r"|факс:?)[  ](?=[\d+])",
    re.IGNORECASE,
)
_W = r"[^\W\d_]"  # буква любого алфавита
_NUM = (
    rf"\d{{1,4}}{_W}?(?:/\d{{1,4}}{_W}?)?(?:-{_W}+)?"  # 47, 47/33, 12А, 12A/3, 108/2Б, 12-uy (индекс — 6 цифр, не дом)
)
# Часть адреса «дом»: «47/33», «12А корп. 3», «д. 12А», «12A/3 korpus 2»; индекс («100000 Ташкент») — не дом.
_FOOT_HOUSE_PART = re.compile(rf"(?:{_W}+\.?[  ])?{_NUM}(?:[  ]{_W}+\.?[  ]?{_NUM})?")
_UP, _LOW = "А-ЯЁA-ZÖĞŞÇ", "а-яёa-zöğşç"
_FOOT_INITIALS = re.compile(rf"(?<!:) (?=[{_UP}]\.)|(?<=\b[{_UP}]\.) (?=[{_UP}][{_LOW}])")
_FOOT_DIGIT_GAP = re.compile(r"(?<=\d) (?=\d)")
_FOOT_URLISH = re.compile(r"[A-Za-z0-9][@./][A-Za-z0-9]")

_FOOT_PT = 6.5  # кегль подвала
_FOOT_CELL_PAD_MM = 2.6
_FOOT_AREA_MM = 158.0  # колонки подвала книжного листа: 175 мм поля минус QR; без QR или на альбомном — только шире
_FOOT_MIN_COL_MM = 11.0  # уже колонка не бывает
_FOOT_WORD_CAP_MM = _FOOT_AREA_MM / 5  # слову (без склейки) колонка гарантирует не больше доли пяти колонок


def _share(mm: float) -> float:
    return (mm * 1.02 + _FOOT_CELL_PAD_MM) / _FOOT_AREA_MM * 100  # +2 %: запас на округление


@lru_cache(maxsize=2)
def _font(bold: bool) -> tuple[dict[int, str], Any, int, dict[str, str]]:
    """Шрифт подвала: таблица знаков, ширины, единиц на em и замены `tnum` (CSS включает `tabular-nums`)."""
    from fontTools.ttLib import TTFont

    font = TTFont(Path(__file__).parent / "fonts" / ("Inter-Bold.ttf" if bold else "Inter-Regular.ttf"))
    gsub = font["GSUB"].table
    tabular: dict[str, str] = {}
    for record in gsub.FeatureList.FeatureRecord:
        if record.FeatureTag == "tnum":
            for index in record.Feature.LookupListIndex:
                for sub in gsub.LookupList.Lookup[index].SubTable:
                    tabular.update(getattr(getattr(sub, "ExtSubTable", sub), "mapping", {}) or {})
    return font.getBestCmap(), font["hmtx"], font["head"].unitsPerEm, tabular


def _width(token: str, *, bold: bool = False) -> float:
    """Ширина куска в мм при 6,5 pt: по ширинам знаков шрифта пакета (Inter) с табличными цифрами, как их верстает
    CSS; без кернинга (запас — в `_share`)."""
    cmap, hmtx, em, tabular = _font(bold)
    units = 0.0
    for char in token:
        glyph = cmap.get(ord(char))
        units += hmtx[tabular.get(glyph, glyph)][0] if glyph else em * 0.55
    return units / em * _FOOT_PT * 25.4 / 72


def _foot_widths(columns: Sequence[tuple[tuple[float, float], float, float]]) -> list[float]:
    """Ширины колонок подвала, %, по ((слово, склеенный кусок), желание, длина строки), мм.

    Минимум — то, что нужно неразрывным кускам колонки: слову, номеру, «ул. X». Свободное место делится поровну между
    колонками, у которых есть желание (весь кусок в одну строку), пока каждая не получит своё; остаток — пропорционально
    длине строк. Минимумов больше, чем места, — сперва сжимаются слова (номер и склеенное держатся), потом всё
    пропорционально."""
    minimum = [_share(max(word, hard)) for (word, hard), _, _ in columns]
    total = sum(minimum)
    if total >= 100:
        floor = [min(m, _share(hard)) for m, ((_, hard), _, _) in zip(minimum, columns, strict=True)]
        room = total - sum(floor)
        if sum(floor) < 100 and room > 0:
            t = (100 - sum(floor)) / room
            return [f + (m - f) * t for m, f in zip(minimum, floor, strict=True)]
        return [100 * value / sum(floor) for value in floor]
    want = [max(_share(wish) - m, 0.0) for m, (_, wish, _) in zip(minimum, columns, strict=True)]
    given = [0.0] * len(columns)
    spare = 100 - total
    active = [i for i, extra in enumerate(want) if extra > 1e-9]
    while spare > 1e-9 and active:
        step = min(spare / len(active), min(want[i] - given[i] for i in active))
        for i in active:
            given[i] += step
        spare -= step * len(active)
        active = [i for i in active if want[i] - given[i] > 1e-9]
    lines = [longest or 1.0 for _, _, longest in columns]
    return [m + g + spare * line / sum(lines) for m, g, line in zip(minimum, given, lines, strict=True)]


def _fits(piece: str, share: float) -> bool:
    """Кусок помещается в колонку шириной `share` % (мера та же, что при расчёте ширин колонок)."""
    return share > 0 and _share(_width(piece)) <= share


def _nowrap(piece: str, share: float) -> str:
    """Кусок неразрывный, только если он помещается в колонку: иначе он вылез бы за ячейку."""
    return f'<span class="rt-nw">{e(piece)}</span>' if _fits(piece, share) else e(piece)


def _need(atom: str, bold: bool) -> tuple[float, float]:
    """Сколько места колонка обязана дать неделимому куску: (слову, склеенному куску). Склеенному неразрывными пробелами
    — всё; слову — не больше доли колонки (длиннее — рвётся где придётся)."""
    width = _width(atom, bold=bold)
    return (0.0, width) if NBSP in atom else (min(width, _FOOT_WORD_CAP_MM), 0.0)


def _token(token: str, share: float, bold: bool) -> tuple[str, tuple[float, float], float]:
    """Слово строки: HTML, необходимая ширина (мм) и желаемая — весь кусок целиком.

    Неделимо слово целиком, пока оно не шире доли колонки, дальше — куски между дефисами; у почты и сайта ещё и между
    «@», «.», «/» (там строка рвётся через `<wbr>`). Кусок
    целиком в `nowrap`, если помещается в колонку, иначе рвётся по своим местам разрыва, и только они."""
    urlish = bool(_FOOT_URLISH.search(token)) and bool(re.search(r"[A-Za-z]", token)) and NBSP not in token
    chunks = [c for c in re.split(r"(?<=[@./])", token) if c] if urlish else [token]
    atoms = [
        a
        for chunk in chunks
        for a in (re.split(r"(?<=-)", chunk) if _width(chunk, bold=bold) > _FOOT_WORD_CAP_MM else [chunk])
        if a
    ]
    needs = [_need(a, bold) for a in atoms]
    need = (max(n[0] for n in needs), max(n[1] for n in needs))
    flexible = urlish or "-" in token
    if not flexible:
        return e(token), need, 0.0
    wish = _width(token, bold=bold)
    if _fits(token, share):
        return _nowrap(token, share), need, wish
    return "<wbr>".join(_nowrap(chunk, share) for chunk in chunks), need, wish


def _soft_address(text: str, share: float) -> tuple[str, float]:
    """Адрес: «последнее слово, дом» и часть адреса целиком склеиваются, только если помещаются в колонку шириной
    `share` %; нет — рвутся по пробелам, номер дома целиком уходит на строку ниже. Неразрывные пробелы не трогаются,
    запятая остаётся у слова слева. Возвращает текст и ширину желаемого куска (мм)."""
    parts = [part for part in text.split(", ") if part]
    out: list[str] = []
    wish = 0.0
    index = 0
    while index < len(parts):
        part = parts[index]
        index += 1
        if _FOOT_HOUSE_PART.fullmatch(part):  # дом без улицы слева: склеен внутри
            out.append(part.replace(" ", NBSP))
            continue
        whole_part = part.replace(" ", NBSP)
        wish = max(wish, _width(whole_part))
        alone = whole_part if _fits(whole_part, share) else part
        if index >= len(parts) or not _FOOT_HOUSE_PART.fullmatch(parts[index]):
            out.append(alone)
            continue
        house = parts[index].replace(" ", NBSP)
        index += 1
        words = part.split(" ")
        last = words[-1]
        cut = last.rsplit("-", 1)
        options: list[tuple[str, str | None]] = [(whole_part, None), (last, " ".join(words[:-1]))]
        if len(cut) == 2:
            options.append((cut[1], " ".join([*words[:-1], cut[0] + "-"])))
        wish = max(wish, _width(f"{last},{NBSP}{house}"))
        for tail, head in options:
            piece = f"{tail},{NBSP}{house}"
            if _fits(piece, share):
                glue = "" if head is None or not head else head + ("" if head.endswith("-") else " ")
                out.append(piece if head is None else f"{glue}{piece}")
                break
        else:
            out.append(f"{alone}, {house}")
    return ", ".join(out), wish


def _foot_line(
    w: _Writer, line: str, *, postal: bool, share: float = 0.0, bold: bool = False
) -> tuple[str, tuple[float, float], float]:
    """Строка подвала: HTML, необходимая и желаемая ширина (мм) — для ширины колонки `share` % (0 — первый проход:
    склейки по месту не ставятся).

    Всегда склеены неразрывными пробелами: метка с номером, инициалы, «ул.» и «г.» со следующим словом, номер дома
    («12А корп. 3»). Остальное — «слово, дом», часть адреса, слово с дефисом, кусок почты — склеивается, только если
    помещается в колонку; внутри слова из букв и цифр строка не рвётся."""
    text = tidy(line, w.lang)
    text = _FOOT_INITIALS.sub(NBSP, text)
    text = _FOOT_DIGIT_GAP.sub(NBSP, _FOOT_LABEL_NUMBER.sub(lambda m: m.group(1).replace(" ", NBSP) + NBSP, text))
    wish = 0.0
    if postal:
        text, wish = _soft_address(text, share)
    out = []
    need = (0.0, 0.0)
    for token in text.split(" "):
        html, token_need, token_wish = _token(token, share, bold)
        out.append(html)
        need, wish = (max(need[0], token_need[0]), max(need[1], token_need[1])), max(wish, token_wish)
    return " ".join(out), need, wish


def _foot_column(
    w: _Writer, column: FooterColumn, index: int, share: float = 0.0
) -> tuple[str, tuple[float, float], float, float]:
    """Колонка подвала: HTML и ((слово, склеенный кусок), желание, длина строки) — всё в мм — для ширины колонок."""
    parts: list[str] = []
    need = (0.0, 0.0)
    wish = longest = 0.0
    if column.title:
        title, need, wish = _foot_line(w, column.title, postal=False, share=share, bold=True)
        parts.append(f'<div class="rt-strong">{title}</div>')
        wish, longest = max(wish, _width(column.title, bold=True)), _width(column.title, bold=True)
    for line in column.lines:
        html, line_need, line_wish = _foot_line(w, line, postal=not index, share=share)
        parts.append(f"<div>{html}</div>")
        need = (max(need[0], line_need[0]), max(need[1], line_need[1]))
        wish, longest = max(wish, line_wish), max(longest, _width(line))
    need = (max(need[0], _FOOT_MIN_COL_MM), need[1])
    return "".join(parts), need, max(wish, *need), longest


def _verify_url(meta: DocumentMeta) -> str:
    """Адрес проверки документа для QR: заданный вызывающим либо по коду (как прежде, ADR-0024 п. 5)."""
    return meta.verification_url or (
        f"https://cabinet.railtech.uz/v/{meta.verification_code}" if meta.verification_code else ""
    )


def _verify_line(url: str, code: str | None) -> str:
    """«адрес / код»: адрес без схемы; код дописывается, когда его нет в самом адресе."""
    shown = re.sub(r"^https?://", "", url)
    return f"{shown} / {code}" if code and code not in shown else shown


def _render_verification_block(w: _Writer, meta: DocumentMeta) -> None:
    """Блок проверки подлинности с QR-кодом на последней странице (ADR-0024 п. 5)."""
    lang = w.lang
    url = _verify_url(meta)
    if not url:
        return
    qr_svg = generate_qr_svg(url)
    w.w('<div class="rt-verify-block">')
    w.w(f'<div class="rt-verify-qr">{qr_svg}</div>')
    w.w('<div class="rt-verify-info">')
    w.w(f'<div class="rt-verify-title">{e(meta.qr_caption or VERIFY_QR_NOTE[lang])}</div>')
    if meta.verification_code:
        w.w(f'<div class="rt-verify-code">{e(VERIFY_CODE[lang])}<strong>{e(meta.verification_code)}</strong></div>')
    if not meta.qr_caption:
        w.w(f'<div class="rt-verify-url">{e(url)}</div>')
    w.w("</div></div>")


def build_html(
    content: Sequence[Node],
    *,
    lang: Lang,
    letterhead: Letterhead,
    meta: DocumentMeta,
    setup: PageSetup,
    options: HtmlOptions,
) -> str:
    """HTML всего документа: бланк, реквизиты, тело, подписи, колонтитулы."""
    w = _Writer(lang, options, meta=meta)
    layout = setup.layout
    title = meta.title or letterhead.company_name
    w.w(f'<!DOCTYPE html><html lang="{_LANG_ATTR[lang]}"><head><meta charset="utf-8"><title>{e(title)}</title>')
    css = stylesheet(
        setup,
        letterhead,
        lang,
        page_numbers=options.page_numbers,
        draft=options.draft,
        grid=identity_grid(meta, layout),
    )
    w.w(f"<style>{css}")
    w.w(".rt-docno-inline { string-set: rtdocref content(); }</style></head>")
    w.w(f'<body class="{_LAYOUT_CLASS[layout]}">')
    if options.draft:
        # position: fixed — WeasyPrint повторяет знак на каждой странице.
        w.w(f'<div class="rt-draft-mark">{e(DRAFT_MARK[lang])}</div>')
    grid = identity_grid(meta, layout)
    if grid:
        # Бегущие элементы — в начале потока: действуют с первой страницы (шапка — со второй, правило @page :first).
        _identity_running(w, letterhead, meta, layout)
        if setup.orientation is Orientation.PORTRAIT:
            # Метки сгиба 105 и 210 мм и дырокола 148,5 мм на левом краю каждой страницы (position: fixed).
            w.w('<div class="rt-fold rt-fold-1"></div><div class="rt-fold rt-hole"></div>')
            w.w('<div class="rt-fold rt-fold-2"></div>')
        _identity_head(w, letterhead, meta, layout)
        w.grid_sign = True
    else:
        if layout is Layout.COMMERCIAL and letterhead.footer:
            # Бегущий подвал — в начале потока: значение действует с первой страницы до последней.
            w.w(f'<div class="rt-footer">{"<br>".join(e(line) for line in letterhead.footer)}</div>')
        _letterhead(w, letterhead, meta, layout)
        _letter_meta(w, meta, layout)
    if meta.title:
        w.w(f'<h1 class="rt-title">{w.t(meta.title)}</h1>')
    w.w('<main class="rt-body">')
    w.blocks(content)
    if not grid and not options.draft and (meta.verification_code or meta.verification_url):
        _render_verification_block(w, meta)
    if grid and meta.executor:
        # В сетке подвал занят колонками: «Исполнитель» — последней строкой потока, над подвалом последней страницы.
        w.w(f'<div class="rt-id-executor">{e(EXECUTOR[lang] + meta.executor)}</div>')
    w.w("</main>")
    if meta.executor and layout is not Layout.COMMERCIAL and not grid:
        # Бегущий элемент в конце потока: появляется только на последней странице (внизу слева).
        w.w(f'<div class="rt-executor">{e(EXECUTOR[lang] + meta.executor)}</div>')
    w.w("</body></html>")
    return "".join(w.out)

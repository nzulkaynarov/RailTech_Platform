"""The status line («draft», «awaiting signature») keeps its own place: on every page it touches nothing else.

Positions come from the rendered layout: the line is one rotated text box, the rest are text and images of the page,
margin boxes (running head, footer, page number) included.
"""

from __future__ import annotations

import io
from dataclasses import replace
from typing import Any

import pytest
from pypdf import PdfReader
from weasyprint.formatting_structure import boxes

from rt_docs.deadline import Deadline
from rt_docs.labels import DRAFT_FOOTER, SIGNING_NOTE
from rt_docs.model import DocumentMeta, Lang, Layout, Letterhead, Logo
from rt_docs.pdf import measure, prepare, render_pdf
from tests import samples

Rect = tuple[float, float, float, float]

NAME = "ООО «Демо Индустриальные Поставки»"
HEADS = {
    "name": replace(samples.GRID_LETTERHEAD, company_name=NAME),
    "wide-logo": replace(samples.GRID_LETTERHEAD, company_name=NAME, logo=Logo(samples.png(400, 80), "image/png")),
    "narrow-logo": replace(samples.GRID_LETTERHEAD, company_name=NAME, logo=Logo(samples.png(80, 96), "image/png")),
}
#: With a document kind the sheet is the grid one; without it, the former letterhead.
SHEETS = {"grid": samples.GRID_META, "letterhead": replace(samples.GRID_META, kind_label=None, info=())}


def _body(lang: Lang) -> dict[str, Any]:
    return samples.body([samples.para("Поставка по договору. " * 400)], lang=lang)


def _classes(box: Any) -> str:
    element = getattr(box, "element", None)
    return str(element.get("class", "")) if element is not None and hasattr(element, "get") else ""


def _rect(box: Any) -> Rect:
    x, y = box.position_x, box.position_y
    return x, y, x + box.margin_width(), y + box.margin_height()


def _page_rects(page_box: Any) -> tuple[list[Rect], list[Rect]]:
    """Rectangles of the status line (as seen after its quarter turn) and of everything else printed on the page."""
    skip: set[int] = set()
    status: list[Rect] = []
    for box in page_box.descendants():
        names = _classes(box).split()
        if "rt-status" in names and not isinstance(box, boxes.TextBox | boxes.LineBox):
            cx = box.border_box_x() + box.border_width() / 2
            cy = box.border_box_y() + box.border_height() / 2
            for child in box.descendants():
                skip.add(id(child))
                if isinstance(child, boxes.TextBox):
                    x0, y0, x1, y1 = _rect(child)
                    status.append((cx + y0 - cy, cy - (x1 - cx), cx + y1 - cy, cy - (x0 - cx)))
        elif "rt-draft-mark" in names:
            skip.update(id(child) for child in box.descendants())
    others = [
        _rect(box)
        for box in page_box.descendants()
        if id(box) not in skip and isinstance(box, boxes.TextBox | boxes.ReplacedBox)
    ]
    return status, others


def _meet(a: Rect, b: Rect) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


@pytest.mark.parametrize("mode", ["draft", "signing"])
@pytest.mark.parametrize("head", list(HEADS))
@pytest.mark.parametrize("sheet", list(SHEETS))
@pytest.mark.parametrize("lang", ["ru", "uz", "en"])
def test_status_line_touches_nothing_on_any_page(sheet: str, head: str, lang: Lang, mode: str) -> None:
    letterhead: Letterhead = HEADS[head]
    meta: DocumentMeta = SHEETS[sheet]
    flags: dict[str, Any] = {mode: True}
    prepared = prepare(_body(lang), letterhead=letterhead, layout=Layout.COMMERCIAL, meta=meta, **flags)
    document = measure(prepared, None, Deadline(None)).document
    assert len(document.pages) >= 2
    places = []
    for number, page in enumerate(document.pages, start=1):
        status, others = _page_rects(page._page_box)
        assert len(status) == 1, f"page {number}: {status}"
        line = status[0]
        assert line[0] >= 0 and line[1] >= 0 and line[2] <= page.width and line[3] <= page.height
        assert [r for r in others if _meet(line, r)] == [], f"page {number}"
        places.append(tuple(round(v, 1) for v in line))
    assert len(set(places)) == 1, "the same place on every page"


@pytest.mark.parametrize("sheet", list(SHEETS))
def test_status_line_is_printed_on_each_page_and_moves_nothing(sheet: str) -> None:
    def pages(**mode: Any) -> list[str]:
        result = render_pdf(
            _body("ru"),
            letterhead=HEADS["wide-logo"],
            layout=Layout.COMMERCIAL,
            meta=SHEETS[sheet],
            **mode,
        )
        return [page.extract_text() for page in PdfReader(io.BytesIO(result.pdf)).pages]

    plain, signing, draft = pages(), pages(signing=True), pages(draft=True)
    assert len(signing) == len(plain)
    assert all(SIGNING_NOTE["ru"] in text for text in signing)
    assert all(DRAFT_FOOTER["ru"] in text for text in draft)
    assert not any(SIGNING_NOTE["ru"] in text or DRAFT_FOOTER["ru"] in text for text in plain)

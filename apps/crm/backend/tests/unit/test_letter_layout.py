"""LETTER-390-1: every HTML letter CRM builds reads on a phone of 390 px without side scrolling.

The same static check as ERP (`notifications/tests/test_letter_layout.py`): no fixed width wider
than a phone outside a scrolling block, data tables scroll inside their own block, long words and
links wrap.
"""

import re
from html.parser import HTMLParser

import pytest

from tests.unit.letter_cases import cases

#: 390 px of the phone minus the insets of the letter.
MAX_FIXED_PX = 360
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"}


def _style(attrs: dict[str, str | None]) -> dict[str, str]:
    pairs = (part.split(":", 1) for part in (attrs.get("style") or "").split(";") if ":" in part)
    return {name.strip().lower(): value.strip().lower() for name, value in pairs}


def _px(value: str) -> int:
    match = re.fullmatch(r"(\d+)(px)?( !important)?", value or "")
    return int(match.group(1)) if match else 0


class Layout(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stack: list[tuple[str, bool]] = []  # (tag, scrolls sideways)
        self.problems: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        named = dict(attrs)
        style = _style(named)
        scrolls = style.get("overflow-x", style.get("overflow")) in ("auto", "scroll")
        inside = scrolls or any(flag for _, flag in self.stack)
        if tag != "img" and not inside:
            self._widths(tag, named, style)
        if tag == "th" and not inside:
            self.problems.append("a data table outside a scrolling block")
        if tag not in VOID:
            self.stack.append((tag, scrolls))

    def handle_endtag(self, tag: str) -> None:
        while self.stack:
            if self.stack.pop()[0] == tag:
                return

    def _widths(self, tag: str, attrs: dict[str, str | None], style: dict[str, str]) -> None:
        for name in ("width", "min-width"):
            if _px(style.get(name, "")) > MAX_FIXED_PX:
                self.problems.append(f"<{tag}> style {name}:{style[name]}")
        # The attribute is for old clients; a percent width in the style with a limit overrides it.
        fluid = style.get("width", "").endswith("%") and "max-width" in style
        if _px(attrs.get("width") or "") > MAX_FIXED_PX and not fluid:
            self.problems.append(f'<{tag} width="{attrs["width"]}">')
        # Only a document number in the header keeps to one line: it is short.
        if style.get("white-space") == "nowrap" and attrs.get("class") != "rt-number":
            self.problems.append(f"<{tag}> white-space:nowrap")


def problems(html: str) -> list[str]:
    layout = Layout()
    layout.feed(html)
    return layout.problems


@pytest.mark.parametrize(("name", "html"), cases(), ids=[name for name, _ in cases()])
def test_a_letter_is_not_wider_than_a_phone(name: str, html: str) -> None:
    assert problems(html) == [], name
    assert "overflow-wrap:anywhere" in html, "long words and links do not wrap"
    assert "&nbsp;&middot;&nbsp;" not in html, "the contacts are one unbreakable line"


def test_the_check_sees_the_old_shell() -> None:
    old = '<table width="600" style="width:600px;max-width:100%"><tr><th>A</th></tr></table>'
    assert len(problems(old)) == 3

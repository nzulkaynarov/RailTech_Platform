"""LETTER-390-1: every file letter reads on a phone of 390 px without side scrolling.

A static check of the rendered HTML in the three languages with long values: no fixed width wider than
a phone outside a scrolling block, data tables scroll inside their own block, long words and links
wrap, the graphite button is marked to be full-width on a narrow screen.
"""

import re
from html.parser import HTMLParser

import pytest
from django.template.loader import render_to_string
from django.utils import translation

from notifications.tests.letter_cases import EMAILS, KEYS, cases

#: 390 px of the phone minus the insets of the letter.
MAX_FIXED_PX = 360
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"}


def _style(attrs: dict) -> dict[str, str]:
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

    def handle_starttag(self, tag: str, attrs_list: list) -> None:
        attrs = dict(attrs_list)
        style = _style(attrs)
        scrolls = style.get("overflow-x", style.get("overflow")) in ("auto", "scroll")
        inside = scrolls or any(flag for _, flag in self.stack)
        if tag != "img" and not inside:
            self._widths(tag, attrs, style)
        if tag == "th" and not inside:
            self.problems.append("a data table outside a scrolling block")
        if tag not in VOID:
            self.stack.append((tag, scrolls))

    def handle_endtag(self, tag: str) -> None:
        while self.stack:
            if self.stack.pop()[0] == tag:
                return

    def _widths(self, tag: str, attrs: dict, style: dict) -> None:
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


@pytest.mark.parametrize(
    "html, found",
    [
        ('<table width="600"></table>', 1),
        ('<table width="600" style="width:600px;max-width:100%"></table>', 2),
        ('<table width="600" style="width:100%; max-width:600px"></table>', 0),
        ('<div style="overflow-x:auto"><table width="900"><th>A</th></table></div>', 0),
        ("<table><tr><th>A</th></tr></table>", 1),
        ('<img width="600" src="x"><!--[if mso]><table width="600"><![endif]-->', 0),
    ],
)
def test_the_check_sees_a_fixed_width(html, found):
    assert len(problems(html)) == found


def test_every_letter_is_covered():
    letters = {path.name.removesuffix(".html") for path in EMAILS.glob("*.html")} - {"base"}
    assert letters - set(KEYS) == set()
    assert {key for _, key, _ in cases()} == set(KEYS)


@pytest.mark.parametrize("language", ["ru", "en", "uz"])
def test_no_letter_is_wider_than_a_phone(language):
    found = {}
    with translation.override(language):
        for name, key, context in cases():
            html = render_to_string(f"emails/{key}.html", context)
            wrong = problems(html)
            if "overflow-wrap:anywhere" not in html:
                wrong.append("long words and links do not wrap")
            buttons = len(re.findall(r"background-color:#0F172A;", html))
            if buttons and len(re.findall(r'class="rt-btn"', html)) != buttons:
                wrong.append("a button is not full-width on a phone")
            if wrong:
                found[name] = wrong
    assert found == {}

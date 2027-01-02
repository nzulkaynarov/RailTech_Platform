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
#: Characters that fit one line of that width: a longer run that may not wrap widens the letter.
MAX_UNBROKEN = 30
#: Boxes that count padding inside their width.
TABLE_BOXES = {"table", "tr", "td", "th"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"}


def _style(attrs: dict[str, str | None]) -> dict[str, str]:
    pairs = (part.split(":", 1) for part in (attrs.get("style") or "").split(";") if ":" in part)
    return {name.strip().lower(): value.strip().lower() for name, value in pairs}


def _full_width_selectors(html: str) -> list[list[str]]:
    """Selectors of the `<style>` blocks that set `width:100%`, as descendant chains."""
    css = " ".join(re.findall(r"<style>(.*?)</style>", html, re.S))
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [
        selector.split()
        for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)
        if re.search(r"(?<![-\w])width\s*:\s*100%", body)
        for selector in selectors.split(",")
    ]


def _matches(part: str, tag: str, classes: list[str]) -> bool:
    name, *wanted = part.split(".")
    return (not name or name == tag) and set(wanted) <= set(classes)


def _side_space(style: dict[str, str]) -> bool:
    """Horizontal padding or a border, which a percent width of a non-table box adds on top."""
    padding = style.get("padding", "0").replace("!important", "").split()
    sides = [padding[1 if len(padding) > 1 else 0], padding[3] if len(padding) > 3 else "0"]
    sides += [style.get("padding-left", "0"), style.get("padding-right", "0")]
    return any(_px(side) for side in sides) or style.get("border", "none") not in ("none", "0")


def _px(value: str) -> int:
    match = re.fullmatch(r"(\d+)(px)?( !important)?", value or "")
    return int(match.group(1)) if match else 0


class Layout(HTMLParser):
    def __init__(self, full_width: list[list[str]] | None = None) -> None:
        super().__init__()
        # (tag, classes, scrolls sideways, how its text wraps)
        self.stack: list[tuple[str, list[str], bool, str]] = []
        self.full_width = full_width or []
        self.problems: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        named = dict(attrs)
        style = _style(named)
        classes = (named.get("class") or "").split()
        scrolls = style.get("overflow-x", style.get("overflow")) in ("auto", "scroll")
        inside = scrolls or any(entry[2] for entry in self.stack)
        plain_box = (
            tag not in TABLE_BOXES and not inside and style.get("box-sizing") != "border-box"
        )
        if plain_box and _side_space(style) and self._is_full_width(tag, classes, style):
            self.problems.append(f"<{tag}> width:100% plus its own padding or border")
        if tag != "img" and not inside:
            self._widths(tag, named, style)
        if tag == "th" and not inside:
            self.problems.append("a data table outside a scrolling block")
        if tag not in VOID:
            self.stack.append((tag, classes, scrolls, self._wrapping(style)))

    def _is_full_width(self, tag: str, classes: list[str], style: dict[str, str]) -> bool:
        if style.get("width") == "100%":
            return True
        for *parents, own in self.full_width:
            ancestors = iter(self.stack)
            if _matches(own, tag, classes) and all(
                any(_matches(part, entry[0], entry[1]) for entry in ancestors) for part in parents
            ):
                return True
        return False

    def _wrapping(self, style: dict[str, str]) -> str:
        """`any` (may break inside a word), `word` or `never`; inherited unless the element says."""
        if style.get("white-space") == "nowrap":
            return "never"
        if style.get("word-break") in ("break-word", "break-all") or style.get("overflow-wrap") in (
            "anywhere",
            "break-word",
        ):
            return "any"
        if "normal" in (style.get("word-break"), style.get("overflow-wrap")):
            return "word"
        return self.stack[-1][3] if self.stack else "word"

    def handle_data(self, data: str) -> None:
        if not self.stack or any(entry[2] for entry in self.stack):
            return
        tag, mode = self.stack[-1][0], self.stack[-1][3]
        if mode == "any" or tag in ("style", "title", "script"):
            return
        text = " ".join(data.split())
        longest = len(text) if mode == "never" else max(map(len, text.split()), default=0)
        if longest > MAX_UNBROKEN:
            self.problems.append(f"<{tag}> {longest} characters that cannot wrap")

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
    layout = Layout(_full_width_selectors(html))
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


@pytest.mark.parametrize(
    "html",
    [
        f'<div style="word-break:normal">{"x" * 60}</div>',
        f'<span class="rt-number" style="white-space:nowrap">{"12 " * 20}</span>',
        '<style>.b { width:100% }</style><a class="b" style="padding:10px 20px">Go</a>',
    ],
)
def test_the_check_sees_what_widens_a_letter(html: str) -> None:
    assert len(problems(html)) == 1


def test_the_shell_holds_its_width_in_outlook() -> None:
    html = dict(cases())["crm_letter_full.ru"]
    assert html.count("<!--[if mso]>") == 2

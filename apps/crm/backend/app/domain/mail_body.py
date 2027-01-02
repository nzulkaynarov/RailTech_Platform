"""Structured letter body (`documents/body.schema.json`) -> the two parts of an e-mail.

The staff editor sends the ProseMirror-like tree; the sender needs a `text/plain` part and a
`text/html` part built from the SAME tree, so what the person formatted (headings, bold, italic,
underline, lists, tables, links) reaches the recipient and a link never loses its address. Only the
nodes and marks of the body schema are rendered, everything is escaped, and a link target must be
`http(s)`, `mailto` or `tel` - anything else is dropped to plain text. The renderer is deliberately
small: the full document renderer (`rt_docs`) builds a letterhead page and needs pango, which an
e-mail does not.
"""

import re
from dataclasses import dataclass
from html import escape
from typing import Any, Final

MAX_DEPTH: Final = 20
MAX_TEXT: Final = 20000
MAX_NODES: Final = 20000
MAX_TABLE_ROWS: Final = 500
# node types of documents/body.schema.json; anything else is rejected, not guessed into text
_KNOWN: Final = frozenset(
    {
        "paragraph", "heading", "listItem", "bulletList", "orderedList", "table", "tableRow",
        "tableCell", "tableHeader", "pageBreak", "signature", "block", "text", "variable",
        "hardBreak",
    }
)  # fmt: skip
_LINK: Final = re.compile(r"^(https?://|mailto:|tel:)[^\s<>\"']+$")
_ALIGN: Final = {"center", "right", "justify"}
_LIST_TYPES: Final = {"bulletList", "orderedList"}
_TABLE_STYLE: Final = "border-collapse:collapse"
#: A table that cannot shrink scrolls inside its own block, not with the whole letter: the fixed
#: outer table keeps the width of the screen, cell words are not cut in the middle.
_SCROLL_OPEN: Final = (
    '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
    'style="table-layout:fixed"><tr><td><div style="overflow-x:auto;overflow-wrap:normal;'
    'word-break:normal">'
)
_SCROLL_CLOSE: Final = "</div></td></tr></table>"
#: A long link or code in the text wraps.
_WRAP: Final = "overflow-wrap:anywhere;word-break:break-word"
_CELL_STYLE: Final = "border:1px solid #999;padding:4px 8px;vertical-align:top"


class MailBodyError(ValueError):
    """The tree is too deep or its text is longer than a letter may be."""


@dataclass(frozen=True, slots=True)
class MailBody:
    text: str
    html: str


def _validate(body: dict[str, Any]) -> None:
    """Iterative walk (no recursion, so a hostile tree cannot overflow the stack): depth, node
    count, table rows and known node types - the limits of the body schema."""
    doc = body.get("doc")
    if not isinstance(doc, dict):
        raise MailBodyError("body has no text")
    stack: list[tuple[dict[str, Any], int]] = [(doc, 0)]
    seen = 0
    while stack:
        node, depth = stack.pop()
        seen += 1
        if seen > MAX_NODES:
            raise MailBodyError("body is too large")
        if depth > MAX_DEPTH:
            raise MailBodyError("body is nested too deep")
        if depth and node.get("type") not in _KNOWN:
            raise MailBodyError("body has an unknown node")
        kids = _children(node)
        if node.get("type") == "table" and len(kids) > MAX_TABLE_ROWS:
            raise MailBodyError("table has too many rows")
        stack.extend((kid, depth + 1) for kid in kids)


def _children(node: Any) -> list[dict[str, Any]]:
    content = node.get("content") if isinstance(node, dict) else None
    return [child for child in content or [] if isinstance(child, dict)]


def _href(node: dict[str, Any]) -> str | None:
    for mark in node.get("marks") or []:
        if isinstance(mark, dict) and mark.get("type") == "link":
            href = (mark.get("attrs") or {}).get("href")
            if isinstance(href, str) and len(href) <= 2000 and _LINK.match(href):
                return href
    return None


def _marked(node: dict[str, Any], text: str) -> str:
    html = escape(text)
    kinds = {m.get("type") for m in node.get("marks") or [] if isinstance(m, dict)}
    for kind, tag in (("bold", "strong"), ("italic", "em"), ("underline", "u")):
        if kind in kinds:
            html = f"<{tag}>{html}</{tag}>"
    href = _href(node)
    return f'<a href="{escape(href)}">{html}</a>' if href else html


def _inline(nodes: list[dict[str, Any]]) -> tuple[str, str]:
    text: list[str] = []
    html: list[str] = []
    for node in nodes:
        kind = node.get("type")
        if kind == "hardBreak":
            text.append("\n")
            html.append("<br>")
        elif kind == "text" and isinstance(node.get("text"), str):
            value = node["text"]
            href = _href(node)
            shown = value
            if (
                href is not None
                and href.removeprefix("mailto:").removeprefix("tel:") != value.strip()
            ):
                shown = f"{value} ({href})"  # the address stays in the plain part
            text.append(shown)
            html.append(_marked(node, value))
        elif kind != "variable":
            inner_text, inner_html = _inline(_children(node))
            text.append(inner_text)
            html.append(inner_html)
    return "".join(text), "".join(html)


def _style(node: dict[str, Any], base: str = "") -> str:
    align = (node.get("attrs") or {}).get("textAlign")
    parts = [base] if base else []
    if align in _ALIGN:
        parts.append(f"text-align:{align}")
    return f' style="{";".join(parts)}"' if parts else ""


def _list(node: dict[str, Any], depth: int) -> tuple[str, str]:
    ordered = node.get("type") == "orderedList"
    start = (node.get("attrs") or {}).get("start")
    first = start if isinstance(start, int) and start > 1 else 1
    lines: list[str] = []
    items: list[str] = []
    for index, item in enumerate(_children(node), first):
        item_text: list[str] = []
        item_html: list[str] = []
        for child in _children(item):
            if child.get("type") in _LIST_TYPES:
                nested_text, nested_html = _list(child, depth + 1)
                item_text.append(nested_text)
                item_html.append(nested_html)
            else:
                inner_text, inner_html = _inline(_children(child))
                item_text.append(inner_text)
                item_html.append(inner_html)
        mark = f"{index}." if ordered else "•"
        head, *rest = [part for part in item_text if part.strip()] or [""]
        lines.append("  " * depth + f"{mark} {head}")
        lines.extend(rest)
        items.append(f"<li>{''.join(item_html)}</li>")
    tag = "ol" if ordered else "ul"
    attrs = f' start="{first}"' if ordered and first > 1 else ""
    return "\n".join(lines), f"<{tag}{attrs}>{''.join(items)}</{tag}>"


def _table(node: dict[str, Any]) -> tuple[str, str]:
    lines: list[str] = []
    rows: list[str] = []
    for row in _children(node):
        cells = [_cell(c) for c in _children(row)]
        lines.append(" | ".join(text for text, _ in cells))
        rows.append(f"<tr>{''.join(html for _, html in cells)}</tr>")
    table = f'<table style="{_TABLE_STYLE}">{"".join(rows)}</table>'
    return "\n".join(lines), f"{_SCROLL_OPEN}{table}{_SCROLL_CLOSE}"


def _cell(node: dict[str, Any]) -> tuple[str, str]:
    texts: list[str] = []
    htmls: list[str] = []
    for paragraph in _children(node):
        inner_text, inner_html = _inline(_children(paragraph))
        texts.append(inner_text)
        htmls.append(inner_html)
    attrs = node.get("attrs") or {}
    extra = ""
    for key in ("colspan", "rowspan"):
        if isinstance(attrs.get(key), int) and attrs[key] > 1:
            extra += f' {key}="{attrs[key]}"'
    align = attrs.get("align")
    style = _CELL_STYLE + (f";text-align:{align}" if align in _ALIGN else "")
    tag = "th" if node.get("type") == "tableHeader" else "td"
    inner_text = " ".join(" ".join(texts).split())
    return inner_text, f'<{tag}{extra} style="{style}">{"<br>".join(htmls)}</{tag}>'


def _block(node: dict[str, Any], depth: int) -> tuple[str, str] | None:
    kind = node.get("type")
    if kind in _LIST_TYPES:
        text, html = _list(node, 0)
    elif kind == "table":
        text, html = _table(node)
    elif kind == "heading":
        text, inner = _inline(_children(node))
        level = (node.get("attrs") or {}).get("level")
        tag = f"h{level}" if level in (1, 2) else "h3"
        html = f"<{tag}{_style(node)}>{inner}</{tag}>"
    else:
        text, inner = _inline(_children(node))
        html = f"<p{_style(node, 'margin:0 0 1em')}>{inner}</p>"
    return (text, html) if text.strip() else None


def render_mail_body(body: dict[str, Any]) -> MailBody:
    """Plain and HTML parts of the letter; an empty or oversized body raises `MailBodyError`."""
    _validate(body)
    parts = [part for node in _children(body.get("doc")) if (part := _block(node, 1)) is not None]
    text = "\n\n".join(t for t, _ in parts).strip()
    if not text:
        raise MailBodyError("body has no text")
    if len(text) > MAX_TEXT:
        raise MailBodyError("body is too long")
    html = "".join(h for _, h in parts)
    return MailBody(text=text, html=f'<div style="{_WRAP}">{html}</div>')

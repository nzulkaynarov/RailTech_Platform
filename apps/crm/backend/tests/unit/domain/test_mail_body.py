"""Structured letter body -> plain and HTML parts, link addresses kept."""

from typing import Any

import pytest

from app.domain.mail_body import MailBodyError, render_mail_body


def _body(*content: dict[str, Any]) -> dict[str, Any]:
    return {"version": 1, "lang": "ru", "doc": {"type": "doc", "content": list(content)}}


def _text(value: str, *marks: dict[str, Any]) -> dict[str, Any]:
    return {"type": "text", "text": value, **({"marks": list(marks)} if marks else {})}


def _p(*inline: dict[str, Any]) -> dict[str, Any]:
    return {"type": "paragraph", "content": list(inline)}


def test_link_keeps_its_address_in_both_parts() -> None:
    link = {"type": "link", "attrs": {"href": "https://example.test/offer"}}
    out = render_mail_body(_body(_p(_text("Смотрите "), _text("здесь", link))))
    assert '<a href="https://example.test/offer">здесь</a>' in out.html
    assert "здесь (https://example.test/offer)" in out.text


def test_unsafe_link_is_plain_text_and_text_is_escaped() -> None:
    link = {"type": "link", "attrs": {"href": "javascript:alert(1)"}}
    out = render_mail_body(_body(_p(_text("<b>x</b>", link))))
    assert "href" not in out.html
    assert "&lt;b&gt;x&lt;/b&gt;" in out.html
    assert "javascript" not in out.text


def test_marks_headings_lists_and_table_are_rendered() -> None:

    def cell(t: str, kind: str = "tableCell") -> dict[str, Any]:
        return {"type": kind, "content": [_p(_text(t))]}

    out = render_mail_body(
        _body(
            {"type": "heading", "attrs": {"level": 2}, "content": [_text("Итог")]},
            _p(
                _text("a", {"type": "bold"}),
                _text("b", {"type": "italic"}),
                _text("c", {"type": "underline"}),
            ),
            {
                "type": "bulletList",
                "content": [{"type": "listItem", "content": [_p(_text("один"))]}],
            },
            {
                "type": "table",
                "content": [
                    {"type": "tableRow", "content": [cell("Цена", "tableHeader"), cell("10")]},
                ],
            },
        )
    )
    assert "<h2>Итог</h2>" in out.html
    assert "<strong>a</strong><em>b</em><u>c</u>" in out.html
    assert "<ul><li>один</li></ul>" in out.html
    assert "<th" in out.html
    assert "<td" in out.html
    assert out.text == "Итог\n\nabc\n\n• один\n\nЦена | 10"


def test_mail_address_link_text_is_not_repeated() -> None:
    link = {"type": "link", "attrs": {"href": "mailto:a@example.test"}}
    out = render_mail_body(_body(_p(_text("a@example.test", link))))
    assert out.text == "a@example.test"


def test_empty_body_is_refused() -> None:
    with pytest.raises(MailBodyError):
        render_mail_body(_body(_p()))


def _nest(kind: str, depth: int, leaf: dict[str, Any]) -> dict[str, Any]:
    node = leaf
    for _ in range(depth):
        node = {"type": kind, "content": [node]}
    return node


def test_hostile_bodies_are_rejected_as_body_errors_not_crashes() -> None:
    deep_inline = _nest("unknownInline", 1200, _text("x"))
    deep_list = _nest("bulletList", 1200, _p(_text("x")))
    deep_para = {"type": "paragraph", "content": [deep_inline]}
    unknown = {"type": "script", "content": [_text("x")]}
    row = {"type": "tableRow", "content": [{"type": "tableCell", "content": [_p(_text("a"))]}]}
    big_table = {"type": "table", "content": [row] * 501}
    for hostile in (deep_para, deep_list, unknown, big_table):
        with pytest.raises(MailBodyError):
            render_mail_body(_body(hostile))


def test_nesting_within_limit_still_renders() -> None:
    out = render_mail_body(
        _body(_nest("bulletList", 1, {"type": "listItem", "content": [_p(_text("ok"))]}))
    )
    assert "ok" in out.text

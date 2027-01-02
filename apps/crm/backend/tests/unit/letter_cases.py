"""HTML letters that CRM builds itself, with the worst-case (long, invented) values."""

from typing import Any

from app.domain.mail_body import render_mail_body
from app.domain.mail_signature import Blank, Kind, Staff, attach, sign_off

LONG_URL = "https://cabinet.example.com/d/" + "sample0token" * 8
LONG_EMAIL = "long.mailbox.name.for.supplier.questions@mail.example.com"
LONG_ARTICLE = "ARTICLE-0000000000-EXTRA-LONG-CODE-1201"
CABINET = "https://cabinet.example.com"

BLANK = Blank(
    name="ООО «Пример Производственно-Торговая Компания Регионального Снабжения»",
    brand="Пример Производственно-Торговая Компания",
    inn="000000000",
    legal_address="100000, г. Примерск, ул. Образцовая, дом 1, строение 2, офис 304",
    footer_text="Это письмо и вложения предназначены только адресату.",
    phone="+000 00 000-00-00",
    email=LONG_EMAIL,
    website="https://www.example.com",
    country="Страна",
)
STAFF = Staff(
    name="Александра Примерова",
    position="Ведущий специалист отдела регионального снабжения",
    phone="+000 00 000-00-01",
    email=LONG_EMAIL,
)


def _text(value: str, href: str | None = None) -> dict[str, Any]:
    node: dict[str, Any] = {"type": "text", "text": value}
    if href:
        node["marks"] = [{"type": "link", "attrs": {"href": href}}]
    return node


def _paragraph(*nodes: dict[str, Any]) -> dict[str, Any]:
    return {"type": "paragraph", "content": list(nodes)}


def _cell(value: str, kind: str = "tableCell") -> dict[str, Any]:
    return {"type": kind, "content": [_paragraph(_text(value))]}


def _row(values: list[str], kind: str = "tableCell") -> dict[str, Any]:
    return {"type": "tableRow", "content": [_cell(v, kind) for v in values]}


BODY = {
    "doc": {
        "type": "doc",
        "content": [
            {"type": "heading", "attrs": {"level": 2}, "content": [_text("Условия поставки")]},
            _paragraph(_text("Здравствуйте! Направляем расчёт по позициям из вашего запроса.")),
            {
                "type": "table",
                "content": [
                    _row(
                        ["№", "Наименование", "Артикул", "Количество", "Цена", "Срок поставки"],
                        "tableHeader",
                    ),
                    _row(["1", "Крепёж М12", LONG_ARTICLE, "40 шт", "20 608 000,00", "30.11.2026"]),
                ],
            },
            _paragraph(_text("Ссылка на документ: "), _text(LONG_URL, LONG_URL)),
            {
                "type": "bulletList",
                "content": [
                    {"type": "listItem", "content": [_paragraph(_text(LONG_ARTICLE * 2))]},
                ],
            },
        ],
    }
}


def cases() -> list[tuple[str, str]]:
    """`(case name, html)`: a staff letter with the full and the short footer, and without one."""
    body = render_mail_body(BODY)
    out = [("crm_letter_plain", body.html)]
    kinds: tuple[tuple[str, Kind], ...] = (
        ("crm_letter_full", "full"),
        ("crm_letter_reply", "short"),
    )
    for name, kind in kinds:
        for lang in ("ru", "en", "uz"):
            block = sign_off("direct", kind, lang, STAFF, BLANK, CABINET)
            _, html = attach(body.text, body.html, block, BLANK, CABINET, "REQ-2026-000123")
            assert html is not None
            out.append((f"{name}.{lang}", html))
    return out

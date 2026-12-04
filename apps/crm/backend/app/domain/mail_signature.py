"""Signature and footer of an outgoing letter (MAIL-SIG-1, documents-standard sections 8-9).

Two kinds, chosen by the system, never typed by the person:

* `full` - a new letter: name, position and company, direct phone and e-mail, site, country, client
  cabinet; footer: the company text of the letterhead, requisites, links;
* `short` - a reply inside an existing thread: name, position, phone; footer: one line (company,
  site, cabinet).

Everything is built from data at send time, in the language of the recipient (ru/uz/en). No
pictures, colours, banners or social icons. A pure module: no database, no settings.
"""

import re
from dataclasses import dataclass
from html import escape
from typing import Final, Literal

Kind = Literal["full", "short"]

_LABELS: Final[dict[str, dict[str, str]]] = {
    "ru": {"phone": "Т", "email": "E", "site": "W", "cabinet": "Кабинет клиента", "tin": "ИНН"},
    "uz": {"phone": "T", "email": "E", "site": "W", "cabinet": "Mijoz kabineti", "tin": "STIR"},
    "en": {"phone": "T", "email": "E", "site": "W", "cabinet": "Client portal", "tin": "TIN"},
}
_HTTP: Final = re.compile(r"^https?://[^\s<>\"']+$")
_INK: Final = "#0F172A"
_MUTED: Final = "#475569"
_LINE: Final = "#E2E8F0"
_SEP: Final = " · "


@dataclass(frozen=True, slots=True)
class Staff:
    name: str = ""
    position: str = ""
    phone: str = ""
    email: str = ""


@dataclass(frozen=True, slots=True)
class Blank:
    """The own company as ERP sent it; every text is already in the language of the letter."""

    name: str = ""
    inn: str = ""
    legal_address: str = ""
    footer_text: str = ""
    phone: str = ""
    email: str = ""
    website: str = ""
    country: str = ""

    def empty(self) -> bool:
        return not any(
            (self.name, self.phone, self.email, self.website, self.footer_text, self.legal_address)
        )


@dataclass(frozen=True, slots=True)
class Signed:
    """Plain and HTML parts of the signature block plus the footer block."""

    text: str
    html: str

    def __bool__(self) -> bool:
        return bool(self.text)


def _labels(lang: str) -> dict[str, str]:
    return _LABELS.get(lang, _LABELS["ru"])


def _link(url: str, shown: str | None = None) -> str:
    label = escape(shown if shown is not None else url)
    return (
        f'<a href="{escape(url)}" style="color:{_MUTED}">{label}</a>' if _HTTP.match(url) else label
    )


def _site_shown(url: str) -> str:
    return re.sub(r"^https?://", "", url).rstrip("/")


def _contact_lines(
    staff: Staff, blank: Blank, lang: str, kind: Kind, cabinet_url: str
) -> list[list[tuple[str, str, str]]]:
    lab = _labels(lang)
    phone = staff.phone or blank.phone
    rows: list[list[tuple[str, str, str]]] = [[(lab["phone"], phone, escape(phone))]]
    if kind == "full":
        email = staff.email
        site = blank.website
        rows = [
            [
                (lab["phone"], phone, escape(phone)),
                (lab["email"], email, escape(email)),
            ],
            [
                (lab["site"], _site_shown(site), _link(site, _site_shown(site))),
                ("", blank.country, escape(blank.country)),
            ],
            [(lab["cabinet"], cabinet_url, _link(cabinet_url))],
        ]
    return [[x for x in row if x[1]] for row in rows if any(x[1] for x in row)]


def _render_row(row: list[tuple[str, str, str]], plain: bool) -> str:
    parts = []
    for label, value, html in row:
        if plain:
            parts.append(f"{label}: {value}" if label else value)
        else:
            parts.append(f'<span style="color:{_MUTED}">{label}:</span> {html}' if label else html)
    return (_SEP if plain else "&nbsp;&middot;&nbsp;").join(parts)


def signature(kind: Kind, lang: str, staff: Staff, blank: Blank, cabinet_url: str = "") -> Signed:
    """The signature block; empty when there is nothing to sign with."""
    name = staff.name.strip()
    company = blank.name.strip()
    position = staff.position.strip()
    title = (
        position
        if kind == "short" or not company
        else _SEP.join(x for x in (position, company) if x)
    )
    rows = _contact_lines(staff, blank, lang, kind, cabinet_url.strip())
    if not (name or title or rows):
        return Signed("", "")
    text = ["-- "] + [line for line in (name, title) if line]
    text += [_render_row(row, True) for row in rows]
    html = [
        f'<div style="border-top:1px solid {_LINE};margin-top:16px;padding-top:12px;'
        f'font-size:12px;line-height:1.5;color:{_MUTED}">'
    ]
    if name:
        html.append(
            f'<div style="font-size:14px;font-weight:bold;color:{_INK}">{escape(name)}</div>'
        )
    if title:
        html.append(f"<div>{escape(title)}</div>")
    html += [f"<div>{_render_row(row, False)}</div>" for row in rows]
    html.append("</div>")
    return Signed("\n".join(text), "".join(html))


def footer(kind: Kind, lang: str, blank: Blank, cabinet_url: str = "") -> Signed:
    """The footer block: the company text and requisites (full) or one line (short)."""
    lab = _labels(lang)
    cabinet = cabinet_url.strip()
    site = blank.website.strip()
    links_text, links_html = [], []
    if site:
        links_text.append(_site_shown(site))
        links_html.append(_link(site, _site_shown(site)))
    if cabinet:
        links_text.append(f"{lab['cabinet']}: {cabinet}")
        links_html.append(f"{escape(lab['cabinet'])}: {_link(cabinet)}")
    lines: list[tuple[str, str]] = []
    if kind == "short":
        head = blank.name.strip()
        text = _SEP.join([x for x in [head, *links_text] if x])
        html = "&nbsp;&middot;&nbsp;".join(
            [x for x in [escape(head) if head else "", *links_html] if x]
        )
        lines.append((text, html))
    else:
        if blank.footer_text.strip():
            note = blank.footer_text.strip()
            lines.append((note, escape(note).replace("\n", "<br>")))
        req = [
            x
            for x in (
                blank.name.strip(),
                f"{lab['tin']} {blank.inn.strip()}" if blank.inn.strip() else "",
                blank.legal_address.strip(),
            )
            if x
        ]
        if req:
            lines.append((_SEP.join(req), "&nbsp;&middot;&nbsp;".join(escape(x) for x in req)))
        if links_text:
            lines.append((_SEP.join(links_text), "&nbsp;&middot;&nbsp;".join(links_html)))
    lines = [(t, h) for t, h in lines if t]
    if not lines:
        return Signed("", "")
    html = (
        f'<div style="margin-top:12px;font-size:12px;line-height:1.5;color:{_MUTED}">'
        + "".join(f"<div>{h}</div>" for _, h in lines)
        + "</div>"
    )
    return Signed("\n".join(t for t, _ in lines), html)


def sign_off(
    kind: Kind,
    lang: str,
    staff: Staff,
    blank: Blank,
    cabinet_url: str = "",
) -> Signed:
    """Signature and footer one after the other: the block appended to the body of a letter."""
    sig = signature(kind, lang, staff, blank, cabinet_url)
    foot = footer(kind, lang, blank, cabinet_url)
    text = "\n\n".join(p for p in (sig.text, foot.text) if p)
    return Signed(text, sig.html + foot.html)


def attach(body_text: str, body_html: str | None, block: Signed) -> tuple[str, str | None]:
    """The body followed by the block; a plain-text letter stays plain."""
    if not block:
        return body_text, body_html
    text = f"{body_text.rstrip()}\n\n{block.text}"
    html = None if body_html is None else f"{body_html}{block.html}"
    return text, html

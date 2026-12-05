"""Signature and footer of an outgoing letter (MAIL-SIG-1, documents-standard sections 8-9).

Two kinds, chosen by the system, never typed by the person:

* `full` - a new letter: name, position and company, direct phone and e-mail, site, country, client
  cabinet; footer: the company text of the letterhead, requisites, links;
* `short` - a reply inside an existing thread: name, position, phone; footer: one line (company,
  site, cabinet).

Everything is built from data at send time, in the language of the recipient (ru/uz/en). The
signature itself has no pictures, colours, banners or social icons (section 9); the letter as a
whole goes out in the shell of section 8: a 600 px table on the `#F8FAFC` backing, a white card with
a 1 px `#E2E8F0` border and 32 px padding, a header with the company logo (28 px) or its name on the
left and the document number in monospace on the right. A pure module: no database, no settings.
"""

import re
from dataclasses import dataclass
from html import escape
from typing import Final, Literal

Kind = Literal["full", "short"]

_LABELS: Final[dict[str, dict[str, str]]] = {
    "ru": {"phone": "T", "email": "E", "site": "W", "cabinet": "Кабинет клиента", "tin": "ИНН"},
    "uz": {"phone": "T", "email": "E", "site": "W", "cabinet": "Mijoz kabineti", "tin": "STIR"},
    "en": {"phone": "T", "email": "E", "site": "W", "cabinet": "Client portal", "tin": "TIN"},
}
_HTTP: Final = re.compile(r"^https?://[^\s<>\"']+$")
_INK: Final = "#0F172A"
_MUTED: Final = "#475569"
_LINE: Final = "#E2E8F0"
_SEP: Final = " · "
_BACKING: Final = "#F8FAFC"
_FONT: Final = "-apple-system,'Segoe UI',Inter,Roboto,Arial,sans-serif"
_MONO: Final = "Consolas,monospace"
LOGO_PATH: Final = "/api/portal/v1/operator/logo"
LOGO_HEIGHT: Final = 28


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
    #: product name (short company name): screens, bot, header; `name` is the legal one (requisites)
    brand: str = ""
    inn: str = ""
    legal_address: str = ""
    footer_text: str = ""
    phone: str = ""
    email: str = ""
    website: str = ""
    country: str = ""
    #: fingerprint of the company logo that the public portal endpoint serves; empty - no logo
    logo_version: str = ""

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
    company = (blank.brand or blank.name).strip()
    position = staff.position.strip()
    title = (
        position
        if kind == "short" or not company
        else _SEP.join(x for x in (position, company) if x)
    )
    rows = _contact_lines(staff, blank, lang, kind, cabinet_url.strip())
    if not (name or title or rows):
        return Signed("", "")
    # Short kind (documents-standard section 9): position and phone share one line.
    inline = kind == "short" and bool(title) and bool(rows)
    text = ["-- "] + [line for line in (name, "" if inline else title) if line]
    text += [
        _SEP.join(x for x in (title if inline and i == 0 else "", _render_row(row, True)) if x)
        for i, row in enumerate(rows)
    ]
    html = [
        f'<div style="border-top:1px solid {_LINE};margin-top:16px;padding-top:12px;'
        f'font-size:12px;line-height:1.5;color:{_MUTED}">'
    ]
    if name:
        html.append(
            f'<div style="font-size:14px;font-weight:bold;color:{_INK}">{escape(name)}</div>'
        )
    if title and not inline:
        html.append(f"<div>{escape(title)}</div>")
    html += [
        "<div>"
        + (f"{escape(title)}&nbsp;&middot;&nbsp;" if inline and i == 0 else "")
        + f"{_render_row(row, False)}</div>"
        for i, row in enumerate(rows)
    ]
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
        head = (blank.brand or blank.name).strip()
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


@dataclass(frozen=True, slots=True)
class Block:
    """The signature and the footer: plain text for the text part, two HTML blocks for the shell."""

    text: str
    signature_html: str
    footer_html: str

    def __bool__(self) -> bool:
        return bool(self.text)


def sign_off(
    kind: Kind,
    lang: str,
    staff: Staff,
    blank: Blank,
    cabinet_url: str = "",
) -> Block:
    """Signature and footer one after the other: the block appended to the body of a letter."""
    sig = signature(kind, lang, staff, blank, cabinet_url)
    foot = footer(kind, lang, blank, cabinet_url)
    text = "\n\n".join(p for p in (sig.text, foot.text) if p)
    return Block(text, sig.html, foot.html)


def _logo_src(blank: Blank, cabinet_url: str) -> str:
    base = cabinet_url.strip().rstrip("/")
    version = re.sub(r"[^0-9A-Za-z]", "", blank.logo_version)
    if not (version and base and _HTTP.match(base)):
        return ""
    return f"{base}{LOGO_PATH}?size=row&v={version}"


def _header(blank: Blank, cabinet_url: str, reference: str) -> str:
    """Section 8 header: the logo (28 px) or the name on the left, the number on the right."""
    name = (blank.brand or blank.name).strip()
    src = _logo_src(blank, cabinet_url)
    if src:
        left = (
            f'<img src="{escape(src)}" alt="{escape(name)}" height="{LOGO_HEIGHT}" '
            f'width="{LOGO_HEIGHT}" style="display:block;border:0;height:{LOGO_HEIGHT}px;'
            f'width:{LOGO_HEIGHT}px">'
        )
    else:
        left = (
            f'<span style="font-size:14px;font-weight:bold;color:{_INK}">{escape(name)}</span>'
            if name
            else ""
        )
    number = reference.strip()
    right = (
        f'<span style="font-family:{_MONO};font-size:12px;color:{_MUTED}">{escape(number)}</span>'
        if number
        else ""
    )
    if not (left or right):
        return ""
    return (
        '<tr><td style="padding:32px 32px 0 32px">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
        f'<td align="left" valign="middle">{left}</td>'
        f'<td align="right" valign="middle">{right}</td>'
        "</tr></table></td></tr>"
    )


def shell(body_html: str, block: Block, blank: Blank, cabinet_url: str, reference: str = "") -> str:
    """The HTML letter of section 8: 600 px table, backing, bordered card, no bar or shadow."""
    cell = f"padding:0 32px;font-family:{_FONT}"
    top = "24px" if _header(blank, cabinet_url, reference) else "32px"
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'style="background:{_BACKING}"><tr><td align="center" style="padding:24px 12px">'
        f'<table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0" '
        f'style="width:600px;max-width:100%;background:#FFFFFF;border:1px solid {_LINE};'
        f'border-radius:8px;font-family:{_FONT}">'
        f"{_header(blank, cabinet_url, reference)}"
        f'<tr><td style="padding:{top} 32px 0 32px;font-family:{_FONT};font-size:14px;'
        f'line-height:1.6;color:{_INK}">{body_html}</td></tr>'
        f'<tr><td style="{cell}">{block.signature_html}</td></tr>'
        f'<tr><td style="{cell};padding-bottom:32px">{block.footer_html}</td></tr>'
        "</table></td></tr></table>"
    )


def attach(
    body_text: str,
    body_html: str | None,
    block: Block,
    blank: Blank | None = None,
    cabinet_url: str = "",
    reference: str = "",
) -> tuple[str, str | None]:
    """The body and the block; a plain-text letter stays plain, an HTML one gets the shell."""
    if not block:
        return body_text, body_html
    text = f"{body_text.rstrip()}\n\n{block.text}"
    if body_html is None:
        return text, None
    return text, shell(body_html, block, blank or Blank(), cabinet_url, reference)

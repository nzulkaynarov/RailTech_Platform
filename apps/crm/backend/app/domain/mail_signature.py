"""Signature and footer of an outgoing letter (MAIL-SIG-1, SIG-1, documents-standard sections 8-9).

Two independent axes, both chosen by the system, never typed by the person:

* the signature set (`signature_sets`): `company` - the face of the company, `direct` - a direct
  contact of the person; which rows each set prints is a setting;
* the footer: `full` - a new letter (the company text of the letterhead, requisites, links),
  `short` - a reply inside an existing thread (one line: company, site, cabinet).

Everything is built from data at send time, in the language of the recipient (ru/uz/en). The
signature itself has no pictures, colours, banners or social icons (section 9); the letter as a
whole goes out in the shell of section 8: a 600 px table on the `#F8FAFC` backing, a white card with
a 1 px `#E2E8F0` border and 32 px padding, a header with the company logo (28 px) or its name on the
left and the document number in monospace on the right. A pure module: no database, no settings.
"""

import re
from collections.abc import Collection
from dataclasses import dataclass
from html import escape
from typing import Final, Literal

from app.domain.signature_sets import DEFAULT_ROWS, Row, SigSet

#: The footer: the whole one (a new letter) or one line (a reply inside a thread). The set of the
#: signature is the other axis (`signature_sets`).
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
    staff: Staff, blank: Blank, lang: str, rows: Collection[Row], cabinet_url: str
) -> list[list[tuple[str, str, str]]]:
    """Contact lines of the enabled rows: phones and e-mails, site and country, the cabinet."""
    lab = _labels(lang)
    site = blank.website
    candidates: list[tuple[Row, list[tuple[str, str, str]]]] = [
        ("company_phone", [(lab["phone"], blank.phone, escape(blank.phone))]),
        # The person without a phone of their own signs with the phone of the company.
        (
            "staff_phone",
            [(lab["phone"], staff.phone or blank.phone, escape(staff.phone or blank.phone))],
        ),
        ("company_email", [(lab["email"], blank.email, escape(blank.email))]),
        ("staff_email", [(lab["email"], staff.email, escape(staff.email))]),
        ("site", [(lab["site"], _site_shown(site), _link(site, _site_shown(site)))]),
        ("country", [("", blank.country, escape(blank.country))]),
        ("cabinet", [(lab["cabinet"], cabinet_url, _link(cabinet_url))]),
    ]
    cells: dict[Row, tuple[str, str, str]] = {
        row: cell[0] for row, cell in candidates if row in rows
    }
    layout: tuple[tuple[Row, ...], ...] = (
        ("company_phone", "staff_phone", "company_email", "staff_email"),
        ("site", "country"),
        ("cabinet",),
    )
    lines: list[list[tuple[str, str, str]]] = []
    for line in layout:
        seen: set[tuple[str, str]] = set()
        cols: list[tuple[str, str, str]] = []
        for row in line:
            cell = cells.get(row)
            if cell is None or not cell[1] or (cell[0], cell[1]) in seen:
                continue
            seen.add((cell[0], cell[1]))
            cols.append(cell)
        if cols:
            lines.append(cols)
    return lines


#: Between the parts of one line. The space after the dot is a normal one: a long line of contacts
#: breaks there on a phone instead of being one unbreakable chain.
_SEP_HTML: Final = "&nbsp;&middot; "
#: Insets of a phone screen; a client that drops media queries keeps the inline 32 px.
_NARROW: Final = (
    "<style>@media only screen and (max-width:480px){"
    ".rt-backing{padding:12px 0 !important}"
    ".rt-pad{padding-left:16px !important;padding-right:16px !important}}</style>"
)


def _render_row(row: list[tuple[str, str, str]], plain: bool) -> str:
    parts = []
    for label, value, html in row:
        if plain:
            parts.append(f"{label}: {value}" if label else value)
        else:
            parts.append(f'<span style="color:{_MUTED}">{label}:</span> {html}' if label else html)
    return (_SEP if plain else _SEP_HTML).join(parts)


def signature(
    sig_set: SigSet,
    lang: str,
    staff: Staff,
    blank: Blank,
    cabinet_url: str = "",
    rows: Collection[Row] | None = None,
) -> Signed:
    """The signature block of a set (`rows` are the lines that are on); empty if none."""
    on = set(DEFAULT_ROWS[sig_set] if rows is None else rows)
    name = staff.name.strip() if "name" in on else ""
    company = (blank.brand or blank.name).strip() if "company" in on else ""
    position = staff.position.strip() if "position" in on else ""
    title = _SEP.join(x for x in (position, company) if x)
    lines = _contact_lines(staff, blank, lang, on, cabinet_url.strip())
    if not (name or title or lines):
        return Signed("", "")
    text = ["-- "] + [line for line in (name, title) if line]
    text += [_render_row(line, True) for line in lines]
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
    html += [f"<div>{_render_row(line, False)}</div>" for line in lines]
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
        html = _SEP_HTML.join([x for x in [escape(head) if head else "", *links_html] if x])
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
            lines.append((_SEP.join(req), _SEP_HTML.join(escape(x) for x in req)))
        if links_text:
            lines.append((_SEP.join(links_text), _SEP_HTML.join(links_html)))
    lines = [(t, h) for t, h in lines if t]
    if not lines:
        return Signed("", "")
    html = (
        f'<div style="margin-top:12px;font-size:12px;line-height:1.5;color:{_MUTED}">'
        + "".join(f"<div>{h}</div>" for _, h in lines)
        + "</div>"
    )
    return Signed("\n".join(t for t, _ in lines), html)


#: Where the signature of a letter that another system renders goes. ERP wraps its fallback
#: signature (the company without a name, from the blank) in a pair of marks; CRM builds the
#: signature from the employee's data and replaces the whole area between the marks when the letter
#: is accepted. An old CRM sends the letter as it is, so the fallback is what the client reads and
#: the marks must not show: the HTML marks are comments, the text marks are invisible characters.
SIGNATURE_MARK_HTML: Final = ("<!--rt-signature-->", "<!--/rt-signature-->")
SIGNATURE_MARK_TEXT: Final = ("\u2063\u2060\u2063", "\u2060\u2063\u2060")
#: The visible spelling that was proposed first; replaced the same way if it ever arrives.
_SIGNATURE_MARK_BRACKETS: Final = ("[[rt-signature]]", "[[/rt-signature]]")


def _area(marks: tuple[str, str]) -> re.Pattern[str]:
    return re.compile(re.escape(marks[0]) + r"(.*?)" + re.escape(marks[1]), re.DOTALL)


def place_signature(text: str, html: str | None, sig: Signed) -> tuple[str, str | None]:
    """The signature instead of the area between the marks; no signature - the fallback stays, the
    marks go."""
    # The sender's text already ends with «С уважением,»: no «-- » separator line in front.
    plain = sig.text.removeprefix("-- \n").rstrip("\n") if sig else ""
    out_text = text
    for marks in (SIGNATURE_MARK_TEXT, _SIGNATURE_MARK_BRACKETS):
        out_text = _area(marks).sub(lambda m: plain or m.group(1), out_text)
    out_html = html
    if html is not None:
        out_html = _area(SIGNATURE_MARK_HTML).sub(lambda m: sig.html if sig else m.group(1), html)
    return out_text, out_html


@dataclass(frozen=True, slots=True)
class Block:
    """The signature and the footer: plain text for the text part, two HTML blocks for the shell."""

    text: str
    signature_html: str
    footer_html: str

    def __bool__(self) -> bool:
        return bool(self.text)


def sign_off(
    sig_set: SigSet,
    kind: Kind,
    lang: str,
    staff: Staff,
    blank: Blank,
    cabinet_url: str = "",
    rows: Collection[Row] | None = None,
) -> Block:
    """Signature (of a set) and footer (of a kind) one after the other: the block of a letter."""
    sig = signature(sig_set, lang, staff, blank, cabinet_url, rows)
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
        f'<span class="rt-number" style="white-space:nowrap;font-family:{_MONO};font-size:12px;'
        f'color:{_MUTED}">{escape(number)}</span>'
        if number
        else ""
    )
    if not (left or right):
        return ""
    return (
        '<tr><td class="rt-pad" style="padding:32px 32px 0 32px">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
        f'<td align="left" valign="middle">{left}</td>'
        f'<td align="right" valign="middle" style="padding-left:12px;overflow-wrap:normal;'
        f'word-break:normal">{right}</td>'
        "</tr></table></td></tr>"
    )


def shell(body_html: str, block: Block, blank: Blank, cabinet_url: str, reference: str = "") -> str:
    """The HTML letter of section 8: a table of at most 600 px, backing, bordered card, no bar or
    shadow; long addresses and links wrap, a phone gets narrower insets."""
    cell = f"padding:0 32px;font-family:{_FONT}"
    top = "24px" if _header(blank, cabinet_url, reference) else "32px"
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'style="background:{_BACKING}"><tr><td class="rt-backing" align="center" '
        f'style="padding:24px 12px">{_NARROW}'
        # Outlook on Windows ignores max-width: a fixed table holds the card for it alone.
        f'<!--[if mso]><table role="presentation" width="600" align="center" cellpadding="0" '
        f'cellspacing="0"><tr><td><![endif]-->'
        f'<table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0" '
        f'style="width:100%;max-width:600px;overflow-wrap:anywhere;word-break:break-word;'
        f"background:#FFFFFF;border:1px solid {_LINE};"
        f'border-radius:8px;font-family:{_FONT}">'
        f"{_header(blank, cabinet_url, reference)}"
        f'<tr><td class="rt-pad" style="padding:{top} 32px 0 32px;font-family:{_FONT};'
        f"font-size:14px;"
        f'line-height:1.6;color:{_INK}">{body_html}</td></tr>'
        f'<tr><td class="rt-pad" style="{cell}">{block.signature_html}</td></tr>'
        f'<tr><td class="rt-pad" style="{cell};padding-bottom:32px">{block.footer_html}</td></tr>'
        "</table><!--[if mso]></td></tr></table><![endif]--></td></tr></table>"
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

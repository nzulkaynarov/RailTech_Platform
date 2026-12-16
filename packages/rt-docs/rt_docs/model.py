"""Входные данные рендера: бланк, реквизиты документа, значения переменных, параметры страницы.

Бланк и реквизиты — данные вызывающего (ERP — владелец бланка, EDS — проекция; ADR-0020 п. 5), пакет в базы не ходит.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from .errors import LetterheadError

Lang = Literal["ru", "uz", "en"]
LANGS: tuple[Lang, ...] = ("ru", "uz", "en")


class Layout(StrEnum):
    """Макет бланка по виду документа (variables.yaml → kinds.*.layout)."""

    LETTER = (
        "letter"  # письмо: шапка бланка на первой странице, реквизиты письма, адресат, «Исполнитель» внизу последней
    )
    INTERNAL = "internal"  # служебка, заявление, отчёт: без логотипа, компактная шапка
    COMMERCIAL = "commercial"  # КП, договор, счёт, акт: шапка бланка, регистрационный подвал на каждой странице


class Density(StrEnum):
    COMPACT = "compact"
    NORMAL = "normal"
    SPACIOUS = "spacious"


class Orientation(StrEnum):
    PORTRAIT = "portrait"
    LANDSCAPE = "landscape"


_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
LOGO_MIME = frozenset({"image/png", "image/jpeg", "image/webp"})
LOGO_MAX_BYTES = 512 * 1024


def image_mime(data: bytes) -> str | None:
    """Тип растровой картинки по сигнатуре байтов (PNG, JPEG, GIF, WebP); иное (SVG, HTML) — None."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


@dataclass(frozen=True)
class Logo:
    """Логотип бланка байтами: рендер не читает файлы и не ходит в сеть (безопасный fetcher)."""

    data: bytes
    mime: str

    def __post_init__(self) -> None:
        if self.mime not in LOGO_MIME:
            raise LetterheadError(f"logo mime {self.mime!r} is not allowed (png, jpeg, webp)")
        if not self.data or len(self.data) > LOGO_MAX_BYTES:
            raise LetterheadError("logo must be 1 byte … 512 KiB")
        if image_mime(self.data) != self.mime:
            raise LetterheadError(f"logo bytes are not {self.mime} (PNG, JPEG or WebP signature expected)")


@dataclass(frozen=True)
class FooterColumn:
    """Колонка подвала сетки документа (стандарт документов §4): заголовок полужирным и строки."""

    lines: Sequence[str]
    title: str | None = None


@dataclass(frozen=True)
class InfoRow:
    """Пара «метка — значение» инфоблока. `code` — значение моноширинным; `role` — номер и дата заменяются в проекте,
    `verify` — строка кода проверки (в проекте не печатается)."""

    label: str
    value: str
    code: bool = False
    role: Literal["", "number", "date", "verify"] = ""
    # Группа инфоблока (стандарт §4 зона 3): номер группы; смена номера — небольшой просвет между группами строк.
    group: int = 0


@dataclass(frozen=True)
class Letterhead:
    """Бланк компании: имя, строки реквизитов, подвал, логотип, акцентный цвет и семейство шрифта.

    Цвет и шрифт документа — только отсюда, не из тела (ADR-0020 п. 2).
    """

    company_name: str
    requisites: Sequence[str] = ()  # строки под названием: адрес, ИНН, банк, телефон, почта
    footer: Sequence[str] = ()  # регистрационный подвал коммерческого макета (каждая страница)
    logo: Logo | None = None
    accent: str = "#15294d"
    font: Literal["sans", "serif"] = "sans"
    # Сетка документа (стандарт §4): подвал из колонок на каждой странице и строка обратного адреса над адресатом.
    footer_columns: Sequence[FooterColumn] = ()
    return_address: str | None = None

    def __post_init__(self) -> None:
        if not _HEX.match(self.accent):
            raise LetterheadError(f"accent {self.accent!r} must be #rrggbb")
        if self.font not in ("sans", "serif"):
            raise LetterheadError("font must be sans or serif")


@dataclass(frozen=True)
class DocumentMeta:
    """Реквизиты документа вне тела: заголовок, номер, дата, адресат, исполнитель, основание и проверка."""

    title: str | None = None
    number: str | None = None
    date: date | None = None
    addressee: Sequence[str] = ()
    reply_to: str | None = None
    executor: str | None = None
    basis_text: str | None = None
    verification_code: str | None = None
    verification_url: str | None = None
    # Подпись QR вместо «Проверка подлинности документа» — для QR, ведущего не на проверку, а на онлайн-версию
    # документа (КП): ссылка с токеном тогда не печатается, её заменяет QR (план 2.6).
    qr_caption: str | None = None
    # Сетка документа (стандарт документов §4): включается видом документа. Без него — прежняя шапка бланка.
    kind_label: str | None = None  # «Коммерческое предложение», «Счёт на оплату» — крупно справа
    info: Sequence[InfoRow] = ()  # инфоблок справа; первые две строки — мини-инфоблок со 2-й страницы
    # Подпись одним рядом (стандарт §4, Б3): строка перед рядом («С уважением,»). Задаёт вызывающий (шаблон вида);
    # без неё перед рядом ничего не печатается.
    closing: str | None = None
    addressee_strong: int | None = None  # строка адресата полужирным (обычно организация)
    window: bool = True  # адресат в окне конверта; договор и спецификация — без окна
    # Факт подписания (письмо по сетке, стандарт §5 п. 4): «дата время» уже в часовом поясе компании. Есть — в строке
    # подписи отметка электронной подписи, нет — «М. П.» только если тело его просит; изображений подписи нет.
    signed_text: str | None = None


@dataclass(frozen=True)
class Money:
    amount: Decimal
    currency: str = "UZS"


Value = str | int | Decimal | date | Money


@dataclass(frozen=True)
class Tuning:
    """Подстройка вёрстки («Подогнать»): плотность, межстрочный, поля и отступ до текста — в пределах схемы тела."""

    density: Density | None = None
    line_height: float | None = None  # 1.2 … 1.6
    margin_delta_mm: int = 0  # −6 … 0: поля сверху и снизу уже
    lead_mm: int = 0  # 0 … 30: отступ до текста короткого письма

    def __post_init__(self) -> None:
        if self.line_height is not None and not 1.2 <= self.line_height <= 1.6:
            raise ValueError("line_height must be within 1.2 … 1.6")
        if not -6 <= self.margin_delta_mm <= 0:
            raise ValueError("margin_delta_mm must be within −6 … 0")
        if not 0 <= self.lead_mm <= 30:
            raise ValueError("lead_mm must be within 0 … 30")

    def to_json(self) -> dict[str, float | int]:
        """Для `page.tuning` тела (density хранится отдельно — `page.density`)."""
        out: dict[str, float | int] = {}
        if self.line_height is not None:
            out["lineHeight"] = self.line_height
        if self.margin_delta_mm:
            out["marginDeltaMm"] = self.margin_delta_mm
        if self.lead_mm:
            out["leadMm"] = self.lead_mm
        return out


@dataclass(frozen=True)
class PageStats:
    """Статистика страниц: число и заполненность последней (доля высоты области текста, 0 … 1)."""

    pages: int
    last_page_fill: float


@dataclass(frozen=True)
class RenderResult:
    pdf: bytes
    stats: PageStats
    tuning: Tuning
    warnings: tuple[str, ...] = ()
    blocked_urls: tuple[str, ...] = field(default=())
    passes: int = 1  # проходов вёрстки WeasyPrint (второй — только для «Стр. N из M» многостраничного)

"""rt_docs — документы RailTech Platform: тело JSON → HTML → PDF (WeasyPrint), DOCX, «Подогнать», форматтеры ru/uz.

Описание и подключение — docs/architecture/rt-docs.md; решение — docs/adr/0020-documents-letterhead-body-rendering.md.
Рендер PDF — `rt_docs.pdf.render_pdf` и `rt_docs.fit.fit` (импорт требует pango и harfbuzz); остальное — без них.
"""

from . import commercial
from .contracts import (
    Catalog,
    clean_text,
    contracts_dir,
    load_catalog,
    normalize_blocks,
    normalize_body,
    validate_blocks,
    validate_body,
)
from .docx_export import DocxResult, to_docx
from .errors import BodyError, ContractsNotFoundError, LetterheadError, RenderTimeoutError, RtDocsError
from .formatters import (
    amount_in_words,
    currency_label,
    format_date,
    format_money,
    format_number,
    format_phone,
    format_value,
)
from .html_import import ImportResult, Loss, html_to_body
from .markdown import body_to_markdown, markdown_to_body
from .model import (
    Density,
    DocumentMeta,
    FooterColumn,
    InfoRow,
    Layout,
    Letterhead,
    Logo,
    Money,
    Orientation,
    PageStats,
    RenderResult,
    Tuning,
)

__all__ = [
    "BodyError",
    "Catalog",
    "ContractsNotFoundError",
    "Density",
    "DocumentMeta",
    "DocxResult",
    "FooterColumn",
    "ImportResult",
    "InfoRow",
    "Layout",
    "Letterhead",
    "LetterheadError",
    "Logo",
    "Loss",
    "Money",
    "Orientation",
    "PageStats",
    "RenderResult",
    "RenderTimeoutError",
    "RtDocsError",
    "Tuning",
    "amount_in_words",
    "body_to_markdown",
    "clean_text",
    "commercial",
    "contracts_dir",
    "currency_label",
    "format_date",
    "format_money",
    "format_number",
    "format_phone",
    "format_value",
    "html_to_body",
    "load_catalog",
    "markdown_to_body",
    "normalize_blocks",
    "normalize_body",
    "to_docx",
    "validate_blocks",
    "validate_body",
]

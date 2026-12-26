"""Рендер PDF через WeasyPrint: изолированные шрифты, безопасный fetcher, статистика страниц, тайм-аут,
«Стр. N из M» только при M > 1.

Импорт этого модуля требует системных библиотек WeasyPrint (pango, harfbuzz): в сервисе — образ потребителя,
в тестах — docker/test.Dockerfile. Остальной пакет (схема, HTML, DOCX, форматтеры) работает без них.
Изоляция шрифтов и статистика страниц опираются на внутренности WeasyPrint 70 — другая версия отклоняется при импорте.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

import weasyprint

from .engine import check_weasyprint_version

check_weasyprint_version(weasyprint.__version__)

from weasyprint import HTML  # noqa: E402 — только после проверки версии
from weasyprint.formatting_structure import boxes  # noqa: E402
from weasyprint.text.ffi import ffi, fontconfig, gobject, pangoft2  # noqa: E402
from weasyprint.text.fonts import FontConfiguration  # noqa: E402
from weasyprint.urls import URLFetcher, URLFetcherResponse  # noqa: E402

from .contracts import Catalog  # noqa: E402
from .css import PageSetup  # noqa: E402
from .deadline import Deadline, Interrupted  # noqa: E402
from .errors import RenderTimeoutError  # noqa: E402
from .fetcher import ResourcePolicy  # noqa: E402
from .model import DocumentMeta, Layout, Letterhead, PageStats, RenderResult, Tuning, Value  # noqa: E402
from .prepare import Prepared, document_html, prepare  # noqa: E402

__all__ = ["Deadline", "Prepared", "RenderTimeoutError", "measure", "prepare", "render_pdf", "render_prepared"]

#: Тайм-аут рендера по умолчанию, с: счёт на 500 позиций укладывается с запасом; сервисы зовут рендер в воркере.
DEFAULT_TIMEOUT_S = 60.0

# FcConfigCreate нет в объявлениях cffi WeasyPrint — объявляем один раз при импорте модуля (ABI-режим разрешает cdef
# после dlopen; импорт идёт под блокировкой импорта, поэтому потоки сервера не объявят его дважды).
ffi.cdef("FcConfig * FcConfigCreate (void);")


class IsolatedFontConfiguration(FontConfiguration):  # type: ignore[misc]
    """Конфигурация fontconfig без системных шрифтов: документ видит только @font-face пакета.

    WeasyPrint строит конфигурацию из системной (FcInitLoadConfigAndFonts) — DejaVu, PT Sans и всё, что стоит в образе,
    участвовало бы в подборе запасного шрифта, и число страниц зависело бы от образа. Здесь карта шрифтов Pango получает
    пустую конфигурацию (FcConfigCreate); @font-face WeasyPrint добавляет в неё вшитые файлы (add_font_face). Тело
    __init__ повторяет WeasyPrint 70 (внутренние имена _config, font_map, _folder проверяют тесты при смене версии).
    """

    def __init__(self) -> None:
        self._config = ffi.gc(fontconfig.FcConfigCreate(), fontconfig.FcConfigDestroy)
        self.font_map = ffi.gc(pangoft2.pango_ft2_font_map_new(), gobject.g_object_unref)
        pangoft2.pango_fc_font_map_set_config(ffi.cast("PangoFcFontMap *", self.font_map), self._config)
        # Тот же учёт ссылок, что в WeasyPrint: ссылку держит карта шрифтов.
        fontconfig.FcConfigDestroy(self._config)
        self._folder = None
        self.strut_layouts: dict[Any, Any] = {}
        self.font_features: dict[Any, Any] = {}


class SafeURLFetcher(URLFetcher):  # type: ignore[misc]
    """URL fetcher WeasyPrint по белому списку `ResourcePolicy`: без сети и без файловой системы."""

    def __init__(self, policy: ResourcePolicy) -> None:
        super().__init__(allowed_protocols=())
        self.policy = policy

    def fetch(self, url: str, headers: Mapping[str, str] | None = None) -> Any:
        resource = self.policy.resolve(url)
        if resource is None:
            raise ValueError(f"rt_docs: resource is not allowed: {url[:80]}")
        return URLFetcherResponse(url, resource.data, {"Content-Type": resource.mime})


def page_stats(document: Any) -> PageStats:
    """Число страниц и заполненность последней: низ самого нижнего бокса потока / высота области текста."""
    pages = document.pages
    page_box = pages[-1]._page_box
    top = page_box.content_box_y()
    height = page_box.height
    root = page_box.children[0]
    bottom = top
    # Fixed boxes (status line, draft mark) repeat on every page and are no content: their text does not fill the page.
    fixed = {
        id(child)
        for box in root.descendants()
        if not isinstance(box, boxes.TextBox) and box.style["position"] == "fixed"
        for child in box.descendants()
    }
    for box in root.descendants():
        if id(box) in fixed or box is root or getattr(box, "element_tag", None) in ("html", "body", "main"):
            continue
        if isinstance(box, boxes.MarginBox) or box.style["position"] not in ("static", "relative"):
            continue
        if isinstance(box, boxes.BlockBox | boxes.TableBox) and box.children:
            continue  # контейнер: считаем по содержимому (его нижнее поле не текст)
        bottom = max(bottom, box.position_y + box.margin_top + box.border_height())
    fill = max(0.0, min(1.0, (bottom - top) / height)) if height else 0.0
    return PageStats(pages=len(pages), last_page_fill=round(fill, 4))


@dataclass(frozen=True)
class Measured:
    """Один проход вёрстки без номеров страниц: разбивка и статистика (номера на поток не влияют)."""

    tuning: Tuning
    setup: PageSetup
    document: Any
    policy: ResourcePolicy
    stats: PageStats
    notes: tuple[str, ...] = ()


#: Зазор между низом подвала и краем листа, мм.
FOOTER_EDGE_MM = 4.0
_PX_MM = 25.4 / 96


def footer_overflow_mm(document: Any) -> float:
    """Сколько мм подвал (бегущий элемент) выступает за нижнее поле самой высокой страницы; 0 — помещается.

    WeasyPrint не растит поле под бегущий элемент, а лишнее обрезает; поэтому высота подвала измеряется по итогам
    вёрстки и поле увеличивается на следующем проходе (`_layout`)."""
    worst = 0.0
    for page in document.pages:
        for margin_box in page._page_box.children:
            if not isinstance(margin_box, boxes.MarginBox) or margin_box.at_keyword != "@bottom-center":
                continue
            base = margin_box.position_y
            used = max(
                (
                    child.position_y + child.margin_height() - base
                    for child in margin_box.descendants()
                    if not getattr(child, "children", None)  # листья: текст и QR; контейнеры тянутся на всё поле
                ),
                default=0.0,
            )
            worst = max(worst, (used + FOOTER_EDGE_MM / _PX_MM - margin_box.margin_height()) * _PX_MM)
    return max(worst, 0.0)


#: Потолок нижнего поля под подвал — треть высоты листа; выше подвал не растёт, документ предупреждает.
FOOTER_CEILING_SHARE = 1 / 3
_PAGE_HEIGHT_MM = {"portrait": 297.0, "landscape": 210.0}
FOOTER_PASSES = 3


def _layout(prepared: Prepared, tuning: Tuning, *, page_numbers: bool) -> tuple[Any, ResourcePolicy, tuple[str, ...]]:
    """Вёрстка; если подвал выше нижнего поля — поле растёт под него (подвал не обрезается, тело уступает место).

    Поле не выше трети листа; упёрлись в потолок или подвал не сошёлся за `FOOTER_PASSES` проходов — предупреждение
    в третьем элементе (документ не обрезается молча)."""
    policy = ResourcePolicy(logo=prepared.letterhead.logo)
    setup = prepared.setup(tuning)
    ceiling = _PAGE_HEIGHT_MM[str(setup.orientation)] * FOOTER_CEILING_SHARE

    def render(bottom: float | None) -> Any:
        html = document_html(prepared, tuning, page_numbers=page_numbers, bottom_mm=bottom)
        return HTML(string=html, base_url=None, url_fetcher=SafeURLFetcher(policy)).render(
            font_config=IsolatedFontConfiguration()
        )

    bottom: float | None = None
    document = render(bottom)
    for _ in range(FOOTER_PASSES):
        extra = footer_overflow_mm(document)
        if extra <= 0.01:
            return document, policy, ()
        wanted = (bottom or setup.margins_mm[2]) + extra + 0.5
        if wanted > ceiling:
            document = render(ceiling)
            return document, policy, (FOOTER_CEILING_NOTE,)
        bottom = wanted
        document = render(bottom)
    return document, policy, (() if footer_overflow_mm(document) <= 0.01 else (FOOTER_UNSETTLED_NOTE,))


FOOTER_CEILING_NOTE = "Подвал не помещается: нижнее поле выросло до трети листа, остаток может быть обрезан."
FOOTER_UNSETTLED_NOTE = "Подвал не уложился за три прохода вёрстки: возможна обрезка."


def measure(prepared: Prepared, tuning: Tuning | None, deadline: Deadline) -> Measured:
    """Проход вёрстки для статистики (кандидаты «Подогнать» и первый проход итогового рендера)."""
    deadline.check()
    effective = tuning if tuning is not None else prepared.tuning
    document, policy, notes = _layout(prepared, effective, page_numbers=False)
    return Measured(effective, prepared.setup(effective), document, policy, page_stats(document), notes)


def finish(prepared: Prepared, measured: Measured, deadline: Deadline, passes: int) -> RenderResult:
    """PDF из измеренного прохода; при двух и более страницах — ещё один проход с «Стр. N из M» (разбивка та же)."""
    document, policy, stats, notes = measured.document, measured.policy, measured.stats, measured.notes
    if stats.pages > 1:
        deadline.check()
        document, policy, notes = _layout(prepared, measured.tuning, page_numbers=True)
        stats = page_stats(document)
        passes += 1
    deadline.check()
    pdf = document.write_pdf()
    used = replace(measured.tuning, density=measured.setup.density, line_height=measured.setup.line_height)
    blocked = tuple(dict.fromkeys([*measured.policy.blocked, *policy.blocked]))
    return RenderResult(pdf, stats, used, (*prepared.warnings, *notes), blocked, passes)


def render_prepared(
    prepared: Prepared, tuning: Tuning | None = None, *, timeout_s: float | None = DEFAULT_TIMEOUT_S
) -> RenderResult:
    """Рендер подготовленного тела с подстройкой `tuning` (по умолчанию — из `page.tuning` тела)."""
    deadline = Deadline(timeout_s)
    try:
        with deadline.armed():
            return finish(prepared, measure(prepared, tuning, deadline), deadline, passes=1)
    except Interrupted:  # сигнал на выходе из блока, после armed(): тоже тайм-аут
        raise RenderTimeoutError(timeout_s or 0) from None


def render_pdf(
    body: Mapping[str, Any],
    *,
    letterhead: Letterhead,
    layout: Layout,
    meta: DocumentMeta | None = None,
    values: Mapping[str, Value] | None = None,
    blocks: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    tuning: Tuning | None = None,
    catalog: Catalog | None = None,
    highlight_missing: bool = True,
    contracts_dir: str | None = None,
    draft: bool = False,
    signing: bool = False,
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
) -> RenderResult:
    """Тело документа (контракт documents/body.schema.json) → PDF на бланке со статистикой страниц.

    `draft=True` — проект (ADR-0024 п. 4): диагональный знак «ПРОЕКТ» (uz «LOYIHA», en «DRAFT») на каждой странице,
    вместо номера и даты «без номера», подпись без «М. П.», в колонтитуле «Проект — не является официальным документом».
    Любой документ на бланке, не подписанный и не выпущенный, рендерится только так.

    `signing=True` — вид на подписании: текст как будет подписан, в колонтитуле «на подписании · не подписан».

    `timeout_s` — предел всего рендера; превышен — `RenderTimeoutError` (вызывающий показывает понятную ошибку).
    """
    prepared = prepare(
        body,
        letterhead=letterhead,
        layout=layout,
        meta=meta,
        values=values,
        blocks=blocks,
        catalog=catalog,
        highlight_missing=highlight_missing,
        contracts_dir=contracts_dir,
        draft=draft,
        signing=signing,
    )
    return render_prepared(prepared, tuning, timeout_s=timeout_s)


def render_html_unsafe_for_tests(html: str) -> tuple[bytes, tuple[str, ...]]:
    """Рендер произвольного HTML с тем же fetcher'ом и шрифтами — только для тестов защиты (file://, http://)."""
    policy = ResourcePolicy()
    document = HTML(string=html, base_url=None, url_fetcher=SafeURLFetcher(policy)).render(
        font_config=IsolatedFontConfiguration()
    )
    return document.write_pdf(), tuple(policy.blocked)

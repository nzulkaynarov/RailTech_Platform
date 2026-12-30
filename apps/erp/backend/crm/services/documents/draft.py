"""«ПРОЕКТ» на документе до выпуска — один механизм для КП, договора, счёта, акта и письма (SIGN-1, ADR-0024 п. 4).

Любой PDF на бланке, который ещё не выпущен (КП до заморозки, договор, счёт и акт в черновике, письмо-черновик),
строится с `document_draft=True` в контексте шаблона `_document_base.html`: диагональный знак «ПРОЕКТ» на каждой
странице, вместо номера и даты «без номера», в колонтитуле «Проект — не является официальным документом». Выпущенный
документ — без знака, как прежде. Подпись и печать ставит отдельный шаг (следующая задача) — до него документ проект.

Кэш PDF в `pdf_file` (рендер идёт в фоне и хранится; имя файла хранилище задаёт само): в каком виде построен файл, рендер
запоминает в кэше Django (`remember_pdf_state`), а скачивание не отдаёт «проект без знака» и «знак на выпущенном» —
перерисовывает (`pdf_is_stale`). Файл проекта отдаётся недолго (`_DRAFT_FRESH_SECONDS`): проект печатает живые данные.
"""

from __future__ import annotations

import time
from typing import Any

from crm.constants import ActStatusCode, ContractStatusCode, GeneratedDocumentStatusCode, InvoiceStatusCode


def draft_context(is_draft: bool, *, offer: bool = False, signing: bool = False) -> dict[str, Any]:
    """Поля контекста шаблона `_document_base.html`; для выпущенного документа — без знака.

    `offer=True` (КП) — под знаком «не является офертой»: прежняя формулировка плашки «ЧЕРНОВИК · не является офертой».
    """
    context = {"document_draft": bool(is_draft), "document_draft_offer": bool(is_draft and offer)}
    if signing:
        context["document_signing"] = True
    return context


def quote_is_draft(quote) -> bool:
    """КП — оферта только после заморозки на отправке."""
    return quote.frozen_at is None


def contract_is_draft(contract) -> bool:
    # Подписанный уполномоченным договор — не проект, хотя статус ещё DRAFT (SIGN-4, FX-10).
    return contract.status_code == ContractStatusCode.DRAFT and not contract.verification_code


def invoice_is_draft(invoice) -> bool:
    return invoice.status_code == InvoiceStatusCode.DRAFT


def act_is_draft(act) -> bool:
    """Черновик у акта — возврат заказчиком до повторного выпуска."""
    return act.status_code == ActStatusCode.DRAFT


def generated_is_draft(document) -> bool:
    return document.status_code == GeneratedDocumentStatusCode.DRAFT


#: Сколько помним, в каком виде построен кэшированный PDF.
_STATE_TTL = 30 * 24 * 3600
#: A draft prints live data (requisites, terms, the client's city) on the current form, so its file is served for a short
#: while only — long enough for the caller that waited for the render — and is rebuilt on the next opening. Otherwise a
#: draft kept the previous sheet for a month after a release or a change of the data it prints.
_DRAFT_FRESH_SECONDS = 120


def _now() -> float:
    return time.time()


#: A caller that waits for a file asks again every couple of seconds; one render per document is enough for that wait.
_RENDER_ASKED_SECONDS = 10


def _state_key(doc_type: str, pk: int) -> str:
    return f"pdf-draft-state:{doc_type}:{pk}"


def _asked_key(doc_type: str, pk: int) -> str:
    return f"pdf-render-asked:{doc_type}:{pk}"


def render_not_asked_yet(doc_type: str, pk: int) -> bool:
    """True once per wait: the caller polls with `Retry-After`, the render task is put in the queue one time.

    The mark goes away when the render ends (`render_ended`) or by itself in a few seconds, so a render that was lost
    is asked for again."""
    from django.core.cache import cache

    return bool(cache.add(_asked_key(doc_type, pk), 1, _RENDER_ASKED_SECONDS))


def render_ended(doc_type: str, pk: int) -> None:
    """The render finished, failed or never reached the queue: the next request may ask for it again."""
    from django.core.cache import cache

    cache.delete(_asked_key(doc_type, pk))


def remember_pdf_state(doc_type: str, pk: int, is_draft: bool) -> None:
    """Рендер записал PDF проекта (`draft:<когда>`) или выпущенного (`final`) — запомнить для `pdf_is_stale`.

    The record of a draft is kept as long as the record of an issued file: it is what stops a file with the «ПРОЕКТ»
    mark from being served once the document is issued. Only its freshness is short."""
    from django.core.cache import cache

    cache.set(_state_key(doc_type, pk), f"draft:{int(_now())}" if is_draft else "final", _STATE_TTL)
    render_ended(doc_type, pk)  # a file stored by any path (a letter renders by itself) ends the wait


def pdf_is_stale(doc_type: str, pk: int, pdf_file, is_draft: bool) -> bool:
    """Кэшированный PDF не соответствует состоянию документа — отдавать его нельзя, нужен рендер.

    Проект без записи о рендере со знаком (построен до SIGN-1, до отката в черновик или запись потеряна) — устарел;
    знак проекта на уже выпущенном (выпуск ещё не перерисован) — тоже. Выпущенный без записи — как прежде, отдаётся.
    Проект, построенный давно (`_DRAFT_FRESH_SECONDS`), — устарел: он печатает живые данные.
    """
    if not pdf_file:
        return False
    from django.core.cache import cache

    state = cache.get(_state_key(doc_type, pk))
    if state is None:
        return bool(is_draft)
    built_as_draft = str(state).startswith("draft")
    if not is_draft:
        return built_as_draft
    if not built_as_draft:
        return True
    built_at = str(state).partition(":")[2]  # a record written before the build time was kept has none: an aged draft
    return not built_at.isdigit() or _now() - int(built_at) > _DRAFT_FRESH_SECONDS

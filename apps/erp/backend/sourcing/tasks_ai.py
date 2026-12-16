"""ARCH-01 — off-thread runner for the interactive AI endpoints.

Each of the 8 request-path LLM endpoints used to call the model synchronously inside a DRF
view, pinning an ASGI threadpool thread for up to AI_REQUEST_TIMEOUT seconds. They now
enqueue ONE generic Celery task (queue "ai") and return 202 + task_id; the frontend polls
GET sourcing/ai-status/<task_id>/ (see `sourcing.ai_jobs`), mirroring the proven Excel
import pattern.

Every handler takes a JSON-safe payload dict (the view resolves and serializes anything
that needs the request/user visibility scope BEFORE enqueue) and returns the EXACT same
JSON-shaped dict the old synchronous view returned, so the frontend result contract is
unchanged. Business-gate failures are returned as {"error": CODE} results — never raised.
The task runs a SINGLE attempt (no autoretry — see run_ai_job) because every handler is a
paid-per-call LLM request and draft_quote also commits writes + billing.
"""

import logging
from types import SimpleNamespace

from celery import shared_task

logger = logging.getLogger(__name__)


def _handle_match(payload: dict) -> dict:
    from ai.services.matching import match_lines_to_catalog

    from accounts.models import CustomUser

    user = CustomUser.objects.filter(pk=payload["user_id"]).first() if payload.get("user_id") else None
    matches = match_lines_to_catalog(
        payload["lines"],
        domain_code=payload.get("domain_code"),
        top_k=payload.get("top_k") or 3,
        user=user,
    )
    return {"matches": matches}


def _handle_preflight(payload: dict) -> dict:
    from ai.services.preflight import pre_flight_check

    findings = pre_flight_check(payload["lines"], domain_code=payload.get("domain_code"))
    return {"findings": findings}


def _handle_extract(payload: dict) -> dict:
    """AI #6 — vision-extract a contract/invoice, then reconcile vs the КП/Contract in code.

    The view resolves the (expected_total, expected_currency, kind) record of truth with
    its visibility checks BEFORE enqueue and ships them JSON-safe (total as str) — the
    worker never re-does request-scoped authorization. The document itself travels as a
    erp-temp storage key (NOT base64 through the broker: prod redis-celery runs maxmemory
    128mb + noeviction, so a handful of queued 10MB uploads would brick all of Celery);
    the temp file is always deleted after the attempt.
    """
    from ai.services.documents import extract_document_fields, reconcile

    from core.storage import get_temp_storage

    file_key = payload["file_key"]
    try:
        with get_temp_storage().open(file_key) as stored:
            raw = stored.read()
        try:
            extracted = extract_document_fields(raw, payload["filename"])
        except RuntimeError as exc:
            # Same contract as the old sync view's 503: a stable error code the frontend maps.
            logger.warning("AI doc-extract failed: %s", exc)
            return {"error": "AI_EXTRACT_FAILED"}
    finally:
        get_temp_storage().delete(file_key)

    comparison = reconcile(extracted, payload.get("expected_total"), payload.get("expected_currency"))
    return {
        "reference": {"kind": payload.get("kind"), "id": payload.get("reference_id")},
        "extracted": extracted,
        "comparison": comparison,
    }


def _handle_import_lines(payload: dict) -> dict:
    """Q2 — импорт позиций КП из файла продавцом: vision-извлечение строк (Excel/PDF/фото) →
    вставка в КП продавца. Тот же экстрактор, что у покупателя (extract_request_items), но цель —
    КОНКРЕТНЫЙ КП по quote_id, а не deal.active_quote. Авторизация перепроверяется с записанным
    user (TOCTOU — как quote_diff): под очередью routing мог быть отозван. Файл едет storage-ключом
    (не через брокер), удаляется после попытки."""
    from ai.services.intake import extract_request_items

    from accounts.models import CustomUser
    from core.storage import get_temp_storage
    from crm.models import Quote
    from crm.services.quotes.bulk import import_extracted_lines_into_quote

    file_key = payload["file_key"]
    user = CustomUser.objects.filter(pk=payload["user_id"]).first()
    quote = Quote.objects.select_related("deal", "cost_currency_default").filter(pk=payload["quote_id"]).first()
    if user is None or quote is None:
        get_temp_storage().delete(file_key)
        return {"error": "QUOTE_NOT_FOUND"}
    try:
        with get_temp_storage().open(file_key) as stored:
            raw = stored.read()
        try:
            rows = extract_request_items(raw, payload.get("filename") or "upload")
        except (RuntimeError, ValueError) as exc:
            logger.warning("AI import-lines extract failed: %s", exc)
            return {"error": "AI_EXTRACT_FAILED"}
    finally:
        get_temp_storage().delete(file_key)

    added, truncated, err = import_extracted_lines_into_quote(quote, user, rows)
    if err:
        return {"error": err}
    return {"added": added, "recognized": len(rows), "truncated": truncated, "quote_id": quote.id}


def _current_job_id(payload: dict):
    """Id текущей задачи Celery (= `AIJob.celery_task_id`); `payload["job_id"]` — для прямого вызова в тестах."""
    if payload.get("job_id"):
        return str(payload["job_id"])
    from celery import current_task

    task_id = getattr(getattr(current_task, "request", None), "id", None)
    return str(task_id) if task_id else None


def _handle_parse_request_text(payload: dict) -> dict:
    """FIX-67 — заявка словами → строки КП. Текст берётся с самой сделки (полный текст клиента, иначе
    комментарий сделки), разбирается тем же извлечением, что и файл клиента (`extract_request_items`), строки
    дописываются в КП. Авторизация перепроверяется с записанным user (TOCTOU — как у import_lines).
    Выключенный ИИ / недоступный шлюз — коды `AI_DISABLED` / `AI_EXTRACT_FAILED`, не исключение.

    FIX-67b: (1) in-flight-блокировка КП снимается в `finally` — успех, код ошибки и исключение; (2) повторный
    запуск того же job (ретрай, повторная доставка) не вызывает платное извлечение и не дублирует строки."""
    from sourcing import parse_text_guard

    job_id = _current_job_id(payload)
    try:
        return _parse_request_text(payload, job_id)
    finally:
        parse_text_guard.release(payload["quote_id"], job_id)


def _parse_request_text(payload: dict, job_id) -> dict:
    from ai.models import AIJob
    from ai.services.intake import extract_request_items

    from accounts.models import CustomUser
    from crm.models import Quote
    from crm.services.draft_quote import deal_request_text
    from crm.services.quotes.bulk import import_extracted_lines_into_quote

    user = CustomUser.objects.filter(pk=payload["user_id"]).first()
    quote = Quote.objects.select_related("deal", "cost_currency_default").filter(pk=payload["quote_id"]).first()
    if user is None or quote is None:
        return {"error": "QUOTE_NOT_FOUND"}
    if job_id:
        # Уже применён этим же job: прежний итог, без платного повторного вызова модели.
        applied = AIJob.objects.filter(celery_task_id=job_id).values_list("applied_rows", flat=True).first()
        if applied is not None:
            return {"added": applied, "recognized": applied, "truncated": False, "quote_id": quote.id}
    text = deal_request_text(quote.deal)
    if not text:
        return {"error": "REQUEST_TEXT_EMPTY"}
    try:
        rows = extract_request_items(text.encode("utf-8"), "request.txt")
    except (RuntimeError, ValueError) as exc:
        logger.warning("AI parse-request-text failed: %s", exc)
        return {"error": "AI_DISABLED" if str(exc).startswith("AI_IMPORT_DISABLED") else "AI_EXTRACT_FAILED"}

    added, truncated, err = import_extracted_lines_into_quote(quote, user, rows, job_id=job_id)
    if err:
        return {"error": err}
    return {"added": added, "recognized": len(rows), "truncated": truncated, "quote_id": quote.id}


def _handle_compose(payload: dict) -> dict:
    from ai.services.compose import build_request_from_text

    return build_request_from_text(payload["text"], domain_code=payload.get("domain_code"))


def _handle_enrich(payload: dict) -> dict:
    from ai.services.enrich import enrich_product

    suggestion = enrich_product(
        payload["name"],
        domain_code=payload.get("domain_code"),
        mpn=payload.get("mpn"),
        gost=payload.get("gost"),
    )
    return {"suggestion": suggestion}


def _handle_quote_diff(payload: dict) -> dict:
    from accounts.models import CustomUser
    from crm.models import Quote
    from crm.services import quote_vs_request_diff, user_can_view_quote_diff

    quote = Quote.objects.select_related("deal").get(pk=payload["quote_id"])
    # Re-run the visibility gate with the recorded user: the view checked it at enqueue,
    # but under queue latency a routing revocation / member deactivation must not still
    # deliver the diff minutes later (TOCTOU).
    user = CustomUser.objects.get(pk=payload["user_id"])
    if not user_can_view_quote_diff(user, quote):
        return {"error": "NOT_AUTHORIZED"}
    return quote_vs_request_diff(quote)


def _handle_draft_quote(payload: dict) -> dict:
    """ADR-0006 Move 3 — build the pre-filled draft КП off-thread.

    The service's gate errors (stable UPPER_SNAKE codes) are mapped into an {"error": CODE}
    result — the frontend helper raises them as Error(CODE) for the existing apiErrors.* map.
    The success shape mirrors the old sync view exactly: {prefilled, quote_id, deal}.
    """
    from accounts.models import CustomUser
    from crm.models import Deal
    from crm.serializers import DealDetailSerializer
    from crm.services.draft_quote import generate_draft_quote

    user = CustomUser.objects.get(pk=payload["user_id"])
    quote, err, prefilled = generate_draft_quote(payload["deal_id"], user)
    if err:
        return {"error": err}
    deal = Deal.objects.get(pk=quote.deal_id)
    # The serializer's viewer-scoped fields (cost redaction, assigned_to, can_edit_request)
    # only read `request.user` — a user-carrying stand-in preserves the actor's projection
    # exactly as the old synchronous response did (the result is only readable by the owner).
    # build_absolute_uri is required by nested raw FileFields (Quote.pdf_file): returning
    # the URL unchanged yields a RELATIVE url, which is acceptable — the SPA downloads PDFs
    # via the authenticated download-pdf endpoint and never dereferences this field directly.
    serializer_context = {"request": SimpleNamespace(user=user, build_absolute_uri=lambda url: url)}
    return {
        "prefilled": prefilled,
        "quote_id": quote.id,
        "deal": DealDetailSerializer(deal, context=serializer_context).data,
    }


def _handle_catalog_import_ai(payload: dict) -> dict:
    """R5b — массовая загрузка каталога ЛЮБЫМ файлом (Excel/PDF/фото) через существующий ИИ.

    Файл едет storage-ключом (не через брокер — как extract/import_lines) и удаляется после
    попытки. Строки извлекает `ai.services.price_list.extract_price_rows` (бесплатный путь для
    нашего xlsx-шаблона, иначе vision-экстракция), дальше — ШТАТНОЕ ядро импорта
    `run_catalog_import_frame`: тот же разбор шапки, справочники и отчёт, что у import-catalog.
    Продавцовая авторизация выполнена вьюхой ДО постановки (supplier_company_id уже разрешён).
    """
    import pandas as pd
    from ai.services.price_list import extract_price_rows

    from core.storage import get_temp_storage
    from sourcing.ai_rows import drop_rows, load_rows, save_rows
    from sourcing.catalog_import import run_catalog_import_frame

    rows_token = payload.get("rows_token")
    if rows_token:
        # CAT-1: «Применить» после проверки — строки, которые человек видел в отчёте, без нового вызова ИИ.
        stored_rows = load_rows(rows_token)
        if stored_rows is None:
            return {"status": "error", "message": "ROWS_TOKEN_EXPIRED"}
        rows, ai_used = stored_rows["rows"], False
    else:
        storage_path = payload["storage_path"]
        try:
            with get_temp_storage().open(storage_path) as stored:
                raw = stored.read()
            try:
                rows, ai_used = extract_price_rows(raw, payload.get("filename") or "upload")
            except RuntimeError as exc:
                logger.warning("AI catalog import: extract failed: %s", exc)
                return {"status": "error", "message": "AI_EXTRACT_FAILED"}
        finally:
            get_temp_storage().delete(storage_path)

    if not rows:
        return {"status": "error", "message": "AI_EXTRACT_EMPTY"}

    dry_run = bool(payload.get("dry_run"))
    try:
        result = run_catalog_import_frame(
            pd.DataFrame(rows),
            supplier_company_id=payload.get("supplier_company_id"),
            dry_run=dry_run,
            actor_id=payload.get("actor_id"),
            valid_from=payload.get("valid_from"),
            valid_until=payload.get("valid_until"),
            owner_company_id=payload.get("owner_company_id"),
            import_id=payload.get("import_id"),
        )
    except ValueError as exc:
        # File-level fatal (NAME_COLUMN_NOT_FOUND) — same contract as process_catalog_import.
        return {"status": "error", "message": str(exc)}
    if rows_token:
        drop_rows(rows_token)
    elif dry_run:
        result["rows_token"] = save_rows(rows, payload.get("actor_id"))
    result["ai_used"] = ai_used
    result["ai_rows"] = len(rows)
    return result


def _handle_hs_classify(payload: dict) -> dict:
    """T4: пакетный подбор кодов для карточек. Предложения, НЕ применение.

    Сигнатура — СТРОГО (payload): диспетчер `run_ai_job` зовёт handler(payload), и лишний
    обязательный `user_id` ронял обе ТН ВЭД-фичи TypeError'ом в рантайме, при зелёных
    тестах — dispatch-тест существовал только для enrich. Владение карточками проверяется
    ДО постановки задачи (вьюха фильтрует can_manage), а `user_id` внутри
    `classify_products` не использовался вовсе.
    """
    from ai.services.hs_lookup import classify_products

    return classify_products(payload.get("product_ids") or [])


def _handle_hs_lookup(payload: dict) -> dict:
    """T3: «опишите товар своими словами» → код ТН ВЭД из справочника с объяснением."""
    from ai.services.hs_lookup import lookup_hs_code

    return lookup_hs_code(payload.get("description") or "")


def _handle_calc_parse_text(payload: dict) -> dict:
    """D2-1 — ИИ-разбор текста заявки в строки расчёта: только предложение, ничего не пишется (строки добавляет
    человек). Авторизация перепроверяется с записанным user (TOCTOU, как у import_lines)."""
    from accounts.models import CustomUser
    from crm.services.calculation import CalcError, parse_payload, parse_proposal

    user = CustomUser.objects.filter(pk=payload["user_id"]).first()
    if user is None:
        return {"error": "ROLE_NOT_PERMITTED"}
    encoded = payload.get("file_b64")
    try:
        checked = parse_payload(payload["deal_id"], user, payload.get("text"), has_file=bool(encoded))
    except CalcError as exc:
        return {"error": exc.code}
    if encoded:  # план 1.1: файл заявки (Word, Excel, PDF…) — байты в задаче, как у импорта каталога
        import base64

        return parse_proposal("", content=base64.b64decode(encoded), filename=payload.get("filename") or "request")
    return parse_proposal(checked["text"])


def _reporting_legacy_read(handler, *, reads):
    """ИМП-1б-2: у задания прежнего входа (`import_id` в задании) итог чтения уходит реестру — «Ждёт проверки» или
    «Не прочитан» с причиной. `reads(payload)` — читает ли это задание файл (проверка прайса — да, «Применить» — нет).
    """

    def wrapped(payload: dict) -> dict:
        import_id = payload.get("import_id")
        if not import_id or not reads(payload):
            return handler(payload)
        from ai.services.legacy_read import report_failure, report_result

        actor = payload.get("actor_id") or payload.get("user_id")
        try:
            result = handler(payload)
        except Exception:
            report_failure(import_id, actor)
            raise
        report_result(import_id, actor, result)
        return result

    wrapped.__name__ = getattr(handler, "__name__", "wrapped")
    return wrapped


FEATURE_HANDLERS = {
    "calc_parse_text": _reporting_legacy_read(_handle_calc_parse_text, reads=lambda payload: True),
    "match": _handle_match,
    "preflight": _handle_preflight,
    "extract": _handle_extract,
    "import_lines": _handle_import_lines,
    "parse_request_text": _handle_parse_request_text,
    "catalog_import_ai": _reporting_legacy_read(
        _handle_catalog_import_ai, reads=lambda payload: bool(payload.get("dry_run")) and not payload.get("rows_token")
    ),
    "compose": _handle_compose,
    "enrich": _handle_enrich,
    "quote_diff": _handle_quote_diff,
    "draft_quote": _handle_draft_quote,
    "hs_lookup": _handle_hs_lookup,
    "hs_classify": _handle_hs_classify,
}


# SINGLE ATTEMPT — deliberate deviation from the CONVENTIONS.md Celery convention
# (max_retries=3, autoretry_for=(Exception,), retry_backoff=True): every feature here is
# a paid-per-call model request (compose fires TWO calls per attempt), and draft_quote
# commits writes inside the handler. A blanket autoretry would multiply the spend up to 4x
# and, on any post-commit failure, duplicate the created quote. An interactive failure must surface to the user (who simply
# clicks again) — never silently re-execute.
@shared_task(
    bind=True,
    name="sourcing.run_ai_job",
    queue="ai",
    time_limit=600,
    soft_time_limit=540,
    max_retries=0,
)
def run_ai_job(self, feature: str, payload: dict) -> dict:
    """Dispatch one off-thread AI job to its feature handler (ARCH-01, single attempt).

    M1-ERP-06: the handler runs inside the job's trace scope (`ai.services.jobs`) — every gateway
    call carries session = this task id and the owning staff member; an exhausted daily budget
    becomes the result {"error": "AI_BUDGET_EXCEEDED"}."""
    from ai.services.jobs import run_traced_job

    handler = FEATURE_HANDLERS.get(feature)
    if handler is None:
        raise ValueError(f"Unknown AI job feature: {feature}")
    if feature == "calc_parse_text":
        # ERP отличает ждущее в очереди задание от потерянного по метке старта (best effort: без кэша - без метки)
        from sourcing.ai_parse_marks import mark_started

        mark_started(str(self.request.id or "adhoc"))
    return run_traced_job(str(self.request.id or "adhoc"), feature, handler, payload)

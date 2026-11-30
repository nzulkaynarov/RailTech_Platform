"""Сквозной поиск ⌘K: CRM — лиды и клиенты, ERP — сделки и документы; группы по модулям.

Заявка (ЗВ) ведёт в «Заявки в расчёте» с окном «Задание» (B-UIA-1) и находится у ролей с
разделом `erp.calc`. Каждая группа и каждый результат проходят по матрице ролей «вида»
(`platform-rbac.yaml`): что раздел скрывает, того в поиске нет. Сделки (заявки ЗВ, проекты ПР)
ищет сам ERP: `GET /crm/deals/?search=` по номеру (латиница ZV/PR и пробелы допустимы),
названию и компании (ERP-09); BFF поиск не повторяет.
"""

import asyncio
from typing import Any

from app.feeds.feed import SNAPSHOT_TTL_SECONDS, Feed, rows
from app.feeds.models import ObjectRef, SearchGroup, SearchHit, SearchResult
from app.feeds.numbers import (
    STEP_TITLES,
    deal_number,
    deal_ref,
    deal_step,
    deal_title,
    invoice_ref,
    lead_id_of,
    lead_number,
    lead_ref,
    letter_ref,
    memo_ref,
    quote_ref,
)
from app.feeds.snapshot import DEALS_PATH
from app.feeds.text import join, segment, short
from app.rbac import Access, allows
from app.rbac_generated import ModuleCode

GROUP_LIMIT = 10
HITS_LIMIT = 10
# Документы ERP, которые Платформа умеет открывать: тип -> раздел матрицы, который его показывает.
_DOC_RESOURCE = {
    "quote": "eds.drafts",
    "contract": "eds.projects",
    "invoice": "eds.payments",
    "act": "eds.projects",
}
# Реестр EDS (`GET /registry`): вид записи -> разделы каталога, любой из которых открывает его.
# Права внутри EDS решает сам EDS по токену `aud=eds` (нет `registry.read` — 403, записей нет);
# раздел каталога — второй замок: запись вида, который роли не открывается, не показывается.
_REGISTRY_SECTIONS: dict[str, tuple[str, ...]] = {
    "letter_in": ("eds.inbox",),
    "letter_out": ("eds.inbox", "eds.drafts", "eds.memo.create"),
    "quote": ("eds.drafts",),
    "memo": ("eds.memo.approve", "eds.memo.create"),
    "application": ("eds.memo.approve", "eds.memo.create"),
    "report": ("eds.memo.approve", "eds.memo.create"),
}
_DRAFT_STATUSES = frozenset({"DRAFT", "PENDING_TRADE_REVIEW", "PENDING_APPROVAL", "READY_TO_SEND"})


def _lead_hit(lead: dict[str, Any]) -> SearchHit | None:
    if not isinstance(lead.get("id"), int):
        return None
    name = str(lead.get("display_name") or lead_number(lead["id"]))
    return SearchHit(
        object=lead_ref(lead["id"], name, is_test=bool(lead.get("is_test"))),
        title=name,
        subtitle=join(lead_number(lead["id"]), short(lead.get("need_summary"), 80)) or None,
    )


def _client_hit(client: dict[str, Any]) -> SearchHit | None:
    if not isinstance(client.get("id"), int):
        return None
    name = str(client.get("name") or client["id"])
    inn = client.get("inn")
    ref = ObjectRef(
        kind="client",
        number=str(client["id"]),
        title=name,
        path=f"/crm/clients/{segment(str(client['id']))}?panel=open&tab=card",
        is_test=bool(client.get("is_test")),
    )
    return SearchHit(object=ref, title=name, subtitle=f"ИНН {inn}" if inn else None)


def _product_hit(product: dict[str, Any]) -> SearchHit | None:
    """FR-26: товар каталога по названию (ERP ищет с опечатками и в другой письменности)."""
    if not isinstance(product.get("id"), int):
        return None
    name = str(product.get("name") or product["id"])
    article = str(product.get("article") or "").strip()
    ref = ObjectRef(
        kind="product",
        number=article or str(product["id"]),
        title=name,
        path=f"/erp/catalog?item={product['id']}",
    )
    return SearchHit(object=ref, title=name, subtitle=article or None)


def _deal_hit(deal: dict[str, Any]) -> SearchHit:
    ref = deal_ref(deal)
    company = deal.get("company_name")
    return SearchHit(
        object=ref,
        title=deal_number(deal) + " · " + deal_title(deal)
        if deal_title(deal) != deal_number(deal)
        else deal_number(deal),
        subtitle=join(str(company) if company else None, STEP_TITLES[deal_step(deal)]) or None,
    )


def _doc_hit(doc: dict[str, Any], deals: dict[int, dict[str, Any]]) -> SearchHit | None:
    kind = doc.get("type")
    label = doc.get("label")
    if kind not in _DOC_RESOURCE or not isinstance(label, str) or not label:
        return None
    deal = deals.get(doc["deal"]) if isinstance(doc.get("deal"), int) else None
    context = deal_title(deal) if deal else None
    of_test = deal is not None and bool(deal.get("is_test"))  # ТЕСТ-2: метка «Тестовая»
    if kind == "quote":
        drafting = doc.get("status_code") in _DRAFT_STATUSES
        return SearchHit(
            object=quote_ref({"number": label}, title=context, drafting=drafting).model_copy(
                update={"is_test": of_test}
            ),
            title=label,
            subtitle=context,
        )
    if kind == "invoice" and isinstance(doc.get("id"), int):
        # Счёт — его карточка в «Счетах и оплатах», с проектом и без
        return SearchHit(
            object=invoice_ref(doc["id"], label, context).model_copy(update={"is_test": of_test}),
            title=label,
            subtitle=context,
        )
    if deal is not None and (project := deal_ref(deal)).kind == "project":
        # Договор и акт — их строка в карточке проекта: экран подсвечивает её по `?focus=<вид>:<id>`
        # и только если это текущий договор/акт проекта (у сделки их несколько — по КП и по счёту)
        record = doc.get("id")
        path = (
            f"{project.path}?focus={kind}:{record}"
            if kind in ("contract", "act") and isinstance(record, int)
            else project.path
        )
    elif deal is not None:
        path = deal_ref(deal).path
    else:
        # Без проекта открыть запись нечем: вкладка вида в «Все документы»
        path = f"/eds/documents?scope=all&kind={kind}"
    ref = ObjectRef(kind=kind, number=label, title=context, path=path, is_test=of_test)
    return SearchHit(object=ref, title=label, subtitle=context)


def _registry_hit(item: dict[str, Any]) -> SearchHit | None:
    """Запись реестра EDS: ВХ — «Входящие» (резолюция), СЗ/ЗЯ/ОТ — «На согласовании», КП — маршрут
    одобрения, ИСХ и документы вне согласования — карточка в «Все документы»."""
    kind = item.get("kind")
    number = item.get("number")
    title = item.get("title")
    if kind not in _REGISTRY_SECTIONS or not isinstance(number, str) or not number:
        return None
    subject = short(title, 80) if isinstance(title, str) else None
    client = item.get("client")
    company = client.get("name") if isinstance(client, dict) else None
    context = join(str(company) if company else None, subject) or None
    if kind == "letter_in":
        ref = letter_ref(number, subject)
        return SearchHit(object=ref, title=number, subtitle=context)
    if kind == "quote":
        # «Исходящие» — отправленные (одобренные); открытое, возвращённое и отклонённое — «Черновик»
        drafting = item.get("status") in ("open", "returned", "rejected")
        ref = quote_ref({"number": number}, title=subject, drafting=drafting)
        return SearchHit(object=ref, title=number, subtitle=context)
    document_id = item.get("id")
    if kind in ("memo", "application", "report") and item.get("status") != "draft":
        ref = memo_ref(number, subject)
        return SearchHit(object=ref, title=number, subtitle=context)
    if not isinstance(document_id, str):
        return None
    # Ящик документа: служебки, заявления, отчёты — «Внутренние», остальное — «Исходящие»
    box = "internal" if kind in ("memo", "application", "report") else "outgoing"
    path = f"/eds/documents?box={box}&scope=all&doc={segment(document_id)}&panel=open"
    ref = ObjectRef(
        kind="memo" if kind in ("memo", "application", "report") else "letter",
        number=number,
        title=subject,
        path=path,
    )
    return SearchHit(object=ref, title=number, subtitle=context)


async def search(feed: Feed, access: Access, query: str) -> SearchResult:
    # Запрос уходит в ERP и EDS как набран: номер, название и компанию разбирают они (в том числе
    # прежние номера). Номера строит схема нумерации, BFF префикс не переписывает.
    typed = query.strip()
    docs_query = typed
    can_leads = allows(access, "crm.leads", "read")
    can_clients = allows(access, "crm.clients", "read")
    can_docs = any(allows(access, res, "read") for res in set(_DOC_RESOURCE.values()))
    # Номер ЗВ открывает рабочий экран заявки «Заявки в расчёте» (B-UIA-1): раздел `erp.calc`.
    can_requests = allows(access, "erp.calc", "read")
    can_deals = allows(access, "eds.projects", "read") or can_requests
    lead_id = lead_id_of(query)
    can_registry = any(
        allows(access, res, "read") for sections in _REGISTRY_SECTIONS.values() for res in sections
    )

    async def leads() -> list[SearchHit]:
        if not can_leads:
            return []
        found, direct = await asyncio.gather(
            feed.get("crm", "/api/v1/leads", {"q": query.strip(), "limit": HITS_LIMIT}),
            feed.get("crm", f"/api/v1/leads/{lead_id}") if lead_id is not None else _none(),
        )
        candidates = ([direct] if isinstance(direct, dict) else []) + rows(found)
        seen: set[int] = set()
        hits: list[SearchHit] = []
        for lead in candidates:
            hit = _lead_hit(lead)
            if hit is not None and lead["id"] not in seen:
                seen.add(lead["id"])
                hits.append(hit)
        return hits

    async def clients() -> list[SearchHit]:
        if not can_clients:
            return []
        payload = await feed.get("crm", "/api/v1/clients", {"q": query.strip()})
        return [h for c in rows(payload) if (h := _client_hit(c)) is not None]

    async def deals_and_docs() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        deal_rows, doc_rows = await asyncio.gather(
            feed.get("erp", DEALS_PATH, {"search": query.strip(), "page_size": HITS_LIMIT})
            if can_deals
            else _none(),
            feed.get(
                "erp",
                "/api/v1/crm/analytics/search-documents/",
                {"q": docs_query, "limit": HITS_LIMIT},
            )
            if can_docs
            else _none(),
        )
        return rows(deal_rows), rows(doc_rows)

    async def products() -> list[SearchHit]:
        if not allows(access, "erp.stock", "read"):
            return []
        payload = await feed.get("erp", "/api/v1/calc/catalog/", {"q": query.strip()})
        return [h for p in rows(payload)[:HITS_LIMIT] if (h := _product_hit(p)) is not None]

    async def registry() -> list[dict[str, Any]]:
        if not can_registry:
            return []
        payload = await feed.get("eds", "/api/v1/registry", {"q": typed, "limit": HITS_LIMIT})
        return rows(payload)

    (
        lead_hits,
        client_hits,
        (all_deals, all_docs),
        registry_rows,
        product_hits,
    ) = await asyncio.gather(leads(), clients(), deals_and_docs(), registry(), products())
    matching = [d for d in all_deals if isinstance(d.get("id"), int)]
    index = await _deals_of_documents(feed, matching, all_docs)
    requests = [_deal_hit(d) for d in matching if deal_ref(d).kind == "request" and can_requests]
    projects = [
        _deal_hit(d)
        for d in matching
        if deal_ref(d).kind == "project" and allows(access, "eds.projects", "read")
    ]
    documents = [
        h
        for doc in all_docs
        if allows(access, _DOC_RESOURCE.get(str(doc.get("type")), "admin"), "read")
        and (h := _doc_hit(doc, index)) is not None
    ]
    known = {h.object.number for h in documents}
    # У каждой версии КП свой маршрут EDS и общий номер; реестр отдаёт новые первыми, поэтому
    # первая запись пары (вид, номер) — последняя версия.
    unique: dict[tuple[str, str], dict[str, Any]] = {}
    for r in registry_rows:
        unique.setdefault((str(r.get("kind")), str(r.get("number"))), r)
    from_registry = [
        h
        for r in unique.values()
        if any(
            allows(access, res, "read") for res in _REGISTRY_SECTIONS.get(str(r.get("kind")), ())
        )
        and (h := _registry_hit(r)) is not None
        and h.object.number not in known  # КП уже нашёл поиск документов ERP
    ]
    by_module: dict[ModuleCode, list[SearchHit]] = {
        "crm": [*lead_hits, *client_hits, *requests],
        "eds": [*projects, *documents, *from_registry],
        "erp": product_hits,
    }
    groups = [
        SearchGroup(module=module, items=hits[:GROUP_LIMIT])
        for module, hits in by_module.items()
        if hits
    ]
    return SearchResult(groups=groups, sources=feed.sources)


async def _deals_of_documents(
    feed: Feed, found: list[dict[str, Any]], docs: list[dict[str, Any]]
) -> dict[int, dict[str, Any]]:
    """Сделки для подписей документов («проект», путь на вкладку «Документы»): найденные поиском и
    сделки документов, которых среди них нет, — по id (не больше `HITS_LIMIT` запросов)."""
    index = {int(d["id"]): d for d in found}
    missing = list(
        dict.fromkeys(
            int(doc["deal"])
            for doc in docs
            if isinstance(doc.get("deal"), int) and int(doc["deal"]) not in index
        )
    )[:HITS_LIMIT]
    loaded = await asyncio.gather(
        *(
            feed.get("erp", f"{DEALS_PATH}{deal_id}/", ttl=SNAPSHOT_TTL_SECONDS)
            for deal_id in missing
        )
    )
    for payload in loaded:
        if isinstance(payload, dict) and isinstance(payload.get("id"), int):
            index[int(payload["id"])] = payload
    return index


async def _none() -> None:
    return None

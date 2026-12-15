"""Документы карточки товара в портале (CAT-CARD-2): кто и какой файл может скачать, имя файла, аудит выдачи.

Правило видимости одно, им же пользуется и список `CatalogItem.documents` (`catalog.published.client_documents`): карточка
опубликована, документ привязан к ней, отмечен «видно клиенту» и действует (срок «действует до» не прошёл, пусто — бессрочно).
Иначе `None` — для API это 404, одинаковый для скрытого, просроченного, чужого и несуществующего документа.

Имя файла строится из названия документа и расширения хранимого файла; имя загруженного файла (`original_name`) клиенту не
отдаётся — в нём бывает имя поставщика (ORCHESTRATOR §3.5).
"""

from __future__ import annotations

import mimetypes
import os
import re

from catalog.models import TechDocument
from catalog.published import client_visible_documents, published_products
from core.file_streaming import storage_file_response

_UNSAFE_FILENAME = re.compile(r"[^\w\-.]+", flags=re.UNICODE)
_MAX_STEM = 80


def find_client_document(product_id: int, document_id: int) -> TechDocument | None:
    """Документ опубликованной карточки, видимый клиенту и действующий; иначе `None`."""
    if not published_products().filter(pk=product_id).exists():
        return None
    return client_visible_documents().filter(pk=document_id, product_id=product_id).first()


def client_documents_for_products(product_ids) -> list[TechDocument]:
    """Документы карточек из `product_ids` на уровне документа — тот же предикат `client_visible_documents`, что у Кабинета
    (`find_client_document`): «видно клиенту», проверка пройдена, срок не прошёл. Публикация карточки здесь НЕ требуется:
    это условие Кабинета (`find_client_document`), а в письме КП товар уже раскрыт клиенту самим КП. Порядок — по id."""
    ids = {pid for pid in product_ids if pid}
    if not ids:
        return []
    return list(client_visible_documents().filter(product_id__in=ids).order_by("id"))


def download_name(document: TechDocument) -> str:
    """Название документа + расширение хранимого файла: `Сертификат_соответствия.pdf`."""
    stem = _UNSAFE_FILENAME.sub("_", (document.title or "").strip()).strip("_.")[:_MAX_STEM].strip("_.")
    extension = os.path.splitext(document.file.name)[1].lower()
    return f"{stem or f'document-{document.pk}'}{extension}"


def content_type(document: TechDocument) -> str:
    return mimetypes.guess_type(document.file.name)[0] or document.content_type or "application/octet-stream"


def file_response(document: TechDocument):
    """Поток файла из приватного хранилища (вложение) или `None`, если файл потерян в хранилище."""
    if not document.file:
        return None
    try:
        response = storage_file_response(
            document.file.storage,
            document.file.name,
            content_type=content_type(document),
            as_attachment=True,
            filename=download_name(document),
        )
    except (OSError, ValueError):  # FileNotFoundError — подкласс OSError
        return None
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    # Файл пишет сотрудник: SVG или HTML из хранилища не должен выполнять скрипт на домене кабинета, даже если его откроют
    # по прямой ссылке (как `serve_public_media`).
    response["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    return response


def record_issue(document: TechDocument, *, contact, session, ip: str) -> None:
    """Аудит выдачи: кто (контакт, сессия, IP), что (вид, номер, id документа и карточки) и когда (метка записи).

    Код события тот же, что у документов сделки (`document.downloaded_by_client`): подпись и лента уже есть у ERP и Платформы;
    отличает запись `source: catalog` и `entity_type: tech_document`.
    """
    from crm.models import ActivityLog

    ActivityLog.objects.create(
        action="Клиент скачал документ",
        event_code="document.downloaded_by_client",
        event_params={
            "document_id": document.pk,
            "kind": document.kind,
            "number": document.number,
            "product_id": document.product_id,
            "source": "catalog",
            "contact_id": contact.pk,
            "contact_name": contact.name,
            "session_id": session.pk,
            "ip": ip,
        },
        detail=f"{document.title}: {contact.name}",
        entity_type="tech_document",
        entity_id=document.pk,
        company_id=contact.company_id,
        contact_id=contact.pk,
    )


def record_mail_issue(document: TechDocument, *, quote, user=None) -> None:
    """Аудит выдачи документа товара клиенту письмом КП: тот же журнал и те же поля, что у `record_issue` (вид, номер,
    id документа и карточки), источник `quote_mail`, плюс КП. Ни имени, ни почты получателя в записи нет — только id контакта.
    """
    from crm.models import ActivityLog
    from crm.services.quotes._shared import resolve_quote_contact

    contact = resolve_quote_contact(quote)
    ActivityLog.objects.create(
        action="Документ товара отправлен клиенту письмом КП",
        event_code="catalog.document_mailed",
        event_params={
            "document_id": document.pk,
            "kind": document.kind,
            "number": document.number,
            "product_id": document.product_id,
            "source": "quote_mail",
            "quote_id": quote.pk,
            "quote_number": quote.number or "",
            "contact_id": contact.pk if contact is not None else None,
        },
        detail=document.title,
        user=user,
        entity_type="tech_document",
        entity_id=document.pk,
        company_id=quote.deal.company_id,
        contact_id=contact.pk if contact is not None else None,
        deal_id=quote.deal_id,
    )

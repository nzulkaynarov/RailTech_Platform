"""Документы товаров в письме КП (QUOTE-ITEM-DOCS).

Клиент просит обновить КП и прислать информацию о продукции — одним письмом. Сотрудник в окне отправки КП видит документы
позиций этого КП, видимые клиенту, и снимает отметку с лишних; отмеченные уходят вложениями в письмо КП.

* Правило видимости документа — одно, из каталога (`catalog.published.client_visible_documents`: «видно клиенту», проверка
  пройдена, срок не прошёл): им же пользуется Кабинет, который дополнительно требует опубликованную карточку (в письме товар уже
  раскрыт самим КП). Здесь оно проверяется на
  сервере при выборе и ещё раз при сборке письма — невидимый документ не приложить даже прямым запросом.
* Хранилища и копий файлов нет: вложение читается из файла документа товара. Выбор сотрудника лежит в
  `Quote.send_report["mail_documents"]` (без миграции) до сборки письма и стирается после неё.
* Предел вложений — существующий (`notifications.mail_bus`): не больше `MAX_ATTACHMENTS` в письме (КП — одно из них), все
  вложения вместе не больше `MAX_ATTACHMENTS_TOTAL_BYTES`; на PDF КП оставлен запас. Превышение — отказ до отправки.
* Выдача пишется в журнал выдачи документов товара (`record_mail_issue`) с источником `quote_mail`.
"""

from __future__ import annotations

import logging

from notifications.mail_bus import MAX_ATTACHMENT_BYTES, MAX_ATTACHMENTS, MAX_ATTACHMENTS_TOTAL_BYTES

logger = logging.getLogger(__name__)

STAGE_KEY = "mail_documents"
#: Запас под PDF КП в общем пределе вложений письма.
PDF_RESERVE_BYTES = 5 * 1024 * 1024
MAX_DOCUMENTS = MAX_ATTACHMENTS - 1  # одно вложение — PDF КП
MAX_DOCUMENTS_BYTES = MAX_ATTACHMENTS_TOTAL_BYTES - PDF_RESERVE_BYTES

DOCUMENT_NOT_AVAILABLE = "DOCUMENT_NOT_AVAILABLE"
DOCUMENTS_TOO_MANY = "DOCUMENTS_TOO_MANY"
DOCUMENTS_TOO_LARGE = "DOCUMENTS_TOO_LARGE"
DOCUMENT_FILE_MISSING = "DOCUMENT_FILE_MISSING"
ERROR_CODES = frozenset({DOCUMENT_NOT_AVAILABLE, DOCUMENTS_TOO_MANY, DOCUMENTS_TOO_LARGE, DOCUMENT_FILE_MISSING})


def _quote_product_ids(quote) -> list[int]:
    return list(
        quote.items.filter(display_type="ITEM", product__isnull=False).values_list("product_id", flat=True).distinct()
    )


def offered_documents(quote) -> list:
    """Документы позиций КП, которые можно приложить: видимые клиенту (правило каталога), по порядку id."""
    from portal.services.catalog_documents import client_documents_for_products

    return client_documents_for_products(_quote_product_ids(quote))


def file_size(document) -> int:
    """Размер файла в хранилище; нет файла — `DOCUMENT_FILE_MISSING` (письмо без него не отправляется)."""
    try:
        return int(document.file.size)
    except (OSError, ValueError):
        raise ValueError(DOCUMENT_FILE_MISSING) from None


def offered_for_window(quote) -> list[dict]:
    """Строки блока «Документы товаров» в окне отправки: без файла и имени загруженного файла."""
    from portal.services.catalog_documents import download_name

    from catalog.models import DocumentKind

    documents = offered_documents(quote)
    kinds = {k.code: k.name for k in DocumentKind.objects.filter(code__in={d.kind for d in documents})}
    rows = []
    for doc in documents:
        try:
            size = file_size(doc)
        except ValueError:
            continue  # файл потерян в хранилище: приложить нечего, в окне не показываем
        rows.append(
            {
                "id": doc.pk,
                "title": doc.title,
                "kind_name": kinds.get(doc.kind, doc.kind),
                "number": doc.number,
                "file_name": download_name(doc),
                "size_bytes": size,
            }
        )
    return rows


def validate(quote, document_ids) -> list:
    """Выбранные документы → объекты в порядке выбора. Чужой, невидимый, непроверенный, просроченный или потерянный документ,
    лишнее число и превышение размера — `ValueError(<код>)`; ничего не записывается."""
    ids = list(dict.fromkeys(int(i) for i in document_ids))
    if not ids:
        return []
    allowed = {doc.pk: doc for doc in offered_documents(quote)}
    if any(i not in allowed for i in ids):
        raise ValueError(DOCUMENT_NOT_AVAILABLE)
    if len(ids) > MAX_DOCUMENTS:
        raise ValueError(DOCUMENTS_TOO_MANY)
    selected = [allowed[i] for i in ids]
    total = 0
    for doc in selected:
        size = file_size(doc)
        if size > MAX_ATTACHMENT_BYTES:
            raise ValueError(DOCUMENTS_TOO_LARGE)
        total += size
    if total > MAX_DOCUMENTS_BYTES:
        raise ValueError(DOCUMENTS_TOO_LARGE)
    return selected


def stage(quote, document_ids) -> list[int]:
    """Проверить и запомнить выбор сотрудника для письма КП (пустой список — «без документов»). Возвращает id."""
    from django.db import transaction

    from crm.models import Quote

    selected = validate(quote, document_ids or [])
    ids = [doc.pk for doc in selected]
    with transaction.atomic():
        fresh = Quote.objects.select_for_update().get(pk=quote.pk)
        report = dict(fresh.send_report or {})
        report[STAGE_KEY] = ids
        fresh.send_report = report
        fresh.save(update_fields=["send_report", "updated_at"])
    quote.send_report = fresh.send_report
    return ids


def staged_ids(quote) -> list[int]:
    report = quote.send_report if isinstance(quote.send_report, dict) else {}
    return [int(i) for i in report.get(STAGE_KEY) or []]


def clear(quote) -> None:
    """Стереть выбор после сборки письма: свежее чтение под блокировкой, чтобы не затереть итог почты."""
    from django.db import transaction

    from crm.models import Quote

    with transaction.atomic():
        fresh = Quote.objects.select_for_update().get(pk=quote.pk)
        report = dict(fresh.send_report or {})
        if report.pop(STAGE_KEY, None) is not None:
            fresh.send_report = report
            fresh.save(update_fields=["send_report", "updated_at"])


def collect_for_email(quote) -> tuple[list[tuple[str, bytes, str]], list]:
    """Вложения письма КП из выбора сотрудника: `([(имя, байты, тип)], [документы])`.

    Видимость и пределы проверяются ещё раз в момент сборки (документ мог скрыться или выйти по сроку между выбором и
    отправкой): такой документ в письмо не попадает, а превышение — `ValueError`, письмо без документов не уходит."""
    from portal.services.catalog_documents import content_type, download_name

    ids = staged_ids(quote)
    if not ids:
        return [], []
    try:
        documents = validate(quote, ids)
    except ValueError as exc:
        if str(exc) == DOCUMENT_NOT_AVAILABLE:
            allowed = {doc.pk for doc in offered_documents(quote)}
            documents = validate(quote, [i for i in ids if i in allowed])
            logger.warning(
                "Quote %s: %d staged document(s) are no longer visible to the client",
                quote.pk,
                len(ids) - len(documents),
            )
        else:
            raise
    attachments = []
    for doc in documents:
        try:
            doc.file.open("rb")
            attachments.append((download_name(doc), doc.file.read(), content_type(doc)))
        finally:
            doc.file.close()
    return attachments, documents

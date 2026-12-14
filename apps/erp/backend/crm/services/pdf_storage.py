"""Сохранение отрендеренного PDF в документ (FIX-2xa).

Рендер идёт долго (WeasyPrint, Celery), а объект прочитан ДО него. Полный ``save()`` после рендера
записал бы поверх БД устаревшие статус, даты и прочие поля — например, ``SENT`` поверх ``APPROVED``,
если клиент принял КП, пока шёл рендер. Поэтому рендер пишет ТОЛЬКО поле файла.
"""

from django.core.files.base import ContentFile


def safe_file_name(filename: str) -> str:
    """Имя файла без разделителей пути: номер по SPEC-v3 §2.2 несёт «/» (`ДОГ-2026/104`), а в имени файла
    вложения или ключа хранилища «/» — подкаталог. `Contract_ДОГ-2026/104.pdf` → `Contract_ДОГ-2026-104.pdf`."""
    return filename.replace("/", "-").replace("\\", "-")


def save_rendered_pdf(instance, filename: str, content: ContentFile, field: str = "pdf_file") -> None:
    """Записать файл в ``field`` и обновить в БД только это поле (``update_fields``)."""
    getattr(instance, field).save(safe_file_name(filename), content, save=False)
    instance.save(update_fields=[field])


def save_rendered_quote_pdf(quote, filename: str, content: ContentFile, *, rendered_as_draft: bool) -> bool:
    """Записать PDF КП, только если состояние «проект / выпущено» не изменилось за время рендера.

    Рендер «Открыть PDF» у неотправленного КП идёт в очереди и может завершиться ПОСЛЕ отправки: ``send_to_client``
    замораживает КП и сбрасывает ``pdf_file``, и запоздавший файл с пометкой «Проект» лёг бы поверх, ушёл клиенту в
    письме и стал бы файлом КП навсегда (``QUOTE_PDF_IMMUTABLE``). Поэтому перед записью строка КП блокируется
    (``select_for_update``) и состояние читается заново: не совпало с тем, с которым шёл рендер, — файл отбрасывается.
    Возвращает ``True``, если файл записан. Вызывать внутри транзакции.
    """
    from crm.models import Quote
    from crm.services.documents import quote_is_draft

    locked = Quote.objects.select_for_update().only("id", "frozen_at", "pdf_file").get(pk=quote.pk)
    if quote_is_draft(locked) != rendered_as_draft:
        return False
    save_rendered_pdf(locked, filename, content)
    quote.pdf_file = locked.pdf_file
    return True

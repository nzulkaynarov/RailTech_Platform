"""Публичная проверка подлинности по коду (`/api/portal/v1/verify/{code}`): отзыв при отмене документа (DOC-CANCEL).

QR на PDF, который уже у клиента, ведёт на запись `PortalDocumentVerification`. Отменённый документ не должен
оставаться на ней «Действует», поэтому любая отмена документа с кодом проверки (договор, счёт, акт) отзывает запись здесь,
в той же транзакции, что и смена статуса. У документа без кода (счёт, не подписанный через ЭДО) отзывать нечего — вызов ничего не делает.
"""

from typing import Optional

from django.utils import timezone


def revoke_verification(code: Optional[str], reason: str) -> int:
    """Отозвать запись проверки с этим кодом: `status=revoked`, время и причина. Число изменённых записей."""
    if not code:
        return 0
    from portal.models import PortalDocumentVerification

    return PortalDocumentVerification.objects.filter(code=code).update(
        status="revoked", revoked_at=timezone.now(), revocation_reason=reason
    )


def revoke_document_verification(document, reason: str) -> int:
    """То же по самому документу: код берётся из `document.verification_code`, если он у вида документа есть."""
    return revoke_verification(getattr(document, "verification_code", "") or "", reason)

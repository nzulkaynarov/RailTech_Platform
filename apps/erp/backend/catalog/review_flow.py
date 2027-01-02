"""Закрытие открытой проверки карточки (PART-2): публикация, снятие, архив и повторная отправка не оставляют её «висеть».

У карточки не больше одной открытой `ProductReview` (`catalog_one_pending_review`). Любое решение сотрудника по статусу
карточки обязано её закрыть: иначе следующая отправка партнёра упирается в ограничение базы. Очередь проверки (PART-3)
использует те же функции для решений «опубликована» и «возвращена».
"""

from __future__ import annotations

from django.utils import timezone

from .models import ProductReview


def close_pending_review(
    product, decision: str, actor=None, *, reason: str = "", field_issues: list | None = None
) -> int:
    """Закрыть открытую проверку карточки решением `decision`; сколько закрыто (0 — открытой не было).

    `reason` и `field_issues` — общий комментарий и замечания по полям при возврате (`clean_issues`).
    """
    return close_pending_reviews([product.pk], decision, actor, reason=reason, field_issues=field_issues)


def close_pending_reviews(
    product_ids, decision: str, actor=None, *, reason: str = "", field_issues: list | None = None
) -> int:
    """То же для пачки карточек — одним запросом."""
    return ProductReview.objects.filter(product_id__in=product_ids, decision=ProductReview.Decision.PENDING).update(
        decision=decision,
        decided_by=actor if getattr(actor, "pk", None) else None,
        decided_at=timezone.now(),
        reason=reason,
        field_issues=list(field_issues or []),
    )

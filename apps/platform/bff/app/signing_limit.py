"""Права подписи: выдаёт не больше, чем имеет сам, и себе — только владелец (ADR-0033 п. 6).

Правило выдачи ролей (`grant_exceeds_own`, CRM) измеряет разделы каталога; у права подписи свои
меры — виды документов, лимит суммы и срок, а данные о том, что есть у выдающего, лежат в EDS.
Пометка владельца платформы приходит из сессии (CRM `is_platform_owner`), в EDS её нет, поэтому
решает BFF: он видит и пометку, и действующие полномочия выдающего. Отказ — тот же 403 `FORBIDDEN`
с `details.reason = grant_exceeds_own`, что у выдачи ролей (`clients/crm_users.py`).

Расширением считается только то, что делает полномочие шире: новый вид, больший или снятый лимит,
более поздний или снятый срок, более ранний старт. Сужение, отзыв и правка основания или примечания проверки не требуют.
"""

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.clients.crm_users import GRANT_EXCEEDS_MESSAGE, GRANT_EXCEEDS_REASON
from app.errors import PlatformError

SELF_MESSAGE = "Выдать полномочие подписи себе может только владелец платформы."
OWN_KINDS = "kinds"  # `details.fields`: вида нет среди своих полномочий
OWN_LIMIT = "limit"
OWN_TERM = "valid_to"
OWN_START = "valid_from"
SELF = "self"  # `details.kind`: полномочие выдают самому себе


@dataclass(frozen=True, slots=True)
class Terms:
    """Что даёт полномочие: виды, лимит (`None` — без лимита) и конец срока (`None` — бессрочно)."""

    kinds: tuple[str, ...]
    limit: Decimal | None
    currency: str | None
    valid_to: dt.date | None
    valid_from: dt.date | None = None


def terms_of(raw: dict[str, Any]) -> Terms:
    """Условия из ответа EDS (`limit_amount` — строка `1000.00`, срок — ISO-дата)."""
    amount, valid_to = raw.get("limit_amount"), raw.get("valid_to")
    valid_from = raw.get("valid_from")
    return Terms(
        kinds=tuple(raw.get("kinds") or ()),
        limit=Decimal(amount) if amount is not None else None,
        currency=raw.get("limit_currency"),
        valid_to=dt.date.fromisoformat(valid_to) if valid_to else None,
        valid_from=dt.date.fromisoformat(valid_from) if valid_from else None,
    )


def _limit_fits(own: Terms, want: Terms) -> bool:
    if own.limit is None:
        return True
    return want.limit is not None and want.currency == own.currency and want.limit <= own.limit


def _term_fits(own: Terms, want: Terms) -> bool:
    if own.valid_to is None:
        return True
    return want.valid_to is not None and want.valid_to <= own.valid_to


def _start_fits(own: Terms, want: Terms) -> bool:
    """Начало не раньше начала своего полномочия (нет даты у выдающего — не мерим)."""
    return own.valid_from is None or want.valid_from is None or want.valid_from >= own.valid_from


def exceeding(held: Sequence[Terms], want: Terms) -> list[str]:
    """Что в желаемом полномочии выше того, что есть у выдающего (`kinds`, `limit`, `valid_to`).

    Каждый вид должен покрываться одним из своих действующих полномочий, и по этому же полномочию
    лимит и срок не ниже желаемых."""
    fields: list[str] = []
    for kind in want.kinds:
        covering = [h for h in held if kind in h.kinds]
        if not covering:
            if OWN_KINDS not in fields:
                fields.append(OWN_KINDS)
            continue
        if any(
            _limit_fits(h, want) and _term_fits(h, want) and _start_fits(h, want) for h in covering
        ):
            continue
        bad = [
            name
            for name, fits in (
                (OWN_LIMIT, _limit_fits),
                (OWN_TERM, _term_fits),
                (OWN_START, _start_fits),
            )
            if not any(fits(h, want) for h in covering)
        ]
        for name in bad or [OWN_LIMIT]:  # пусто: по отдельности достижимо, вместе — нет
            if name not in fields:
                fields.append(name)
    return [name for name in (OWN_KINDS, OWN_LIMIT, OWN_TERM, OWN_START) if name in fields]


def widened(old: Terms, new: Terms) -> bool:
    """Правка делает полномочие шире: добавлен вид, лимит больше или снят, срок позже или снят."""
    if set(new.kinds) - set(old.kinds):
        return True
    if old.limit is not None and not _limit_fits(old, new):
        return True
    if old.valid_to is not None and not _term_fits(old, new):
        return True
    return old.valid_from is not None and not _start_fits(old, new)


def refusal(kind: str, fields: Sequence[str] = ()) -> PlatformError:
    """403 `FORBIDDEN` / `grant_exceeds_own`: формат и текст как у выдачи ролей в CRM."""
    message = SELF_MESSAGE if kind == SELF else GRANT_EXCEEDS_MESSAGE
    return PlatformError(
        "FORBIDDEN",
        message,
        status_code=403,
        source="bff",
        details={
            "reason": GRANT_EXCEEDS_REASON,
            "kind": kind,
            "sections": [],
            "fields": list(fields),
            "levels": {},
        },
    )

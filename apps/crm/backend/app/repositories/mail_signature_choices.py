"""Signature set chosen by a person for a correspondence (SIG-3), keyed by the recipient address.

The choices are one row of `settings` (a map «hash of the address -> set and time»): no address is
stored, and a write merges into the row, so two people switching at once keep both choices.
"""

from collections.abc import Iterable
from datetime import UTC, datetime
from hashlib import sha256
from typing import get_args

from sqlalchemy import String, cast, func, update
from sqlalchemy.dialects.postgresql import ARRAY, insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.signature_sets import SigSet
from app.models.leads import Setting

KEY = "mail_signature_choices"


def addresses(to: Iterable[str | None]) -> list[str]:
    """Normalised recipient addresses."""
    return sorted({a.strip().lower() for a in to if a and a.strip()})


def _keys(to: Iterable[str | None]) -> list[str]:
    return [sha256(address.encode()).hexdigest() for address in addresses(to)]


async def remembered(session: AsyncSession, to: Iterable[str | None]) -> SigSet | None:
    """The latest choice made for any of the recipients; None - nobody chose."""
    keys = _keys(to)
    if not keys:
        return None
    row = await session.get(Setting, KEY, populate_existing=True)
    if row is None:
        return None
    found = [row.value[key] for key in keys if key in row.value]
    if not found:
        return None
    latest = max(found, key=lambda choice: str(choice.get("at", "")))
    return next((s for s in get_args(SigSet) if s == latest.get("set")), None)


async def remember(
    session: AsyncSession, to: Iterable[str | None], sig_set: SigSet, user_id: int | None
) -> int:
    keys = _keys(to)
    if not keys:
        return 0
    choice = {"set": sig_set, "at": datetime.now(UTC).isoformat(), "by": user_id}
    stmt = insert(Setting).values(key=KEY, value=dict.fromkeys(keys, choice), updated_by=user_id)
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=[Setting.key],
            set_={
                "value": Setting.value.op("||")(stmt.excluded.value),
                "updated_by": user_id,
                "updated_at": func.now(),
            },
        )
    )
    return len(keys)


async def forget(session: AsyncSession, to: Iterable[str | None]) -> None:
    keys = _keys(to)
    if keys:
        await session.execute(
            update(Setting)
            .where(Setting.key == KEY)
            .values(value=Setting.value.op("-")(cast(keys, ARRAY(String))))
        )

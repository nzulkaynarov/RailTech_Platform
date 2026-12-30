"""Signature set chosen by a person for a correspondence (SIG-3), keyed by the recipient address.

The choices are one row of `settings` (a map «hash of the address -> set and time»): no address is
stored, and a write merges into the row, so two people switching at once keep both choices. The
hash is keyed (HMAC with a key derived from the server secret for this purpose only): without the
secret a stored hash cannot be matched to a guessed address.
"""

import hmac
from collections.abc import Iterable
from datetime import UTC, datetime
from functools import lru_cache
from hashlib import sha256
from typing import Final, get_args

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import String, cast, func, update
from sqlalchemy.dialects.postgresql import ARRAY, insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.domain.signature_sets import SigSet
from app.models.leads import Setting

KEY = "mail_signature_choices"
_PURPOSE: Final = b"rt-mail-signature-choice-v1"


@lru_cache(maxsize=1)
def _derive(secret: str) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_PURPOSE).derive(
        secret.encode()
    )


def addresses(to: Iterable[str | None]) -> list[str]:
    """Normalised recipient addresses."""
    return sorted({a.strip().lower() for a in to if a and a.strip()})


def key_of(address: str) -> str:
    """The key of a normalised address in the stored map."""
    secret = _derive(get_settings().jwt_secret.get_secret_value())
    return hmac.new(secret, address.encode(), sha256).hexdigest()


def _keys(to: Iterable[str | None]) -> list[str]:
    return [key_of(address) for address in addresses(to)]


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

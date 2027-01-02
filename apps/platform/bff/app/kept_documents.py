"""The documents of a project card, kept for a few seconds of one session (SRV-LIMITS-2).

The screen asks for the card and then, separately, for the recipient links of each document; the
links come with the card, so they are read from here instead of asking ERP again. A write moves the
session to a new generation of keys: the old ones are no longer read and expire by themselves, with
no walk over the whole Redis.
"""

from typing import Any

KEPT_SECONDS = 8
#: far longer than any kept card, so a generation that expires cannot bring an old card back
GENERATION_SECONDS = 3600


def _generation_key(sid: str) -> str:
    return f"feed:{sid}:cards"


async def documents_key(redis: Any, sid: str, ref: str) -> str:
    generation = await redis.get(_generation_key(sid))
    # under the session's feed cache: a bus hint drops it together with the rest
    return f"feed:{sid}:data:card:{int(generation or 0)}:{ref}"


async def drop_kept_documents(redis: Any, sid: str) -> None:
    await redis.incr(_generation_key(sid))
    await redis.expire(_generation_key(sid), GENERATION_SECONDS)

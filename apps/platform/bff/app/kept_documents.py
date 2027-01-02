"""The documents of a project card, kept for a few seconds of one session (SRV-LIMITS-2).

The screen asks for the card and then, separately, for the recipient links of each document; the
links come with the card, so they are read from here instead of asking ERP again.
"""

from typing import Any

KEPT_SECONDS = 8


def documents_key(sid: str, ref: str) -> str:
    # under the session's feed cache: a bus hint drops it together with the rest
    return f"feed:{sid}:data:card:{ref}"


async def drop_kept_documents(redis: Any, sid: str) -> None:
    async for key in redis.scan_iter(match=documents_key(sid, "*"), count=200):
        await redis.delete(key)

"""Another person's phone and e-mail are shown only with a journal record (owner 10.11).

One place writes that record, for the card in «Люди» and for the signature chooser.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from app.security import audit


async def record_reveal(session: AsyncSession, actor: audit.Actor, user_id: int, name: str) -> None:
    """«Who, when, whose»; the caller answers with the contacts only if this commits."""
    await audit.record(session, actor, "contact.reveal", "staff", user_id, after={"name": name})

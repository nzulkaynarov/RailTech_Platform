"""The client's address of a КП, shared by the letters and the portal."""

from typing import Optional


def public_quote_url(quote) -> Optional[str]:
    """The quote's page in the Cabinet (it asks to sign in), or None before send (no `public_access_token` yet).
    ONE place owns the address (Rule 8): portal API, summary and letters. A personal `/d/<token>` link is minted by
    the letter and the event that know their recipient."""
    if not getattr(quote, "public_access_token", None):
        return None
    from portal.services.doc_links import quote_page_url

    return quote_page_url(quote)

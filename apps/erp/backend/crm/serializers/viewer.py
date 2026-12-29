"""What the viewer of a response may see: asked once per response, not once per row (DEALS-LIST-1)."""


def sees_costs(context, quote) -> bool:
    """`can_view_quote_costs_for` for the viewer of this response. Every КП belongs to the own company, so the answer does
    not depend on the quote; it is kept in the serializer context shared by all nested serializers."""
    cached = context.get("sees_costs")
    if cached is None:
        from accounts.services.permissions import can_view_quote_costs_for

        user = getattr(context.get("request"), "user", None)
        cached = context["sees_costs"] = bool(user and quote is not None and can_view_quote_costs_for(user, quote))
    return cached

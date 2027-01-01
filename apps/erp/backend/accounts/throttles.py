"""Anti-abuse throttles for sensitive unauthenticated auth endpoints.

The global AnonRateThrottle (20/min) is far too loose to stop targeted abuse like
password-reset email bombing. These add tight, purpose-built limits.
"""

import hashlib
from collections.abc import Mapping

from rest_framework.throttling import ScopedRateThrottle, SimpleRateThrottle

from accounts.services.sso import verified_subject


class PasswordResetEmailThrottle(SimpleRateThrottle):
    """Throttle forgot-password by the TARGET email, not the requester IP.

    An IP-based throttle alone lets an attacker rotate IPs to keep bombing one
    victim's inbox. Keying on the requested email caps how many reset emails any
    single address can receive per window, regardless of source IP.
    """

    scope = "password_reset_email"

    def get_cache_key(self, request, view):
        email = (request.data.get("email") or "").strip().lower()
        if not email:
            return None  # nothing to key on → fall through to the IP-scoped throttle
        # SEC-tail: hash the email before using it as the cache ident so no plaintext
        # address (PII) is ever written to Redis. sha256 is deterministic → the same
        # address maps to the same key, so throttling still works exactly as before.
        ident = hashlib.sha256(email.encode("utf-8")).hexdigest()
        return self.cache_format % {"scope": self.scope, "ident": ident}


def _sso_subject(request):
    """`sub` проверенного токена из тела или None; тело и токен читаются один раз на запрос.

    Любая ошибка разбора — это None: такой запрос считается по адресу, а не выпадает из счёта.
    """
    if not hasattr(request, "_sso_subject"):
        try:
            data = request.data
            subject = verified_subject(data.get("token")) if isinstance(data, Mapping) else None
        except Exception:  # noqa: BLE001 — лимит обязан посчитать любой запрос
            subject = None
        request._sso_subject = subject
    return request._sso_subject


class SsoExchangeThrottle(SimpleRateThrottle):
    """Обмен SSO-токена: один счётчик на человека — `sub` проверенного токена CRM."""

    scope = "sso_exchange"

    def get_cache_key(self, request, view):
        subject = _sso_subject(request)
        if subject is None:
            return None  # считает SsoExchangeUnverifiedThrottle
        return self.cache_format % {"scope": self.scope, "ident": subject}


class SsoExchangeUnverifiedThrottle(SimpleRateThrottle):
    """Обмен без проверенного токена (нет, подделан, просрочен): лимит по адресу вызывающего."""

    scope = "sso_exchange_unverified"

    def get_cache_key(self, request, view):
        if _sso_subject(request) is not None:
            return None
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


# IP-scoped throttle whose rate is taken from the view's `throttle_scope`
# (DEFAULT_THROTTLE_RATES). Re-exported so views import everything from one place.
__all__ = [
    "PasswordResetEmailThrottle",
    "ScopedRateThrottle",
    "SsoExchangeThrottle",
    "SsoExchangeUnverifiedThrottle",
]

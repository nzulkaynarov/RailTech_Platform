"""Обмен SSO-токена сотрудника CRM на сессию ERP (CONTRACTS §6, docs/architecture/sso-token.md, M3-CRM-06).

Токен обменивает BFF Платформы. Выдачи токена ERP для входа в CRM нет (служила переходу между старыми SPA).

Реализует:
1. Проверку и обмен входящего SSO-токена (iss=crm, aud=erp).
2. Проверку срока (exp − iat ≤ 60 с), допуск часов (≤ 5 с), одноразовость jti (10 мин в кэше).
3. Поиск пользователя только по `sub` через CrmUserMapping; обмен не создаёт пользователей и не меняет права
   (FIX-10, решение владельца 2026-10-18); запись в аудит (ActivityLog).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

import jwt
from django.conf import settings
from django.core.cache import cache
from integration.models import CrmUserMapping
from integration.services.provision import split_full_name
from sales.models import ActivityLog

from accounts.constants import GRANTING_PERMISSIONS
from accounts.models import CompanyMember, CustomUser
from core.cache import UNAVAILABLE_MESSAGE, CacheUnavailable, fail_closed
from core.tenant import own_company

logger = logging.getLogger(__name__)

SSO_ALGORITHM = "HS256"
SSO_TOKEN_TTL_S = 60
SSO_CLOCK_LEEWAY_S = 5
SSO_JTI_CACHE_TTL_S = 600  # 10 минут


class SsoError(Exception):
    """Базовая ошибка SSO."""

    def __init__(self, detail: str, status_code: int = 401):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


class SsoValidationError(SsoError):
    def __init__(self, detail: str = "INVALID_SSO_TOKEN"):
        super().__init__(detail=detail, status_code=401)


class SsoForbiddenError(SsoError):
    def __init__(self, detail: str = "FORBIDDEN"):
        super().__init__(detail=detail, status_code=403)


class SsoNotConfiguredError(SsoError):
    def __init__(self, detail: str = "SSO_NOT_CONFIGURED"):
        super().__init__(detail=detail, status_code=503)


class SsoUnavailableError(SsoError):
    """Хранилище одноразовых `jti` (кэш) недоступно: вход отклонён, токен не погашен и не принят «на веру» (S0-2)."""

    def __init__(self, detail: str = "SSO_TEMPORARILY_UNAVAILABLE"):
        super().__init__(detail=detail, status_code=503)
        self.message = UNAVAILABLE_MESSAGE


def get_sso_secrets() -> List[str]:
    """Активные ключи SSO (первый подписывает); пусто — SSO выключен (FIX-01: ключа по умолчанию нет)."""
    raw = getattr(settings, "PLATFORM_SSO_SECRET", [])
    if isinstance(raw, str):
        return [s.strip() for s in raw.split(",") if s.strip()]
    if isinstance(raw, (list, tuple)):
        return [str(s).strip() for s in raw if str(s).strip()]
    return []


def build_staff_user_payload(user: CustomUser, crm_user_id: int) -> Dict[str, Any]:
    company = own_company()
    member = CompanyMember.objects.filter(user=user, company=company, is_active=True).first() if company else None

    roles: List[Dict[str, str]] = []
    permissions: List[str] = []

    if user.is_superuser:
        roles.append({"code": "admin", "name": "Администратор"})
        permissions = list(GRANTING_PERMISSIONS)
    elif member:
        for r in member.company_roles.all():
            code = (r.code or "calculation").lower()
            roles.append({"code": code, "name": r.name})
            if isinstance(r.permissions, list):
                for p in r.permissions:
                    if p not in permissions:
                        permissions.append(p)
    if not roles:
        roles.append({"code": "calculation", "name": "Расчёт"})

    return {
        "erp_user_id": user.pk,
        "crm_user_id": crm_user_id,
        "email": user.email,
        "name": user.get_full_name() or user.username,
        "roles": roles,
        "permissions": permissions,
        "platform_access": ["crm", "erp"],
    }


def _require_sso_enabled() -> None:
    if not getattr(settings, "PLATFORM_SSO_ENABLED", False):
        raise SsoForbiddenError("SSO_DISABLED")


def _decode_sso_token(token: str, secrets: List[str]) -> Tuple[Optional[Dict[str, Any]], Optional[Exception]]:
    """Claims токена CRM с верной подписью, issuer, audience и сроком; иначе None и причина (журнал — у вызывающего)."""
    payload = None
    last_err = None

    for secret in secrets:
        try:
            payload = jwt.decode(
                token,
                secret,
                algorithms=[SSO_ALGORITHM],
                audience="erp",
                issuer="crm",
                leeway=SSO_CLOCK_LEEWAY_S,
                options={"require": ["exp", "iat", "sub", "iss", "aud", "jti"]},
            )
            break
        except (jwt.ExpiredSignatureError, jwt.InvalidAudienceError, jwt.InvalidIssuerError) as e:
            last_err = e
            break  # Нарушение claims — повторная проверка другим секретом не поможет
        except jwt.PyJWTError as e:
            last_err = e
            continue
        except Exception as e:  # строка, которую нельзя даже разобрать, — такой же непроверенный токен
            last_err = e
            break

    return payload, last_err


def verified_subject(token: Any) -> Optional[str]:
    """`sub` проверенного токена CRM — ключ лимита обмена (accounts/throttles.py). Токен не гасит."""
    if not isinstance(token, str) or not token:
        return None
    payload, _ = _decode_sso_token(token, get_sso_secrets())
    return None if payload is None else str(payload["sub"])


def verify_and_exchange_sso_token(token: str, client_ip: Optional[str] = None) -> Tuple[CustomUser, Dict[str, Any]]:
    _require_sso_enabled()
    if not token or not isinstance(token, str):
        raise SsoValidationError("TOKEN_REQUIRED")

    secrets = get_sso_secrets()
    if not secrets:
        raise SsoNotConfiguredError()
    payload, decode_error = _decode_sso_token(token, secrets)
    if payload is None:
        logger.warning("SSO token verification failed: %s", decode_error)
        raise SsoValidationError("INVALID_SSO_TOKEN")

    # 3б. Срок жизни токена: exp − iat ≤ 60 с (+ допуск часов 5 с), иначе 401 даже при верной подписи
    try:
        lifetime = int(payload["exp"]) - int(payload["iat"])
    except (ValueError, TypeError):
        raise SsoValidationError("INVALID_SSO_TOKEN")
    if lifetime <= 0 or lifetime > SSO_TOKEN_TTL_S + SSO_CLOCK_LEEWAY_S:
        logger.warning("SSO token lifetime %s s exceeds the contract limit", lifetime)
        raise SsoValidationError("INVALID_SSO_TOKEN")

    jti = payload.get("jti")
    if not jti or not isinstance(jti, str):
        raise SsoValidationError("INVALID_JTI")

    # 4. Проверка одноразовости jti (хранится 10 минут)
    cache_key = f"sso_jti:{jti}"
    try:
        with fail_closed():  # кэш недоступен — отказ входа, а не пропуск: иначе токен можно было бы предъявить повторно
            was_added = cache.add(cache_key, True, timeout=SSO_JTI_CACHE_TTL_S)
    except CacheUnavailable as exc:
        logger.warning("SSO exchange refused: one-time jti store (cache) is unavailable")
        raise SsoUnavailableError() from exc
    if not was_added:
        logger.warning("SSO token replay attack detected: jti=%s", jti)
        raise SsoValidationError("TOKEN_ALREADY_USED")

    # 5. Пользователь — только по sub (crm_user_id) через сопоставление; по e-mail не ищем и не создаём
    try:
        crm_user_id = int(payload["sub"])
    except (ValueError, TypeError):
        raise SsoValidationError("INVALID_SUB")

    mapping = CrmUserMapping.objects.filter(crm_user_id=crm_user_id).select_related("user").first()
    if mapping is None:
        raise SsoForbiddenError("USER_NOT_PROVISIONED")
    user = mapping.user
    if not user.is_active:
        raise SsoForbiddenError("USER_INACTIVE")

    # Из токена обновляются только email и name; роли, права и is_superuser — только провижинингом.
    email = str(payload.get("email") or "").strip().lower()
    name = str(payload.get("name") or "").strip()
    update_fields: List[str] = []
    if email and user.email != email:
        if CustomUser.objects.filter(email__iexact=email).exclude(pk=user.pk).exists():
            logger.warning("SSO exchange: email of crm_user %s is taken by another ERP user, kept as is", crm_user_id)
        else:
            user.email = email
            update_fields.append("email")
    if name:
        # N-03 (FIX-64): имя делится на имя и фамилию тем же правилом, что при провижининге; раньше всё имя
        # писалось в first_name и `get_full_name()` давал «Имя Фамилия Фамилия».
        first_name, last_name = split_full_name(name)
        if (user.first_name, user.last_name) != (first_name, last_name):
            user.first_name, user.last_name = first_name, last_name
            update_fields += ["first_name", "last_name"]
    if update_fields:
        user.save(update_fields=update_fields)

    # 6. Аудит sso.exchange
    try:
        ActivityLog.objects.create(
            user=user,
            action="sso.exchange",
            event_code="sso.exchange",
            event_params={
                "iss": payload.get("iss"),
                "sub": payload.get("sub"),
                "jti": jti,
                "ip": client_ip or "",
            },
            detail=f"SSO exchange from {payload.get('iss')} for crm_user #{crm_user_id} (jti={jti})",
        )
    except Exception as e:
        logger.warning("Failed to record ActivityLog for sso.exchange: %s", e)

    staff_user = build_staff_user_payload(user, crm_user_id=crm_user_id)
    return user, staff_user

"""Подписант бумажного оригинала договора из реестра полномочий EDS (OBL-1): сервисные пути EDS, токен ERP → EDS.

ERP не хранит реестр и не угадывает подписанта: кто вправе подписать вид документа на сумму в день D, отвечает EDS
(`GET/POST /api/v1/service/signing/paper-signers[/check]`). Недоступность EDS — отдельная ошибка `EdsSigningUnavailable`,
а не «подписант не найден»: человеку нельзя сказать «нет полномочия», когда реестр просто не ответил.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Optional

import httpx
from django.conf import settings

TIMEOUT_SECONDS = 10


class EdsSigningUnavailable(Exception):
    """Сеть, токен или EDS временно недоступны."""


def _headers() -> dict[str, str]:
    token = settings.SERVICE_TOKEN_ERP_TO_EDS
    if not token:
        raise EdsSigningUnavailable("SERVICE_TOKEN_ERP_TO_EDS is not set")
    return {"Authorization": f"Bearer {token}"}


def _money(amount: Optional[Decimal], currency: Optional[str]) -> dict[str, str]:
    if amount is None or not currency:
        return {}
    return {"amount": f"{Decimal(amount):.2f}", "currency": currency}


def _call(method: str, path: str, **kwargs: Any) -> dict[str, Any]:
    url = f"{settings.EDS_INTERNAL_URL}/api/v1/service/signing{path}"
    try:
        response = httpx.request(method, url, headers=_headers(), timeout=TIMEOUT_SECONDS, **kwargs)
    except httpx.HTTPError as exc:
        raise EdsSigningUnavailable(str(exc)) from exc
    if response.status_code != 200:
        raise EdsSigningUnavailable(f"HTTP {response.status_code}")
    return dict(response.json())


def paper_signers(kind: str, amount: Optional[Decimal], currency: Optional[str], on_date: dt.date) -> list[dict]:
    """Из кого выбирать подписанта: уполномоченные с учётной записью и без неё (`signs_off_system`)."""
    params = {"kind": kind, "on_date": on_date.isoformat(), **_money(amount, currency)}
    return list(_call("GET", "/paper-signers", params=params)["signers"])


def check_paper_signer(
    kind: str,
    amount: Optional[Decimal],
    currency: Optional[str],
    on_date: dt.date,
    *,
    crm_user_id: Optional[int] = None,
    erp_person_id: Optional[int] = None,
) -> dict[str, Any]:
    """Итог проверки: `{allowed, signer, reason, message}` — отказ с причиной словами EDS."""
    body = {
        "kind": kind,
        "on_date": on_date.isoformat(),
        **_money(amount, currency),
        "signer": {"crm_user_id": crm_user_id, "erp_person_id": erp_person_id},
    }
    return _call("POST", "/paper-signers/check", json=body)

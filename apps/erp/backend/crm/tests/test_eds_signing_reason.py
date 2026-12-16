"""OBL-PAPER-FIX: реестр полномочий не ответил — причина видна в журнале и на экране, а не «Повторите позже» на всё.

Настоящий `eds_signing` (без подмены реестра): пустой токен → `SIGNING_REGISTRY_NOT_CONFIGURED`, сбой сети или не-200 →
`SIGNING_REGISTRY_UNAVAILABLE`; в журнале одна строка с причиной и без токена; `signing_choice` не глотает ошибку молча.
"""

import datetime as dt
import logging

import httpx
import pytest
from django.utils import timezone

from crm.constants import ContractStatusCode as S
from crm.services import signing_choice
from crm.tests.projects_world import api, contract_in, pw  # noqa: F401

pytestmark = pytest.mark.django_db

URL = "/api/v1/crm/contracts/{id}/paper-signers/"
SECRET = "very-secret-service-token"
LOGGER = "integration.services.eds_signing"


def _list(pw):  # noqa: F811
    contract = contract_in(pw, S.ISSUED_EXTERNAL, client_signed_at=timezone.now())
    return api(pw.accountant).get(URL.format(id=contract.id)), contract


def _reasons(caplog):
    return [r.getMessage() for r in caplog.records if r.name == LOGGER]


def test_empty_token_is_its_own_reason(pw, settings, caplog):  # noqa: F811
    settings.SERVICE_TOKEN_ERP_TO_EDS = ""
    caplog.set_level(logging.WARNING, logger=LOGGER)
    response, _ = _list(pw)
    assert response.status_code == 424
    assert response.json()["detail"] == "SIGNING_REGISTRY_NOT_CONFIGURED"
    assert "Повтор не поможет" in response.json()["reason"]
    assert any("reason=token_not_set" in line for line in _reasons(caplog))


def test_network_error_is_transient_and_logged_without_the_token(pw, settings, monkeypatch, caplog):  # noqa: F811
    settings.SERVICE_TOKEN_ERP_TO_EDS = SECRET
    settings.EDS_INTERNAL_URL = "http://eds-api:8000"

    def boom(*args, **kwargs):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "request", boom)
    caplog.set_level(logging.WARNING, logger=LOGGER)
    response, _ = _list(pw)
    assert response.status_code == 424 and response.json()["detail"] == "SIGNING_REGISTRY_UNAVAILABLE"
    lines = _reasons(caplog)
    assert any("reason=ConnectError host=eds-api:8000" in line for line in lines)
    assert SECRET not in caplog.text


def test_http_status_is_logged(pw, settings, monkeypatch, caplog):  # noqa: F811
    settings.SERVICE_TOKEN_ERP_TO_EDS = SECRET
    monkeypatch.setattr(httpx, "request", lambda *a, **k: httpx.Response(401, json={}))
    caplog.set_level(logging.WARNING, logger=LOGGER)
    response, _ = _list(pw)
    assert response.status_code == 424 and response.json()["detail"] == "SIGNING_REGISTRY_UNAVAILABLE"
    assert any("reason=HTTP 401" in line for line in _reasons(caplog))
    assert SECRET not in caplog.text


def test_working_registry_returns_the_list(pw, settings, monkeypatch):  # noqa: F811
    settings.SERVICE_TOKEN_ERP_TO_EDS = SECRET
    signer = {"crm_user_id": None, "erp_person_id": 7, "full_name": "Анна Пример", "signs_off_system": True}
    monkeypatch.setattr(httpx, "request", lambda *a, **k: httpx.Response(200, json={"signers": [signer]}))
    response, _ = _list(pw)
    assert response.status_code == 200 and response.json()["signers"][0]["full_name"] == "Анна Пример"


def test_signing_choice_keeps_behaviour_but_logs_a_warning(pw, settings, caplog):  # noqa: F811
    settings.SERVICE_TOKEN_ERP_TO_EDS = ""
    caplog.set_level(logging.WARNING, logger=LOGGER)
    contract = contract_in(pw, S.ISSUED_EXTERNAL, client_signed_at=timezone.now())
    assert signing_choice._holders("contract", contract, dt.date.today()) is None
    assert any("operation=holders:contract" in line and "reason=token_not_set" in line for line in _reasons(caplog))


def test_credentials_in_the_eds_url_never_reach_the_log(pw, settings, monkeypatch, caplog):  # noqa: F811
    settings.SERVICE_TOKEN_ERP_TO_EDS = SECRET
    settings.EDS_INTERNAL_URL = "http://user:hunter2@eds-api:8000"

    def boom(*args, **kwargs):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "request", boom)
    caplog.set_level(logging.WARNING, logger=LOGGER)
    _list(pw)
    assert any("host=eds-api:8000" in line for line in _reasons(caplog))
    assert "hunter2" not in caplog.text and "user:" not in caplog.text

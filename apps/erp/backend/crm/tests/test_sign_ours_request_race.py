"""SIGN-DEPUTY-3: «Подписать от компании» и «На подпись» одного договора, два соединения сразу.

Оба пути берут строку договора и решают по перечитанному: либо запрос уносит в EDS записанного подписанта, либо подпись
отклоняется, пока запрос ждёт виз. Иначе записанный подписант остаётся для EDS неизвестен и ставит визу за замещаемого.
"""

import threading
import time

import pytest
from django.db import connection
from documents.models import DocumentTemplateKind
from integration.models import CommercialSigningRequest, CrmUserMapping
from rt_bus.django.models import Outbox

from crm.services import contract_original, contract_templates, signing_outbound
from crm.tests.projects_world import eds_registry, pw  # noqa: F401
from crm.tests.test_contract_templates import generate, make_template, rules

pytestmark = pytest.mark.django_db(transaction=True)

SIGNER = 902


@pytest.fixture
def draft(pw, eds_registry, monkeypatch):  # noqa: F811
    from crm.constants import ContractStatusCode, DealStageCode, QuoteStatusCode
    from crm.models import ContractStatus, DealStage, QuoteStatus
    from crm.tasks import render_document_pdf

    # транзакционный тест после себя очищает таблицы: справочники из миграций заводим сами
    DocumentTemplateKind.objects.get_or_create(code="CONTRACT", defaults={"name": "CONTRACT"})
    for model, codes in (
        (QuoteStatus, QuoteStatusCode),
        (DealStage, DealStageCode),
        (ContractStatus, ContractStatusCode),
    ):
        values = [value for key, value in vars(codes).items() if key.isupper() and isinstance(value, str)]
        for order, code in enumerate(values):
            model.objects.get_or_create(code=code, defaults={"name": code, "sort_order": order})
    monkeypatch.setattr(render_document_pdf, "delay", lambda *a, **k: None)
    rules(pw, contract_auto_send=False, contract_sign_before_send=True)
    make_template(pw)
    contract, _ = generate(pw)
    CrmUserMapping.objects.update_or_create(user=pw.accountant, defaults={"crm_user_id": 901})
    CrmUserMapping.objects.update_or_create(user=pw.director, defaults={"crm_user_id": SIGNER})
    eds_registry.add_user(SIGNER, "Борис Пример")
    return contract


def _pause_under_lock(monkeypatch, module, name):
    """The first one stops right after taking the row, so the second runs while the first is not committed."""
    original = getattr(module, name)
    inside = threading.Event()

    def paused(*args, **kwargs):
        if not inside.is_set():
            inside.set()
            time.sleep(1.5)
        return original(*args, **kwargs)

    monkeypatch.setattr(module, name, paused)
    return inside


@pytest.mark.parametrize("request_first", [True, False], ids=["request_first", "sign_first"])
def test_signing_by_the_company_and_sending_to_sign_at_once(pw, draft, monkeypatch, request_first):  # noqa: F811
    results: dict = {}

    def run(name, call):
        try:
            results[name] = call()
        except Exception as exc:  # the assertions below show it
            results[name] = exc
        finally:
            connection.close()

    def sign():
        return contract_templates.sign_by_company(draft.pk, pw.accountant, {"crm_user_id": SIGNER})

    def send():
        fresh = type(draft).objects.get(pk=draft.pk)
        return signing_outbound.request_commercial_signing(kind="contract", doc=fresh, user=pw.accountant)

    sign_thread = threading.Thread(target=run, args=("sign", sign))
    send_thread = threading.Thread(target=run, args=("send", send))
    if request_first:
        inside = _pause_under_lock(monkeypatch, signing_outbound, "_check_can_be_signed")
        first, second = send_thread, sign_thread
    else:
        inside = _pause_under_lock(monkeypatch, contract_original, "registry_signer")
        first, second = sign_thread, send_thread
    first.start()
    assert inside.wait(timeout=30)
    second.start()
    for thread in (first, second):
        thread.join(timeout=60)

    assert isinstance(results["send"], CommercialSigningRequest), results
    signed, refusal = results["sign"]
    [event] = [row.envelope for row in Outbox.objects.filter(type=signing_outbound.SIGNING_REQUESTED)]
    recorded = (event["data"].get("recorded_signer") or {}).get("crm_user_id")
    if request_first:
        assert signed is None and str(refusal) == "SIGN_OURS_VISAS_PENDING"
        assert recorded is None
        assert type(draft).objects.get(pk=draft.pk).manager_signed_at is None
    else:
        assert refusal is None
        assert recorded == SIGNER

"""DOC-CANCEL: сотрудник отменяет договор, счёт и акт из карточки проекта.

* договор: `withdraw` из любого статуса до подписи, причина обязательна, подписанный — нет; право `contract.manage`;
* счёт: `cancel` только без оплат, список `actions` в карточке повторяет то, что разрешит сервис;
* акт: `cancel_actions` в карточке; причина обязательна; согласованный акт не отменяется;
* отменённый документ уходит из карточки, проект снова предлагает сформировать договор.
"""

import pytest
from integration.tests import bus_support
from integration.tests import world as w

from crm.constants import ActStatusCode as A
from crm.constants import ContractStatusCode as S
from crm.constants import InvoiceStatusCode
from crm.models import ActivityLog
from crm.tests.projects_world import api, contract_in, pw  # noqa: F401

pytestmark = pytest.mark.django_db

CARD = "/api/v1/crm/projects/{id}/"
CANCELLABLE = [S.DRAFT, S.PENDING_CLIENT, S.PENDING_MANAGER, S.ISSUED_EXTERNAL, S.REJECTED]


def _card(user, pw):  # noqa: F811
    return api(user).get(CARD.format(id=pw.deal.id)).json()


def _withdraw(user, contract, reason="Условия изменились"):
    return api(user).post(f"/api/v1/crm/contracts/{contract.id}/withdraw/", {"reason": reason}, format="json")


@pytest.mark.parametrize("status", CANCELLABLE)
def test_contract_is_cancelled_before_signing(pw, status):  # noqa: F811
    contract = contract_in(pw, status)
    assert _card(pw.accountant, pw)["contract"]["cancel_actions"] == ["withdraw"]
    response = _withdraw(pw.accountant, contract)
    assert response.status_code == 200, response.content
    contract.refresh_from_db()
    assert contract.status.code == S.CANCELLED
    entry = ActivityLog.objects.get(event_code="contract.cancelled", entity_id=contract.id)
    assert entry.reason == "Условия изменились" and entry.user_id == pw.accountant.id
    assert bus_support.published("contract.status_changed")
    card = _card(pw.accountant, pw)
    assert card["contract"] is None and card["can_create_contract"] is True


def test_cancel_action_is_not_mixed_into_old_actions(pw):  # noqa: F811
    contract_in(pw, S.PENDING_CLIENT)
    contract = _card(pw.accountant, pw)["contract"]
    assert "withdraw" not in contract["actions"] and contract["cancel_actions"] == ["withdraw"]


@pytest.mark.parametrize("status", [S.SIGNED, S.CANCELLED])
def test_signed_or_cancelled_contract_is_not_withdrawn(pw, status):  # noqa: F811
    contract = contract_in(pw, status)
    response = _withdraw(pw.accountant, contract)
    assert response.status_code == 409 and response.json() == {"detail": "CONTRACT_TRANSITION_NOT_ALLOWED"}
    contract.refresh_from_db()
    assert contract.status.code == status


def test_contract_cancel_needs_a_reason(pw):  # noqa: F811
    contract = contract_in(pw, S.DRAFT)
    for body in ({}, {"reason": "  "}):
        response = api(pw.accountant).post(f"/api/v1/crm/contracts/{contract.id}/withdraw/", body, format="json")
        assert response.status_code == 400 and response.json() == {"detail": "REASON_REQUIRED"}
    contract.refresh_from_db()
    assert contract.status.code == S.DRAFT


def test_contract_cancel_needs_the_right(pw):  # noqa: F811
    contract = contract_in(pw, S.DRAFT)
    for user in (pw.manager, pw.supply):
        assert _withdraw(user, contract).status_code == 403
        assert _card(user, pw)["contract"]["cancel_actions"] == []
    for user in (pw.outsider, pw.stranger):
        assert _withdraw(user, contract).status_code in (403, 404)
    contract.refresh_from_db()
    assert contract.status.code == S.DRAFT


def test_invoice_cancel_is_offered_only_without_payments(pw, grant):  # noqa: F811
    grant(pw.accountant, "finance.invoice")
    contract = contract_in(pw, S.SIGNED)
    issued = w.add_invoice(pw.deal, InvoiceStatusCode.ISSUED, total="5", contract=contract)
    paid = w.add_invoice(pw.deal, InvoiceStatusCode.PAID, total="5", contract=contract)
    by_id = {i["id"]: i for i in _card(pw.accountant, pw)["invoices"]}
    assert by_id[issued.id]["actions"] == ["cancel"] and by_id[paid.id]["actions"] == []
    assert api(pw.accountant).post(f"/api/v1/crm/invoices/{paid.id}/cancel/").status_code == 400
    assert api(pw.accountant).post(f"/api/v1/crm/invoices/{issued.id}/cancel/").status_code == 200
    assert [i["id"] for i in _card(pw.accountant, pw)["invoices"]] == [paid.id]
    assert all(i["actions"] == [] for i in _card(pw.manager, pw)["invoices"])


@pytest.mark.parametrize("status", [A.DRAFT, A.ISSUED])
def test_act_cancel_is_offered_and_needs_a_reason(pw, status):  # noqa: F811
    contract = contract_in(pw, S.SIGNED)
    invoice = w.add_invoice(pw.deal, InvoiceStatusCode.ISSUED, total="5", contract=contract)
    act = w.add_act(pw.deal, status, contract=contract, invoice=invoice)
    assert _card(pw.accountant, pw)["act"]["cancel_actions"] == ["cancel"]
    assert _card(pw.manager, pw)["act"]["cancel_actions"] == []
    url = f"/api/v1/crm/acts/{act.id}/cancel/"
    assert api(pw.accountant).post(url, {}, format="json").status_code == 400
    assert api(pw.accountant).post(url, {"reason": "Ошибка в сумме"}, format="json").status_code == 200
    assert _card(pw.accountant, pw)["act"] is None


def test_signed_act_is_not_cancelled(pw):  # noqa: F811
    contract = contract_in(pw, S.SIGNED)
    invoice = w.add_invoice(pw.deal, InvoiceStatusCode.ISSUED, total="5", contract=contract)
    act = w.add_act(pw.deal, A.SIGNED, contract=contract, invoice=invoice)
    assert _card(pw.accountant, pw)["act"]["cancel_actions"] == []
    response = api(pw.accountant).post(f"/api/v1/crm/acts/{act.id}/cancel/", {"reason": "Ошибка"}, format="json")
    assert response.status_code == 400 and response.json() == {"detail": "ACT_CANCEL_NOT_ALLOWED"}

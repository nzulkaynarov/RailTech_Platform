"""DOC-CANCEL: сотрудник отменяет договор, счёт и акт из карточки проекта.

* договор: `withdraw` из любого статуса до подписи, причина обязательна, подписанный — нет; право `contract.manage`;
* счёт: `cancel` только без оплат, список `actions` в карточке повторяет то, что разрешит сервис;
* акт: `cancel_actions` в карточке; причина обязательна; согласованный акт не отменяется;
* отменённый договор уходит из карточки, проект снова предлагает сформировать договор; отменённые счёт и акт остаются в
  карточке строкой «Отменён» с причиной, а публичная проверка подлинности такого документа отдаёт «Отозван».
"""

from datetime import date
from decimal import Decimal

import pytest
from django.db import transaction
from django.utils import timezone
from integration.models import CommercialSigningRequest
from integration.tests import bus_support
from integration.tests import world as w
from portal.models import PortalDocumentVerification
from rest_framework.test import APIClient

from crm.constants import ActStatusCode as A
from crm.constants import ContractStatusCode as S
from crm.constants import InvoiceStatusCode
from crm.models import Act, ActivityLog
from crm.services import cancel_act, cancel_invoice, signing_outbound
from crm.services.billing import apply_act_return, reissue_act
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


def _cancel_invoice(user, invoice, reason="Выставили не тому покупателю"):
    return api(user).post(f"/api/v1/crm/invoices/{invoice.id}/cancel/", {"reason": reason}, format="json")


def test_invoice_cancel_is_offered_only_without_payments(pw, grant):  # noqa: F811
    grant(pw.accountant, "finance.invoice")
    contract = contract_in(pw, S.SIGNED)
    issued = w.add_invoice(pw.deal, InvoiceStatusCode.ISSUED, total="5", contract=contract)
    paid = w.add_invoice(pw.deal, InvoiceStatusCode.PAID, total="5", contract=contract)
    by_id = {i["id"]: i for i in _card(pw.accountant, pw)["invoices"]}
    assert by_id[issued.id]["actions"] == ["cancel"] and by_id[paid.id]["actions"] == []
    assert _cancel_invoice(pw.accountant, paid).status_code == 400
    assert _cancel_invoice(pw.accountant, issued).status_code == 200
    card = _card(pw.accountant, pw)
    assert [i["id"] for i in card["invoices"]] == [paid.id]
    assert [i["id"] for i in card["cancelled_invoices"]] == [issued.id]


def test_invoice_cancel_is_offered_only_with_the_finance_right(pw, grant):  # noqa: F811
    """Кнопка «Отменить» совпадает с правом вьюхи `finance.invoice`: менеджер и снабженец её не видят, а POST у них 403."""
    grant(pw.accountant, "finance.invoice")
    contract = contract_in(pw, S.SIGNED)
    unpaid = w.add_invoice(pw.deal, InvoiceStatusCode.ISSUED, total="5", contract=contract)
    draft = w.add_invoice(pw.deal, InvoiceStatusCode.DRAFT, total="5", contract=contract)
    for user in (pw.manager, pw.supply):
        assert all(i["actions"] == [] for i in _card(user, pw)["invoices"])
        assert _card(user, pw)["can_create_invoice"] is False
        assert _cancel_invoice(user, unpaid).status_code == 403
    offered = {i["id"]: i["actions"] for i in _card(pw.accountant, pw)["invoices"]}
    assert offered == {unpaid.id: ["cancel"], draft.id: ["cancel"]}
    assert _card(pw.accountant, pw)["can_create_invoice"] is True


def test_invoice_cancel_needs_a_reason_and_keeps_it_in_the_journal(pw, grant):  # noqa: F811
    grant(pw.accountant, "finance.invoice")
    invoice = w.add_invoice(pw.deal, InvoiceStatusCode.ISSUED, total="5", contract=contract_in(pw, S.SIGNED))
    for body in ({}, {"reason": "  "}):
        response = api(pw.accountant).post(f"/api/v1/crm/invoices/{invoice.id}/cancel/", body, format="json")
        assert response.status_code == 400 and response.json() == {"detail": "REASON_REQUIRED"}
    invoice.refresh_from_db()
    assert invoice.status.code == InvoiceStatusCode.ISSUED
    assert _cancel_invoice(pw.accountant, invoice, " Ошибка в сумме ").status_code == 200
    entry = ActivityLog.objects.get(event_code="invoice.cancelled", deal=pw.deal)
    assert entry.reason == "Ошибка в сумме" and entry.event_params["reason"] == "Ошибка в сумме"
    assert entry.user_id == pw.accountant.id


def test_cancelled_documents_stay_in_the_card_as_cancelled_with_a_reason(pw, grant):  # noqa: F811
    grant(pw.accountant, "finance.invoice")
    contract = contract_in(pw, S.SIGNED)
    invoice = w.add_invoice(pw.deal, InvoiceStatusCode.ISSUED, total="5", contract=contract)
    act = w.add_act(pw.deal, A.ISSUED, contract=contract, invoice=invoice)
    assert api(pw.accountant).post(f"/api/v1/crm/acts/{act.id}/cancel/", {"reason": "Ошибка в акте"}, format="json")
    assert _cancel_invoice(pw.accountant, invoice, "Двойной счёт").status_code == 200
    card = _card(pw.accountant, pw)
    assert card["invoices"] == [] and card["act"] is None
    (cancelled_invoice,) = card["cancelled_invoices"]
    (cancelled_act,) = card["cancelled_acts"]
    assert (cancelled_invoice["number"], cancelled_invoice["status"], cancelled_invoice["reason"]) == (
        invoice.number,
        "cancelled",
        "Двойной счёт",
    )
    assert cancelled_invoice["total"] == {"amount": "5.00", "currency": "UZS"}
    assert cancelled_invoice["cancelled_at"] is not None
    assert (cancelled_act["number"], cancelled_act["status"], cancelled_act["reason"]) == (
        act.number,
        "cancelled",
        "Ошибка в акте",
    )
    # проект без живого счёта по-прежнему предлагает выставить новый
    assert card["can_create_invoice"] is True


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
    card = _card(pw.accountant, pw)
    assert card["act"] is None and [a["id"] for a in card["cancelled_acts"]] == [act.id]


def test_signed_act_is_not_cancelled(pw):  # noqa: F811
    contract = contract_in(pw, S.SIGNED)
    invoice = w.add_invoice(pw.deal, InvoiceStatusCode.ISSUED, total="5", contract=contract)
    act = w.add_act(pw.deal, A.SIGNED, contract=contract, invoice=invoice)
    assert _card(pw.accountant, pw)["act"]["cancel_actions"] == []
    response = api(pw.accountant).post(f"/api/v1/crm/acts/{act.id}/cancel/", {"reason": "Ошибка"}, format="json")
    assert response.status_code == 400 and response.json() == {"detail": "ACT_CANCEL_NOT_ALLOWED"}


def _stamp(code, kind, number):
    """Запись публичной проверки, как её создаёт подпись документа до отправки клиенту."""
    return PortalDocumentVerification.objects.create(
        code=code,
        kind=kind,
        number=number,
        date=date(2026, 11, 5),
        company_name="Своя компания",
        signatory_name="Иванов Иван",
        signatory_position="Директор",
        signatory_basis="Устав",
        status="valid",
        sha256_hash="0" * 64,
        signed_at=timezone.now(),
    )


def _verify(code):
    return APIClient().get(f"/api/portal/v1/verify/{code}").json()


@pytest.mark.parametrize("status", [S.DRAFT, S.PENDING_CLIENT, S.PENDING_MANAGER])
def test_withdrawn_contract_signed_by_us_is_revoked_on_the_public_check(pw, status):  # noqa: F811
    """Договор, подписанный нами до отправки, после отмены не остаётся «Действует»: QR на его PDF показывает «Отозван»."""
    contract = contract_in(pw, status, verification_code="DOGCANCEL01")
    _stamp("DOGCANCEL01", "contract", contract.number)
    assert _verify("DOGCANCEL01")["status"] == "valid"
    assert _withdraw(pw.accountant, contract, "Передумали").status_code == 200
    shown = _verify("DOGCANCEL01")
    assert shown["status"] == "revoked" and shown["revocation_reason"] == "Договор отменён"
    assert PortalDocumentVerification.objects.get(code="DOGCANCEL01").revoked_at is not None


def test_withdrawn_contract_without_a_code_touches_no_other_stamp(pw):  # noqa: F811
    other = _stamp("OTHERDOC001", "contract", "CT-OTHER")
    contract = contract_in(pw, S.DRAFT)
    assert _withdraw(pw.accountant, contract).status_code == 200
    other.refresh_from_db()
    assert other.status == "valid"


@pytest.mark.parametrize("status", [A.DRAFT, A.ISSUED])
def test_cancelled_act_is_revoked_on_the_public_check(pw, status):  # noqa: F811
    contract = contract_in(pw, S.SIGNED)
    invoice = w.add_invoice(pw.deal, InvoiceStatusCode.ISSUED, total="5", contract=contract)
    act = w.add_act(pw.deal, status, contract=contract, invoice=invoice, verification_code="ACTCANCEL01")
    _stamp("ACTCANCEL01", "act", act.number)
    assert _verify("ACTCANCEL01")["status"] == "valid"
    response = api(pw.accountant).post(f"/api/v1/crm/acts/{act.id}/cancel/", {"reason": "Ошибка"}, format="json")
    assert response.status_code == 200
    shown = _verify("ACTCANCEL01")
    assert shown["status"] == "revoked" and shown["revocation_reason"] == "Акт аннулирован"


def test_cancelled_signed_invoice_is_revoked_on_the_public_check(pw, grant):  # noqa: F811
    """Подписанный счёт (код проверки записан после подписи в ЭДО) после отмены показывает «Отозван»."""
    grant(pw.accountant, "finance.invoice")
    invoice = w.add_invoice(
        pw.deal,
        InvoiceStatusCode.ISSUED,
        total="5",
        contract=contract_in(pw, S.SIGNED),
        verification_code="INVCANCEL01",
    )
    _stamp("INVCANCEL01", "invoice", invoice.number)
    assert _verify("INVCANCEL01")["status"] == "valid"
    assert _cancel_invoice(pw.accountant, invoice, "Ошибка").status_code == 200
    shown = _verify("INVCANCEL01")
    assert shown["status"] == "revoked" and shown["revocation_reason"] == "Счёт отменён"


def test_manual_invoice_takes_the_company_vat_and_the_numbering_editor_number(pw, grant):  # noqa: F811
    """Ручной счёт из карточки: сумма и назначение — строкой, НДС — ставка настроек компании, номер — из нумерации."""
    from accounts.models import Company

    row = Company.objects.get(pk=pw.own.pk).settings
    row.default_vat_rate = Decimal("15.00")
    row.save()
    grant(pw.accountant, "finance.invoice")
    body = {
        "deal": pw.deal.id,
        "due_days": 7,
        "lines": [{"description": "Предоплата по договору", "quantity": 1, "unit_price_excl_vat": "1000.00"}],
    }
    response = api(pw.accountant).post("/api/v1/crm/invoices/create-manual/", body, format="json")
    assert response.status_code == 201, response.content
    data = response.json()
    assert Decimal(str(data["subtotal_excl_vat"])) == Decimal("1000.00")
    assert Decimal(str(data["vat_amount"])) == Decimal("150.00")
    assert Decimal(str(data["total_incl_vat"])) == Decimal("1150.00")
    assert data["number"] and data["status"]
    for user in (pw.manager, pw.supply):
        assert api(user).post("/api/v1/crm/invoices/create-manual/", body, format="json").status_code == 403


def test_card_offers_signing_only_for_an_invoice_that_the_request_accepts(pw, grant):  # noqa: F811
    """«На подпись» answered 409 on a draft invoice: the card now says which invoice the request accepts."""
    draft = w.add_invoice(pw.deal, InvoiceStatusCode.DRAFT)
    issued = w.add_invoice(pw.deal, InvoiceStatusCode.ISSUED)
    signed = w.add_invoice(pw.deal, InvoiceStatusCode.PAID, paid="1000000", verification_code="SIGNED-CODE")
    card = _card(pw.accountant, pw)
    assert {i["id"]: (i["can_request_signing"], i["signing_refusal"]) for i in card["invoices"]} == {
        draft.id: (False, "NOT_ISSUED"),
        issued.id: (True, ""),
        signed.id: (False, "ALREADY_SIGNED"),
    }


def _pending_request(pw, kind, doc):  # noqa: F811
    doc = type(doc).objects.get(pk=doc.pk)  # the fingerprint reads what the database holds
    return CommercialSigningRequest.objects.create(
        kind=kind,
        object_id=doc.pk,
        number=doc.number,
        fingerprint=signing_outbound.fingerprint(kind, doc),
        requested_by=pw.accountant,
    )


@pytest.mark.parametrize("kind", ["contract", "invoice", "act"])
def test_card_and_request_agree_on_a_document_already_sent_for_signature(pw, grant, kind):  # noqa: F811
    """The button stayed after «На подпись» and the second click answered 409 `ALREADY_REQUESTED`."""
    grant(pw.accountant, "finance.invoice", "contract.manage", "fulfillment.act")
    if kind == "contract":
        doc = contract_in(pw, S.DRAFT)
    elif kind == "invoice":
        doc = w.add_invoice(pw.deal, InvoiceStatusCode.ISSUED)
    else:
        doc = w.add_act(pw.deal, A.ISSUED)

    def card_state():
        card = _card(pw.accountant, pw)
        entry = card["invoices"][0] if kind == "invoice" else card[kind]
        return entry["can_request_signing"], entry["signing_refusal"]

    assert card_state() == (True, "")
    _pending_request(pw, kind, doc)

    assert card_state() == (False, "ALREADY_REQUESTED")
    response = api(pw.accountant).post(f"/api/v1/crm/{kind}s/{doc.pk}/request-signing/", {}, format="json")
    assert response.status_code == 409 and response.json()["code"] == "ALREADY_REQUESTED", response.content
    CommercialSigningRequest.objects.update(fingerprint="an older edition")
    assert card_state() == (True, "")


def test_card_does_not_offer_signing_on_a_returned_act(pw, grant):  # noqa: F811
    grant(pw.accountant, "fulfillment.act")
    w.add_act(pw.deal, A.DRAFT)
    act = _card(pw.accountant, pw)["act"]
    assert (act["can_request_signing"], act["signing_refusal"]) == (False, "NOT_ISSUED")


@pytest.mark.parametrize("sent", [True, False], ids=["reissued-not-resent", "return-recorded-never-sent"])
def test_an_annulled_act_that_the_registry_knows_is_reported(pw, grant, sent):  # noqa: F811
    """«Документы» kept «Возвращён» forever: the annulment was published only for an act marked as sent."""
    grant(pw.accountant, "finance.invoice", "fulfillment.act")
    act = w.add_act(pw.deal, A.ISSUED, **({} if sent else {"sent_to_client_at": None}))
    apply_act_return(Act.objects.get(pk=act.pk), pw.accountant, "Не то количество")
    if sent:
        reissued, error = reissue_act(act.id, pw.accountant)
        assert error is None and reissued.sent_to_client_at is None
    bus_support.reset()

    _, error = cancel_act(act.id, pw.accountant, "Выставлен по ошибке")

    assert error is None
    (event,) = bus_support.published("act.cancelled")
    assert event["data"]["payload"]["erp_act_id"] == act.id


@pytest.mark.parametrize("kind", ["invoice", "act"])
def test_a_rolled_back_cancellation_publishes_nothing(pw, grant, kind):  # noqa: F811
    grant(pw.accountant, "finance.invoice", "fulfillment.act")
    doc = w.add_invoice(pw.deal) if kind == "invoice" else w.add_act(pw.deal)

    class Abort(Exception):
        pass

    with pytest.raises(Abort), transaction.atomic():
        if kind == "invoice":
            _, error = cancel_invoice(doc, pw.accountant, "Ошибка")
        else:
            _, error = cancel_act(doc.id, pw.accountant, "Ошибка")
        assert error is None and bus_support.published(f"{kind}.cancelled")
        raise Abort

    assert not bus_support.published(f"{kind}.cancelled")


def test_cancelling_an_issued_document_tells_the_document_registry(pw, grant):  # noqa: F811
    """«Документы» showed a cancelled invoice as «Выставлен»: the cancellation never left ERP."""
    grant(pw.accountant, "finance.invoice")
    invoice = w.add_invoice(pw.deal, InvoiceStatusCode.ISSUED)
    act = w.add_act(pw.deal, A.ISSUED)
    reason = {"reason": "Выставлен по ошибке"}
    assert (
        api(pw.accountant).post(f"/api/v1/crm/invoices/{invoice.id}/cancel/", reason, format="json").status_code == 200
    )
    assert api(pw.accountant).post(f"/api/v1/crm/acts/{act.id}/cancel/", reason, format="json").status_code == 200
    (sent_invoice,) = bus_support.published("invoice.cancelled")
    assert sent_invoice["data"]["payload"]["erp_invoice_id"] == invoice.id
    (sent_act,) = bus_support.published("act.cancelled")
    assert sent_act["data"]["payload"]["erp_act_id"] == act.id


def test_cancelling_a_document_that_was_never_announced_publishes_nothing(pw, grant):  # noqa: F811
    grant(pw.accountant, "finance.invoice")
    draft = w.add_invoice(pw.deal, InvoiceStatusCode.DRAFT)
    unsent = w.add_act(pw.deal, A.DRAFT, sent_to_client_at=None)
    reason = {"reason": "Не нужен"}
    assert api(pw.accountant).post(f"/api/v1/crm/invoices/{draft.id}/cancel/", reason, format="json").status_code == 200
    assert api(pw.accountant).post(f"/api/v1/crm/acts/{unsent.id}/cancel/", reason, format="json").status_code == 200
    assert not bus_support.published("invoice.cancelled") and not bus_support.published("act.cancelled")

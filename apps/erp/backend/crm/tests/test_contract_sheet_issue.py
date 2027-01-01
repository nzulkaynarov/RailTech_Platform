"""CONTRACT-SHEET-1: every way a contract is issued or gets the company's signature takes the facts of its sheet.

Through the real endpoints: «Подписать от компании», «Отправка», the Cabinet's acceptance, «Внести подписанный
оригинал», rejection and «Доработать».
"""

from collections import Counter
from unittest.mock import patch

import pytest
from django.conf import settings as django_settings
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from integration.models import CommercialSigningRequest as Request
from integration.services.eds_inbound import apply_signing_decided
from parties.models import CompanyBankAccount, Contact
from parties.models.company_settings import CompanySettings
from portal.tests.conftest import PortalAPIClient, make_portal_session

from core.models import Currency
from core.tests.rights import grant_all_rights
from crm.constants import ContractStatusCode as S
from crm.models import Contract
from crm.services import contract_flow, contract_visas
from crm.services.document_blocks import contract_payment_terms
from crm.services.documents.contract_sheet import LEGACY, frozen_facts, save_issue
from crm.services.signing_outbound import request_commercial_signing
from crm.tests.projects_world import PDF, api, contract_in, eds_registry, pw, scan  # noqa: F401
from crm.tests.test_commercial_signing import _version_of
from crm.tests.test_contract_sheet import _sheet_texts
from crm.tests.test_contract_templates import generate, make_template, post, rules

pytestmark = pytest.mark.django_db

PERSON = 4107
FIRST, LATER = "Первые условия оплаты", "Поздние условия оплаты"
URL = "/api/v1/crm/contracts/{id}/{action}/"


@pytest.fixture(autouse=True)
def _world(pw, eds_registry, settings):  # noqa: F811
    grant_all_rights(pw.admin, pw.own)  # the signature right: the administrator of these tests signs
    settings.RT_DOCS_DOCUMENTS = ("contract",)
    eds_registry.add_person(PERSON, "Анна Пример", "Директор")
    for user in (pw.director, pw.accountant):
        eds_registry.add_user(user.id, user.email)
    pw.quote.payment_terms, pw.quote.seller_company = "", pw.own
    pw.quote.save(update_fields=["payment_terms", "seller_company"])
    rules(pw, contract_auto_send=False, contract_sign_before_send=True, default_payment_terms=FIRST)
    make_template(pw)


def _draft(pw) -> Contract:  # noqa: F811
    contract, error = generate(pw)
    assert error is None and contract.status.code == S.DRAFT and contract.sheet_snapshot is None
    return contract


def _fresh(contract) -> Contract:
    return Contract.objects.get(pk=contract.pk)


def _asked(contract) -> dict:
    return {"kind": "contract", "object_id": contract.pk, "version": _version_of("contract", contract)}


def _text(contract) -> str:
    return " ".join(_sheet_texts(_fresh(contract)).elements())


def _sign_ours(user, contract, **body):
    response = post(user, contract, "sign-ours", body or {"signer_person_id": PERSON})
    assert response.status_code == 200, response.content


def _change_terms(pw) -> None:  # noqa: F811
    CompanySettings.objects.filter(company=pw.own).update(default_payment_terms=LATER)


def _request_signature(pw, contract) -> None:  # noqa: F811
    with patch("crm.services.signing_outbound.get_bus"):
        request_commercial_signing(kind="contract", doc=_fresh(contract), user=pw.director)


def test_signed_by_us_then_sent_then_accepted_keeps_what_was_read(pw):  # noqa: F811
    contract = _draft(pw)
    _sign_ours(pw.director, contract)
    assert _fresh(contract).sheet_snapshot["ours"] == ["Анна Пример", "Директор"]
    assert post(pw.accountant, contract, "send-to-client").status_code == 200
    before = _sheet_texts(_fresh(contract))

    _change_terms(pw)
    pw.client.legal_address = "г. Навои, ул. Другая, 3"
    pw.client.save(update_fields=["legal_address"])
    contact = Contact.objects.create(company=pw.client, name="Новый Н. Н.", email="n@client.test", can_act=True)
    session = make_portal_session(contact, pw.client, "telegram")
    cabinet = PortalAPIClient()
    cabinet.cookies[django_settings.PORTAL_SESSION_COOKIE_NAME] = session.raw_token
    cabinet.credentials(HTTP_X_PORTAL_SESSION=session.raw_token)
    response = cabinet.post(f"/api/portal/v1/contracts/{contract.pk}/sign", {}, format="json")

    assert response.status_code == 200, response.content
    added, removed = _sheet_texts(_fresh(contract)) - before, before - _sheet_texts(_fresh(contract))
    assert removed == Counter()
    assert all("Новый Н. Н." in line for line in added), added


def test_paper_original_of_a_draft_takes_the_facts(pw):  # noqa: F811
    contract = _draft(pw)
    body = {"file": scan(), "signed_on": "2026-12-01", "signer_person_id": PERSON}
    response = api(pw.accountant).post(URL.format(id=contract.id, action="record-original"), body, format="multipart")
    assert response.status_code == 200, response.content
    assert frozen_facts(_fresh(contract).sheet_snapshot)
    _change_terms(pw)
    printed = _text(contract)
    assert FIRST in printed and LATER not in printed and "Анна Пример" in printed


def test_a_refused_request_does_not_bring_back_the_old_terms(pw):  # noqa: F811
    contract = _draft(pw)
    _request_signature(pw, contract)
    assert _fresh(contract).sheet_snapshot["payment_terms"] == FIRST
    apply_signing_decided({"decision": "rejected", "object": _asked(contract), "comment": "нет"})
    _change_terms(pw)
    assert LATER in _text(contract) and FIRST not in _text(contract)  # a draft again: live facts
    _sign_ours(pw.director, contract)
    assert _fresh(contract).sheet_snapshot["payment_terms"] == LATER


def test_a_refused_request_still_says_why(pw):  # noqa: F811
    """The refused edition keeps its fingerprint: the card names the reason instead of asking for the visas again."""
    contract = _draft(pw)
    _request_signature(pw, contract)
    apply_signing_decided({"decision": "rejected", "object": _asked(contract), "comment": "нет графика"})
    request = contract_visas._current_request(_fresh(contract))
    assert request is not None and (request.status, request.comment) == ("rejected", "нет графика")


def test_a_contract_issued_by_the_previous_version_keeps_its_sheet(pw):  # noqa: F811
    """Sent between the migration and the switch of the containers, or after a rollback: no mark was set."""
    contract = contract_in(pw, S.PENDING_CLIENT)
    assert contract.sheet_snapshot is None
    row = _fresh(contract)
    row.notes = "x"
    save_issue(row, ["notes"])
    assert _fresh(contract).sheet_snapshot == LEGACY


def test_signed_while_on_signature_keeps_the_facts_and_names_who_signed(pw):  # noqa: F811
    contract = _draft(pw)
    _request_signature(pw, contract)
    Contract.objects.filter(pk=contract.pk).update(
        sheet_snapshot={**_fresh(contract).sheet_snapshot, "ours": ["Петров П. П.", "Директор"]}
    )
    _change_terms(pw)
    _sign_ours(pw.director, contract)  # a person without an account, no verification code
    assert Request.objects.get(object_id=contract.pk).status == "pending"
    printed = _text(contract)
    assert FIRST in printed and "Петров П. П." in printed and "Подписал: Анна Пример" in printed


def test_a_new_edition_after_our_signature_takes_nobody_from_the_old_one(pw):  # noqa: F811
    contract = _draft(pw)
    _sign_ours(pw.director, contract)
    assert post(pw.accountant, contract, "send-to-client").status_code == 200
    assert post(pw.accountant, contract, "reject", {"reason": "нет"}).status_code == 200
    assert post(pw.accountant, contract, "revise").status_code == 200
    row = _fresh(contract)
    assert (row.signatory_name, row.signatory_position, row.signatory_basis) == ("", "", "")
    assert row.sheet_snapshot is None and "Анна Пример" not in _text(contract)


# ── nothing is issued without its facts ──


def _issued_or_stamped(contract) -> bool:
    row = _fresh(contract)
    return row.status.code not in (S.DRAFT, S.CANCELLED) or row.manager_signed_at is not None


@pytest.mark.parametrize("action", sorted(contract_flow.TRANSITIONS))
def test_no_transition_leaves_an_issued_contract_without_its_facts(pw, action):  # noqa: F811
    """Walks every transition, so a new one cannot forget them."""
    transition = contract_flow.TRANSITIONS[action]
    source = S.DRAFT if S.DRAFT in transition.sources else sorted(transition.sources)[0]
    signed = {"manager_signed_at": "2026-12-01T10:00:00Z"} if transition.needs_our_signature else {}
    contract = contract_in(pw, source, **signed)
    with (
        patch.object(contract_flow, "send_blocker", return_value=None),
        patch("crm.services.outbox.confirmed", return_value=None),
    ):
        _, error = contract_flow.apply_transition(
            contract.pk,
            action,
            pw.admin,
            send_token="t",
            reason="причина",
            note="заметка",
            scan=scan(content=PDF) if transition.needs_file else None,
            channel="email" if transition.needs_on_behalf else "",
            counterparty_person="Кто-то" if transition.needs_on_behalf else "",
        )
    assert error is None, error
    if _issued_or_stamped(contract):
        snapshot = _fresh(contract).sheet_snapshot
        # what had already been issued without its facts comes from the previous version and keeps the previous sheet
        assert frozen_facts(snapshot) if source == S.DRAFT and not signed else snapshot == LEGACY, action
    else:
        assert _fresh(contract).sheet_snapshot is None or action == "withdraw"


def test_the_migration_marks_only_what_was_already_issued(pw):  # noqa: F811
    def numbered(number: str, status: str, **fields) -> Contract:
        contract = contract_in(pw, status, **fields)
        Contract.objects.filter(pk=contract.pk).update(number=number)
        return contract

    numbered("CT-D", S.DRAFT)
    numbered("CT-S", S.PENDING_CLIENT)
    numbered("CT-M", S.DRAFT, manager_signed_at="2026-12-01T10:00:00Z")
    on_signature = numbered("CT-R", S.DRAFT)
    Request.objects.create(kind="contract", object_id=on_signature.pk, number="CT-R", fingerprint="x")

    def migrate(name: str) -> None:
        connection.cursor().execute("SET CONSTRAINTS ALL IMMEDIATE")
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate([("sales", name)])

    def columns() -> set:
        with connection.cursor() as cursor:
            table = connection.introspection.get_table_description(cursor, Contract._meta.db_table)
        return {column.name for column in table}

    migrate("0039_fulfillment_announced")
    assert "sheet_snapshot" not in columns()
    migrate("0040_contract_sheet_snapshot")
    marks = dict(Contract.objects.values_list("number", "sheet_snapshot"))
    assert marks == {"CT-D": None, "CT-S": LEGACY, "CT-M": LEGACY, "CT-R": LEGACY}


# ── the seller's facts the sheet falls back to ──


def test_the_footer_bank_of_an_issued_sheet_is_frozen_with_its_fallback(pw):  # noqa: F811
    currency, _ = Currency.objects.get_or_create(code="UZS", defaults={"name": "Сум"})
    account = CompanyBankAccount.objects.create(
        company=pw.own, currency=currency, account="20208000111122223333", bank_name="Банк Первый", is_default=False
    )
    contract = _draft(pw)
    _sign_ours(pw.director, contract)
    before = _text(contract)
    assert "Банк Первый" in before
    account.bank_name = "Банк Второй"
    account.save(update_fields=["bank_name"])
    assert "Банк Второй" not in _text(contract)


def test_default_terms_are_found_the_way_the_quote_finds_its_seller(pw):  # noqa: F811
    pw.quote.seller_company = None
    pw.quote.prepared_by = pw.director
    pw.quote.save(update_fields=["seller_company", "prepared_by"])
    assert contract_payment_terms(pw.quote) == FIRST

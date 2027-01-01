"""OBL-1: «Внести подписанный оригинал» — бумажный оригинал, подписант из реестра полномочий EDS (в том числе человек без
учётной записи), без подмены подписанта и без тупика при несобранных визах.

Покрыто: сквозной сценарий (подписан, сделка выиграна, журнал и событие); подписант с учётной записью и без неё; визы не
блокируют, но предупреждение стоит в журнале и карточке; договор по шаблону и не по шаблону; отказы без изменения договора
(нет подписанта, не из реестра, реестр недоступен, дата, скан, уже подписан); права (403); `sign_by_company` записывает
названного подписанта, а не нажавшего.
"""

import datetime as dt

import pytest
from django.utils import timezone
from integration.models import CommercialSigningRequest, CrmUserMapping
from integration.tests import bus_support
from rt_bus.django.models import Outbox

from crm.constants import ContractStatusCode as S
from crm.constants import DealStageCode
from crm.models import ActivityLog, Deal
from crm.services import contract_flow, contract_original
from crm.services import contract_templates as templates
from crm.services import projects, signing_outbound
from crm.services.projects import _contract_template_card, awaiting_step
from crm.tests.projects_world import PDF, api, collect_visas, contract_in, eds_registry, pw, scan  # noqa: F401
from crm.tests.test_contract_templates import approver, generate, make_template, rules  # noqa: F401

pytestmark = pytest.mark.django_db

URL = "/api/v1/crm/contracts/{id}/{action}/"
PERSON = 4107


def _record(user, contract, *, signer=None, signed_on=None, **extra):
    body = {"file": scan(), "signed_on": (signed_on or timezone.localdate()).isoformat(), **extra}
    if signer:
        body.update(signer)
    return api(user).post(URL.format(id=contract.id, action="record-original"), body, format="multipart")


@pytest.fixture
def registry(eds_registry, pw):  # noqa: F811
    eds_registry.add_person(PERSON, "Анна Пример", "Директор")
    eds_registry.add_user(pw.director.id, "Борис Пример", "Заместитель")
    return eds_registry


def _untouched(contract, status):
    contract.refresh_from_db()
    assert contract.status.code == status and contract.manager_signed_at is None and not contract.signed_file
    assert not ActivityLog.objects.filter(event_code=contract_original.EVENT_CODE).exists()


def test_paper_original_signed_by_a_person_without_account_closes_the_deal(pw, registry):  # noqa: F811
    contract = contract_in(pw, S.ISSUED_EXTERNAL, client_signed_at=timezone.now())
    day = timezone.localdate() - dt.timedelta(days=2)
    response = _record(pw.accountant, contract, signer={"signer_person_id": PERSON}, signed_on=day)
    assert response.status_code == 200, response.content
    contract.refresh_from_db()
    assert contract.status.code == S.SIGNED and contract.signed_file and contract_flow.signed_by_us(contract)
    assert contract.manager_signer is None  # учётной записи нет — записывать некого, не подставляем нажавшего
    assert (contract.signatory_name, contract.signatory_position) == ("Анна Пример", "Директор")
    assert contract.manager_signed_at.date() == day
    assert Deal.objects.get(pk=pw.deal.pk).stage.code == DealStageCode.CLOSED_WON
    check = registry.checks[-1]  # EDS спрошен про вид «договор», сумму договора и день подписания
    assert (check["kind"], check["key"], check["on_date"]) == ("contract", ("p", PERSON), day)
    assert str(check["amount"]) == "5000000.00" and check["currency"] == "UZS"

    entry = ActivityLog.objects.get(event_code=contract_original.EVENT_CODE)
    assert entry.user_id == pw.accountant.pk and entry.entity_id == contract.id
    params = entry.event_params
    assert params["signer_name"] == "Анна Пример" and params["signer_without_account"] is True
    assert params["recorded_by"] and params["signed_on"] == day.isoformat()
    bus_support.assert_matches_contract(bus_support.only("contract.signed"))


def test_signer_with_account_becomes_the_manager_signer(pw, registry):  # noqa: F811
    from integration.models import CrmUserMapping

    CrmUserMapping.objects.update_or_create(user=pw.director, defaults={"crm_user_id": pw.director.id})
    contract = contract_in(pw, S.PENDING_MANAGER, client_signed_at=timezone.now())
    response = _record(pw.accountant, contract, signer={"signer_crm_user_id": pw.director.id})
    assert response.status_code == 200, response.content
    contract.refresh_from_db()
    assert contract.manager_signer_id == pw.director.id and contract.signatory_name == "Борис Пример"
    assert (
        ActivityLog.objects.get(event_code=contract_original.EVENT_CODE).event_params["signer_without_account"] is False
    )


def test_visas_not_collected_do_not_block_but_warn(pw, registry):  # noqa: F811
    contract = contract_in(pw, S.ISSUED_EXTERNAL, client_signed_at=timezone.now())
    assert _record(pw.accountant, contract, signer={"signer_person_id": PERSON}).status_code == 200
    entry = ActivityLog.objects.get(event_code=contract_original.EVENT_CODE)
    assert entry.event_params["visas_skipped"] is True and entry.level == "WARNING"
    contract.refresh_from_db()
    assert contract_original.card(contract)["visas_skipped"] is True


def test_collected_visas_leave_no_warning(pw, registry):  # noqa: F811
    contract = contract_in(pw, S.ISSUED_EXTERNAL, client_signed_at=timezone.now())
    collect_visas(contract)
    assert _record(pw.accountant, contract, signer={"signer_person_id": PERSON}).status_code == 200
    assert ActivityLog.objects.get(event_code=contract_original.EVENT_CODE).event_params["visas_skipped"] is False


def test_template_contract_is_recorded_too(pw, registry):  # noqa: F811
    rules(pw, contract_auto_send=False, contract_sign_before_send=False)
    make_template(pw)
    contract, _ = generate(pw)
    assert contract.template_id is not None and contract.status.code == S.DRAFT
    assert _record(pw.accountant, contract, signer={"signer_person_id": PERSON}).status_code == 200
    contract.refresh_from_db()
    assert contract.status.code == S.SIGNED and contract_flow.signed_by_us(contract)
    assert ActivityLog.objects.get(event_code=contract_original.EVENT_CODE).event_params["visas_skipped"] is False


def test_open_signing_request_is_closed_by_the_original(pw, registry):  # noqa: F811
    from integration.models import CommercialSigningRequest

    contract = contract_in(pw, S.ISSUED_EXTERNAL, client_signed_at=timezone.now())
    request = collect_visas(contract)
    assert _record(pw.accountant, contract, signer={"signer_person_id": PERSON}).status_code == 200
    request.refresh_from_db()
    assert request.status == CommercialSigningRequest.Status.STALE


@pytest.mark.parametrize(
    ("signer", "code", "http"),
    [
        (None, "SIGNER_REQUIRED", 400),
        ({"signer_person_id": 999}, "SIGNER_NOT_AUTHORIZED", 409),
        ({"signer_person_id": PERSON, "signer_crm_user_id": 1}, "SIGNER_REQUIRED", 400),
    ],
)
def test_signer_refusals_leave_the_contract_untouched(pw, registry, signer, code, http):  # noqa: F811
    contract = contract_in(pw, S.ISSUED_EXTERNAL, client_signed_at=timezone.now())
    response = _record(pw.accountant, contract, signer=signer)
    assert response.status_code == http and response.json()["detail"] == code
    assert response.json().get("reason")
    _untouched(contract, S.ISSUED_EXTERNAL)


def test_unavailable_registry_is_not_reported_as_no_authority(pw, registry):  # noqa: F811
    registry.down()
    contract = contract_in(pw, S.ISSUED_EXTERNAL, client_signed_at=timezone.now())
    response = _record(pw.accountant, contract, signer={"signer_person_id": PERSON})
    assert response.status_code == 424 and response.json()["detail"] == "SIGNING_REGISTRY_UNAVAILABLE"
    _untouched(contract, S.ISSUED_EXTERNAL)
    assert api(pw.accountant).get(URL.format(id=contract.id, action="paper-signers")).status_code == 424


def test_date_scan_and_status_refusals(pw, registry):  # noqa: F811
    contract = contract_in(pw, S.ISSUED_EXTERNAL, client_signed_at=timezone.now())
    tomorrow = timezone.localdate() + dt.timedelta(days=1)
    response = _record(pw.accountant, contract, signer={"signer_person_id": PERSON}, signed_on=tomorrow)
    assert response.status_code == 400 and response.json()["detail"] == "SIGNED_ON_IN_FUTURE"
    bad = api(pw.accountant).post(
        URL.format(id=contract.id, action="record-original"),
        {
            "file": scan("x.pdf", b"not a pdf"),
            "signed_on": timezone.localdate().isoformat(),
            "signer_person_id": PERSON,
        },
        format="multipart",
    )
    assert bad.status_code == 400 and bad.json()["detail"] == "SCAN_INVALID"
    _untouched(contract, S.ISSUED_EXTERNAL)

    for status in (S.SIGNED, S.REJECTED, S.CANCELLED):
        other = contract_in(pw, status)
        again = _record(pw.accountant, other, signer={"signer_person_id": PERSON})
        assert again.status_code == 409 and again.json()["detail"] == "CONTRACT_TRANSITION_NOT_ALLOWED"


def test_only_a_holder_of_contract_sign_may_record(pw, registry):  # noqa: F811
    contract = contract_in(pw, S.ISSUED_EXTERNAL, client_signed_at=timezone.now())
    for user in (pw.manager, pw.supply):
        assert _record(user, contract, signer={"signer_person_id": PERSON}).status_code == 403
    assert _record(pw.outsider, contract, signer={"signer_person_id": PERSON}).status_code in (403, 404)
    _untouched(contract, S.ISSUED_EXTERNAL)
    assert contract_original.actions_for(contract, pw.manager) == []
    assert contract_original.actions_for(contract, pw.accountant) == ["record_original"]


def test_card_offers_the_action_and_then_shows_what_was_entered(pw, registry):  # noqa: F811
    contract = contract_in(pw, S.ISSUED_EXTERNAL, client_signed_at=timezone.now())
    before = projects._contract_card(contract, pw.accountant, [])
    assert before["original_actions"] == ["record_original"] and before["paper_original"] is None
    _record(pw.accountant, contract, signer={"signer_person_id": PERSON})
    contract.refresh_from_db()
    after = projects._contract_card(contract, pw.accountant, [])
    assert after["original_actions"] == []
    assert after["paper_original"]["signer_name"] == "Анна Пример" and after["paper_original"]["visas_skipped"] is True


def test_paper_signers_list_comes_from_the_registry(pw, registry):  # noqa: F811
    contract = contract_in(pw, S.ISSUED_EXTERNAL)
    response = api(pw.accountant).get(URL.format(id=contract.id, action="paper-signers"))
    assert response.status_code == 200
    assert {s["full_name"] for s in response.json()["signers"]} == {"Анна Пример", "Борис Пример"}
    assert api(pw.supply).get(URL.format(id=contract.id, action="paper-signers")).status_code == 403
    # покупатель этой сделки и чужая компания реестр подписантов не читают (ФИО и ключи людей — не для клиента)
    for outsider in (pw.outsider, pw.stranger, pw.manager):
        got = api(outsider).get(URL.format(id=contract.id, action="paper-signers"))
        assert got.status_code in (403, 404), (outsider, got.status_code)
        assert "Анна Пример" not in got.content.decode()


# ── подпись от компании до отправки: подписант назван, нажавший — только «кто отметил» ────────────────────────────────────


def test_sign_ours_records_the_named_signer_not_the_presser(pw, registry):  # noqa: F811
    rules(pw, contract_auto_send=False, contract_sign_before_send=True)
    make_template(pw)
    contract, _ = generate(pw)
    response = api(pw.accountant).post(
        URL.format(id=contract.id, action="sign-ours"), {"signer_person_id": PERSON}, format="json"
    )
    assert response.status_code == 200, response.content
    contract.refresh_from_db()
    assert contract.manager_signer is None and contract.signatory_name == "Анна Пример"
    entry = ActivityLog.objects.get(event_code="contract.signed_by_us")
    assert entry.user_id == pw.accountant.pk and entry.event_params["signer_name"] == "Анна Пример"
    assert entry.event_params["signer_without_account"] is True


def test_sign_ours_without_a_named_signer_is_refused(pw, registry):  # noqa: F811
    rules(pw, contract_auto_send=False, contract_sign_before_send=True)
    make_template(pw)
    contract, _ = generate(pw)
    response = api(pw.accountant).post(URL.format(id=contract.id, action="sign-ours"), {}, format="json")
    assert response.status_code == 400 and response.json()["detail"] == "SIGNER_REQUIRED"
    unknown = api(pw.accountant).post(
        URL.format(id=contract.id, action="sign-ours"), {"signer_person_id": 999}, format="json"
    )
    assert unknown.status_code == 409 and unknown.json()["detail"] == "SIGNER_NOT_AUTHORIZED"
    contract.refresh_from_db()
    assert contract.manager_signed_at is None and contract.manager_signer is None


def test_serializer_errors_name_their_own_field(pw, registry):  # noqa: F811
    contract = contract_in(pw, S.ISSUED_EXTERNAL, client_signed_at=timezone.now())
    url = URL.format(id=contract.id, action="record-original")
    client = api(pw.accountant)

    def base():  # файл читается один раз — на каждый запрос свой
        return {"file": scan(), "signed_on": "2026-12-01", "signer_person_id": PERSON}

    bad_date = client.post(url, {**base(), "signed_on": "не дата"}, format="multipart")
    assert bad_date.status_code == 400 and bad_date.json()["detail"] == "SIGNED_ON_INVALID"
    bad_signer = client.post(url, {**base(), "signer_person_id": "abc"}, format="multipart")
    assert bad_signer.status_code == 400 and bad_signer.json()["detail"] == "SIGNER_REQUIRED"
    no_file = client.post(url, {k: v for k, v in base().items() if k != "file"}, format="multipart")
    assert no_file.status_code == 400 and no_file.json()["detail"] == "NO_FILE_PROVIDED"


def test_our_signature_survives_entering_the_clients_scan(pw, registry):  # noqa: F811
    """OBL-PAPER-FIX: наша подпись уже стоит (подписали в EDS) — вносится только скан клиента и дата: без подписанта,
    без реестра; `manager_signed_at`, `manager_signer` и `signatory_*` остаются как были."""
    ours_at = timezone.now() - dt.timedelta(days=5)
    contract = contract_in(
        pw,
        S.ISSUED_EXTERNAL,
        client_signed_at=timezone.now() - dt.timedelta(days=3),
        manager_signed_at=ours_at,
        manager_signer=pw.director,
        signatory_name="Борис Пример",
        signatory_position="Заместитель",
    )
    registry.down()  # реестра нет — и это не мешает: он здесь не нужен
    day = timezone.localdate() - dt.timedelta(days=1)
    response = _record(pw.accountant, contract, signed_on=day)  # подписант не назван
    assert response.status_code == 200, response.content
    contract.refresh_from_db()
    assert contract.status.code == S.SIGNED and contract.signed_file
    assert contract.signed_at.date() == day
    assert contract.manager_signed_at == ours_at
    assert contract.manager_signer_id == pw.director.pk
    assert (contract.signatory_name, contract.signatory_position) == ("Борис Пример", "Заместитель")
    assert registry.checks == []  # реестр не спрашивали
    assert Deal.objects.get(pk=pw.deal.pk).stage.code == DealStageCode.CLOSED_WON


def test_without_our_signature_the_signer_is_still_required(pw, registry):  # noqa: F811
    contract = contract_in(pw, S.ISSUED_EXTERNAL, client_signed_at=timezone.now())
    response = _record(pw.accountant, contract)
    assert response.status_code == 400 and response.json()["detail"] == "SIGNER_REQUIRED"
    _untouched(contract, S.ISSUED_EXTERNAL)


# --- SIGN-DEPUTY-3: a visa for the replaced person and the signature are different people -----------------------------

WORDS = "Борис Пример не может подписать: сам поставил визу за замещаемого."


def test_the_barred_person_cannot_be_recorded_as_the_signer(pw, registry):  # noqa: F811
    registry.barred[("u", pw.director.id)] = WORDS
    contract = contract_in(pw, S.ISSUED_EXTERNAL, client_signed_at=timezone.now())

    response = _record(pw.accountant, contract, signer={"signer_crm_user_id": pw.director.id})

    assert response.status_code == 409 and response.json() == {"detail": "SIGNER_OWN_DEPUTY_VISA", "reason": WORDS}
    _untouched(contract, S.ISSUED_EXTERNAL)
    asked = registry.documents[-1]  # EDS is asked about exactly this contract and edition
    assert asked["object_id"] == contract.pk and isinstance(asked["version"], int)
    # the one who records may name another holder
    assert _record(pw.accountant, contract, signer={"signer_person_id": PERSON}).status_code == 200


def test_a_changed_text_is_asked_about_as_another_edition(pw, registry):  # noqa: F811
    contract = contract_in(pw, S.ISSUED_EXTERNAL, client_signed_at=timezone.now())
    contract_original.registry_signer(contract, {"signer_person_id": None, "erp_person_id": PERSON}, dt.date.today())
    contract.notes = "Другие условия"
    contract.save(update_fields=["notes"])
    contract_original.registry_signer(contract, {"erp_person_id": PERSON}, dt.date.today())

    first, second = registry.documents[-2:]
    assert first["version"] != second["version"]


def test_the_company_signature_before_sending_has_the_same_rule(pw, registry):  # noqa: F811
    rules(pw, contract_auto_send=False, contract_sign_before_send=True)
    make_template(pw)
    contract, _ = generate(pw)
    registry.barred[("u", pw.director.id)] = WORDS
    url = URL.format(id=contract.id, action="sign-ours")

    refused = api(pw.accountant).post(url, {"signer_crm_user_id": pw.director.id}, format="json")

    assert refused.status_code == 409 and refused.json() == {"detail": "SIGNER_OWN_DEPUTY_VISA", "reason": WORDS}
    contract.refresh_from_db()
    assert contract.manager_signed_at is None
    assert api(pw.accountant).post(url, {"signer_person_id": PERSON}, format="json").status_code == 200


def test_the_company_does_not_sign_while_the_request_waits_for_visas(pw, registry):  # noqa: F811
    """The order «record the signer, then put a visa for another» is closed here: the signer is recorded after visas."""
    rules(pw, contract_auto_send=False, contract_sign_before_send=True)
    make_template(pw)
    contract, _ = generate(pw)
    CrmUserMapping.objects.get_or_create(user=pw.accountant, defaults={"crm_user_id": 901})
    signing_outbound.request_commercial_signing(kind="contract", doc=contract, user=pw.accountant)
    url = URL.format(id=contract.id, action="sign-ours")
    body = {"signer_person_id": PERSON}

    refused = api(pw.accountant).post(url, body, format="json")

    assert refused.status_code == 409 and refused.json()["detail"] == "SIGN_OURS_VISAS_PENDING"
    assert "визирующий может вернуть" in refused.json()["reason"]
    card = _contract_template_card(contract, pw.accountant)
    assert "sign_ours" not in card["actions"] and card["sign_ours_blocked"] == refused.json()["reason"]
    assert awaiting_step(contract) == "visas"

    CommercialSigningRequest.objects.filter(object_id=contract.id).update(
        visas=[{"permission": "approvals.visa_finance", "status": "approved"}]
    )
    contract.refresh_from_db()
    card = _contract_template_card(contract, pw.accountant)
    assert "sign_ours" in card["actions"] and card["sign_ours_blocked"] == ""
    assert api(pw.accountant).post(url, body, format="json").status_code == 200


@pytest.mark.parametrize("account", [True, False])
def test_the_request_tells_eds_who_is_already_recorded(pw, registry, account):  # noqa: F811
    """The other order: the company signed first. EDS refuses that person a visa for another, so it must know them."""
    rules(pw, contract_auto_send=False, contract_sign_before_send=True)
    make_template(pw)
    contract, _ = generate(pw)
    CrmUserMapping.objects.get_or_create(user=pw.accountant, defaults={"crm_user_id": 901})
    director = CrmUserMapping.objects.get_or_create(user=pw.director, defaults={"crm_user_id": 902})[0].crm_user_id
    registry.add_user(director, "Борис Пример")
    body = {"signer_crm_user_id": director} if account else {"signer_person_id": PERSON}
    assert (
        api(pw.accountant).post(URL.format(id=contract.id, action="sign-ours"), body, format="json").status_code == 200
    )
    contract.refresh_from_db()

    signing_outbound.request_commercial_signing(kind="contract", doc=contract, user=pw.accountant)

    [envelope] = [row.envelope for row in Outbox.objects.filter(type=signing_outbound.SIGNING_REQUESTED)]
    assert (envelope["data"].get("recorded_signer") or {}).get("crm_user_id") == (director if account else None)
    assert not bus_support.registry().validate_data(envelope["type"], envelope["data"], tolerant=False)


def test_the_signer_account_reaches_eds_without_a_link_in_erp(pw, registry):  # noqa: F811
    """The registry knows the account, ERP has no user for it: the id of the answer is kept."""
    rules(pw, contract_auto_send=False, contract_sign_before_send=True)
    make_template(pw)
    contract, _ = generate(pw)
    CrmUserMapping.objects.get_or_create(user=pw.accountant, defaults={"crm_user_id": 901})
    registry.add_user(777, "Борис Пример")
    url = URL.format(id=contract.id, action="sign-ours")
    assert api(pw.accountant).post(url, {"signer_crm_user_id": 777}, format="json").status_code == 200
    contract.refresh_from_db()
    assert contract.manager_signer is None

    signing_outbound.request_commercial_signing(kind="contract", doc=contract, user=pw.accountant)

    [envelope] = [row.envelope for row in Outbox.objects.filter(type=signing_outbound.SIGNING_REQUESTED)]
    assert envelope["data"]["recorded_signer"] == {"crm_user_id": 777, "name": "Борис Пример"}
    assert not bus_support.registry().validate_data(envelope["type"], envelope["data"], tolerant=False)


def test_a_new_edition_does_not_inherit_the_signer_account(pw, registry, approver):  # noqa: F811
    rules(pw, contract_auto_send=False, contract_sign_before_send=True)
    make_template(pw)
    contract, _ = generate(pw)
    CrmUserMapping.objects.get_or_create(user=pw.accountant, defaults={"crm_user_id": 901})
    registry.add_user(777, "Анна Пример")
    url = URL.format(id=contract.id, action="sign-ours")
    assert api(pw.accountant).post(url, {"signer_crm_user_id": 777}, format="json").status_code == 200
    _, error = templates.request_deviation(contract.id, pw.accountant, "Оплата частями")
    assert error is None
    _, error = templates.decide_deviation(contract.id, approver, approve_it=True)
    assert error is None
    contract.refresh_from_db()
    assert contract.manager_signed_at is None

    def sent() -> dict:
        signing_outbound.request_commercial_signing(kind="contract", doc=contract, user=pw.accountant)
        last = Outbox.objects.filter(type=signing_outbound.SIGNING_REQUESTED).order_by("-created_at", "-id").first()
        return last.envelope["data"]

    assert "recorded_signer" not in sent()  # nothing is signed on the new edition yet
    CommercialSigningRequest.objects.filter(object_id=contract.pk).update(
        visas=[{"permission": "approvals.visa_finance", "status": "approved"}],
        status=CommercialSigningRequest.Status.REJECTED,  # closed: the signature may be recorded again
    )
    # the same name, a person without an account
    assert api(pw.accountant).post(url, {"signer_person_id": PERSON}, format="json").status_code == 200
    contract.refresh_from_db()
    assert contract.signatory_name == "Анна Пример"
    assert "recorded_signer" not in sent()

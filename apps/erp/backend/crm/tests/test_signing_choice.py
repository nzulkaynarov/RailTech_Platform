"""OBL-1b: «На подпись» — подписанта называет отправитель; порядок в списке держателей его не выбирает.

Покрыто: несколько держателей и подписант не назван — 409 со списком, запрос не создаётся и событие не уходит; держатель
один — берётся сам; назван из списка — уходит в событие; назван вне списка — 409 с причиной; единственный держатель вне
системы — отказ с путём «внести подписанный оригинал»; реестр недоступен — запрос уходит как раньше, а названный
подписант всё равно передаётся (EDS проверит); подписанта нет в `candidates[0]` нигде.
"""

import pytest
from integration.models import CommercialSigningRequest, CrmUserMapping
from rt_bus.django.models import Outbox

from crm.constants import ContractStatusCode as S
from crm.tests.projects_world import api, contract_in, eds_registry, pw  # noqa: F401

pytestmark = pytest.mark.django_db

URL = "/api/v1/crm/contracts/{id}/request-signing/"
CRM_DIRECTOR, CRM_ACCOUNTANT, CRM_SENDER = 9101, 9102, 9103


@pytest.fixture
def mapped(pw):  # noqa: F811
    """Сотрудники с учётной записью в CRM: отправитель и два возможных подписанта."""
    for crm_id, user in ((CRM_DIRECTOR, pw.director), (CRM_ACCOUNTANT, pw.accountant), (CRM_SENDER, pw.admin)):
        CrmUserMapping.objects.create(crm_user_id=crm_id, user=user)
    return pw


def _events():
    return [
        row.envelope
        for row in Outbox.objects.filter(type="uz.railtech.erp.signing.requested.v1").order_by("created_at", "id")
    ]


def _only():
    found = _events()
    assert len(found) == 1
    return found[0]


def _send(pw, contract, signer=None):  # noqa: F811
    body = {"signer_crm_user_id": signer} if signer else {}
    return api(pw.admin).post(URL.format(id=contract.id), body, format="json")


def _requests(contract):
    return CommercialSigningRequest.objects.filter(kind="contract", object_id=contract.pk).count()


def test_several_holders_without_a_named_signer_are_not_resolved_by_order(mapped, eds_registry):  # noqa: F811
    eds_registry.add_user(CRM_DIRECTOR, "Борис Пример")
    eds_registry.add_user(CRM_ACCOUNTANT, "Вера Пример")
    eds_registry.add_person(4107, "Анна Пример")
    contract = contract_in(mapped, S.DRAFT)
    response = _send(mapped, contract)
    assert response.status_code == 409 and response.json()["code"] == "SIGNER_CHOICE_REQUIRED"
    names = {(s["full_name"], s["signs_off_system"]) for s in response.json()["signers"]}
    assert names == {("Борис Пример", False), ("Вера Пример", False), ("Анна Пример", True)}  # «вне системы» помечено
    assert _requests(contract) == 0 and not _events()


def test_a_sole_holder_is_taken_without_a_choice(mapped, eds_registry):  # noqa: F811
    eds_registry.add_user(CRM_DIRECTOR, "Борис Пример")
    contract = contract_in(mapped, S.DRAFT)
    assert _send(mapped, contract).status_code == 201
    event = _only()
    assert event["data"]["requested_signer"] is None  # единственного держателя выберет EDS
    assert _requests(contract) == 1


def test_a_named_signer_goes_into_the_event(mapped, eds_registry):  # noqa: F811
    eds_registry.add_user(CRM_DIRECTOR, "Борис Пример")
    eds_registry.add_user(CRM_ACCOUNTANT, "Вера Пример")
    contract = contract_in(mapped, S.DRAFT)
    assert _send(mapped, contract, CRM_ACCOUNTANT).status_code == 201
    assert _only()["data"]["requested_signer"]["crm_user_id"] == CRM_ACCOUNTANT


def test_a_signer_outside_the_holders_is_refused(mapped, eds_registry):  # noqa: F811
    eds_registry.add_user(CRM_DIRECTOR, "Борис Пример")
    eds_registry.add_user(CRM_ACCOUNTANT, "Вера Пример")
    contract = contract_in(mapped, S.DRAFT)
    response = _send(mapped, contract, CRM_SENDER)  # нажавший сам не держатель — подписантом не становится
    assert response.status_code == 409 and response.json()["code"] == "SIGNER_NOT_AUTHORIZED"
    assert _requests(contract) == 0 and not _events()


def test_a_sole_off_system_holder_points_to_the_paper_original(mapped, eds_registry):  # noqa: F811
    eds_registry.add_person(4107, "Анна Пример")
    contract = contract_in(mapped, S.DRAFT)
    response = _send(mapped, contract)
    assert response.status_code == 409 and response.json()["code"] == "SIGNING_OFF_SYSTEM"
    assert "вне системы" in response.json()["detail"] and "оригинал" in response.json()["detail"]
    assert _requests(contract) == 0


def test_unavailable_registry_does_not_stop_the_request(mapped, eds_registry):  # noqa: F811
    eds_registry.down()
    contract = contract_in(mapped, S.DRAFT)
    assert _send(mapped, contract).status_code == 201  # решит EDS
    named = contract_in(mapped, S.DRAFT)
    assert _send(mapped, named, CRM_DIRECTOR).status_code == 201
    assert _events()[-1]["data"]["requested_signer"]["crm_user_id"] == CRM_DIRECTOR

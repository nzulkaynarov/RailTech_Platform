"""SET-01 (DM-NUMBERING-1, «расширить»): ERP — единственный источник настройки нумерации реестра EDS.

Обозначения и шаблон `import` лежат в платформенной строке схемы; изменение уходит событием `erp.numbering.updated` в той же
транзакции; перенос из EDS (`eds.numbering.snapshot`) кладёт значение вида, только если своего у ERP нет.
"""

from types import SimpleNamespace

import pytest
from django.core.exceptions import ValidationError
from django.db import transaction
from integration.bus_handlers import on_numbering_snapshot
from integration.tests.bus_support import assert_matches_contract, reset
from rt_bus.django.models import Outbox
from rest_framework.test import APIClient

from accounts.models import Company, CompanyMember, CompanyType, CustomUser, WorkspaceRole
from crm.models import DocumentNumberingScheme
from crm.services import registry_numbering as rn
from crm.services.numbering import _resolve_scheme, next_document_number
from crm.services.registry_numbering import NUMBERING_UPDATED

pytestmark = pytest.mark.django_db
URL = "/api/v1/crm/numbering-scheme/"


def _stored():
    return DocumentNumberingScheme.objects.get(company__isnull=True).registry_settings


def published(_short=None):
    return [row.envelope for row in Outbox.objects.filter(type=NUMBERING_UPDATED).order_by("created_at", "id")]


def only(_short=None):
    found = published()
    assert len(found) == 1, found
    return found[0]


def _snapshot(registry):
    on_numbering_snapshot(SimpleNamespace(data={"registry": registry}))


def test_saved_labels_and_template_are_stored_once_and_published_with_the_contract():
    assert rn.set_registry_settings({"letter_in": "IN", "import": "IMP"}, {"import": "{label}-{year}-{seq:4}"}) is True

    assert _stored() == {"letter_in": {"label": "IN"}, "import": {"label": "IMP", "template": "{label}-{year}-{seq:4}"}}
    envelope = only("numbering.updated")
    assert_matches_contract(envelope)
    assert envelope["data"] == {"registry": _stored()}


def test_nothing_changed_publishes_nothing():
    rn.set_registry_settings({"outgoing": "OUT"})
    reset()
    assert rn.set_registry_settings({"outgoing": "OUT"}) is False
    assert published("numbering.updated") == []


@pytest.mark.parametrize(
    ("labels", "templates", "field"),
    [
        ({"outgoing": "Исх"}, {}, "registry_labels.outgoing"),  # не латиница
        ({"outgoing": "out"}, {}, "registry_labels.outgoing"),  # строчные
        ({"outgoing": "A" * 17}, {}, "registry_labels.outgoing"),
        ({"nope": "OUT"}, {}, "registry_labels.nope"),
        ({}, {"memo": "{label}-{year}-{seq:4}"}, "registry_templates.memo"),  # шаблон только у import
        ({}, {"import": "{label}-{seq:4}"}, "registry_templates.import"),  # без года счётчик повторится
        ({}, {"import": "IMP-{year}-{seq:4}"}, "registry_templates.import"),  # без обозначения
        ({}, {"import": "{label} {year} {seq:4}"}, "registry_templates.import"),  # пробелы
    ],
)
def test_bad_values_are_refused_and_nothing_is_saved_or_published(labels, templates, field):
    with pytest.raises(ValidationError) as caught:
        rn.set_registry_settings(labels, templates)
    assert field in caught.value.message_dict
    assert not DocumentNumberingScheme.objects.filter(company__isnull=True).exclude(registry_settings={}).exists()
    assert published("numbering.updated") == []


def test_rollback_of_the_saving_transaction_leaves_no_event():
    with pytest.raises(RuntimeError), transaction.atomic():
        rn.set_registry_settings({"memo": "MEMO"})
        raise RuntimeError("rollback")
    assert published("numbering.updated") == []
    assert rn.registry_settings() == {}


def test_transfer_fills_only_what_erp_does_not_have():
    rn.set_registry_settings({"outgoing": "OUT2"})
    reset()

    assert rn.accept_transfer({"outgoing": {"label": "OLD"}, "letter_in": {"label": "IN7"}}) is True

    assert rn.registry_settings() == {"outgoing": {"label": "OUT2"}, "letter_in": {"label": "IN7"}}
    assert only("numbering.updated")["data"]["registry"] == rn.registry_settings()


def test_transfer_of_a_value_erp_already_holds_changes_nothing_and_stays_silent():
    rn.set_registry_settings({"outgoing": "OUT2"})
    reset()
    assert rn.accept_transfer({"outgoing": {"label": "OLD"}}) is False
    assert rn.registry_settings() == {"outgoing": {"label": "OUT2"}}
    assert published("numbering.updated") == []


def test_configured_in_eds_then_transfer_then_erp_publication_keeps_the_same_values():
    """Порядок выкладки: настроено в EDS → перенос → публикация ERP (любая правка другого вида) → значения EDS прежние."""
    from_eds = {"outgoing": {"label": "ISX"}, "import": {"label": "IMP9", "template": "{label}/{yy}-{seq:3}"}}

    _snapshot(from_eds)  # событие шины от EDS
    first = only("numbering.updated")
    assert first["data"]["registry"] == from_eds
    assert_matches_contract(first)

    rn.set_registry_settings({"memo": "NOTE"})  # первая «своя» публикация ERP
    last = published("numbering.updated")[-1]["data"]["registry"]
    assert last["outgoing"] == {"label": "ISX"}
    assert last["import"] == from_eds["import"]
    assert last["memo"] == {"label": "NOTE"}


def test_repeated_transfer_after_a_change_in_erp_does_not_bring_the_old_value_back():
    _snapshot({"outgoing": {"label": "ISX"}})
    rn.set_registry_settings({"outgoing": "OUT"})
    reset()
    _snapshot({"outgoing": {"label": "ISX"}})  # воркер EDS перезапущен — снимок отправлен снова
    assert rn.registry_settings() == {"outgoing": {"label": "OUT"}}
    assert published("numbering.updated") == []


def test_bad_values_in_a_transfer_are_skipped_not_fatal():
    _snapshot({"outgoing": {"label": "Исх"}, "memo": {"label": "MEMO"}, "nope": {"label": "X"}})
    assert rn.registry_settings() == {"memo": {"label": "MEMO"}}


def test_issued_numbers_and_counters_do_not_change():
    from documents.models import DocumentSequence as Seq

    with transaction.atomic():
        issued = next_document_number("KP")
    before = list(Seq.objects.values_list("doc_type", "period", "last_value"))
    effective = _resolve_scheme(None)

    rn.set_registry_settings({"letter_in": "IN", "import": "IMP"}, {"import": "{label}-{year}-{seq:4}"})

    assert list(Seq.objects.values_list("doc_type", "period", "last_value")) == before
    assert _resolve_scheme(None) == effective, "схема номеров ERP от настройки EDS не зависит"
    assert issued.startswith("QT-")


# ── редактор: GET/PATCH схемы ────────────────────────────────────────────────────────


def _seller():
    CompanyType.objects.get_or_create(code="SUPPLIER", defaults={"name": "Supplier", "sort_order": 20})
    company = Company.objects.create(name="Seller", inn="6200000900")
    company.types.add(CompanyType.objects.get(code="SUPPLIER"))
    from accounts.services.roles import ensure_default_company_roles

    ws = WorkspaceRole.objects.get_or_create(code="OWNER", defaults={"name": "Owner", "sort_order": 10})[0]
    user = CustomUser.objects.create_user(
        email="o@seller.test", username="o@seller.test", password="pw", is_active=True
    )
    CompanyMember.objects.create(
        user=user,
        company=company,
        role=ws,
        is_primary=True,
        is_active=True,
        can_sell=True,
        company_roles=[ensure_default_company_roles(company)["HEAD"]],
    )
    client = APIClient()
    client.force_authenticate(user)
    return client


def test_editor_saves_registry_values_and_reads_them_back():
    client = _seller()
    body = client.patch(
        URL,
        {"registry_labels": {"outgoing": "ISX"}, "registry_templates": {"import": "{label}-{year}-{seq:4}"}},
        format="json",
    ).json()
    assert body["registry_labels"] == {"outgoing": "ISX"}
    assert body["registry_templates"] == {"import": "{label}-{year}-{seq:4}"}
    assert client.get(URL).json()["registry_labels"] == {"outgoing": "ISX"}
    assert only("numbering.updated")["data"]["registry"]["outgoing"] == {"label": "ISX"}


def test_editor_refuses_a_bad_registry_label_with_a_code_and_saves_no_part_of_the_request():
    client = _seller()
    resp = client.patch(URL, {"type_labels": {"KP": "RFQ"}, "registry_labels": {"outgoing": "Исх"}}, format="json")
    assert resp.status_code == 400
    assert resp.json()["detail"] == "INVALID_NUMBERING_REGISTRY"
    assert "registry_labels.outgoing" in resp.json()["fields"]
    assert not DocumentNumberingScheme.objects.exists(), "отказ — запрос не сохранён ни частично"
    assert published("numbering.updated") == []

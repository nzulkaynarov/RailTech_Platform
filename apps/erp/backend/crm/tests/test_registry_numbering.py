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
from rest_framework.test import APIClient
from rt_bus.django.models import Outbox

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


def _seller(permissions=None):
    """Продавец со своей компанией; по умолчанию — «Руководитель» (есть `team.manage`), иначе роль с заданными правами."""
    CompanyType.objects.get_or_create(code="SUPPLIER", defaults={"name": "Supplier", "sort_order": 20})
    company = Company.objects.create(name="Seller", inn="6200000900")
    company.types.add(CompanyType.objects.get(code="SUPPLIER"))
    from accounts.models import CompanyRole
    from accounts.services.roles import ensure_default_company_roles

    ws = WorkspaceRole.objects.get_or_create(code="OWNER", defaults={"name": "Owner", "sort_order": 10})[0]
    user = CustomUser.objects.create_user(
        email="o@seller.test", username="o@seller.test", password="pw", is_active=True
    )
    if permissions is None:
        role = ensure_default_company_roles(company)["HEAD"]
    else:
        role = CompanyRole.objects.create(company=company, name="Only settings", permissions=permissions)
    CompanyMember.objects.create(
        user=user, company=company, role=ws, is_primary=True, is_active=True, can_sell=True, company_roles=[role]
    )
    client = APIClient()
    client.force_authenticate(user)
    return client


@pytest.mark.parametrize("permissions", [None, ["settings.edit"], ["settings.edit", "team.manage"]])
def test_nobody_writes_the_registry_numbering_directly_in_erp(permissions):
    """SET-01, срез 1: ERP хранит и раздаёт, пишет EDS (`bus.manage`). Прямой PATCH `registry_*` — 403 всем, в том числе
    «Руководителю» и держателю `team.manage`: права не шире прежних (прежде — только `bus.manage` в EDS)."""
    client = _seller(permissions=permissions)

    by_label = client.patch(URL, {"registry_labels": {"outgoing": "ISX"}}, format="json")
    by_template = client.patch(URL, {"registry_templates": {"import": "{label}-{year}-{seq:4}"}}, format="json")
    mixed = client.patch(URL, {"type_labels": {"KP": "RFQ"}, "registry_labels": {"outgoing": "ISX"}}, format="json")

    assert by_label.status_code == by_template.status_code == mixed.status_code == 403
    assert rn.registry_settings() == {}
    assert published("numbering.updated") == []
    assert not DocumentNumberingScheme.objects.exists(), "отказ — запрос не сохранён ни частично"
    assert client.get(URL).status_code == 200, "читать можно"


def test_editor_still_saves_other_labels_and_reads_registry_values_that_eds_wrote():
    client = _seller()
    _apply({"outgoing": {"label": "ISX"}}, T1)
    assert client.patch(URL, {"type_labels": {"KP": "RFQ"}}, format="json").status_code == 200
    body = client.get(URL).json()
    assert body["registry_labels"] == {"outgoing": "ISX"}
    assert rn.registry_settings() == {"outgoing": {"label": "ISX"}}


# ── запись из EDS: снимок «принять как есть» ─────────────────────────────────────────

T1 = "2026-12-13T08:00:00Z"
T2 = "2026-12-13T09:00:00Z"


def _apply(registry, written_at):
    on_numbering_snapshot(SimpleNamespace(data={"registry": registry, "mode": "apply", "written_at": written_at}))


def test_apply_snapshot_replaces_the_values_and_publishes_them_back():
    _snapshot({"outgoing": {"label": "OLD"}})
    reset()
    _apply({"outgoing": {"label": "ISX"}, "import": {"label": "IMP", "template": "{label}/{yy}/{seq:5}"}}, T1)
    assert rn.registry_settings() == {
        "outgoing": {"label": "ISX"},
        "import": {"label": "IMP", "template": "{label}/{yy}/{seq:5}"},
    }
    assert_matches_contract(only("numbering.updated"))


def test_confirmation_carries_the_eds_write_time_for_apply_and_not_for_transfer():
    _snapshot({"outgoing": {"label": "OLD"}})
    transfer = only("numbering.updated")
    assert "written_at" not in transfer["data"]
    reset()
    _apply({"outgoing": {"label": "ISX"}}, T1)
    confirmation = only("numbering.updated")
    assert confirmation["data"]["written_at"] == T1, "время записи EDS, а не публикации"
    assert_matches_contract(confirmation)


def test_an_old_apply_snapshot_after_a_newer_one_does_not_roll_it_back():
    _apply({"outgoing": {"label": "ISX"}}, T2)
    reset()
    _apply({"outgoing": {"label": "OLD"}}, T1)  # запоздавший снимок (шина лежала, доставка повторена)
    assert rn.registry_settings() == {"outgoing": {"label": "ISX"}}
    assert published("numbering.updated") == []


def test_if_absent_transfer_after_an_apply_does_not_roll_it_back():
    """Воркер EDS перезапущен и повторил перенос со старой настройкой: новая запись ERP остаётся."""
    _apply({"outgoing": {"label": "ISX"}}, T2)
    reset()
    _snapshot({"outgoing": {"label": "OLD"}})
    assert rn.registry_settings() == {"outgoing": {"label": "ISX"}}
    assert published("numbering.updated") == []


def test_resent_state_after_lost_event_brings_erp_to_the_same_values():
    """Событие первого сохранения (outgoing=ISX) потеряно; второе сохранение (только шаблон) несёт всё состояние EDS."""
    rn.set_registry_settings({"outgoing": "OLD"})
    _apply({"outgoing": {"label": "ISX"}, "import": {"label": "IMP", "template": "{label}/{yy}/{seq:5}"}}, T2)
    assert rn.registry_settings()["outgoing"] == {"label": "ISX"}


def test_apply_snapshot_may_swap_labels_of_two_kinds_in_one_write():
    _apply({"outgoing": {"label": "AA"}, "memo": {"label": "BB"}}, T1)
    _apply({"outgoing": {"label": "BB"}, "memo": {"label": "AA"}}, T2)
    assert rn.registry_settings() == {"outgoing": {"label": "BB"}, "memo": {"label": "AA"}}


def test_apply_snapshot_skips_what_is_taken_or_invalid_and_keeps_the_rest():
    _apply({"outgoing": {"label": "ISX"}}, T1)
    _apply({"memo": {"label": "ISX"}, "report": {"label": "RPT"}, "application": {"label": "Зя"}}, T2)
    assert rn.registry_settings() == {"outgoing": {"label": "ISX"}, "report": {"label": "RPT"}}


@pytest.mark.parametrize(
    ("labels", "taken"),
    [
        ({"memo": "OUT"}, "memo"),  # обозначение другого вида (умолчание EDS)
        ({"letter_in": "SAME", "report": "SAME"}, "report"),  # два вида одним запросом
    ],
)
def test_label_of_another_registry_kind_is_refused_and_nothing_is_saved(labels, taken):  # noqa: ARG001
    with pytest.raises(ValidationError) as caught:
        rn.set_registry_settings(labels)
    assert any(name.startswith("registry_labels.") for name in caught.value.message_dict)
    assert rn.registry_settings() == {} and published("numbering.updated") == []


def test_a_kind_may_keep_its_own_label_and_swap_after_the_other_is_freed():
    rn.set_registry_settings({"outgoing": "OUT"})  # своё же — можно
    rn.set_registry_settings({"outgoing": "ISX"})
    assert rn.set_registry_settings({"memo": "OUT"}) is True, "OUT освободили"


def test_transfer_skips_a_label_taken_by_another_kind():
    rn.set_registry_settings({"outgoing": "ISX"})
    reset()
    _snapshot({"memo": {"label": "ISX"}, "report": {"label": "RPT"}})
    assert rn.registry_settings() == {"outgoing": {"label": "ISX"}, "report": {"label": "RPT"}}


def test_the_platform_row_is_one_even_when_two_writers_meet():
    from django.db import IntegrityError

    DocumentNumberingScheme.objects.create(company=None)
    with pytest.raises(IntegrityError), transaction.atomic():
        DocumentNumberingScheme.objects.create(company=None)
    rn.set_registry_settings({"memo": "NOTE"})  # get_or_create находит единственную строку, не создаёт вторую
    _snapshot({"report": {"label": "RPT"}})
    assert DocumentNumberingScheme.objects.filter(company__isnull=True).count() == 1
    assert rn.registry_settings() == {"memo": {"label": "NOTE"}, "report": {"label": "RPT"}}

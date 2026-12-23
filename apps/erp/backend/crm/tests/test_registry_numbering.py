"""SET-01 (DM-NUMBERING-1, «расширить»): ERP — единственный источник настройки нумерации реестра EDS.

Обозначения и шаблон `import` лежат в платформенной строке схемы; изменение уходит событием `erp.numbering.updated` в той же
транзакции; перенос из EDS (`eds.numbering.snapshot`) кладёт значение вида, только если своего у ERP нет.
"""

from datetime import date, datetime
from types import SimpleNamespace

import pytest
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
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
    assert only("numbering.updated")["data"]["registry"] == rn.registry_settings()  # копии EDS — значения ERP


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


# SET-01 «сузить»: пишет только ERP, право на реестр — `team.manage` (прежнее `bus.manage` EDS).


@pytest.mark.parametrize("permissions", [None, ["settings.edit", "team.manage"]])
def test_an_administrator_writes_the_registry_numbering_and_eds_gets_the_event(permissions):
    client = _seller(permissions=permissions)

    response = client.patch(
        URL,
        {
            "type_labels": {"KP": "RFQ"},
            "registry_labels": {"outgoing": "ISX"},
            "registry_templates": {"import": "{label}/{yy}/{seq:5}"},
        },
        format="json",
    )

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["registry_labels"] == {"outgoing": "ISX"}
    assert body["registry_templates"] == {"import": "{label}/{yy}/{seq:5}"}
    year = timezone.localdate().year
    assert body["registry_samples"] == {"import": f"IMP/{year % 100:02d}/00001"}
    assert body["type_labels"]["KP"] == "RFQ"
    envelope = only("numbering.updated")
    assert envelope["data"]["registry"] == rn.registry_settings()
    assert envelope["data"]["written_at"]
    assert_matches_contract(envelope)


def test_without_team_manage_the_registry_cannot_be_changed_and_nothing_is_saved():
    client = _seller(permissions=["settings.edit"])

    by_label = client.patch(URL, {"registry_labels": {"outgoing": "ISX"}}, format="json")
    by_template = client.patch(URL, {"registry_templates": {"import": "{label}-{year}-{seq:5}"}}, format="json")
    mixed = client.patch(URL, {"type_labels": {"KP": "RFQ"}, "registry_labels": {"outgoing": "ISX"}}, format="json")

    assert by_label.status_code == by_template.status_code == mixed.status_code == 403
    assert rn.registry_settings() == {}
    assert published("numbering.updated") == []
    assert not DocumentNumberingScheme.objects.exists(), "отказ — запрос не сохранён ни частично"


def test_unchanged_registry_values_do_not_need_team_manage():
    """Редактор шлёт обозначения всех видов разом: директор меняет обозначение ERP, реестр прежний."""
    rn.set_registry_settings({"outgoing": "ISX"})
    reset()
    client = _seller(permissions=["settings.edit"])

    response = client.patch(
        URL,
        {"type_labels": {"KP": "RFQ"}, "registry_labels": {"outgoing": "ISX", "memo": "MEMO"}},
        format="json",
    )

    assert response.status_code == 200, response.content
    assert rn.registry_settings() == {"outgoing": {"label": "ISX"}}, "умолчание не записано, заданное прежнее"
    assert published("numbering.updated") == []


@pytest.mark.parametrize(
    ("body", "field", "reason"),
    [
        ({"registry_labels": {"memo": "IN"}}, "labels.memo", "label_taken"),
        ({"registry_labels": {"memo": "A B"}}, "labels.memo", "invalid_label"),
        ({"registry_labels": {"memo": ""}}, "labels.memo", "invalid_label"),
        ({"registry_labels": {"nonsense": "X"}}, "labels.nonsense", "unknown_kind"),
        ({"registry_templates": {"import": "{label}-{year}"}}, "templates.import", "invalid_template"),
        ({"registry_templates": {"import": "{label}-{seq:4}"}}, "templates.import", "invalid_template"),
        ({"registry_templates": {"letter_in": "{label}-{year}-{seq:4}"}}, "templates.letter_in", "kind_not_supported"),
        (
            {"registry_templates": {"import": "{label}{label}{label}{label}-{year}-{seq:9}"}},
            "templates.import",
            "too_long",
        ),
    ],
)
def test_a_refused_registry_value_names_the_field_and_saves_nothing(body, field, reason):
    client = _seller()

    response = client.patch(URL, {"type_labels": {"KP": "RFQ"}, **body}, format="json")

    assert response.status_code == 400, response.content
    assert response.json()["detail"] == "INVALID_REGISTRY_NUMBERING"
    assert response.json()[field] == [reason]
    assert rn.registry_settings() == {} and published("numbering.updated") == []
    assert not DocumentNumberingScheme.objects.exclude(registry_settings={}).exists()
    assert client.get(URL).json()["type_labels"]["KP"] != "RFQ", "ERP-часть того же запроса не сохранена"


def test_a_bad_scheme_in_the_same_request_rolls_the_registry_back():
    client = _seller()

    response = client.patch(URL, {"pattern": "{type}", "registry_labels": {"outgoing": "ISX"}}, format="json")

    assert response.status_code == 400
    assert rn.registry_settings() == {} and published("numbering.updated") == []


def test_every_save_is_later_than_the_previous_one_even_within_one_clock_tick():
    client = _seller()
    ahead = "2099-01-01T00:00:00Z"
    _apply({"outgoing": {"label": "ISX"}}, ahead)  # запись с «убежавшими» часами
    reset()

    assert client.patch(URL, {"registry_labels": {"outgoing": "ISY"}}, format="json").status_code == 200

    written = only("numbering.updated")["data"]["written_at"]
    assert datetime.fromisoformat(written) > datetime.fromisoformat(ahead)


def test_saving_the_mask_does_not_overwrite_the_registry_saved_meanwhile(monkeypatch):
    """Платформенная строка одна: сохранение маски, прочитавшее строку до записи реестра, не откатывает её."""
    client = _seller()
    rn.set_registry_settings({"outgoing": "OLD"})
    original = DocumentNumberingScheme.full_clean

    def concurrent_write(self, *args, **kwargs):
        DocumentNumberingScheme.objects.filter(pk=self.pk).update(registry_settings={"outgoing": {"label": "NEW"}})
        return original(self, *args, **kwargs)

    monkeypatch.setattr(DocumentNumberingScheme, "full_clean", concurrent_write)
    assert client.patch(URL, {"padding": 4}, format="json").status_code == 200
    assert rn.registry_settings() == {"outgoing": {"label": "NEW"}}


def test_the_editor_does_not_touch_counters_and_issued_numbers():
    from documents.models import DocumentSequence as Seq

    with transaction.atomic():
        issued = next_document_number("KP")
    before = list(Seq.objects.values_list("doc_type", "period", "last_value"))
    client = _seller()

    assert client.patch(URL, {"registry_labels": {"outgoing": "ISX"}}, format="json").status_code == 200

    assert list(Seq.objects.values_list("doc_type", "period", "last_value")) == before
    assert issued.startswith("QT-")


def test_editor_still_saves_other_labels_and_reads_registry_values():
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
    assert only("numbering.updated")["data"]["registry"] == rn.registry_settings()  # копии EDS — значения ERP


def test_a_copy_resent_with_the_time_erp_already_knows_changes_nothing_here():
    """Перенос при старте воркера EDS: время копии не новее известного ERP — расхождение копии настройку не меняет, а копию выправляет."""
    _apply({"outgoing": {"label": "ISX"}}, T2)
    reset()
    _apply({"outgoing": {"label": "STALE"}}, T2)
    assert rn.registry_settings() == {"outgoing": {"label": "ISX"}}
    assert only("numbering.updated")["data"]["registry"] == rn.registry_settings()  # копии EDS — значения ERP


def test_a_save_made_in_eds_and_never_delivered_wins_over_the_older_erp_value():
    """Выкладка: копия EDS новее ERP — значения переносятся без ручных шагов и возвращаются в EDS событием."""
    _apply({"outgoing": {"label": "OLD"}}, T1)
    reset()
    _apply({"outgoing": {"label": "ISX"}}, T2)
    assert rn.registry_settings() == {"outgoing": {"label": "ISX"}}
    assert only("numbering.updated")["data"]["written_at"] == T2


def test_if_absent_transfer_after_an_apply_does_not_roll_it_back():
    """Воркер EDS перезапущен и повторил перенос со старой настройкой: новая запись ERP остаётся."""
    _apply({"outgoing": {"label": "ISX"}}, T2)
    reset()
    _snapshot({"outgoing": {"label": "OLD"}})
    assert rn.registry_settings() == {"outgoing": {"label": "ISX"}}
    assert only("numbering.updated")["data"]["registry"] == rn.registry_settings()  # копии EDS — значения ERP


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


def _copy_of_eds(mode, registry, written_at=None):
    data = {"registry": registry, "mode": mode}
    if written_at is not None:
        data["written_at"] = written_at
    on_numbering_snapshot(SimpleNamespace(data=data, time=None))


@pytest.mark.parametrize("mode", ["apply", "if_absent"])
def test_a_stale_eds_copy_gets_the_erp_values_again(mode):
    rn.set_registry_settings({"memo": "NEW"}, written_at=datetime.fromisoformat(T2))
    reset()

    _copy_of_eds(mode, {"memo": {"label": "OLD"}}, T1 if mode == "apply" else None)

    event = only()
    assert event["data"] == {"registry": {"memo": {"label": "NEW"}}, "written_at": T2}
    assert _stored() == {"memo": {"label": "NEW"}}


def test_an_eds_copy_that_lacks_a_value_gets_it_again():
    rn.set_registry_settings({"memo": "NEW", "report": "RPT"}, written_at=datetime.fromisoformat(T2))
    reset()

    _copy_of_eds("apply", {"report": {"label": "RPT"}}, T2)

    assert only()["data"]["registry"]["memo"] == {"label": "NEW"}


def test_a_matching_eds_copy_is_not_answered():
    """Иначе каждый старт воркера EDS вызывал бы событие; после выправления копии ERP молчит."""
    rn.set_registry_settings({"memo": "NEW", "import": "SZ"}, written_at=datetime.fromisoformat(T2))
    reset()

    _copy_of_eds(
        "apply", {"memo": {"label": "NEW"}, "import": {"label": "SZ", "template": "{label}-{year}-{seq:4}"}}, T2
    )
    _copy_of_eds("if_absent", {"memo": {"label": "NEW"}, "import": {"label": "SZ"}})

    assert published() == []


@pytest.mark.parametrize(
    ("changes", "refused"),
    [
        ({"memo": "IN"}, ["memo"]),
        ({"letter_in": "MEM2", "memo": "MEM2"}, ["letter_in", "memo"]),
    ],
)
def test_a_taken_label_is_refused_at_the_field_that_was_changed(changes, refused):
    """Форма шлёт обозначения всех видов, а не только изменённые."""
    full = {**rn.EDS_DEFAULT_LABELS, "letter_in": "IN"}
    rn.set_registry_settings(full)

    with pytest.raises(ValidationError) as error:
        rn.set_registry_settings({**full, **changes})

    assert sorted(error.value.message_dict) == [f"registry_labels.{kind}" for kind in refused]
    assert _stored()["memo"] == {"label": full["memo"]}


# DM-NUMBERING-3: обозначение, побывавшее в этом году у другого вида, ему не даётся — номера повторились бы.


def _refused(**labels):
    with pytest.raises(ValidationError) as error:
        rn.save_registry_settings(labels, {})
    return {field: messages for field, messages in error.value.message_dict.items()}


def test_swapping_two_labels_in_one_save_is_refused_at_both_fields():
    assert _refused(letter_in="OUT", outgoing="IN") == {
        "registry_labels.letter_in": ["label_used_by_outgoing"],
        "registry_labels.outgoing": ["label_used_by_letter_in"],
    }
    assert rn.registry_settings() == {}


def test_a_label_left_by_one_kind_is_not_given_to_another_but_returns_to_its_owner():
    rn.save_registry_settings({"memo": "SZ"}, {})

    assert _refused(report="MEMO") == {"registry_labels.report": ["label_used_by_memo"]}
    assert _refused(report="SZ") == {"registry_labels.report": ["label_taken"]}
    rn.save_registry_settings({"memo": "MEMO"}, {})  # своё прежнее обозначение
    assert _refused(application="SZ") == {"registry_labels.application": ["label_used_by_memo"]}
    rn.save_registry_settings({"memo": "SZ"}, {})
    assert rn.registry_settings() == {"memo": {"label": "SZ"}}


def test_the_history_of_labels_lasts_one_year(monkeypatch):
    monkeypatch.setattr(rn, "localdate", lambda: date(2026, 12, 31))
    rn.save_registry_settings({"memo": "SZ"}, {})
    monkeypatch.setattr(rn, "localdate", lambda: date(2027, 1, 1))

    rn.save_registry_settings({"report": "MEMO"}, {})

    assert rn.registry_settings()["report"] == {"label": "MEMO"}


@pytest.mark.parametrize("move", ["apply", "if_absent"])
def test_a_change_transferred_from_eds_is_remembered(move):
    if move == "apply":
        _apply({"memo": {"label": "SZ"}}, T2)
    else:
        _snapshot({"memo": {"label": "SZ"}})

    assert _refused(report="MEMO") == {"registry_labels.report": ["label_used_by_memo"]}


def test_the_screen_save_refuses_a_swap_with_the_reason_at_each_field():
    response = _seller().patch(URL, {"registry_labels": {"letter_in": "OUT", "outgoing": "IN"}}, format="json")

    assert response.status_code == 400, response.content
    assert response.json() == {
        "detail": "INVALID_REGISTRY_NUMBERING",
        "labels.letter_in": ["label_used_by_outgoing"],
        "labels.outgoing": ["label_used_by_letter_in"],
    }

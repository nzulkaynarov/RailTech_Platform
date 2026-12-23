"""Проекции ERP по событиям CRM (B3, L13): `client.updated`, `contact.created|updated|deleted` (CONTRACTS §9, ADR-0015 п. 5).

Снимки с `updated_at` (у удаления — `deleted_at`): более старый уже применённого не применяется, повтор — без действий,
неизвестный клиент — пропуск с записью, не ошибка. ERP обновляет только поля, которыми владеет CRM (имя и контакты клиента);
реквизиты (ИНН) и права контакта в Cabinet — свои.
"""

from __future__ import annotations

import copy
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from integration.models import CrmContactMapping, CrmProjectionState
from integration.services import crm_projections as projections
from integration.tests.world import make_company
from parties.models import Company, Contact
from portal.models import PortalSession

pytestmark = pytest.mark.django_db

EVENTS_DIR = Path(os.environ.get("RT_BUS_CONTRACTS_DIR", "/opt/rt/contracts/events"))
T0 = datetime(2026, 10, 22, 9, 0, tzinfo=timezone.utc)


def example(name: str) -> dict:
    return json.loads((EVENTS_DIR / "crm" / "examples" / f"{name}.v1.json").read_text(encoding="utf-8"))["data"]


def client_data(crm_client_id=42, *, name="Новое имя", at=T0, inn="999000111"):
    data = example("client.updated")
    data["client"].update(
        {"crm_client_id": crm_client_id, "name": name, "inn": inn, "updated_at": at.isoformat().replace("+00:00", "Z")}
    )
    return data


def contact_data(crm_contact_id=58, crm_client_id=42, *, at=T0, **fields):
    data = example("contact.created")
    data["contact"].update(
        {
            "crm_contact_id": crm_contact_id,
            "crm_client_id": crm_client_id,
            "updated_at": at.isoformat().replace("+00:00", "Z"),
            **fields,
        }
    )
    return data


def deleted_data(crm_contact_id=58, crm_client_id=42, *, at=T0):
    data = example("contact.deleted")
    data.update(
        {
            "crm_contact_id": crm_contact_id,
            "crm_client_id": crm_client_id,
            "deleted_at": at.isoformat().replace("+00:00", "Z"),
        }
    )
    return data


@pytest.fixture
def company():
    return make_company(name="ООО Клиент", crm_client_id=42, inn="123456789")


# ── client.updated ──────────────────────────────────────────────────────────────────────────────────


def test_client_updated_no_longer_changes_the_name_and_the_inn_erp_owns_them(company):
    """СУЩ-2.7 (ADR-0028 п. 6): название и ИНН ведёт ERP — снимок CRM их не меняет, только отмечается."""
    outcome = projections.apply_client_snapshot(client_data(name="ООО «Новое имя»", inn="999000111"))

    company.refresh_from_db()
    assert outcome.applied and (company.name, company.inn) == ("ООО Клиент", "123456789")
    assert CrmProjectionState.objects.get(kind="client", crm_id=42).applied_at == T0


def test_an_older_client_snapshot_is_not_applied(company):
    projections.apply_client_snapshot(client_data(name="Свежее", at=T0 + timedelta(minutes=5)))
    outcome = projections.apply_client_snapshot(client_data(name="Старое", at=T0))
    assert outcome.status == projections.SKIPPED_STALE


def test_the_same_client_snapshot_twice_is_a_noop(company):
    first = projections.apply_client_snapshot(client_data(name="Имя"))
    again = projections.apply_client_snapshot(client_data(name="Имя"))
    assert first.applied and again.status == projections.SKIPPED_NO_CHANGE


def test_unknown_client_is_skipped_with_a_record_not_an_error(caplog):
    with caplog.at_level(logging.INFO):
        outcome = projections.apply_client_snapshot(client_data(crm_client_id=555))
    assert outcome.status == projections.SKIPPED_UNKNOWN_CLIENT
    assert "skipped_unknown_client" in caplog.text and "client.updated" in caplog.text
    assert not CrmProjectionState.objects.exists() and not Company.objects.filter(name="Новое имя").exists()


# ── contact.created / updated ──────────────────────────────────────────────────────────────────────


def test_contact_created_makes_an_erp_contact_without_the_right_to_act(company):
    outcome = projections.apply_contact_snapshot(contact_data(), "contact.created")

    assert outcome.applied
    mapping = CrmContactMapping.objects.get(crm_contact_id=58)
    contact = mapping.contact
    assert contact.company_id == company.pk and contact.name == "Иван Петров"
    assert (contact.email, contact.phone, contact.position) == (
        "ivan.petrov@example.com",
        "+998900000001",
        "Начальник снабжения",
    )
    assert (
        contact.telegram_user_id == 100000001 and contact.language == "ru" and contact.preferred_channel == "telegram"
    )
    assert contact.is_primary is False, "у компании уже есть главный контакт ERP: снимок его не отбирает"
    assert contact.can_act is False, "право действовать в Cabinet не выдаётся молча (FIX-54)"


def test_new_crm_contact_with_the_phone_of_an_existing_admin_is_created_apart(company):
    """Враждебный случай: телефон не проверен. Проекция нового контакта CRM с телефоном администратора и чужим
    e-mail не привязывается к нему и не меняет его; контакт создаётся отдельно (дубль безопаснее слияния)."""
    admin = Contact.objects.create(
        company=company, name="Админ Компании", phone="+998900000001", email="admin@company.test", is_admin=True
    )
    before = (admin.name, admin.email, admin.phone, admin.is_admin)

    outcome = projections.apply_contact_snapshot(
        contact_data(name="Захватчик", phone="+998900000001", email="evil@other.test"), "contact.created"
    )

    assert outcome.applied
    admin.refresh_from_db()
    assert (admin.name, admin.email, admin.phone, admin.is_admin) == before
    created = CrmContactMapping.objects.get(crm_contact_id=58).contact
    assert created.pk != admin.pk and created.email == "evil@other.test" and not created.is_admin


def test_contact_updated_fills_the_empty_and_keeps_what_erp_already_has(company, caplog):
    """PTY-16, срез 3: снимок CRM — автоматическая запись, разные непустые значения не переписываются."""
    projections.apply_contact_snapshot(contact_data(position="", phone_e164=None), "contact.created")
    contact = CrmContactMapping.objects.get(crm_contact_id=58).contact
    Contact.objects.filter(pk=contact.pk).update(can_act=True, name="Имя из ERP", email="erp@example.test")

    with caplog.at_level("WARNING"):
        outcome = projections.apply_contact_snapshot(
            contact_data(
                at=T0 + timedelta(minutes=1),
                full_name="Иван П. Петров",
                position="Директор",
                phone_e164="+998901234567",
                email="crm@example.test",
                preferred_channel="telegram",
            ),
            "contact.updated",
        )

    contact.refresh_from_db()
    assert outcome.applied
    assert (contact.name, contact.email) == ("Имя из ERP", "erp@example.test")
    assert (contact.position, contact.phone) == ("Директор", "+998901234567")
    assert contact.preferred_channel == "telegram", "канал связи по-прежнему ведёт CRM"
    assert contact.can_act is True, "права в Cabinet — своё ERP, снимком CRM не трогаются"
    assert "fields=name,email" in caplog.text and "erp@example.test" not in caplog.text


def test_a_repeated_and_a_reordered_snapshot_do_not_move_the_values(company):
    projections.apply_contact_snapshot(contact_data(position=""), "contact.created")
    newer = contact_data(at=T0 + timedelta(minutes=2), position="Директор")
    older = contact_data(at=T0 + timedelta(minutes=1), position="Снабженец")
    for data in (newer, older, newer):
        projections.apply_contact_snapshot(data, "contact.updated")
    assert CrmContactMapping.objects.get(crm_contact_id=58).contact.position == "Директор"


def test_an_older_contact_snapshot_is_not_applied(company):
    projections.apply_contact_snapshot(
        contact_data(full_name="Свежее", at=T0 + timedelta(minutes=5)), "contact.updated"
    )
    outcome = projections.apply_contact_snapshot(contact_data(full_name="Старое", at=T0), "contact.updated")
    assert outcome.status == projections.SKIPPED_STALE
    assert CrmContactMapping.objects.get(crm_contact_id=58).contact.name == "Свежее"


def test_contact_of_an_unknown_client_is_skipped(caplog):
    with caplog.at_level(logging.INFO):
        outcome = projections.apply_contact_snapshot(contact_data(crm_client_id=555), "contact.created")
    assert (
        outcome.status == projections.SKIPPED_UNKNOWN_CLIENT and not Contact.objects.filter(name="Иван Петров").exists()
    )
    assert "skipped_unknown_client" in caplog.text


def test_contact_republished_after_the_handoff_brings_position_and_username_once():
    """CRM sends `contact.created` before the hand-over (skipped: unknown client), the hand-over body has neither
    position nor Telegram username; after it CRM re-publishes `contact.updated` of the same moment (people audit G2)."""
    first = projections.apply_contact_snapshot(
        contact_data(position="Директор", telegram_username="ivan_p"), "contact.created"
    )
    assert first.status == projections.SKIPPED_UNKNOWN_CLIENT
    assert not CrmProjectionState.objects.filter(crm_id=58).exists(), "a skipped snapshot is not remembered"

    # The hand-over: company with the client mapping and the contact it created (no position, no username).
    company = make_company(name="ООО Клиент", crm_client_id=42, inn="123456789")
    contact = Contact.objects.create(company=company, name="Иван Петров", email="ivan.petrov@example.com")
    CrmContactMapping.objects.create(crm_contact_id=58, contact=contact)

    second = projections.apply_contact_snapshot(
        contact_data(position="Директор", telegram_username="ivan_p"), "contact.updated"
    )
    contact.refresh_from_db()
    assert second.applied
    assert (contact.position, contact.telegram_username) == ("Директор", "ivan_p")

    again = projections.apply_contact_snapshot(
        contact_data(position="Директор", telegram_username="ivan_p"), "contact.updated"
    )
    assert again.status == projections.SKIPPED_NO_CHANGE, "a repeated delivery has no second effect"
    assert CrmContactMapping.objects.filter(crm_contact_id=58).count() == 1


def test_a_crm_snapshot_never_takes_the_primary_mark_from_an_erp_contact(company):
    """Новый контакт CRM и правка контакта, которого CRM считает главным, главного ERP не снимают: получатель КП
    не меняется молча. Двух главных снимок не создаёт."""
    first = Contact.objects.filter(company=company).get()
    assert first.is_primary and not CrmContactMapping.objects.filter(contact=first).exists()

    projections.apply_contact_snapshot(contact_data(is_primary=True), "contact.created")

    first.refresh_from_db()
    newcomer = CrmContactMapping.objects.get(crm_contact_id=58).contact
    assert first.is_primary is True and newcomer.is_primary is False

    later = T0 + timedelta(minutes=5)
    projections.apply_contact_snapshot(
        contact_data(at=later, is_primary=True, phone="+998901112299"), "contact.updated"
    )

    first.refresh_from_db()
    newcomer.refresh_from_db()
    assert first.is_primary is True and newcomer.is_primary is False
    assert Contact.objects.filter(company=company, is_primary=True).count() == 1


def test_a_crm_snapshot_marks_the_primary_when_no_erp_contact_holds_it(company):
    """Главного ERP нет — между контактами CRM отметку ведёт CRM: снимок применяется и снимает прежнего контакта CRM."""
    Contact.objects.filter(company=company).update(is_primary=False)
    projections.apply_contact_snapshot(contact_data(is_primary=True), "contact.created")
    assert CrmContactMapping.objects.get(crm_contact_id=58).contact.is_primary is True

    projections.apply_contact_snapshot(
        contact_data(crm_contact_id=59, at=T0 + timedelta(minutes=1), is_primary=True, email="z@example.test"),
        "contact.created",
    )

    assert Contact.objects.filter(company=company, is_primary=True).count() == 1
    assert CrmContactMapping.objects.get(crm_contact_id=59).contact.is_primary is True
    assert CrmContactMapping.objects.get(crm_contact_id=58).contact.is_primary is False


def test_explicit_mark_of_a_contact_crm_already_calls_primary_reaches_erp(company):
    """Путь «Сделать главным» у контакта CRM, которого CRM и так считает главным: снимок был подавлен (главный ERP),
    BFF снимает отметку ERP (`release-primary`), CRM публикует тот же снимок с прежним `updated_at` — ERP применяет
    его повторно: главный один, это контакт CRM (иначе главного нет совсем)."""
    from portal.desk import contact_edit

    first = Contact.objects.filter(company=company).get()
    projections.apply_contact_snapshot(contact_data(is_primary=True), "contact.created")
    crm_contact = CrmContactMapping.objects.get(crm_contact_id=58).contact
    assert first.is_primary and not crm_contact.is_primary, "снимок подавлен"

    contact_edit.release_erp_primaries(crm_contact, actor=None)
    again = projections.apply_contact_snapshot(contact_data(is_primary=True), "contact.updated")

    first.refresh_from_db()
    crm_contact.refresh_from_db()
    assert again.applied
    assert (first.is_primary, crm_contact.is_primary) == (False, True)
    assert Contact.objects.filter(company=company, is_primary=True).count() == 1


def test_a_suppressed_snapshot_is_applied_on_resend_once_the_erp_primary_is_gone(company):
    """Главного ERP удалили (или сняли), CRM переотправил тот же снимок — контакт CRM становится главным."""
    first = Contact.objects.filter(company=company).get()
    projections.apply_contact_snapshot(contact_data(is_primary=True), "contact.created")
    crm_contact = CrmContactMapping.objects.get(crm_contact_id=58).contact
    assert not crm_contact.is_primary

    still = projections.apply_contact_snapshot(contact_data(is_primary=True), "contact.updated")
    assert not still.applied, "пока главный ERP на месте, повтор не меняет ничего"

    first.delete()
    resent = projections.apply_contact_snapshot(contact_data(is_primary=True), "contact.updated")

    crm_contact.refresh_from_db()
    assert resent.applied and crm_contact.is_primary is True


def test_a_contact_deleted_in_crm_loses_the_primary_mark(company):
    """Удалённый в CRM контакт уходит в архив без отметки «главный»: иначе она держит место и блокирует отметку
    другого контакта (получатель КП)."""
    Contact.objects.filter(company=company).update(is_primary=False)
    projections.apply_contact_snapshot(contact_data(is_primary=True), "contact.created")
    crm_contact = CrmContactMapping.objects.get(crm_contact_id=58).contact
    assert crm_contact.is_primary is True

    projections.apply_contact_deleted(deleted_data(at=T0 + timedelta(minutes=1)))

    crm_contact.refresh_from_db()
    assert crm_contact.archived_at is not None and crm_contact.is_primary is False


def test_a_telegram_id_taken_by_another_erp_contact_is_not_stolen(company, caplog):
    Contact.objects.create(company=company, name="Другой", email="x@y.z", telegram_user_id=100000001)
    with caplog.at_level(logging.WARNING):
        outcome = projections.apply_contact_snapshot(contact_data(), "contact.created")
    contact = CrmContactMapping.objects.get(crm_contact_id=58).contact
    assert outcome.applied and contact.telegram_user_id is None
    assert Contact.objects.get(email="x@y.z").telegram_user_id == 100000001
    assert "уже у другого контакта" in caplog.text


def test_a_contact_without_telegram_in_crm_clears_it_in_the_projection(company):
    projections.apply_contact_snapshot(contact_data(), "contact.created")
    projections.apply_contact_snapshot(
        contact_data(at=T0 + timedelta(seconds=1), telegram_user_id=None), "contact.updated"
    )
    assert CrmContactMapping.objects.get(crm_contact_id=58).contact.telegram_user_id is None


# ── contact.deleted ────────────────────────────────────────────────────────────────────────────────


def test_contact_deleted_archives_the_contact_keeps_the_acceptance_trace_and_closes_access(company):
    from integration.tests.world import add_quote, make_deal
    from portal.models import MagicLinkToken
    from sales.models.acceptance import QuoteAcceptanceCode

    from crm.constants import QuoteStatusCode

    contact = Contact.objects.filter(company=company).first()
    contact.telegram_user_id = 424242
    contact.save(update_fields=["telegram_user_id"])
    CrmContactMapping.objects.create(contact=contact, crm_contact_id=58)
    from portal.tests.conftest import make_portal_session

    make_portal_session(contact, company, "telegram")
    MagicLinkToken.objects.create(token_hash="h" * 64, contact=contact, expires_at=T0 + timedelta(days=3650))
    quote = add_quote(make_deal(company), 1, QuoteStatusCode.APPROVED, "1000")
    code = QuoteAcceptanceCode.objects.create(
        quote=quote,
        contact=contact,
        email=contact.email,
        code_hash="c" * 64,
        expires_at=T0 + timedelta(days=3650),
        consumed_at=T0,
    )

    outcome = projections.apply_contact_deleted(deleted_data())

    assert outcome.applied
    contact.refresh_from_db()
    assert contact.archived_at == T0 and contact.is_archived
    assert contact.can_act is False and contact.telegram_user_id is None
    assert CrmContactMapping.objects.filter(contact=contact, crm_contact_id=58).exists(), "связи остаются"
    assert QuoteAcceptanceCode.objects.filter(pk=code.pk, contact=contact).exists(), "след акцепта сохранился"
    assert not PortalSession.objects.filter(contact_id=contact.pk).exists(), "сессии сняты"
    assert not MagicLinkToken.objects.filter(contact_id=contact.pk).exists(), "ссылки входа сняты"
    state = CrmProjectionState.objects.get(kind="contact", crm_id=58)
    assert state.deleted and state.applied_at == T0


def test_an_archived_contact_cannot_sign_in_or_be_invited(company):
    from django.core import mail
    from portal.services.invitation import invite_contact_to_portal
    from portal.services.magic_link import deliver_login_link, find_login_contact

    contact = Contact.objects.filter(company=company).first()
    CrmContactMapping.objects.create(contact=contact, crm_contact_id=58)
    assert find_login_contact(contact.email) == contact
    projections.apply_contact_deleted(deleted_data())

    contact.refresh_from_db()
    assert find_login_contact(contact.email) is None
    assert deliver_login_link(contact.pk) is False
    assert invite_contact_to_portal(contact, channel="email") == (None, "CONTACT_ARCHIVED")
    assert mail.outbox == []


def test_a_live_session_of_an_archived_contact_is_rejected_by_the_portal(company):
    from portal.tests.conftest import make_portal_session
    from rest_framework.test import APIClient

    contact = Contact.objects.filter(company=company).first()
    CrmContactMapping.objects.create(contact=contact, crm_contact_id=58)
    session = make_portal_session(contact, company, "telegram")
    client = APIClient()
    client.credentials(HTTP_X_PORTAL_SESSION=session.raw_token)
    assert client.get("/api/portal/v1/company").status_code == 200
    # сессию снимает архивация; если бы её восстановили руками — аутентификация всё равно отказывает архивному контакту
    projections.apply_contact_deleted(deleted_data())
    session = make_portal_session(contact, company, "telegram")
    client.credentials(HTTP_X_PORTAL_SESSION=session.raw_token)
    assert client.get("/api/portal/v1/company").status_code == 401
    assert client.get("/api/portal/v1/team").status_code == 401


def test_archived_contact_is_not_in_the_team_list(company):
    from portal.tests.conftest import make_portal_session
    from rest_framework.test import APIClient

    me = Contact.objects.filter(company=company).first()
    colleague = Contact.objects.create(company=company, name="Коллега", email="k@x.uz", can_act=False)
    CrmContactMapping.objects.create(contact=colleague, crm_contact_id=59)
    session = make_portal_session(me, company, "telegram")
    client = APIClient()
    client.credentials(HTTP_X_PORTAL_SESSION=session.raw_token)
    assert {m["name"] for m in client.get("/api/portal/v1/team").json()} == {me.name, "Коллега"}
    projections.apply_contact_deleted(deleted_data(crm_contact_id=59))
    assert {m["name"] for m in client.get("/api/portal/v1/team").json()} == {me.name}


def test_late_update_after_deletion_does_not_resurrect_the_contact(company):
    projections.apply_contact_snapshot(contact_data(), "contact.created")
    projections.apply_contact_deleted(deleted_data(at=T0 + timedelta(minutes=2)))
    contact = CrmContactMapping.objects.get(crm_contact_id=58).contact
    assert contact.is_archived

    for moment in (T0 + timedelta(minutes=1), T0 + timedelta(minutes=2)):  # старше и ровно в момент удаления
        outcome = projections.apply_contact_snapshot(contact_data(at=moment, full_name="Позднее"), "contact.updated")
        assert outcome.status == projections.SKIPPED_STALE
    contact.refresh_from_db()
    assert contact.is_archived and contact.name == "Иван Петров" and contact.can_act is False


def test_a_newer_snapshot_after_archiving_returns_the_contact_without_the_right_to_act(company):
    projections.apply_contact_snapshot(contact_data(), "contact.created")
    contact = CrmContactMapping.objects.get(crm_contact_id=58).contact
    projections.apply_contact_deleted(deleted_data(at=T0 + timedelta(minutes=1)))

    outcome = projections.apply_contact_snapshot(contact_data(at=T0 + timedelta(minutes=2)), "contact.updated")

    contact.refresh_from_db()
    assert outcome.applied and not contact.is_archived and contact.can_act is False
    assert CrmProjectionState.objects.get(kind="contact", crm_id=58).deleted is False


def test_a_contact_moved_to_another_crm_client_follows_it_to_its_company(company):
    other = make_company(name="Второй клиент", crm_client_id=43, inn="555000111")
    projections.apply_contact_snapshot(contact_data(), "contact.created")
    contact = CrmContactMapping.objects.get(crm_contact_id=58).contact
    Contact.objects.filter(pk=contact.pk).update(can_act=True)

    outcome = projections.apply_contact_snapshot(
        contact_data(crm_client_id=43, at=T0 + timedelta(minutes=1)), "contact.updated"
    )

    contact.refresh_from_db()
    assert outcome.applied and contact.company_id == other.pk
    assert contact.can_act is False, "право действовать принадлежало прежней компании"


def test_a_contact_moved_to_an_unknown_client_stays_and_leaves_a_log(company, caplog):
    projections.apply_contact_snapshot(contact_data(), "contact.created")
    with caplog.at_level(logging.WARNING):
        projections.apply_contact_snapshot(
            contact_data(crm_client_id=9999, at=T0 + timedelta(minutes=1)), "contact.updated"
        )
    assert CrmContactMapping.objects.get(crm_contact_id=58).contact.company_id == company.pk
    assert "не передан в ERP" in caplog.text


def test_an_empty_crm_value_never_clears_the_erp_one(company):
    projections.apply_contact_snapshot(contact_data(), "contact.created")
    before = CrmContactMapping.objects.get(crm_contact_id=58).contact.email
    projections.apply_contact_snapshot(contact_data(at=T0 + timedelta(minutes=1), email=None), "contact.updated")
    assert before and CrmContactMapping.objects.get(crm_contact_id=58).contact.email == before


def test_a_newer_snapshot_after_deletion_creates_the_contact_again(company):
    projections.apply_contact_deleted(deleted_data(at=T0))
    outcome = projections.apply_contact_snapshot(contact_data(at=T0 + timedelta(seconds=1)), "contact.updated")
    assert outcome.applied and CrmContactMapping.objects.filter(crm_contact_id=58).exists()
    assert CrmProjectionState.objects.get(kind="contact", crm_id=58).deleted is False


def test_repeated_deletion_is_a_noop(company):
    projections.apply_contact_snapshot(contact_data(), "contact.created")
    assert projections.apply_contact_deleted(deleted_data(at=T0 + timedelta(minutes=1))).applied
    again = projections.apply_contact_deleted(deleted_data(at=T0 + timedelta(minutes=1)))
    assert again.status == projections.SKIPPED_NO_CHANGE


def test_a_deletion_older_than_an_applied_snapshot_is_ignored(company):
    projections.apply_contact_snapshot(contact_data(at=T0 + timedelta(minutes=5)), "contact.updated")
    outcome = projections.apply_contact_deleted(deleted_data(at=T0))
    assert outcome.status == projections.SKIPPED_STALE and CrmContactMapping.objects.filter(crm_contact_id=58).exists()


def test_deleting_an_unknown_contact_only_leaves_a_tombstone():
    outcome = projections.apply_contact_deleted(deleted_data(crm_contact_id=7777))
    assert outcome.applied and "проекции не было" in outcome.detail
    assert CrmProjectionState.objects.get(kind="contact", crm_id=7777).deleted


def test_handlers_are_registered_for_the_four_crm_types():
    import integration.bus_handlers  # noqa: F401
    from rt_bus import default_registry

    for event_type in (
        "uz.railtech.crm.client.updated.v1",
        "uz.railtech.crm.contact.created.v1",
        "uz.railtech.crm.contact.updated.v1",
        "uz.railtech.crm.contact.deleted.v1",
    ):
        assert default_registry.match(event_type), event_type
    assert not default_registry.match("uz.railtech.crm.lead.created.v1")


def test_snapshots_are_not_mutated(company):
    data = client_data()
    before = copy.deepcopy(data)
    projections.apply_client_snapshot(data)
    assert data == before


def test_client_snapshot_keeps_the_crm_owner_for_the_requests_of_the_client(company):
    from integration.models import CrmClientMapping

    data = client_data()
    data["client"]["owner"] = {"crm_user_id": 77, "full_name": "Дилноза Каримова"}
    projections.apply_client_snapshot(data)
    assert CrmClientMapping.objects.get(crm_client_id=42).owner_crm_user_id == 77

    # передача дел: ответственного сняли — заявки больше его не называют
    data = client_data(at=T0 + timedelta(minutes=1))
    data["client"]["owner"] = None
    projections.apply_client_snapshot(data)
    assert CrmClientMapping.objects.get(crm_client_id=42).owner_crm_user_id is None


def test_republished_snapshot_of_the_same_moment_adds_the_owner_but_older_one_does_not(company):
    """СЦ-9: снимок того же момента (переотправка CRM) дописывает ответственного; более старый — нет."""
    from integration.models import CrmClientMapping

    first = client_data()  # применён раньше, когда ERP ответственного не хранила
    first["client"]["owner"] = None
    projections.apply_client_snapshot(first)
    assert CrmClientMapping.objects.get(crm_client_id=42).owner_crm_user_id is None

    again = client_data()
    again["client"]["owner"] = {"crm_user_id": 77, "full_name": "Дилноза Каримова"}
    assert projections.apply_client_snapshot(again).status == projections.APPLIED
    assert CrmClientMapping.objects.get(crm_client_id=42).owner_crm_user_id == 77
    assert projections.apply_client_snapshot(again).status == projections.SKIPPED_NO_CHANGE

    older = client_data(at=T0 - timedelta(minutes=1))
    older["client"]["owner"] = {"crm_user_id": 99, "full_name": "Другой"}
    assert projections.apply_client_snapshot(older).status == projections.SKIPPED_STALE
    assert CrmClientMapping.objects.get(crm_client_id=42).owner_crm_user_id == 77


def test_a_crm_primary_snapshot_clears_an_old_archived_primary_row_and_the_request_contact_is_active(company):
    """Старая строка «архив + главный» (имя раньше по алфавиту) после снимка с новым главным не остаётся главной."""
    from types import SimpleNamespace

    from integration.services import client_requests

    from crm.services.quotes._shared import resolve_quote_recipient

    Contact.objects.filter(company=company).update(is_primary=False)
    gone = Contact.objects.create(
        company=company, name="Аброр Удалённый", email="gone@old.example.uz", is_primary=True, archived_at=T0
    )
    CrmContactMapping.objects.create(crm_contact_id=57, contact=gone)

    projections.apply_contact_snapshot(
        contact_data(
            59,
            at=T0 + timedelta(minutes=1),
            is_primary=True,
            full_name="Бобур Новый",
            email="bobur@example.test",
            phone_e164="+998901110059",
            telegram_user_id=None,
        ),
        "contact.created",
    )

    gone.refresh_from_db()
    assert gone.is_primary is False
    picked = client_requests._contact(company, {})
    assert picked.archived_at is None and picked.name == "Бобур Новый"
    recipient = resolve_quote_recipient(
        SimpleNamespace(deal=SimpleNamespace(client=None, contact=picked, company=company))
    )
    assert "gone@old.example.uz" not in str(recipient)


def test_readers_never_pick_an_archived_contact_even_if_nothing_cleared_the_old_primary_flag(company):
    """Старая строка «архив + главный», главного после неё никто не отмечал; архивное имя сортируется раньше активного:
    читатели (контакт заявки, отправитель события, помощник) берут активного, не удалённого."""
    from types import SimpleNamespace

    from integration.services import client_requests, event_builders
    from parties.models.contacts import active_primary_or_first

    Contact.objects.filter(company=company).delete()
    Contact.objects.create(company=company, name="Аброр Удалённый", is_primary=True, archived_at=T0)
    active = Contact.objects.create(company=company, name="Бобур Активный", is_primary=False)

    assert active_primary_or_first(company) == active
    assert client_requests._contact(company, {}) == active
    deal = SimpleNamespace(company=company, contact=None, client=None, assigned_to=None, manager=None)
    assert event_builders.request_parties(deal)["contact_name"] == "Бобур Активный"

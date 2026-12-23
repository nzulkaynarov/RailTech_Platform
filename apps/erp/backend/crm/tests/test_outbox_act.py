# flake8: noqa: F811  (fixtures `world`/`lookups` are imported from sibling tests)
"""OUT-C: акт уходит контрагенту только из подтверждённого окна «Отправка»; выпуск сам ничего не отправляет."""

import threading
import time
from unittest.mock import patch

import pytest
from django.db import connection
from portal import projections
from portal.services import doc_links

from crm.constants import ActStatusCode
from crm.models import Act
from crm.services import act_flow, act_sending, outbox
from crm.services.billing import generate_act
from crm.tests.delivery_support import mark_delivered
from crm.tests.projects_world import api
from crm.tests.test_action_notification_recipients import _member, _with_role
from crm.tests.test_post_contract_emails import _invoice, contacts, lookups, world  # noqa: F401

GENERATE = "/api/v1/crm/invoices/{id}/generate-act/"
WINDOW_BEFORE = "/api/v1/crm/invoices/{id}/act-send-window/"
WINDOW = "/api/v1/crm/acts/{id}/send-window/"
SEND = "/api/v1/crm/acts/{id}/send/"


@pytest.fixture
def act_world(world, settings):
    mark_delivered(world["deal"])
    settings.OWN_COMPANY_ID = world["seller_co"].pk
    world["accountant"] = _with_role(world, "act-accountant@out.test", "fulfillment.act")
    world["invoice"] = _invoice(world, "ISSUED")
    return world


@pytest.fixture
def outgoing():
    """Всё, что уходит контрагенту: письмо с документом и письмо-уведомление Кабинета."""
    with patch("crm.tasks.send_document_link_email") as letter, patch("portal.tasks.send_notice_email") as notice:
        yield letter, notice


def _nothing_left(outgoing):
    letter, notice = outgoing
    letter.delay.assert_not_called()
    notice.delay.assert_not_called()


def _window(act_world):
    response = api(act_world["accountant"]).get(WINDOW_BEFORE.format(id=act_world["invoice"].id))
    assert response.status_code == 200, response.content
    return response.json()


def _generate(act_world, **body):
    return api(act_world["accountant"]).post(GENERATE.format(id=act_world["invoice"].id), body, format="json")


def _act(act_world) -> Act:
    return Act.objects.select_related("status", "deal").get(invoice=act_world["invoice"])


def test_releasing_the_act_sends_nothing_and_the_client_does_not_see_it(
    act_world, contacts, outgoing, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        act, error = generate_act(act_world["invoice"].id, actor=act_world["accountant"])
    assert error is None
    _nothing_left(outgoing)
    assert act.sent_to_client_at is None
    assert not projections.client_acts_visible(_act(act_world))
    assert not Act.objects.filter(projections.client_acts_q(), pk=act.pk).exists()


def test_without_the_window_an_act_that_reaches_someone_is_not_released(
    act_world, contacts, outgoing, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        response = _generate(act_world)
    assert response.status_code == 409, response.content
    assert response.json()["detail"] == outbox.CONFIRMATION_REQUIRED
    assert not Act.objects.filter(invoice=act_world["invoice"]).exists()
    _nothing_left(outgoing)


def test_confirmed_window_releases_and_sends(act_world, contacts, outgoing, django_capture_on_commit_callbacks):
    window = _window(act_world)
    assert window["kind"] == "act" and window["recipients"] and window["attachment_pdf"]
    with django_capture_on_commit_callbacks(execute=True):
        response = _generate(act_world, send_token=window["token"])
    assert response.status_code == 201, response.content
    letter, _ = outgoing
    sent_to = {call.args[2] for call in letter.delay.call_args_list}
    assert sent_to and sent_to <= {p["address"] for p in window["recipients"]}
    assert {call.args[0] for call in letter.delay.call_args_list} == {"act"}
    act = _act(act_world)
    assert act.sent_to_client_at is not None and projections.client_acts_visible(act)


def test_stale_window_releases_nothing(act_world, contacts, outgoing, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        response = _generate(act_world, send_token="0" * 40)
    assert response.status_code == 409 and response.json()["detail"] == outbox.WINDOW_STALE
    assert not Act.objects.filter(invoice=act_world["invoice"]).exists()
    _nothing_left(outgoing)


def test_nobody_to_receive_it_release_only_sends_nothing(act_world, outgoing, django_capture_on_commit_callbacks):
    assert _window(act_world)["reaches_nobody"] is True
    with django_capture_on_commit_callbacks(execute=True):
        response = _generate(act_world)
    assert response.status_code == 201, response.content
    _nothing_left(outgoing)
    assert _act(act_world).sent_to_client_at is None


def test_released_only_act_is_sent_later_from_the_window(
    act_world, outgoing, django_capture_on_commit_callbacks, request
):
    with django_capture_on_commit_callbacks(execute=True):
        assert _generate(act_world).status_code == 201
    request.getfixturevalue("contacts")
    act = _act(act_world)
    client = api(act_world["accountant"])
    with django_capture_on_commit_callbacks(execute=True):
        refused = client.post(SEND.format(id=act.id), {}, format="json")
    assert refused.status_code == 409 and refused.json()["detail"] == outbox.CONFIRMATION_REQUIRED
    _nothing_left(outgoing)
    token = client.get(WINDOW.format(id=act.id)).json()["token"]
    with django_capture_on_commit_callbacks(execute=True):
        assert client.post(SEND.format(id=act.id), {"send_token": token}, format="json").status_code == 200
        again = client.post(SEND.format(id=act.id), {"send_token": token}, format="json")
    assert again.status_code == 409 and again.json()["detail"] == outbox.WINDOW_STALE
    letter, _ = outgoing
    assert letter.delay.call_count == len(doc_links.deal_recipients(act_world["deal"]))
    assert _act(act_world).sent_to_client_at is not None


def test_reminder_needs_the_window_too(act_world, contacts, outgoing, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        _generate(act_world, send_token=_window(act_world)["token"])
    letter, _ = outgoing
    letter.delay.reset_mock()
    act = _act(act_world)
    client = api(act_world["accountant"])
    with django_capture_on_commit_callbacks(execute=True):
        refused = client.post(f"/api/v1/crm/acts/{act.id}/remind/", {}, format="json")
    assert refused.status_code == 409 and refused.json()["detail"] == outbox.CONFIRMATION_REQUIRED
    letter.delay.assert_not_called()


def test_returned_act_goes_out_again_only_from_the_window(
    act_world, contacts, outgoing, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        _generate(act_world, send_token=_window(act_world)["token"])
    act = _act(act_world)
    assert act_flow.record_act_return(act.id, act_world["accountant"], "Не та сумма")[1] is None
    client = api(act_world["accountant"])
    reissue = f"/api/v1/crm/acts/{act.id}/reissue/"
    letter, _ = outgoing
    letter.delay.reset_mock()
    with django_capture_on_commit_callbacks(execute=True):
        refused = client.post(reissue, {}, format="json")
    assert refused.status_code == 409 and refused.json()["detail"] == outbox.CONFIRMATION_REQUIRED
    assert _act(act_world).status.code == ActStatusCode.DRAFT
    letter.delay.assert_not_called()
    token = client.get(WINDOW.format(id=act.id)).json()["token"]
    with django_capture_on_commit_callbacks(execute=True):
        assert client.post(reissue, {"send_token": token}, format="json").status_code == 200
    assert letter.delay.called and _act(act_world).status.code == ActStatusCode.ISSUED


def test_a_reissued_act_released_only_is_hidden_again(act_world, outgoing, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        assert _generate(act_world).status_code == 201
    act = _act(act_world)
    Act.objects.filter(pk=act.pk).update(sent_to_client_at="2026-01-01")
    assert act_flow.record_act_return(act.id, act_world["accountant"], "Не та сумма")[1] is None
    with django_capture_on_commit_callbacks(execute=True):
        assert act_sending.reissue_act_from_window(act.id, act_world["accountant"], None)[1] is None
    assert _act(act_world).sent_to_client_at is None


def test_an_act_the_client_accepted_is_visible_without_sending(act_world, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        _generate(act_world)
    act = _act(act_world)
    _, error = act_flow.mark_act_accepted(
        act.id, act_world["accountant"], channel="phone", counterparty_person="Бухгалтер клиента", note="принят"
    )
    assert error is None
    assert projections.client_acts_visible(_act(act_world))


@pytest.mark.django_db(transaction=True)
def test_two_parallel_act_sends_with_one_token_give_one_letter(
    world, settings, request, django_capture_on_commit_callbacks
):
    from core.seeds.accounts import seed_roles
    from core.seeds.catalog import seed_catalog_lookups
    from core.seeds.parties import seed_company_types
    from core.seeds.sales import seed_sales_lookups

    for seed in (seed_sales_lookups, seed_catalog_lookups, seed_company_types, seed_roles):
        seed()
    state = request.getfixturevalue("act_world")
    request.getfixturevalue("contacts")
    with patch("crm.tasks.send_document_link_email"):
        act, error = generate_act(state["invoice"].id, actor=state["accountant"])
    assert error is None
    token = outbox.window("act", Act.objects.get(pk=act.pk))["token"]
    barrier, results, errors = threading.Barrier(2), [], []
    real = outbox.confirmed

    def slow(*args):
        answer = real(*args)
        time.sleep(0.5)  # без замка строки оба прочли бы акт до записи
        return answer

    def worker():
        try:
            barrier.wait(timeout=10)
            results.append(act_sending.send_act(act.pk, state["accountant"], token)[1])
        except Exception as exc:  # noqa: BLE001 — ошибка потока должна дойти до теста
            errors.append(exc)
        finally:
            connection.close()

    with (
        patch.object(outbox, "confirmed", slow),
        patch("crm.tasks.send_document_link_email") as letter,
        patch("integration.services.events.publish_act_event") as bus,
    ):
        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
    assert errors == []
    assert sorted(results, key=str) == [None, outbox.WINDOW_STALE]
    assert letter.delay.call_count == len(doc_links.deal_recipients(state["deal"]))
    assert [call.args[0] for call in bus.call_args_list] == ["act.issued"]


def _telegram_contact(act_world, **fields):
    from integration.models import CrmClientMapping, CrmContactMapping
    from parties.models import Contact

    company = act_world["invoice"].deal.company
    contact = Contact.objects.create(company=company, name="Бот Только", telegram_user_id=424299, **fields)
    CrmClientMapping.objects.get_or_create(company=company, defaults={"crm_client_id": 9001})
    CrmContactMapping.objects.create(contact=contact, crm_contact_id=9002)
    deal = act_world["invoice"].deal
    deal.contact = contact
    deal.save(update_fields=["contact"])
    return contact


@pytest.fixture
def bot_links():
    with patch("integration.services.events.publish_document_link_telegram", return_value=object()) as publish:
        yield publish


def _send_from_window(act_world, django_capture_on_commit_callbacks):
    window = _window(act_world)
    with django_capture_on_commit_callbacks(execute=True):
        response = _generate(act_world, send_token=window["token"])
    assert response.status_code == 201, response.content
    return window


def test_a_contact_without_email_gets_the_link_in_the_bot(
    act_world, outgoing, bot_links, django_capture_on_commit_callbacks
):
    contact = _telegram_contact(act_world)
    window = _send_from_window(act_world, django_capture_on_commit_callbacks)
    [person] = window["recipients"]
    assert person["channels"] == ["telegram"] and not window["attachment_pdf"] and not window["reaches_nobody"]
    outgoing[0].delay.assert_not_called()
    [call] = bot_links.call_args_list
    assert call.args[0] == contact and call.kwargs["kind"] == "link" and "/d/" in call.kwargs["url"]


def test_release_only_sends_nothing_to_the_bot(act_world, outgoing, bot_links, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        act_sending.issue_act_from_window(act_world["invoice"].id, act_world["accountant"], None)
    bot_links.assert_not_called()


def test_a_contact_with_email_gets_one_message_only(
    act_world, contacts, outgoing, bot_links, django_capture_on_commit_callbacks
):
    _send_from_window(act_world, django_capture_on_commit_callbacks)
    bot_links.assert_not_called()


def test_the_person_nothing_reaches_is_named_and_is_not_a_recipient(act_world, outgoing):
    from parties.models import Contact

    deal = act_world["invoice"].deal
    deal.contact = Contact.objects.create(company=deal.company, name="Без Связи")
    deal.save(update_fields=["contact"])
    window = _window(act_world)
    assert window["reaches_nobody"] and window["recipients"] == []
    assert window["unreachable"] == [{"name": "Без Связи", "address": "", "sees_in_portal": False}]
    response = _generate(act_world, send_token=window["token"])
    assert response.status_code == 409 and response.json()["detail"] == outbox.NO_RECIPIENTS


def test_the_invoice_window_counts_channels_per_person_too(
    act_world, outgoing, bot_links, django_capture_on_commit_callbacks
):
    from crm.services import invoice_lifecycle

    contact = _telegram_contact(act_world)
    invoice = act_world["invoice"]
    window = outbox.window("invoice", invoice)
    assert [p["channels"] for p in window["recipients"]] == [["telegram"]] and not window["attachment_pdf"]
    with django_capture_on_commit_callbacks(execute=True):
        _, error = invoice_lifecycle.send_invoice(invoice, act_world["seller_user"], window["token"])
    assert error is None, error
    [call] = bot_links.call_args_list
    assert call.args[0] == contact and call.kwargs["document_kind"] == "invoice"


def test_the_release_window_is_void_after_a_release_and_a_cancellation(
    act_world, contacts, outgoing, django_capture_on_commit_callbacks
):
    from crm.services.billing import cancel_act

    window = _send_from_window(act_world, django_capture_on_commit_callbacks)
    _, error = cancel_act(_act(act_world).pk, act_world["accountant"], "ошибка")
    assert error is None, error
    response = _generate(act_world, send_token=window["token"])
    assert response.status_code == 409 and response.json()["detail"] == outbox.WINDOW_STALE


def test_the_release_window_is_void_after_the_amount_changed(act_world, contacts, outgoing):
    window = _window(act_world)
    invoice = act_world["invoice"]
    invoice.total_incl_vat = 999
    invoice.save()
    response = _generate(act_world, send_token=window["token"])
    assert response.status_code == 409 and response.json()["detail"] == outbox.WINDOW_STALE
    assert not Act.objects.filter(invoice=invoice).exists()


def test_reminder_is_not_the_first_sending_and_the_window_names_the_last_date(
    act_world, contacts, outgoing, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        act, _ = generate_act(act_world["invoice"].id, actor=act_world["accountant"])
    client = api(act_world["accountant"])
    window = client.get(WINDOW.format(id=act.pk)).json()
    assert window["last_sent_on"] is None
    response = client.post(f"/api/v1/crm/acts/{act.pk}/remind/", {"send_token": window["token"]}, format="json")
    assert response.status_code == 400 and response.json()["detail"] == "ACT_NOT_SENT"
    _nothing_left(outgoing)
    with django_capture_on_commit_callbacks(execute=True):
        assert client.post(SEND.format(id=act.pk), {"send_token": window["token"]}, format="json").status_code == 200
    assert client.get(WINDOW.format(id=act.pk)).json()["last_sent_on"]


def test_crm_learns_of_the_act_when_it_is_sent_not_when_it_is_released(
    act_world, contacts, outgoing, django_capture_on_commit_callbacks
):
    from crm.services.projects import client_status, project_row

    with patch("integration.services.events.publish_act_event") as publish:
        act, _ = generate_act(act_world["invoice"].id, actor=act_world["accountant"])
        publish.assert_not_called()
        deal = _act(act_world).deal
        assert client_status(deal) != "awaiting_acceptance"
        assert project_row(deal)["documents"]["act"]["sent_to_client"] is False
        token = outbox.window("act", _act(act_world))["token"]
        _, error = act_sending.send_act(act.pk, act_world["accountant"], token)
        assert error is None, error
        assert [call.args[0] for call in publish.call_args_list] == ["act.issued"]


def test_acts_delivered_by_the_previous_version_are_marked_once(act_world, contacts):
    from portal.services import doc_links

    act, _ = generate_act(act_world["invoice"].id, actor=act_world["accountant"])
    assert act_sending.mark_delivered_acts() == 0  # «только выпустить»: писем не было
    doc_links.mint_document_link("act", act, "someone@client.test", "Someone")
    assert act_sending.mark_delivered_acts() == 1
    assert act_sending.mark_delivered_acts() == 0
    assert _act(act_world).sent_to_client_at is not None


@pytest.mark.django_db(transaction=True)
def test_two_parallel_releases_with_one_window_give_one_act(act_world, contacts, outgoing):
    token = _window(act_world)["token"]
    invoice_id, user = act_world["invoice"].id, act_world["accountant"]
    barrier = threading.Barrier(2)
    real = outbox.confirmed
    errors = []

    def slow_confirmed(*args, **kwargs):
        result = real(*args, **kwargs)
        time.sleep(0.5)  # второй приходит, пока первый ещё не выпустил акт
        return result

    def run():
        try:
            barrier.wait(timeout=10)
            errors.append(act_sending.issue_act_from_window(invoice_id, user, token)[1])
        finally:
            connection.close()

    with patch.object(outbox, "confirmed", slow_confirmed):
        threads = [threading.Thread(target=run) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

    refused = [error for error in errors if error]
    assert len(errors) == 2 and len(refused) == 1 and refused[0].startswith("ACT_ALREADY_EXISTS"), errors
    assert Act.objects.filter(invoice_id=invoice_id).count() == 1


# ─── Ссылку создать не удалось: не отправляется никому ───────────────────────────────────────────


@pytest.fixture
def dead_cache(settings):
    """Настоящий клиент Redis на закрытом порту: секрет ссылки положить некуда."""
    from core import cache as rt_cache
    from core.tests.test_cache_resilience import DEAD

    def kill():
        settings.CACHES = DEAD

    rt_cache._state.update({"down_until": 0.0, "last_log": 0.0, "down": False})
    yield kill
    rt_cache._state.update({"down_until": 0.0, "last_log": 0.0, "down": False})


def _no_events():
    from integration.tests import bus_support

    assert bus_support.published("act.issued") == []
    assert bus_support.published("document_link.telegram_requested") == []


@pytest.mark.parametrize("also_by_email", [False, True])
def test_dead_cache_releases_and_sends_nothing(
    act_world, outgoing, dead_cache, django_capture_on_commit_callbacks, request, also_by_email
):
    from portal.models_doclink import DocumentLink

    if also_by_email:
        request.getfixturevalue("contacts")
    _telegram_contact(act_world)
    window = _window(act_world)
    assert window["recipients"]
    dead_cache()
    with django_capture_on_commit_callbacks(execute=True):
        response = _generate(act_world, send_token=window["token"])
    assert response.status_code == 409, response.content
    assert response.json()["detail"] == "SEND_LINK_FAILED"
    assert not Act.objects.filter(invoice=act_world["invoice"]).exists()
    assert not DocumentLink.objects.exists()
    _nothing_left(outgoing)
    _no_events()


def test_dead_cache_leaves_a_released_act_unsent(
    act_world, contacts, outgoing, dead_cache, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        act, _ = generate_act(act_world["invoice"].id, actor=act_world["accountant"])
    _telegram_contact(act_world)
    client = api(act_world["accountant"])
    token = client.get(WINDOW.format(id=act.pk)).json()["token"]
    dead_cache()
    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(SEND.format(id=act.pk), {"send_token": token}, format="json")
    assert response.status_code == 409 and response.json()["detail"] == "SEND_LINK_FAILED"
    assert _act(act_world).sent_to_client_at is None
    _nothing_left(outgoing)
    _no_events()


@pytest.mark.parametrize("also_by_email", [False, True])
def test_dead_cache_leaves_an_invoice_unsent(
    act_world, outgoing, dead_cache, django_capture_on_commit_callbacks, request, also_by_email
):
    if also_by_email:
        request.getfixturevalue("contacts")
    _telegram_contact(act_world)
    invoice = act_world["invoice"]
    type(invoice).objects.filter(pk=invoice.pk).update(sent_to_client_at=None)  # фикстура выставляет «отправлен»
    invoice.refresh_from_db()
    window = outbox.window("invoice", invoice)
    dead_cache()
    client = api(_with_role(act_world, "invoice-sender@out.test", "finance.invoice"))
    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(
            f"/api/v1/crm/invoices/{invoice.pk}/send/", {"send_token": window["token"]}, format="json"
        )
    assert response.status_code == 409, response.content
    assert response.json()["detail"] == "SEND_LINK_FAILED"
    invoice.refresh_from_db()
    assert invoice.sent_to_client_at is None
    _nothing_left(outgoing)
    _no_events()


def test_a_link_the_bot_did_not_take_cancels_the_whole_sending(
    act_world, contacts, outgoing, django_capture_on_commit_callbacks
):
    _telegram_contact(act_world)
    window = _window(act_world)
    with patch("integration.services.events.publish_document_link_telegram", return_value=None):
        with django_capture_on_commit_callbacks(execute=True):
            response = _generate(act_world, send_token=window["token"])
    assert response.status_code == 409 and response.json()["detail"] == "SEND_LINK_FAILED"
    assert not Act.objects.filter(invoice=act_world["invoice"]).exists()
    _nothing_left(outgoing)


# ─── «Кабинет» — канал только для того, кто может войти ──────────────────────────────────────────


def _invited(act_world, **fields):
    from django.utils import timezone
    from parties.models import Contact

    deal = act_world["invoice"].deal
    contact = Contact.objects.create(company=deal.company, name="Звали Раньше", invited_at=timezone.now(), **fields)
    deal.contact = contact
    deal.save(update_fields=["contact"])
    return contact


def _nobody(act_world, sees_in_portal):
    window = _window(act_world)
    assert window["reaches_nobody"] and window["recipients"] == [], window
    assert window["unreachable"] == [{"name": "Звали Раньше", "address": "", "sees_in_portal": sees_in_portal}]
    response = _generate(act_world, send_token=window["token"])
    assert response.status_code == 409 and response.json()["detail"] == outbox.NO_RECIPIENTS


def test_email_erased_after_the_invitation_is_not_a_recipient(act_world, outgoing):
    contact = _invited(act_world, email="was@client.test")
    contact.email = ""
    contact.save(update_fields=["email"])
    _nobody(act_world, sees_in_portal=False)


def test_telegram_unlinked_by_the_client_is_not_a_recipient(act_world, outgoing):
    contact = _invited(act_world, telegram_user_id=5151)
    contact.telegram_user_id = None
    contact.save(update_fields=["telegram_user_id"])
    _nobody(act_world, sees_in_portal=False)


def test_a_live_session_is_named_as_will_see_it_only_by_signing_in(act_world, outgoing):
    from portal.services.tokens import issue_portal_session

    contact = _invited(act_world)
    issue_portal_session(contact, "magic_link")
    _nobody(act_world, sees_in_portal=True)


# ─── Неотправленного акта для клиента не существует ──────────────────────────────────────────────


def test_cancelling_an_unsent_act_tells_the_client_nothing(
    act_world, contacts, outgoing, django_capture_on_commit_callbacks
):
    from crm.services.billing import cancel_act

    with django_capture_on_commit_callbacks(execute=True):
        act, _ = generate_act(act_world["invoice"].id, actor=act_world["accountant"])
    with patch("crm.services.deal_notifications.notify_act_cancelled") as notify:
        with django_capture_on_commit_callbacks(execute=True):
            _, error = cancel_act(act.pk, act_world["accountant"], "ошибка")
    assert error is None, error
    notify.assert_not_called()


def test_cancelling_a_sent_act_tells_the_client(act_world, contacts, outgoing, django_capture_on_commit_callbacks):
    from crm.services.billing import cancel_act

    _send_from_window(act_world, django_capture_on_commit_callbacks)
    with patch("crm.services.deal_notifications.notify_act_cancelled") as notify:
        with django_capture_on_commit_callbacks(execute=True):
            cancel_act(_act(act_world).pk, act_world["accountant"], "ошибка")
    notify.assert_called_once()


def test_the_buyer_does_not_get_an_unsent_act_from_the_list(
    act_world, contacts, outgoing, django_capture_on_commit_callbacks
):
    buyer = _member(act_world["invoice"].deal.company, "buyer-member@out.test")
    with django_capture_on_commit_callbacks(execute=True):
        act, _ = generate_act(act_world["invoice"].id, actor=act_world["accountant"])

    def listed():
        body = api(buyer).get("/api/v1/crm/acts/").json()
        return [row["id"] for row in (body["results"] if isinstance(body, dict) else body)]

    assert listed() == []
    assert api(buyer).get(f"/api/v1/crm/acts/{act.pk}/").status_code == 404
    token = outbox.window("act", _act(act_world))["token"]
    with django_capture_on_commit_callbacks(execute=True):
        act_sending.send_act(act.pk, act_world["accountant"], token)
    assert listed() == [act.pk]


def test_the_client_cannot_return_an_act_nobody_sent(act_world, contacts, outgoing):
    from crm.services.billing import reject_act

    act, _ = generate_act(act_world["invoice"].id, actor=act_world["accountant"])
    contact = act_world["invoice"].deal.company.contacts.first()
    with patch("integration.services.events.publish_act_event") as publish:
        _, error = reject_act(act.pk, None, "не то", portal_contact=contact)
    assert error == "ACT_NOT_SENT", error
    publish.assert_not_called()


def test_a_return_recorded_by_staff_names_the_release_first(act_world, contacts, outgoing):
    act, _ = generate_act(act_world["invoice"].id, actor=act_world["accountant"])
    with patch("integration.services.events.publish_act_event") as publish:
        _, error = act_flow.record_act_return(act.pk, act_world["accountant"], "позвонили: сумма не та")
    assert error is None, error
    assert [call.args[0] for call in publish.call_args_list] == ["act.issued", "act.returned"]


@pytest.mark.django_db
def test_a_migration_rollback_marks_nothing_and_does_not_fail():
    """`post_migrate` после отката схемы: колонки нет — отметка пропускается молча."""
    from django.apps import apps
    from django.db.models.signals import post_migrate

    with (
        patch("django.db.backends.postgresql.introspection.DatabaseIntrospection.table_names", return_value=[]),
        patch.object(act_sending, "mark_delivered_acts") as mark,
    ):
        post_migrate.send(
            sender=apps.get_app_config("crm"),
            app_config=apps.get_app_config("crm"),
            verbosity=0,
            interactive=False,
            using="default",
            plan=[],
            apps=apps,
        )
    mark.assert_not_called()

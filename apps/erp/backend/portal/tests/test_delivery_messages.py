# flake8: noqa: F811  (fixtures are imported from the portal test modules)
"""OUT-C2: отгрузка и доставка доходят до клиента письмом — по одному разу, через реестр автосообщений; не дойдёт — это
видит исполнитель («Не дошло», путь OUT-D). Всё идёт настоящим `update_fulfillment_status` и тестовым почтовым ящиком."""

import pytest
from django.core import mail
from integration.tests.world import make_shippable
from portal.models import PortalNotice
from portal.services import auto_messages, notices
from portal.tests.test_auto_messages import crm_mapped, outputs, telegram_contact  # noqa: F401  (fixtures)
from portal.tests.test_doc_links_kinds import _env, deal  # noqa: F401  (fixtures)

from accounts.models import CustomUser
from core.tests.rights import grant_all_rights
from crm.models import ActivityLog, Fulfillment, FulfillmentStatus
from crm.services.fulfillment import update_fulfillment_status
from notifications.models import Notification

pytestmark = pytest.mark.django_db

SHIPPED_TITLE = "отгружен"
DELIVERED_TITLE = "доставлен"


@pytest.fixture(autouse=True)
def _letters_leave_at_once(monkeypatch):
    """Очереди в тестах нет: задача письма выполняется сразу после коммита."""
    from portal import tasks

    monkeypatch.setattr(tasks.send_notice_email, "delay", notices.deliver_email)


@pytest.fixture
def manager(db):
    return grant_all_rights(
        CustomUser.objects.create_superuser(username="boss", email="boss@own.example", password=None)
    )


@pytest.fixture
def shipment(deal, manager):
    for code in ("PENDING", "SHIPPED", "IN_TRANSIT", "DELIVERED", "ACCEPTED", "DISPUTED"):
        FulfillmentStatus.objects.get_or_create(code=code, defaults={"name": code})
    deal.manager = manager
    deal.save(update_fields=["manager"])
    make_shippable(deal)  # товар уходит только по подписанному договору и выставленному счёту (SHIP-NEXT-1)
    return Fulfillment.objects.create(deal=deal, status=FulfillmentStatus.objects.get(code="PENDING"))


@pytest.fixture
def email_only(client_contact):
    client_contact.telegram_user_id = None
    client_contact.save(update_fields=["telegram_user_id"])
    return client_contact


def _move(fulfillment, actor, code, capture):
    with capture(execute=True):
        _obj, error = update_fulfillment_status(fulfillment.deal_id, actor, code)
    assert error is None


def _subjects(word):
    return [m for m in mail.outbox if word in m.subject]


def _unreached():
    return Notification.objects.filter(event_code="delivery.email_failed")


def test_shipment_and_delivery_are_each_told_once(shipment, manager, email_only, django_capture_on_commit_callbacks):
    for code in ("SHIPPED", "IN_TRANSIT", "DELIVERED", "DELIVERED"):
        _move(shipment, manager, code, django_capture_on_commit_callbacks)

    assert [m.to for m in _subjects(SHIPPED_TITLE)] == [[email_only.email]]
    assert [m.to for m in _subjects(DELIVERED_TITLE)] == [[email_only.email]]
    assert len(mail.outbox) == 2
    assert not _unreached().exists()
    journal = ActivityLog.objects.filter(event_code=auto_messages.JOURNAL_EVENT)
    assert journal.count() == 2, "исполнитель видит оба письма в журнале проекта"


def test_a_repeated_event_sends_no_second_letter(shipment, manager, email_only, django_capture_on_commit_callbacks):
    from integration.services import events

    _move(shipment, manager, "SHIPPED", django_capture_on_commit_callbacks)
    shipment.refresh_from_db()
    shipment.save()  # новая отметка времени: ключ письма от неё не зависит
    with django_capture_on_commit_callbacks(execute=True):
        events.publish_delivery_event("delivery.status_changed", shipment)

    assert len(mail.outbox) == 1


def test_mark_in_transit_first_is_the_shipment_message(
    shipment, manager, email_only, django_capture_on_commit_callbacks
):
    _move(shipment, manager, "IN_TRANSIT", django_capture_on_commit_callbacks)

    assert len(_subjects(SHIPPED_TITLE)) == 1


def test_the_bot_writes_once_about_the_shipment_and_the_delivery(
    shipment, manager, telegram_contact, crm_mapped, outputs, monkeypatch, django_capture_on_commit_callbacks
):
    from integration.services import events

    muted = []
    original = events.publish_event

    def spy(event_type, *args, **kwargs):
        if event_type == "delivery.status_changed":
            muted.append(bool(kwargs.get("extra_muted_telegram_user_ids")))
        return original(event_type, *args, **kwargs)

    monkeypatch.setattr(events, "publish_event", spy)
    for code in ("SHIPPED", "IN_TRANSIT", "DELIVERED"):
        _move(shipment, manager, code, django_capture_on_commit_callbacks)

    assert muted == [False, True, False]
    assert not mail.outbox, "контакту с мессенджером пишет бот — второй канал не нужен"
    assert not _unreached().exists()


@pytest.mark.parametrize("closed", ["no_address", "no_cabinet"])
def test_nobody_reachable_is_told_to_the_executor_once_per_stage(
    shipment, manager, email_only, client_company, closed, django_capture_on_commit_callbacks
):
    if closed == "no_address":
        type(email_only).objects.filter(pk=email_only.pk).update(email="")
    else:
        type(client_company).objects.filter(pk=client_company.pk).update(is_active=False)

    for code in ("SHIPPED", "IN_TRANSIT", "DELIVERED"):
        _move(shipment, manager, code, django_capture_on_commit_callbacks)

    rows = _unreached().order_by("pk")
    assert [(row.user, row.event_params["stage"]) for row in rows] == [(manager, "shipped"), (manager, "delivered")]
    assert not mail.outbox
    _assert_advice_is_doable(rows)


def _assert_advice_is_doable(rows):
    """Повторить сообщение о поставке нечем — «отправьте снова» не советуем."""
    for row in rows:
        assert row.message.endswith("Сообщите клиенту сами или добавьте почту контакту.")
        assert "снова" not in row.message


def test_a_contact_who_turned_letters_off_is_not_reported_as_unreached(
    shipment, manager, email_only, django_capture_on_commit_callbacks
):
    email_only.notification_settings = {"deliveries": {"email": False}}
    email_only.save(update_fields=["notification_settings"])

    _move(shipment, manager, "SHIPPED", django_capture_on_commit_callbacks)

    assert not mail.outbox and not _unreached().exists()


def test_a_letter_that_never_leaves_is_reported_to_the_executor(
    shipment, manager, email_only, monkeypatch, django_capture_on_commit_callbacks
):
    from notifications import emails
    from notifications.models import EmailLog

    monkeypatch.setattr(
        emails, "send_templated_email", lambda *a, **k: EmailLog(status=EmailLog.STATUS_FAILED, error="boom")
    )
    _move(shipment, manager, "SHIPPED", django_capture_on_commit_callbacks)  # первая попытка — сразу
    row = PortalNotice.objects.get(kind="delivery_status_changed", contact=email_only)
    for _ in range(notices.MAX_EMAIL_ATTEMPTS - 1):  # паузы повтора пропускаем
        PortalNotice.objects.filter(pk=row.pk).update(email_due_at=row.created_at)
        notices.deliver_email(row.pk)

    failed = _unreached().get()
    assert failed.user == manager and failed.event_params["to"] == email_only.email
    _assert_advice_is_doable([failed])


def test_client_acceptance_is_not_echoed_to_the_client(
    shipment, manager, email_only, django_capture_on_commit_callbacks
):
    _move(shipment, manager, "DELIVERED", django_capture_on_commit_callbacks)
    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        _obj, error = update_fulfillment_status(shipment.deal_id, None, "ACCEPTED", client_contact=email_only)

    assert error is None and not mail.outbox


@pytest.mark.parametrize(
    ("describe", "code", "word"),
    [
        (auto_messages.describe_ship_from_stock, "SHIPPED", SHIPPED_TITLE),
        (auto_messages.describe_mark_in_transit, "IN_TRANSIT", SHIPPED_TITLE),
        (auto_messages.describe_mark_delivery, "DELIVERED", DELIVERED_TITLE),
    ],
)
def test_the_warning_names_the_letter_that_is_then_sent(
    shipment, manager, email_only, describe, code, word, django_capture_on_commit_callbacks
):
    described = describe(shipment.deal)
    _move(shipment, manager, code, django_capture_on_commit_callbacks)

    assert word in described["title"] and [m.subject for m in mail.outbox] == [described["title"]]
    assert [r["address"] for r in described["recipients"] if "email" in r["channels"]] == [email_only.email]


def _promised(described):
    return [r for r in described["recipients"] if {"email", "telegram", "telegram_if_connected"} & set(r["channels"])]


def test_in_transit_after_shipped_promises_no_letter(shipment, manager, email_only, django_capture_on_commit_callbacks):
    _move(shipment, manager, "SHIPPED", django_capture_on_commit_callbacks)
    before = PortalNotice.objects.count()
    described = auto_messages.describe_mark_in_transit(shipment.deal)

    assert not _promised(described) and not described["reaches_nobody"]  # только Кабинет — это не отказ
    assert PortalNotice.objects.count() == before  # описание ничего не пишет


@pytest.mark.parametrize("closed", ["no_address", "no_cabinet"])
def test_the_warning_says_beforehand_that_nothing_will_reach_the_client(
    shipment, manager, email_only, client_company, closed
):
    if closed == "no_address":
        type(email_only).objects.filter(pk=email_only.pk).update(email="")
    else:
        type(client_company).objects.filter(pk=client_company.pk).update(is_active=False)

    for describe in (
        auto_messages.describe_ship_from_stock,
        auto_messages.describe_mark_in_transit,
        auto_messages.describe_mark_delivery,
    ):
        described = describe(shipment.deal)
        assert described["reaches_nobody"] and not described["recipients"]
    shipment.refresh_from_db()
    assert shipment.shipment_announced_at is None and shipment.delivery_announced_at is None


@pytest.mark.parametrize(
    ("first", "back", "describe"),
    [
        ("SHIPPED", "PENDING", auto_messages.describe_ship_from_stock),
        ("DELIVERED", "IN_TRANSIT", auto_messages.describe_mark_delivery),
    ],
)
def test_a_rolled_back_and_repeated_mark_tells_nothing_twice(
    shipment, manager, email_only, first, back, describe, django_capture_on_commit_callbacks
):
    _move(shipment, manager, first, django_capture_on_commit_callbacks)
    _move(shipment, manager, back, django_capture_on_commit_callbacks)
    assert not _promised(describe(shipment.deal)), "предупреждение не обещает того, что не уйдёт"
    _move(shipment, manager, first, django_capture_on_commit_callbacks)

    assert len(mail.outbox) == 1


@pytest.mark.parametrize(
    ("first", "back", "expected"),
    [
        ("SHIPPED", "PENDING", [False, True, True]),
        ("DELIVERED", "IN_TRANSIT", [False, True, True]),
    ],
)
def test_the_bot_stays_silent_about_a_repeated_stage(
    shipment,
    manager,
    telegram_contact,
    crm_mapped,
    outputs,
    monkeypatch,
    first,
    back,
    expected,
    django_capture_on_commit_callbacks,
):
    from integration.services import events

    muted = []
    original = events.publish_event

    def spy(event_type, *args, **kwargs):
        if event_type == "delivery.status_changed":
            muted.append(bool(kwargs.get("extra_muted_telegram_user_ids")))
        return original(event_type, *args, **kwargs)

    monkeypatch.setattr(events, "publish_event", spy)
    for code in (first, back, first):
        _move(shipment, manager, code, django_capture_on_commit_callbacks)

    assert muted == expected


@pytest.mark.parametrize(("language", "word"), [("en", "has been shipped"), ("uz", "jönatildi")])
def test_the_letter_speaks_the_contacts_language(
    shipment, manager, email_only, language, word, django_capture_on_commit_callbacks
):
    email_only.language = language
    email_only.save(update_fields=["language"])
    _move(shipment, manager, "SHIPPED", django_capture_on_commit_callbacks)

    from django.utils import translation

    with translation.override(language):
        if translation.gettext("Заказ по проекту %(deal)s отгружен").startswith("Заказ"):
            pytest.skip("каталоги переводов не скомпилированы в этой среде (msgfmt — шаг сборки образа)")
    assert word in mail.outbox[0].subject


def test_a_chat_that_only_the_crm_knows_counts_as_a_channel(
    shipment, manager, email_only, crm_mapped, django_capture_on_commit_callbacks
):
    """Компания сопоставлена клиенту CRM, в ERP у контакта ни почты, ни мессенджера: событие уходит, бот CRM напишет в
    чаты клиента — окно называет этот канал, а «Не дошло» не заводится."""
    type(email_only).objects.filter(pk=email_only.pk).update(email="")

    described = auto_messages.describe_mark_delivery(shipment.deal)
    assert not described["reaches_nobody"]
    assert ["telegram_if_connected" in row["channels"] for row in described["recipients"]] == [True]

    _move(shipment, manager, "DELIVERED", django_capture_on_commit_callbacks)
    assert not _unreached().exists()


def test_a_bot_the_contact_turned_off_is_not_a_channel(
    shipment, manager, email_only, crm_mapped, django_capture_on_commit_callbacks
):
    email_only.notification_settings = {"deliveries": {"telegram": False}}
    email_only.email = ""
    email_only.save(update_fields=["email", "notification_settings"])

    assert auto_messages.describe_mark_delivery(shipment.deal)["reaches_nobody"]
    _move(shipment, manager, "DELIVERED", django_capture_on_commit_callbacks)
    assert _unreached().count() == 1


@pytest.mark.parametrize(
    ("code", "shipment_unmarked", "delivery_unmarked"),
    [
        ("PENDING", True, True),
        ("SHIPPED", False, True),
        ("IN_TRANSIT", False, True),
        ("DELIVERED", False, False),
        ("ACCEPTED", False, False),
        ("DISPUTED", False, False),
    ],
)
def test_the_migration_marks_what_was_told_before_the_release(shipment, code, shipment_unmarked, delivery_unmarked):
    from importlib import import_module

    from django.apps import apps

    migration = import_module("sales.migrations.0039_fulfillment_announced")
    Fulfillment.objects.filter(pk=shipment.pk).update(status=FulfillmentStatus.objects.get(code=code))

    migration.mark_past_stages(apps, None)

    shipment.refresh_from_db()
    assert (shipment.shipment_announced_at is None, shipment.delivery_announced_at is None) == (
        shipment_unmarked,
        delivery_unmarked,
    )

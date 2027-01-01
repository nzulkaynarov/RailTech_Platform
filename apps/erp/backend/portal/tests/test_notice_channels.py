# flake8: noqa: F811  (fixtures are imported from the portal test modules)
"""CAB-NOTICE-TRUE-1: Кабинет предлагает и обещает только те каналы, которыми сервер на самом деле доставляет.

Перечень каналов — `notices.delivered_channels`, его отдаёт `GET /notifications/settings`; здесь он сверяется с тем, кто
отправляет: маршрутизатор писем, события бота CRM (`BOT_EVENT_GROUPS`) и виды «всеми каналами»."""

from decimal import Decimal

import pytest
from django.core import mail
from django.utils import timezone
from integration.services import events
from parties.models import Contact
from portal.models import NoticeChannel, PortalNotice
from portal.services import auto_messages, notices, roles
from portal.tests.test_auto_messages import DIRECT_SENDS
from portal.tests.test_doc_links_kinds import _env, contract, deal, invoice, quote  # noqa: F401  (fixtures)
from portal.tests.test_portal_notifications import crm_mapped, locmem  # noqa: F401  (fixtures)

pytestmark = pytest.mark.django_db

SETTINGS_URL = "/api/portal/v1/notifications/settings"

#: Что приходит клиенту и партнёру — выписано по отправителям, а не выведено из кода, который проверяется.
CLIENT = {
    "documents": ["in_app", "email", "telegram"],
    "money": ["in_app", "email", "telegram"],
    "deliveries": ["in_app", "email", "telegram"],
    "messages": ["in_app", "email"],
    "partner_products": [],
    "security": ["in_app", "email", "telegram"],
}
PARTNER = {
    "documents": [],
    "money": [],
    "deliveries": [],
    "messages": ["in_app", "email"],
    "partner_products": ["in_app", "email"],
    "security": ["in_app", "email", "telegram"],
}


@pytest.mark.parametrize(
    ("modules", "expected"),
    [(roles.modules_for(["client"]), CLIENT), (roles.modules_for(["partner"], ["my_products"]), PARTNER)],
    ids=["client", "partner"],
)
def test_channels_are_the_ones_with_a_sender(modules, expected):
    assert {group: notices.delivered_channels(group, modules) for group in notices.GROUPS} == expected


def test_every_kind_has_a_row_and_telegram_has_a_real_sender():
    everything = roles.modules_for(["client", "partner"], ["my_products"])
    for kind in notices.KINDS.values():
        assert kind.module in everything and "in_app" in notices.delivered_channels(kind.group, everything), kind.code
    bot_groups = set(events.BOT_EVENT_GROUPS.values())
    for kind in notices.KINDS.values():
        if kind.bot_sends:  # «бот шлёт сам» — только при событии той же группы, которое бот действительно получает
            event = auto_messages.REGISTRY[kind.code].bot_event
            assert events.BOT_EVENT_GROUPS.get(event) == kind.group, kind.code
    offered = {g for g in notices.GROUPS if "telegram" in notices.delivered_channels(g, everything)}
    assert offered == bot_groups | {kind.group for kind in notices.KINDS.values() if kind.all_channels}


def test_settings_answer_carries_the_channels(portal_client):
    response = portal_client.get(SETTINGS_URL)
    assert response.status_code == 200
    groups = response.json()["groups"]
    assert {group: row["channels"] for group, row in groups.items()} == CLIENT
    modules = roles.modules_for(["client"])
    assert {g: row["switchable"] for g, row in groups.items()} == {
        g: notices.switchable_channels(g, modules) for g in notices.GROUPS
    }


# ── Оплата подтверждена: колокольчик и письмо ─────────────────────────────────────────────────────────────────────────


@pytest.fixture
def buyer(client_company):
    """Контакт без Telegram, приглашённый в кабинет."""
    return Contact.objects.create(
        company=client_company, name="Nodira", email="nodira@client.example", invited_at=timezone.now()
    )


def _pay(invoice, django_capture_on_commit_callbacks):
    invoice.amount_paid = invoice.total_incl_vat = Decimal("1000000")
    invoice.save(update_fields=["amount_paid", "total_incl_vat"])
    with django_capture_on_commit_callbacks(execute=True):
        events.publish_invoice_event("invoice.paid", invoice)


@pytest.fixture
def sent_now(monkeypatch):
    from portal import tasks

    monkeypatch.setattr(tasks.send_notice_email, "delay", notices.deliver_email)


def test_paid_invoice_reaches_a_client_without_telegram(
    locmem, sent_now, crm_mapped, invoice, buyer, django_capture_on_commit_callbacks
):
    _pay(invoice, django_capture_on_commit_callbacks)
    row = PortalNotice.objects.get(contact=buyer, kind="invoice_paid")
    assert (row.group, row.channel) == ("money", NoticeChannel.EMAIL)
    letters = [message for message in mail.outbox if message.to == [buyer.email]]
    assert len(letters) == 1 and invoice.number in letters[0].subject
    assert "Счёт оплачен полностью." in letters[0].body
    _pay(invoice, django_capture_on_commit_callbacks)  # повтор события — ни строки, ни письма
    assert PortalNotice.objects.filter(contact=buyer, kind="invoice_paid").count() == 1
    assert len([message for message in mail.outbox if message.to == [buyer.email]]) == 1


def test_paid_invoice_respects_the_money_boxes(
    locmem, sent_now, crm_mapped, invoice, buyer, client_contact, django_capture_on_commit_callbacks
):
    buyer.notification_settings = {"money": {"email": False}}
    buyer.save(update_fields=["notification_settings"])
    _pay(invoice, django_capture_on_commit_callbacks)
    assert PortalNotice.objects.get(contact=buyer, kind="invoice_paid").channel == NoticeChannel.CABINET
    assert not [message for message in mail.outbox if message.to == [buyer.email]]
    # контакту с Telegram пишет бот CRM — ERP второго письма не шлёт
    assert PortalNotice.objects.get(contact=client_contact, kind="invoice_paid").channel == NoticeChannel.TELEGRAM


# ── Что можно выключить: только то, что настройка правит ──────────────────────────────────────────────────────────────


def test_only_what_the_settings_rule_is_switchable():
    client, partner = roles.modules_for(["client"]), roles.modules_for(["partner"], ["my_products"])
    assert {g: notices.switchable_channels(g, client) for g in notices.GROUPS} == {
        "documents": ["email", "telegram"],
        "money": ["email", "telegram"],
        "deliveries": ["email", "telegram"],
        "messages": ["email"],
        "partner_products": [],
        "security": [],
    }
    assert notices.switchable_channels("partner_products", partner) == ["email"]


def test_a_letter_past_the_settings_is_delivered_but_not_a_switch(monkeypatch):
    monkeypatch.setattr(notices, "KINDS", {})  # остаются только письма мимо настроек
    modules = roles.modules_for(["client"])
    assert notices.delivered_channels("money", modules) == ["email"]
    assert notices.switchable_channels("money", modules) == []


#: Прямые письма, у которых нет группы настроек: по запросу самого получателя, вход и принятие КП.
OUTSIDE_THE_MATRIX = {
    "portal_invitation",
    "quote_accepted_contact",
    "request.quote_acceptance_code",
    "request.document_link_code",
    "request.magic_link",
}


def test_every_sender_past_the_settings_is_named():
    """Новая прямая отправка контрагенту (`DIRECT_SENDS`) мимо маршрутизатора уведомлений — строка в `DIRECT_LETTERS`."""
    direct = {row for row in DIRECT_SENDS.values() if row != "notice-kinds" and not row.startswith("internal:")}
    listed = {code for code, _group, _module in notices.DIRECT_LETTERS}
    # напоминание и акт/договор шлёт та же функция, что и счёт; решение по карточке — одна функция на оба вида
    same_call = {"letter.invoice_reminder", "letter.act", "letter.contract", "partner_card_published"}
    through_a_notice = {"letter.partner_document"}  # письмо собирает уведомление: настройка действует
    assert direct - OUTSIDE_THE_MATRIX - through_a_notice == listed - same_call
    assert listed <= set(auto_messages.REGISTRY) and not listed & OUTSIDE_THE_MATRIX
    for code in ("letter.invoice", "letter.invoice_reminder", "letter.act", "letter.contract", "letter.quote"):
        assert auto_messages.CHANNEL_EMAIL in auto_messages.REGISTRY[code].channels


@pytest.mark.parametrize(
    "body",
    [
        {"messages": {"telegram": True}},  # отправителя нет
        {"messages": {"sms": True}},  # канала нет вовсе
        {"money": {"email": False, "sms": True}},
        {"partner_products": {"email": False}},  # у клиента нет таких событий
    ],
)
def test_a_channel_nothing_delivers_is_refused_and_not_stored(portal_client, client_contact, body):
    response = portal_client.patch(SETTINGS_URL, {"groups": body}, format="json")
    assert response.status_code == 422, response.content
    client_contact.refresh_from_db()
    assert not client_contact.notification_settings


@pytest.mark.parametrize(("off", "sent"), [("money", False), ("documents", True)], ids=["money-off", "documents-off"])
def test_the_invoice_link_in_telegram_obeys_money(crm_mapped, invoice, client_contact, off, sent):
    from integration.models import CrmContactMapping
    from portal.services import doc_links

    CrmContactMapping.objects.get_or_create(contact=client_contact, defaults={"crm_contact_id": 9001})
    client_contact.notification_settings = {off: {"telegram": False}}
    client_contact.save(update_fields=["notification_settings"])
    link, raw = doc_links.mint_contact_link("invoice", invoice, client_contact)
    assert doc_links.send_link_telegram(link, raw) is sent
    assert doc_links.letter_goes_to_messenger(invoice.deal, client_contact.email, "invoice") is sent

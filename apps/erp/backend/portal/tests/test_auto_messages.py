# flake8: noqa: F811  (fixtures are imported from the portal test modules)
"""OUT-A2: реестр автосообщений контрагенту, «Клиент получит: …» до нажатия, журнал отправленного.

«Клиент получит» не имеет своих правил: тест каждого действия сверяет описание с тем, что действие потом отправляет на
самом деле (получатели, каналы, заголовок письма)."""

from types import SimpleNamespace

import pytest
from django.core import mail
from integration.models import CrmClientMapping
from portal.models import NoticeChannel, PortalNotice
from portal.services import auto_messages, notice_sources, notices
from portal.tests.test_doc_links_kinds import _env, act, contract, deal, invoice, quote  # noqa: F401  (fixtures)
from portal.tests.test_portal_notifications import locmem  # noqa: F401  (fixtures)

from crm.models import ActivityLog, Fulfillment, FulfillmentStatus

pytestmark = pytest.mark.django_db

EMAIL_CHANNELS = (NoticeChannel.EMAIL, NoticeChannel.EMAIL_DELAYED)


@pytest.fixture
def crm_mapped(client_company):
    return CrmClientMapping.objects.create(crm_client_id=7001, company=client_company)


def _people(described, channel):
    return {row["address"] or row["name"] for row in described["recipients"] if channel in row["channels"]}


def _notice_people(kind, channels):
    return {n.contact.email for n in PortalNotice.objects.filter(kind=kind) if n.channel in channels}


# ── Реестр ────────────────────────────────────────────────────────────────────────────────────────────────────────────


#: Каждая прямая отправка контрагенту (`send_templated_email`, ссылка документа в мессенджер) указывает вид из реестра.
#: Новая отправка без строки здесь — красный тест: сначала строка в реестре (`auto_messages.REGISTRY`), потом код.
#: Ключ — (файл, вызов, шаблон-литерал или `<имя аргумента>`); значение — код вида реестра, `notice-kinds` (все виды
#: `notices.KINDS`) или `internal: …` — письмо сотруднику, а не контрагенту.
DIRECT_SENDS = {
    ("accounts/services/auth.py", "send_transactional_email.delay", "reset_password"): "internal: сотруднику",
    ("accounts/services/members.py", "send_templated_email", "account_created_by_operator"): "internal: сотруднику",
    ("accounts/services/members.py", "send_templated_email", "invite_member"): "internal: сотруднику",
    ("accounts/wizard.py", "send_templated_email", "setup_password"): "internal: сотруднику",
    ("crm/services/deal_emails.py", "send_transactional_email.delay", "<template>"): "internal: коллегам по сделке",
    ("crm/services/document_letters.py", "send_link_telegram", "<link>"): "letter.invoice",
    ("crm/services/document_letters.py", "send_templated_email", "document_link_sent"): "letter.invoice",
    ("crm/services/public_page.py", "send_templated_email", "quote_acceptance_code"): "request.quote_acceptance_code",
    ("crm/services/public_page.py", "send_templated_email", "quote_accepted_contact"): "quote_accepted_contact",
    ("crm/tasks.py", "send_link_telegram", "<*minted>"): "letter.quote",
    ("crm/tasks.py", "send_templated_email", "generated_document"): "letter.generated_document",
    ("crm/tasks.py", "send_templated_email", "quote_sent"): "letter.quote",
    (
        "notifications/services_email_templates.py",
        "send_templated_email",
        "<key>",
    ): "internal: пробная отправка шаблона",
    ("notifications/signals.py", "send_transactional_email.delay", "new_rfq_seller"): "internal: продавцам",
    ("notifications/tasks.py", "send_templated_email", "<template_name>"): "internal: обёртка; вызовы — выше",
    ("portal/services/doc_links.py", "publish_document_link_telegram", "<contact>"): "request.document_link_code",
    ("portal/services/doc_links.py", "send_templated_email", "document_link_code"): "request.document_link_code",
    ("portal/services/invitation.py", "send_templated_email", "portal_invitation"): "portal_invitation",
    ("portal/services/magic_link.py", "send_templated_email", "portal_magic_link"): "request.magic_link",
    ("portal/services/notices.py", "send_templated_email", "portal_notice"): "notice-kinds",
    ("portal/services/partner_decision_mail.py", "send_templated_email", "<template>"): "partner_card_returned",
    ("portal/services/partner_letters.py", "send_templated_email", "partner_document_sent"): "letter.partner_document",
    ("supply/services/orders.py", "send_templated_email", "supplier_order"): "letter.supplier_order",
    ("supply/services/price_requests.py", "send_templated_email", "price_request"): "letter.price_request",
}


def _direct_sends() -> "collections.Counter[tuple[str, str, str]]":
    import collections
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[2]
    pattern = re.compile(
        r"(?<!def )\b(send_templated_email|send_transactional_email\.delay|send_link_telegram|"
        r'publish_document_link_telegram)\(\s*(?:"([a-z_]+)"|(\*?[A-Za-z_][\w.]*))'
    )
    found: collections.Counter = collections.Counter()
    for path in root.rglob("*.py"):
        rel = path.relative_to(root).as_posix()
        if "/tests/" in rel or "migrations" in rel or path.name.startswith(("test_", "conftest")):
            continue
        if rel == "notifications/emails.py":
            continue
        for match in pattern.finditer(path.read_text(encoding="utf-8")):
            found[(rel, match.group(1), match.group(2) or f"<{match.group(3)}>")] += 1
    return found


def test_every_direct_send_to_a_counterparty_points_at_a_registry_row():
    found = _direct_sends()
    assert set(found) - set(DIRECT_SENDS) == set(), "новая отправка: сначала строка в реестре и запись в DIRECT_SENDS"
    twice = {
        ("portal/services/doc_links.py", "publish_document_link_telegram", "<contact>"): 2,
        # вместе с письмом и отдельно — получателю без почты (OUT-C)
        ("crm/services/document_letters.py", "send_link_telegram", "<link>"): 2,
    }
    assert {k: n for k, n in found.items() if n != twice.get(k, 1)} == {}, "лишняя такая же отправка в файле"
    assert set(DIRECT_SENDS) - set(found) == set(), "запись DIRECT_SENDS без отправки в коде — уберите"
    for (_file, call, template), target in DIRECT_SENDS.items():
        if target.startswith("internal:") or target == "notice-kinds":
            continue
        row = auto_messages.REGISTRY[target]
        if not template.startswith("<"):
            assert template in row.templates, f"{template}: шаблон не записан у вида {target}"
        if call in ("send_link_telegram", "publish_document_link_telegram"):
            assert auto_messages.CHANNEL_TELEGRAM in row.channels, f"{target}: мессенджер не назван среди каналов"


def test_every_bot_event_the_client_gets_is_a_registry_row():
    """События шины, по которым бот CRM пишет клиенту, названы в реестре (`bot_event`) — иначе сообщение невидимо."""
    from integration.services import events

    in_registry = {m.bot_event for m in auto_messages.REGISTRY.values() if m.bot_event}
    assert set(events.BOT_EVENT_GROUPS) == in_registry


def test_partner_decision_mail_is_described_as_it_is():
    """Карточка партнёра: только письмо контактам с правом действовать, колокольчика нет (`partner_decision_mail`)."""
    for code in ("partner_card_returned", "partner_card_published"):
        row = auto_messages.REGISTRY[code]
        assert row.channels == (auto_messages.CHANNEL_EMAIL,) and row.templates == (code,)


def test_every_notice_kind_is_in_the_registry():
    assert set(notices.KINDS) <= set(auto_messages.REGISTRY)
    for code, row in auto_messages.REGISTRY.items():
        assert code in notices.KINDS or code.startswith(("letter.", "bot.", "request.")) or row.templates, code


def test_registry_has_no_internal_decisions():
    """Передача, взятие коллегой, визы, возврат боту контрагенту не сообщаются: в реестре таких видов нет."""
    internal = ("hand", "take", "taken", "visa", "vote", "return_to_bot", "assign", "manager_joined", "returned_to_bot")
    assert not [code for code in auto_messages.REGISTRY if any(word in code for word in internal)]
    for code in auto_messages.ACTION_MESSAGES.values():
        assert code in auto_messages.REGISTRY


def test_every_registry_row_is_complete():
    for message in auto_messages.REGISTRY.values():
        assert message.trigger and message.recipient and message.channels and message.template


def test_timer_messages_are_a_setting_and_off_by_default():
    from parties.models import CompanySettings

    timers = auto_messages.timer_messages()
    assert {m.code for m in timers} >= {"payment_overdue", "letter.invoice_reminder", "contract_renewed"}
    for message in timers:
        if message.setting:
            assert not message.default_on
            assert CompanySettings._meta.get_field(message.setting).default is False


# ── «Клиент получит» совпадает с отправленным ─────────────────────────────────────────────────────────────────────────
#
# Сверяем с настоящими выходами: письма из `mail.outbox`, публикация ссылки документа в мессенджер
# (`events.publish_document_link_telegram`), события шины для бота CRM (`events.publish_event`) и строки кабинета.


@pytest.fixture
def telegram_contact(client_contact, client_company):
    """Контакт с мессенджером, который бот CRM знает: привязка и сопоставления с CRM есть."""
    from integration.models import CrmContactMapping

    CrmContactMapping.objects.create(crm_contact_id=9001, contact=client_contact)
    return client_contact


@pytest.fixture
def outputs(monkeypatch):
    """Всё, что уходит наружу помимо писем: ссылки в мессенджер (адреса контактов) и типы событий шины для бота."""
    from integration.services import events

    seen = SimpleNamespace(link_telegram=[], bus=[])
    publish_event, publish_link = events.publish_event, events.publish_document_link_telegram

    def spy_event(event_type, *args, **kwargs):
        event = publish_event(event_type, *args, **kwargs)
        if event is not None:
            seen.bus.append(event_type)
        return event

    def spy_link(contact, **kwargs):
        event = publish_link(contact, **kwargs)
        if event is not None:
            seen.link_telegram.append(contact.email)
        return event

    monkeypatch.setattr(events, "publish_event", spy_event)
    monkeypatch.setattr(events, "publish_document_link_telegram", spy_link)
    return seen


def _shown(described, *channels):
    return {row["address"] for row in described["recipients"] if set(channels) & set(row["channels"])}


def _send_documents(kind, doc, recipients):
    from crm.services.document_letters import deliver_document_letter

    for email, name in recipients:
        assert deliver_document_letter(kind, doc.pk, email, name)["status"] == "sent"


@pytest.mark.parametrize("mapped", [True, False])
def test_issue_invoice_descriptor_matches_what_is_sent(
    locmem, invoice, telegram_contact, outputs, client_company, mapped, django_capture_on_commit_callbacks
):
    from integration.services import events
    from portal.services.doc_links import deal_recipients

    if mapped:
        CrmClientMapping.objects.create(crm_client_id=7001, company=client_company)
    recipients = deal_recipients(invoice.deal)
    described = auto_messages.describe_issue_invoice(invoice)
    assert described["code"] == "invoice_issued" and described["attachment_pdf"] and not described["reaches_nobody"]

    with django_capture_on_commit_callbacks(execute=True):
        events.publish_invoice_event("invoice.issued", invoice)
    _send_documents("invoice", invoice, recipients)

    sent_to = {m.to[0] for m in mail.outbox if m.subject == described["title"]}
    assert _shown(described, "email") == sent_to == {email for email, _ in recipients}
    assert _shown(described, "telegram") == set(outputs.link_telegram) if mapped else not outputs.link_telegram
    bot = "invoice.issued" in outputs.bus
    assert bot is mapped
    assert bool(_shown(described, "telegram", "telegram_if_connected")) is (mapped and bot)


def test_the_messenger_line_follows_the_contacts_own_switch(locmem, invoice, telegram_contact, outputs, client_company):
    """Контакт отключил Telegram-уведомления о документах: ссылка в мессенджер не уходит, и строка её не обещает."""
    from portal.services.doc_links import deal_recipients

    CrmClientMapping.objects.create(crm_client_id=7001, company=client_company)
    telegram_contact.notification_settings = {"documents": {"telegram": False}, "money": {"telegram": False}}
    telegram_contact.save()
    described = auto_messages.describe_issue_invoice(invoice)
    _send_documents("invoice", invoice, deal_recipients(invoice.deal))
    assert not outputs.link_telegram
    assert not _shown(described, "telegram", "telegram_if_connected")
    assert _shown(described, "email") == {telegram_contact.email}


@pytest.mark.parametrize("mapped", [True, False])
def test_issue_act_descriptor_matches_what_is_sent(
    locmem, act, telegram_contact, outputs, client_company, mapped, django_capture_on_commit_callbacks
):
    from integration.services import events
    from portal.services.doc_links import deal_recipients

    if mapped:
        CrmClientMapping.objects.create(crm_client_id=7001, company=client_company)
    recipients = deal_recipients(act.deal)
    described = auto_messages.describe_issue_act(act)
    with django_capture_on_commit_callbacks(execute=True):
        events.publish_act_event("act.issued", act)
        notice_sources.act_issued(act, bot_reaches=False)
    _send_documents("act", act, recipients)
    assert _shown(described, "email") == {m.to[0] for m in mail.outbox if m.subject == described["title"]}
    assert (_shown(described, "telegram") == set(outputs.link_telegram)) if mapped else not outputs.link_telegram
    assert ("act.issued" in outputs.bus) is mapped
    assert bool(_shown(described, "telegram", "telegram_if_connected")) is mapped
    assert _shown(described, "cabinet") == {n.contact.email for n in PortalNotice.objects.filter(kind="act_issued")}


def test_issue_act_before_the_act_exists_still_describes_the_letter(deal, client_contact):
    described = auto_messages.describe_issue_act(auto_messages.draft_act(deal))
    assert client_contact.email in _people(described, "email")
    assert "№" not in described["title"], "номера ещё нет — «№» без номера не пишем"


@pytest.mark.parametrize(
    ("describe", "event", "kind"),
    [
        (auto_messages.describe_mark_in_transit, "delivery.status_changed", "delivery_status_changed"),
        (auto_messages.describe_change_delivery_term, "delivery.eta_changed", "delivery_eta_changed"),
    ],
)
@pytest.mark.parametrize("mapped", [True, False])
def test_delivery_descriptors_match_what_is_sent(
    deal, telegram_contact, outputs, client_company, describe, event, kind, mapped, django_capture_on_commit_callbacks
):
    """Отгрузка и изменение срока — письмом и колокольчиком, бот CRM пишет сам по событию шины: строка называет мессенджер
    ровно тогда, когда событие действительно публикуется (компания сопоставлена клиенту CRM)."""
    import datetime

    from integration.services import events

    if mapped:
        CrmClientMapping.objects.create(crm_client_id=7001, company=client_company)
    status, _ = FulfillmentStatus.objects.get_or_create(code="IN_TRANSIT", defaults={"name": "IN_TRANSIT"})
    fulfillment = Fulfillment.objects.create(
        deal=deal, status=status, expected_delivery_date=datetime.date(2026, 12, 30)
    )
    described = describe(deal)
    with django_capture_on_commit_callbacks(execute=True):
        events.publish_delivery_event(
            event, fulfillment, previous_eta=datetime.date(2026, 12, 20) if "eta" in event else None
        )
    assert (event in outputs.bus) is mapped
    assert bool(_shown(described, "telegram", "telegram_if_connected")) is mapped
    actual = {n.contact.email for n in PortalNotice.objects.filter(kind=kind)}
    assert actual and actual == {row["address"] for row in described["recipients"]} == _shown(described, "cabinet")
    assert described["title"].endswith("отгружен") or described["title"].startswith("Изменился")
    emailed = {n.contact.email for n in PortalNotice.objects.filter(kind=kind) if n.channel in EMAIL_CHANNELS}
    assert _shown(described, "email") == emailed


def test_send_contract_descriptor_matches_the_letter(locmem, contract, telegram_contact, outputs, client_company):
    from portal.services.doc_links import deal_recipients

    CrmClientMapping.objects.create(crm_client_id=7001, company=client_company)
    described = auto_messages.describe_send_contract(contract)
    _send_documents("contract", contract, deal_recipients(contract.deal))
    assert _shown(described, "email") == {m.to[0] for m in mail.outbox if m.subject == described["title"]}
    assert _shown(described, "telegram") == set(outputs.link_telegram) == {telegram_contact.email}


def test_sign_contract_descriptor_is_empty_when_nothing_will_be_sent(contract):
    contract.status = type(contract.status).objects.get_or_create(code="SIGNED", defaults={"name": "x"})[0]
    contract.save()
    assert auto_messages.describe_sign_contract(contract) is None


def test_decline_renewal_descriptor_matches_what_is_sent(deal, contract, client_contact):
    described = auto_messages.describe_contract_notice("contract_renewal_declined", contract)
    notice_sources.contract_renewal_declined(contract)
    notices_sent = PortalNotice.objects.filter(kind="contract_renewal_declined")
    assert _shown(described, "cabinet") == {n.contact.email for n in notices_sent}
    assert _shown(described, "cabinet")
    shown = {(row["address"], c) for row in described["recipients"] for c in row["channels"] if c != "cabinet"}
    actual = {
        (n.contact.email, "telegram" if n.channel == NoticeChannel.TELEGRAM else "email")
        for n in notices_sent
        if n.channel != NoticeChannel.CABINET
    }
    assert shown == actual


def test_renew_by_agreement_descriptor_matches_the_notice(deal, contract, client_contact):
    """«Продлить по соглашению» шлёт то же уведомление, что ночное продление: описание есть и совпадает."""
    import datetime

    from crm.services import contract_term

    contract.valid_until = datetime.date.today() - datetime.timedelta(days=1)
    contract.status = type(contract.status).objects.get_or_create(code="SIGNED", defaults={"name": "x"})[0]
    contract.save()
    described = auto_messages.describe_renew_by_agreement(contract)
    assert described is not None and described["code"] == "contract_renewed" and not described["reaches_nobody"]
    term = contract_term.agreement_term(contract, contract_term._rules_of(contract), datetime.date.today())
    notice_sources.contract_renewed([contract], contract.deal.company, until=str(term.valid_until))
    assert _shown(described, "cabinet") == {
        n.contact.email for n in PortalNotice.objects.filter(kind="contract_renewed")
    }
    assert described["title"].startswith("Договор продлён")


def test_renewal_is_both_a_timer_and_a_button_in_the_registry():
    row = auto_messages.REGISTRY["contract_renewed"]
    assert {auto_messages.TRIGGER_TIMER, auto_messages.TRIGGER_ACTION} <= set(row.triggers)
    assert auto_messages.ACTION_MESSAGES["renew_by_agreement"] == "contract_renewed"
    for action, code in auto_messages.ACTION_MESSAGES.items():
        assert auto_messages.TRIGGER_ACTION in auto_messages.REGISTRY[code].triggers, action


# ── Журнал отправленного ──────────────────────────────────────────────────────────────────────────────────────────────


def test_an_automatic_letter_is_visible_to_the_deal_executor_in_the_project_journal(locmem, invoice, client_contact):
    from crm.services import projects
    from crm.services.document_letters import deliver_document_letter

    deliver_document_letter("invoice", invoice.pk, client_contact.email, client_contact.name)
    row = ActivityLog.objects.get(event_code=auto_messages.JOURNAL_EVENT, deal=invoice.deal)
    assert client_contact.email in row.action and "Счёт" in row.action
    assert any(entry["code"] == auto_messages.JOURNAL_EVENT for entry in projects._journal(invoice.deal))


def test_a_notice_email_is_visible_in_the_project_journal(locmem, contract, no_tg_contact_for_deal):
    from portal.tests.test_portal_notifications import _due_now

    notice_sources.contract_renewal_declined(contract)
    notice = PortalNotice.objects.filter(kind="contract_renewal_declined", channel__in=EMAIL_CHANNELS).first()
    assert notice is not None and notice.contact == no_tg_contact_for_deal, "письмом уходит именно это уведомление"
    _due_now(notice)
    assert not ActivityLog.objects.filter(event_code=auto_messages.JOURNAL_EVENT, deal=contract.deal).exists()
    assert notices.deliver_email(notice.pk) == "sent"
    assert ActivityLog.objects.filter(event_code=auto_messages.JOURNAL_EVENT, deal=contract.deal).exists()


@pytest.fixture
def no_tg_contact_for_deal(client_company, deal):
    from django.utils import timezone
    from parties.models import Contact

    contact = Contact.objects.create(
        company=client_company, name="Nodira", email="nodira@client.example", can_act=True, invited_at=timezone.now()
    )
    deal.contact = contact
    deal.save(update_fields=["contact"])
    return contact


def test_the_payment_reminder_to_the_client_is_off_until_the_company_turns_it_on(invoice, seller_company):
    """Сообщения по таймеру — настройка компании, по умолчанию выключена; новой миграции для этого нет."""
    from crm.tasks import reminders_enabled

    assert reminders_enabled(invoice) is False
    settings_row = seller_company.settings
    settings_row.remind_overdue_invoices = True
    settings_row.save()
    assert reminders_enabled(invoice) is True


def test_the_payment_reminder_task_sends_nothing_while_the_setting_is_off(
    invoice, client_contact, monkeypatch, django_capture_on_commit_callbacks
):
    import datetime

    from crm import tasks
    from crm.services import deal_emails

    invoice.due_date = datetime.date.today() - datetime.timedelta(days=3)
    invoice.save()
    sent = []
    monkeypatch.setattr(deal_emails, "email_payment_reminder", lambda inv: sent.append(inv.pk))
    with django_capture_on_commit_callbacks(execute=True):
        result = tasks.send_payment_reminders()
    assert result == {"reminded": 0} and not sent
    assert not PortalNotice.objects.filter(kind="payment_overdue").exists()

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

from crm.models import ActivityLog

pytestmark = pytest.mark.django_db

EMAIL_CHANNELS = (NoticeChannel.EMAIL, NoticeChannel.EMAIL_DELAYED)


@pytest.fixture
def crm_mapped(client_company):
    return CrmClientMapping.objects.create(crm_client_id=7001, company=client_company)


def _people(described, channel):
    return {row["address"] or row["name"] for row in described["recipients"] if channel in row["channels"]}


def _notice_people(kind, channels):
    return {n.contact.email for n in PortalNotice.objects.filter(kind=kind) if n.channel in channels}


def _letters(monkeypatch, run, capture):
    from crm import tasks

    sent = []
    monkeypatch.setattr(tasks.send_document_link_email, "delay", lambda *args: sent.append(args))
    with capture(execute=True):
        run()
    return {item[2] for item in sent}


# ── Реестр ────────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_every_notice_kind_is_in_the_registry():
    assert set(notices.KINDS) <= set(auto_messages.REGISTRY)
    for code in auto_messages.REGISTRY:
        assert code in notices.KINDS or code.startswith("letter.")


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


def test_issue_invoice_descriptor_matches_what_is_sent(
    locmem, invoice, client_contact, crm_mapped, monkeypatch, django_capture_on_commit_callbacks
):
    from portal.services.doc_links import deal_recipients

    from crm.services.deal_emails import email_invoice_issued

    described = auto_messages.describe_issue_invoice(invoice)
    assert described["code"] == "invoice_issued" and described["attachment_pdf"] and not described["reaches_nobody"]

    def run():
        notice_sources.invoice_issued(invoice)
        email_invoice_issued(invoice)

    letters = _letters(monkeypatch, run, django_capture_on_commit_callbacks)
    assert _people(described, "email") == letters | _notice_people("invoice_issued", EMAIL_CHANNELS)
    assert _people(described, "telegram") == _notice_people("invoice_issued", (NoticeChannel.TELEGRAM,))
    assert letters == {email for email, _ in deal_recipients(invoice.deal)}

    from crm.services.document_letters import deliver_document_letter

    deliver_document_letter("invoice", invoice.pk, client_contact.email, client_contact.name)
    assert mail.outbox[-1].subject == described["title"]


def test_issue_act_descriptor_matches_what_is_sent(
    locmem, act, client_contact, crm_mapped, monkeypatch, django_capture_on_commit_callbacks
):
    from crm.services.deal_emails import email_act_awaiting_acceptance

    described = auto_messages.describe_issue_act(act)

    def run():
        notice_sources.act_issued(act)
        email_act_awaiting_acceptance(act)

    letters = _letters(monkeypatch, run, django_capture_on_commit_callbacks)
    assert _people(described, "email") == letters | _notice_people("act_issued", EMAIL_CHANNELS)
    assert _people(described, "telegram") == _notice_people("act_issued", (NoticeChannel.TELEGRAM,))
    from crm.services.document_letters import deliver_document_letter

    deliver_document_letter("act", act.pk, client_contact.email, client_contact.name)
    assert mail.outbox[-1].subject == described["title"]


def test_issue_act_before_the_act_exists_still_describes_the_letter(deal, client_contact):
    described = auto_messages.describe_issue_act(auto_messages.draft_act(deal))
    assert client_contact.email in _people(described, "email")


@pytest.mark.parametrize(
    ("describe", "source", "kind"),
    [
        (auto_messages.describe_mark_delivery, "status", "delivery_status_changed"),
        (auto_messages.describe_change_delivery_term, "eta", "delivery_eta_changed"),
    ],
)
def test_delivery_descriptors_match_what_is_sent(deal, client_contact, crm_mapped, describe, source, kind):
    import datetime

    fulfillment = SimpleNamespace(
        pk=1,
        deal=deal,
        status=SimpleNamespace(code="IN_TRANSIT"),
        status_id=1,
        expected_delivery_date=datetime.date(2026, 12, 30),
        updated_at=None,
    )
    described = describe(deal)
    if source == "status":
        notice_sources.delivery_status_changed(fulfillment, "in_transit")
    else:
        notice_sources.delivery_eta_changed(fulfillment, datetime.date(2026, 12, 20))
    actual = {
        (n.contact.email, "telegram" if n.channel == NoticeChannel.TELEGRAM else "email")
        for n in PortalNotice.objects.filter(kind=kind)
        if n.channel in (NoticeChannel.TELEGRAM, *EMAIL_CHANNELS)
    }
    shown = {(row["address"], c) for row in described["recipients"] for c in row["channels"] if c != "cabinet"}
    assert shown == actual
    assert described["title"].startswith("Изменился")


def test_send_contract_descriptor_matches_the_letter(
    locmem, contract, client_contact, monkeypatch, django_capture_on_commit_callbacks
):
    from crm.services.document_letters import deliver_document_letter, email_document

    described = auto_messages.describe_send_contract(contract)
    letters = _letters(monkeypatch, lambda: email_document("contract", contract), django_capture_on_commit_callbacks)
    assert _people(described, "email") == letters
    deliver_document_letter("contract", contract.pk, client_contact.email, client_contact.name)
    assert mail.outbox[-1].subject == described["title"]


def test_sign_contract_descriptor_is_empty_when_nothing_will_be_sent(contract):
    contract.status = type(contract.status).objects.get_or_create(code="SIGNED", defaults={"name": "x"})[0]
    contract.save()
    assert auto_messages.describe_sign_contract(contract) is None


def test_decline_renewal_descriptor_matches_what_is_sent(deal, contract, client_contact):
    described = auto_messages.describe_contract_notice("contract_renewal_declined", contract)
    notice_sources.contract_renewal_declined(contract)
    shown = {(row["address"], c) for row in described["recipients"] for c in row["channels"] if c != "cabinet"}
    actual = {
        (n.contact.email, "telegram" if n.channel == NoticeChannel.TELEGRAM else "email")
        for n in PortalNotice.objects.filter(kind="contract_renewal_declined")
        if n.channel != NoticeChannel.CABINET
    }
    assert shown == actual


# ── Журнал отправленного ──────────────────────────────────────────────────────────────────────────────────────────────


def test_an_automatic_letter_is_visible_to_the_deal_executor_in_the_project_journal(locmem, invoice, client_contact):
    from crm.services import projects
    from crm.services.document_letters import deliver_document_letter

    deliver_document_letter("invoice", invoice.pk, client_contact.email, client_contact.name)
    row = ActivityLog.objects.get(event_code=auto_messages.JOURNAL_EVENT, deal=invoice.deal)
    assert client_contact.email in row.action and "Счёт" in row.action
    assert any(entry["code"] == auto_messages.JOURNAL_EVENT for entry in projects._journal(invoice.deal))


def test_a_notice_email_is_visible_in_the_project_journal(locmem, act, no_tg_contact_for_deal):
    from portal.tests.test_portal_notifications import _due_now

    rows = notice_sources.act_issued(act, bot_reaches=False) or []
    notice = PortalNotice.objects.filter(kind="act_issued", contact=no_tg_contact_for_deal).first()
    assert notice is not None
    _due_now(notice)
    if notice.channel in EMAIL_CHANNELS:
        assert notices.deliver_email(notice.pk) == "sent"
        assert ActivityLog.objects.filter(event_code=auto_messages.JOURNAL_EVENT, deal=act.deal).exists()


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

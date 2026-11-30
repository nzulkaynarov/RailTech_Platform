"""УВ-2: отказ почты по договору, счёту, акту и приглашению возвращается отправителю строкой в колокольчик."""

from __future__ import annotations

import pytest

from accounts.models import CustomUser
from core.models import EmailLog
from notifications import mail_bus
from notifications.models import Notification


def failed(log: EmailLog, kind: str, ref_id: str) -> dict:
    return {
        "requester": "erp",
        "request_key": f"erp:email_log:{log.pk}",
        "purpose": "erp_mail",
        "ref": {"kind": kind, "id": ref_id},
        "reason": "mailbox_unavailable",
        "detail": "550 no such user",
        "attempts": 1,
    }


def queued_log(template: str, to: str) -> EmailLog:
    return EmailLog.objects.create(
        template=template, channel="transactional", subject="s", to_emails=[to], status=EmailLog.STATUS_QUEUED
    )


@pytest.fixture
def author(contract_world):
    user = CustomUser.objects.create_user(email="sender@notify.test", username="sender@notify.test", password="x")
    contract = contract_world["contracts"]["sent"]
    contract.quote.prepared_by = user
    contract.quote.save(update_fields=["prepared_by"])
    return user


@pytest.mark.parametrize("kind", ["contract", "invoice", "act"])
def test_failed_document_mail_tells_the_sender_once(contract_world, author, kind):
    contract = contract_world["contracts"]["sent"]
    deal = contract.deal
    if kind == "contract":
        doc = contract
    else:
        doc = {"invoice": contract_world["invoices"], "act": contract_world["acts"]}[kind]
        doc = next(iter(doc.values()))
        deal = doc.deal
        deal.manager = author
        deal.save(update_fields=["manager"])
    log = queued_log("document_link_sent", "client@example.org")

    mail_bus.apply_mail_result(mail_bus.MAIL_FAILED, failed(log, kind, str(doc.pk)))
    mail_bus.apply_mail_result(mail_bus.MAIL_FAILED, failed(log, kind, str(doc.pk)))  # повтор итога

    rows = Notification.objects.filter(event_code=f"{kind}.email_failed")
    assert [(n.user_id, n.deal_id) for n in rows] == [(author.pk, deal.pk)]
    note = rows.get()
    assert "client@example.org" in note.message
    assert note.link.startswith("/eds/projects/")
    assert note.event_params["number"] == (doc.number or f"#{doc.pk}")


def test_delivered_mail_and_unknown_kind_make_no_notification(contract_world, author):
    contract = contract_world["contracts"]["sent"]
    log = queued_log("document_link_sent", "client@example.org")
    mail_bus.apply_mail_result(mail_bus.MAIL_SENT, failed(log, "contract", str(contract.pk)))
    other = queued_log("document_link_sent", "client@example.org")
    mail_bus.apply_mail_result(mail_bus.MAIL_FAILED, failed(other, "newsletter", "1"))
    assert not Notification.objects.filter(event_code__endswith=".email_failed").exists()


def test_failed_invitation_goes_to_the_one_who_invited(contract_world, author, client_contact):
    log = queued_log("portal_invitation", "invitee@example.org")

    mail_bus.apply_mail_result(mail_bus.MAIL_FAILED, failed(log, "invitation", f"{client_contact.pk}:{author.pk}"))

    (note,) = Notification.objects.filter(event_code="invitation.email_failed")
    assert note.user_id == author.pk
    assert client_contact.name in note.title
    assert note.link == ""  # экрана контакта по адресу в Платформе нет


def test_sent_invitation_does_not_close_the_failure_of_a_namesake_contact(contract_world, author, client_contact):
    from parties.models import Contact

    log = queued_log("portal_invitation", "invitee@example.org")
    mail_bus.apply_mail_result(mail_bus.MAIL_FAILED, failed(log, "invitation", f"{client_contact.pk}:{author.pk}"))
    namesake = Contact.objects.create(
        company=client_contact.company, name=client_contact.name, email="other@example.org"
    )
    ok = queued_log("portal_invitation", "other@example.org")
    mail_bus.apply_mail_result(mail_bus.MAIL_SENT, failed(ok, "invitation", f"{namesake.pk}:{author.pk}"))

    (note,) = Notification.objects.filter(event_code="invitation.email_failed")
    assert note.is_read is False


def test_failed_mail_without_a_known_sender_stays_in_the_mail_log_only(contract_world):
    contract = contract_world["contracts"]["sent"]
    contract.quote.prepared_by = None
    contract.quote.save(update_fields=["prepared_by"])
    contract.deal.manager = None
    contract.deal.assigned_to = None
    contract.deal.save(update_fields=["manager", "assigned_to"])
    log = queued_log("document_link_sent", "client@example.org")

    mail_bus.apply_mail_result(mail_bus.MAIL_FAILED, failed(log, "contract", str(contract.pk)))

    log.refresh_from_db()
    assert log.status == EmailLog.STATUS_FAILED
    assert not Notification.objects.filter(event_code="contract.email_failed").exists()


def test_bounce_after_sent_marks_the_mail_failed_and_tells_the_sender_once(contract_world, author):
    """Почта приняла письмо (`sent`), потом пришёл отчёт о недоставке: письмо «не доставлено», отправитель узнаёт."""
    contract = contract_world["contracts"]["sent"]
    log = queued_log("document_link_sent", "client@example.org")
    ok = failed(log, "contract", str(contract.pk))
    ok.pop("reason"), ok.pop("detail")
    mail_bus.apply_mail_result(mail_bus.MAIL_SENT, ok)
    log.refresh_from_db()
    assert log.status == EmailLog.STATUS_SENT
    assert not Notification.objects.filter(event_code="contract.email_failed").exists()

    bounce = {**failed(log, "contract", str(contract.pk)), "reason": "mailbox_not_found"}
    bounce.pop("detail")
    mail_bus.apply_mail_result(mail_bus.MAIL_FAILED, bounce)
    mail_bus.apply_mail_result(mail_bus.MAIL_FAILED, bounce)  # отчёт прочитан повторно

    log.refresh_from_db()
    assert log.status == EmailLog.STATUS_FAILED
    assert log.error == "mailbox_not_found"
    (note,) = Notification.objects.filter(event_code="contract.email_failed")
    assert note.user_id == author.pk
    assert "такого ящика нет" in note.message
    assert "Проверьте адрес" in note.message


def test_supplier_order_title_says_letter_with_order():
    from notifications.mail_failure import TITLES

    assert TITLES["supplier_order"] == "Письмо с заказом {name} не доставлено"


def _act_failure(contract_world, author):
    act = next(iter(contract_world["acts"].values()))
    act.deal.manager = author
    act.deal.save(update_fields=["manager"])
    log = queued_log("document_link_sent", "client@example.org")
    mail_bus.apply_mail_result(mail_bus.MAIL_FAILED, failed(log, "act", str(act.pk)))
    return act, Notification.objects.get(event_code="act.email_failed")


def test_failure_stays_open_while_the_cause_is_there(contract_world, author):
    from notifications import mail_failure

    _, note = _act_failure(contract_world, author)
    assert mail_failure.reconcile(author) == 0
    note.refresh_from_db()
    assert note.is_read is False


def test_failure_goes_when_the_act_is_signed(contract_world, author):
    from finance.models import ActStatus

    from notifications import mail_failure

    act, note = _act_failure(contract_world, author)
    act.status = ActStatus.objects.get(code="SIGNED")
    act.save(update_fields=["status"])

    assert mail_failure.reconcile(author) == 1
    note.refresh_from_db()
    assert note.is_read is True


def test_failure_goes_when_the_mail_is_resent_successfully(contract_world, author):
    act, note = _act_failure(contract_world, author)
    log = queued_log("document_link_sent", "client@example.org")
    mail_bus.apply_mail_result(mail_bus.MAIL_SENT, {**failed(log, "act", str(act.pk))})

    note.refresh_from_db()
    assert note.is_read is True


@pytest.mark.parametrize(
    ("reason", "says", "silent"),
    [
        ("smtp_not_configured", "Сообщите администратору", "Проверьте адрес"),
        ("secrets_key_missing", "Сообщите администратору", "Проверьте адрес"),
        ("domain_not_found", "Проверьте адрес", "Сообщите администратору"),
        ("mailbox_full", "позже", "Проверьте адрес"),
        ("mailbox_unavailable", "журнале писем", "Проверьте адрес"),
    ],
)
def test_advice_follows_the_reason(contract_world, author, reason, says, silent):
    """Совет «проверьте адрес» — только когда виноват адрес; не настроена почта — совет про настройки."""
    contract = contract_world["contracts"]["sent"]
    log = queued_log("document_link_sent", "client@example.org")
    mail_bus.apply_mail_result(mail_bus.MAIL_FAILED, {**failed(log, "contract", str(contract.pk)), "reason": reason})
    note = Notification.objects.get(event_code="contract.email_failed")
    assert says in note.message
    assert silent not in note.message


@pytest.mark.parametrize("reason", ["smtp_not_configured", "secrets_key_missing", "auth_failed"])
def test_settings_advice_only_for_who_can_open_settings(contract_world, author, reason):
    """«Подключите почту в Настройках» — администратору; остальным — «Сообщите администратору», экран им закрыт."""
    contract = contract_world["contracts"]["sent"]
    for admin, says, silent in ((False, "Сообщите администратору", "Настройках"), (True, "Настройках", "Сообщите")):
        Notification.objects.all().delete()
        author.is_superuser = admin
        author.save(update_fields=["is_superuser"])
        log = queued_log("document_link_sent", "client@example.org")
        mail_bus.apply_mail_result(
            mail_bus.MAIL_FAILED, {**failed(log, "contract", str(contract.pk)), "reason": reason}
        )
        note = Notification.objects.get(event_code="contract.email_failed")
        assert says in note.message
        assert silent not in note.message

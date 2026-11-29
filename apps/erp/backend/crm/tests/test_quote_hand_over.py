"""КЛИЕНТ-ЗА-1: «Передано клиенту вне системы» — КП уходит клиенту без почты, Telegram и кабинета.

Менеджер сам отдал КП (лично, на бумаге, в мессенджере): КП «Отправлено» с заморозкой, номером и публичной ссылкой, письмо
и сообщение бота не создаются, в журнале «Передано клиенту: …». Все гейты отправки на месте (цена ниже себестоимости, нет
курса), право — как у «Отправить клиенту». После этого работает «Клиент принял / отклонил».
"""

from __future__ import annotations

import datetime

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from integration.tests import bus_support

from accounts.constants import Permission
from crm.models import ActivityLog, Quote
from crm.tests import test_eds_quote_approval as eds_world
from crm.tests.projects_world import PDF

pytestmark = pytest.mark.django_db

world = eds_world.world  # та же сцена: продавец, менеджер, клиент без контактов
_api, _approve_with, _staff = eds_world._api, eds_world._approve_with, eds_world._staff

URL = "/api/v1/crm/quotes/{id}/hand-over/"


def _manager(world):
    manager = _staff(
        world,
        "manager@railtech.test",
        5,
        [Permission.DEAL_MANAGE.value, Permission.QUOTE_SEND.value],
    )
    world["deal"].manager = manager
    world["deal"].save(update_fields=["manager"])
    return manager


def _ready(world, channels=()):
    """Одобренное КП «Готово к отправке» клиента без единого контакта (ни e-mail, ни Telegram, ни кабинета)."""
    world["deal"].client = None  # зарегистрированного покупателя с e-mail нет — писать некуда
    world["deal"].save(update_fields=["client"])
    quote, _ = _approve_with(world, list(channels))
    assert quote.status.code == "READY_TO_SEND"
    return quote


def _body(**over):
    data = {
        "how": "in_person",
        "to_name": "Бахтиёр Каримов",
        "occurred_on": timezone.localdate().isoformat(),
    }
    data.update(over)
    return data


def _post(user, quote, data):
    return _api(user).post(URL.format(id=quote.pk), data, format="multipart")


def test_handed_over_without_any_contact_channel_sends_the_quote_and_creates_no_message(world, monkeypatch):
    from core.models import EmailLog
    from crm import tasks

    calls = []
    monkeypatch.setattr(tasks.send_quote_email, "delay", lambda *a, **k: calls.append(a))
    quote = _ready(world)
    manager = _manager(world)

    response = _post(
        manager,
        quote,
        _body(note="отдал на встрече", file=SimpleUploadedFile("scan.pdf", PDF)),
    )

    assert response.status_code == 200, response.content
    quote.refresh_from_db()
    assert quote.status.code == "SENT" and quote.frozen_at is not None
    assert quote.number and quote.public_access_token
    assert world["deal"].__class__.objects.get(pk=world["deal"].pk).stage.code == "QUOTE_SENT"
    # ни письма, ни сообщения бота
    assert calls == [] and not EmailLog.objects.exists()
    assert bus_support.only("quote.sent")["data"]["payload"]["channels"] == []
    record = quote.send_report["handed_over"]
    assert record["how"] == "in_person" and record["to_name"] == "Бахтиёр Каримов" and record["file_attachment_id"]
    assert quote.send_report["sent_via"] == []
    entry = ActivityLog.objects.get(entity_id=quote.pk, event_code="quote.handed_over")
    today = timezone.localdate().strftime("%d.%m.%Y")
    assert entry.action == f"Передано клиенту: лично, Бахтиёр Каримов, {today}" and entry.user_id == manager.pk


def test_client_decision_on_behalf_works_after_the_handover(world):
    quote = _ready(world)
    manager = _manager(world)
    assert _post(manager, quote, _body(how="paper")).status_code == 200

    decision = _api(manager).post(
        f"/api/v1/crm/quotes/{quote.pk}/record-client-decision/",
        {
            "decision": "accept",
            "channel": "paper",
            "counterparty_person": "Бахтиёр Каримов",
            "occurred_on": timezone.localdate().isoformat(),
            "comment": "Подписал на бумаге",
            "file": SimpleUploadedFile("signed.pdf", PDF),
        },
        format="multipart",
    )

    assert decision.status_code == 200, decision.content
    quote.refresh_from_db()
    assert quote.status.code == "APPROVED" and quote.client_decision_meta["channel"] == "paper"
    # цепочка доходит до договора: генерация best-effort и проглатывает ошибки, поэтому проверяем явно
    from crm.models import Contract

    assert Contract.objects.filter(quote=quote).exists()
    world["deal"].refresh_from_db()
    assert world["deal"].stage.code == "CONTRACT_SIGNED"


def test_handover_to_a_contact_with_email_sends_no_letter_only_the_cabinet_bell(world, monkeypatch):
    from portal.models import PortalNotice

    from core.models import EmailLog
    from crm import tasks

    calls = []
    monkeypatch.setattr(tasks.send_quote_email, "delay", lambda *a, **k: calls.append(a))
    quote = _ready(world)
    eds_world._contact(world, email="client@example.test")
    manager = _manager(world)

    assert _post(manager, quote, _body()).status_code == 200

    notices = PortalNotice.objects.filter(kind="quote_sent", company=world["client"])
    assert notices.exists()  # колокольчик кабинета остаётся
    assert not notices.filter(channel__in=["email", "email_delayed", "telegram"]).exists()
    assert not notices.exclude(email_state="").exists()
    assert calls == [] and not EmailLog.objects.exists()


def test_all_send_gates_stay(world, monkeypatch):
    from crm.services.quotes import lifecycle

    quote = _ready(world)
    manager = _manager(world)
    for gate, economics in (
        (
            "QUOTE_BELOW_COST",
            {"fx_missing": False, "below_cost": True, "below_floor": False},
        ),
        (
            "FX_RATE_MISSING",
            {"fx_missing": True, "below_cost": False, "below_floor": False},
        ),
    ):
        monkeypatch.setattr(lifecycle, "compute_quote_economics", lambda q, e=economics: e)
        response = _post(manager, quote, _body(file=SimpleUploadedFile("a.pdf", PDF)))
        assert response.status_code == 400 and response.json()["detail"] == gate, response.content
        quote.refresh_from_db()
        assert quote.status.code == "READY_TO_SEND" and not quote.send_report.get("handed_over")
    from sourcing.models import Attachment

    assert not Attachment.objects.filter(quote=quote).exists(), "отказ ничего не оставляет"


def test_rights_are_the_same_as_for_sending(world):
    quote = _ready(world)
    manager = _manager(world)
    author_without_send = _staff(world, "builder@railtech.test", 9, [Permission.QUOTE_BUILD.value])
    other = _staff(
        world,
        "other@railtech.test",
        6,
        [Permission.DEAL_MANAGE.value, Permission.QUOTE_SEND.value],
    )

    assert _post(author_without_send, quote, _body()).status_code == 403
    assert _post(other, quote, _body()).status_code == 403
    quote.refresh_from_db()
    assert quote.status.code == "READY_TO_SEND"
    assert _post(manager, quote, _body()).status_code == 200


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"how": "phone"}, "HOW_INVALID"),
        ({"to_name": "  "}, "RECIPIENT_NAME_REQUIRED"),
        ({"occurred_on": "TOMORROW"}, "OCCURRED_ON_IN_FUTURE"),
        ({"occurred_on": "вчера"}, "OCCURRED_ON_INVALID"),
        ({"file": SimpleUploadedFile("x.exe", b"MZ")}, "FILE_INVALID"),
    ],
)
def test_bad_fields_are_refused_before_anything_is_written(world, over, code):
    quote = _ready(world)
    if (
        over.get("occurred_on") == "TOMORROW"
    ):  # дата считается в теле теста, не при сборе (core/tests/test_no_import_time_clock)
        over = {"occurred_on": (timezone.localdate() + datetime.timedelta(days=1)).isoformat()}
    response = _post(_manager(world), quote, _body(**over))
    assert response.status_code == 400 and response.json()["detail"] == code, response.content
    quote.refresh_from_db()
    assert quote.status.code == "READY_TO_SEND"


def test_date_defaults_to_today_and_file_is_optional(world):
    quote = _ready(world)
    response = _post(_manager(world), quote, {"how": "messenger", "to_name": "Каримов"})
    assert response.status_code == 200, response.content
    quote.refresh_from_db()
    record = quote.send_report["handed_over"]
    assert record["occurred_on"] == timezone.localdate().isoformat() and record["file_attachment_id"] is None


def test_a_sent_quote_cannot_be_handed_over_again(world):
    quote = _ready(world)
    manager = _manager(world)
    assert _post(manager, quote, _body()).status_code == 200
    again = _post(manager, quote, _body())
    assert again.status_code == 400 and again.json()["detail"] == "INVALID_STATUS"
    assert Quote.objects.get(pk=quote.pk).send_report["handed_over"]["how"] == "in_person"


def test_director_choice_that_cannot_deliver_leaves_the_quote_ready_with_the_way_out(
    world,
):
    """Директор выбрал почту и Telegram, а у клиента нет ни того, ни другого: КП «Готово к отправке», причина в итоге, менеджеру
    — уведомление, в котором назван выход «Передано клиенту»; действие после этого работает."""
    from notifications.models import Notification

    quote = _ready(world, ["email", "telegram"])

    assert quote.send_report["sent_via"] == []
    assert {s["channel"] for s in quote.send_report["skipped"]} == {"email", "telegram"}
    note = Notification.objects.get(user=world["calc"], event_code="quote.auto_send_failed")
    assert "Передано клиенту" in note.message
    assert _post(_manager(world), quote, _body()).status_code == 200
    quote.refresh_from_db()
    assert quote.status.code == "SENT" and quote.send_report["skipped"] == []

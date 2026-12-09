"""CLIENT-TRUTH F4: письмо «КП принято» обещает кабинет только тому, у кого он есть."""

from types import SimpleNamespace

import pytest
from django.core import mail
from django.utils import timezone
from parties.models import Company, Contact

from notifications.emails import send_templated_email

pytestmark = pytest.mark.django_db

PROMISE = "появится в кабинете"
NEUTRAL = "пришлём договор ссылкой на вашу почту"
CONTEXT = {"quote_number": "Q-1", "contract_number": "ДГ-1", "seller_name": "ООО «Продавец»"}


@pytest.fixture(autouse=True)
def _locmem(settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"


def _letter(**extra):
    send_templated_email("quote_accepted_contact", {**CONTEXT, **extra}, to=["c@example.uz"], language="ru")
    message = mail.outbox[-1]
    return message.body, message.alternatives[0][0]


def test_letter_without_a_cabinet_says_the_manager_will_send_the_contract():
    for text in _letter(in_cabinet=False):
        assert NEUTRAL in text and PROMISE not in text
        assert "подключите бот" not in text and "Уведомления в Telegram" not in text


def test_letter_with_a_cabinet_keeps_the_promise():
    for text in _letter(in_cabinet=True):
        assert PROMISE in text and NEUTRAL not in text


@pytest.fixture
def sent_context(monkeypatch):
    """Контекст, с которым `_send_accepted_next_step_email` просит отправить письмо."""
    captured: dict = {}

    class _NoContracts:
        objects = SimpleNamespace(
            filter=lambda **_: SimpleNamespace(order_by=lambda *_a: SimpleNamespace(first=lambda: None))
        )

    monkeypatch.setattr("crm.models.Contract", _NoContracts)
    monkeypatch.setattr("crm.services.documents.public_quote_url", lambda quote: "")
    monkeypatch.setattr("notifications.emails.email_brand", lambda company: {})
    monkeypatch.setattr(
        "notifications.emails.send_templated_email", lambda name, context, **kwargs: captured.update(context)
    )
    return captured


def _quote():
    return SimpleNamespace(
        number="Q-1",
        deal_id=1,
        version=1,
        deal=SimpleNamespace(manager=None),
        prepared_by=None,
        seller_company=None,
    )


def _contact(**fields):
    company = Company.objects.create(name="Client LLC")
    return Contact.objects.create(company=company, name="Azamat", email="azamat@client.example", **fields)


def test_next_step_mail_knows_whether_the_contact_has_a_cabinet(sent_context):
    from crm.services.public_page import _send_accepted_next_step_email

    _contact()  # адрес известен, но ни приглашения, ни входа не было
    _send_accepted_next_step_email(_quote(), "azamat@client.example")
    assert sent_context["in_cabinet"] is False


@pytest.mark.parametrize("field", ["invited_at", "last_login_at"])
def test_next_step_mail_promises_the_cabinet_to_an_invited_or_logged_in_contact(sent_context, field):
    from crm.services.public_page import _send_accepted_next_step_email

    _contact(**{field: timezone.now()})
    _send_accepted_next_step_email(_quote(), "azamat@client.example")
    assert sent_context["in_cabinet"] is True

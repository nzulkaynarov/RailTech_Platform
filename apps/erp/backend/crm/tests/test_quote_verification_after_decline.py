"""МКП-1: страница проверки старого кода после отказа клиента и выпуска новой версии — «Заменено новой версией».

Новая версия делается тем же сервисом, что и в Платформе («Новая версия КП» — `calculation.new_version` через
`POST /calc/…/new-version/`): новая строка `Quote` той же сделки и с тем же номером, версия +1, без ссылки на родителя.
"""

from django.utils import timezone
from rest_framework.test import APIClient

from crm.models import Quote
from crm.services.quotes.verification import ensure_quote_verification
from crm.tests.test_calc import _api, _url, world  # noqa: F401 — фикстура world
from crm.tests.test_quote_lifecycle_d26g import _sent_and_rejected


def _verify(code):
    return APIClient().get(f"/api/portal/v1/verify/{code}").json()


def test_old_code_declined_then_superseded_by_version_made_by_the_platform_service(world):  # noqa: F811
    quote, _goods, _service = _sent_and_rejected(world)
    Quote.objects.filter(pk=quote.pk).update(frozen_at=timezone.now())
    quote.refresh_from_db()
    code = ensure_quote_verification(quote)

    body = _verify(code)
    assert (body["validity"], body["status"]) == ("declined", "valid"), "отказ клиента — не «отозван»"
    assert body["superseded_at"] is None

    response = _api(world["supply"]).post(_url(world, "new-version/"))
    assert response.status_code == 200, response.json()
    copy = Quote.objects.get(deal=world["deal"], version=2)
    assert copy.number == quote.number, "версии одного КП — один номер, связь — сделка и версия"
    body = _verify(code)
    assert body["validity"] == "declined", "черновик новой версии ещё не заменяет"

    Quote.objects.filter(pk=copy.pk).update(frozen_at=timezone.now())  # версия вышла к клиенту
    body = _verify(code)
    assert (body["validity"], body["status"], body["revocation_reason"]) == ("superseded", "valid", None)
    assert body["superseded_at"] == timezone.localdate().isoformat()

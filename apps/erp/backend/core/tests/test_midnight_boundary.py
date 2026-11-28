"""ЧАСЫ-1: «сегодня» бизнеса не зависит от часа суток — ни у продового кода, ни у тестов.

Ночью 2026-11-29 (около 00:00 по Ташкенту, 19:00 UTC) три теста ERP упали, а через час прошли на тех же файлах:
`test_availability_ignores_inactive_and_lapsed_offers`, `test_bad_proof_is_422…`, `test_invalid_fields_are_400…[OCCURRED_ON_IN_FUTURE]`.
Причина — в ТЕСТАХ: «сегодня», «завтра», «вчера» были константами модуля (`TODAY = datetime.date.today()`,
`TOMORROW = …`), то есть считались при сборе тестов, а прогон шёл после полуночи по Ташкенту. Продовый код
считает «сегодня» через `timezone.localdate()` и ответил верно: его «сегодня» уже новое, а «завтра» теста — вчерашнее.

Здесь те же три сценария на четырёх мгновениях вокруг обеих полуночей (по Ташкенту и по UTC) с подменой
`django.utils.timezone.now` (freezegun в образе тестов нет — так делает `test_cat_card_client`).
Что ловит: «сегодня» продового кода, посчитанное иначе, чем `localdate()` (дата UTC, дата процесса); сдвиг границы срока цены,
запрета «дата в будущем» у решения клиента и у подтверждения оплаты на 5 часов в сутки. Чего не ловит: сами тесты других
файлов — модульные константы `date.today()` в них находит обзор хвостов (см. PR), а не этот файл.
"""

import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone
from portal.serializers import PaymentProofCreateSerializer
from rest_framework import serializers

from catalog.published import ON_ORDER, availability
from crm.services.quotes.client_decision import _occurred_on, _Refused

TASHKENT = ZoneInfo("Asia/Tashkent")

#: 23:59 и 00:01 по Ташкенту (канун и начало 29.11), 04:59 и 05:01 по Ташкенту (до и после полуночи по UTC).
INSTANTS = [
    "2026-11-28T18:59:00+00:00",
    "2026-11-28T19:01:00+00:00",
    "2026-11-28T23:59:00+00:00",
    "2026-11-29T00:01:00+00:00",
]


def business_day(moment: str) -> datetime.date:
    """Эталон «сегодня компании» — независимо от кода проекта."""
    return datetime.datetime.fromisoformat(moment).astimezone(TASHKENT).date()


@pytest.fixture(params=INSTANTS)
def moment(request, monkeypatch):
    frozen = datetime.datetime.fromisoformat(request.param)
    monkeypatch.setattr("django.utils.timezone.now", lambda: frozen)
    return request.param


def offer(**fields):
    base = dict(
        is_active=True,
        valid_from=None,
        valid_until=None,
        stock_quantity=3,
        stock_status=None,
        in_stock_lead_time_days=1,
        order_lead_time_days=14,
    )
    return SimpleNamespace(**{**base, **fields})


def test_the_helper_is_the_business_day_at_every_instant(moment):
    assert timezone.localdate() == business_day(moment)


def test_offer_window_follows_the_business_day(moment):
    """Цена до «вчера» истекла, с «завтра» ещё не действует, «до сегодня» и «с сегодня» — действует: в любой час."""
    today = business_day(moment)
    day = datetime.timedelta(days=1)

    def status(**fields):
        return availability(SimpleNamespace(active_offers=[offer(**fields)]))[0]

    assert status(valid_until=today - day) == ON_ORDER, "цена истекла"
    assert status(valid_from=today + day) == ON_ORDER, "цена ещё не действует"
    assert status(valid_until=today) != ON_ORDER, "последний день цены — действует"
    assert status(valid_from=today) != ON_ORDER, "первый день цены — действует"


def test_client_decision_date_in_the_future_follows_the_business_day(moment):
    today = business_day(moment)
    assert _occurred_on(today.isoformat()) == today
    with pytest.raises(_Refused) as refused:
        _occurred_on((today + datetime.timedelta(days=1)).isoformat())
    assert refused.value.code == "OCCURRED_ON_IN_FUTURE"


def test_payment_proof_date_in_the_future_follows_the_business_day(moment):
    today = business_day(moment)
    serializer = PaymentProofCreateSerializer()
    assert serializer.validate_paid_on(today) == today
    with pytest.raises(serializers.ValidationError):
        serializer.validate_paid_on(today + datetime.timedelta(days=1))


def test_a_module_constant_goes_stale_across_midnight(monkeypatch):
    """Почему «сегодня» в тесте считают на месте, а не в константе модуля: сбор — 23:59, прогон — 00:01."""
    collected = datetime.datetime.fromisoformat(INSTANTS[0])
    monkeypatch.setattr("django.utils.timezone.now", lambda: collected)
    tomorrow_constant = timezone.localdate() + datetime.timedelta(days=1)  # TOMORROW = … при сборе
    monkeypatch.setattr("django.utils.timezone.now", lambda: datetime.datetime.fromisoformat(INSTANTS[1]))
    # константа «завтра» — уже сегодня, продовый код её справедливо принимает: тест, ждавший отказ, краснел
    assert _occurred_on(tomorrow_constant.isoformat()) == tomorrow_constant
    assert tomorrow_constant == timezone.localdate()

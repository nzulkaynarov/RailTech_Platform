"""FX-RETRY-1: hourly CBU load until the day's success, and the «loading fails» notice."""

import datetime
from decimal import Decimal

import pytest
from celery.schedules import crontab
from django.core.cache import cache
from django.utils import timezone
from django_celery_beat.models import PeriodicTask
from django_celery_beat.schedulers import ModelEntry
from finance.services.fx import day_is_loaded, rate_notice, set_manual_rate
from rest_framework.test import APIClient

from accounts.models import Company, CompanyMember, CompanyRole, CompanyType, CustomUser, WorkspaceRole
from core.celery import app
from core.external_status import record_failure, record_success, set_enabled
from core.seeds.beat import seed_beat_tasks
from master_data.models import Currency, ExchangeRate
from master_data.tasks import refresh_exchange_rates

pytestmark = pytest.mark.django_db

JOB = "Refresh CBU exchange rates"
NOTICE = "/api/v1/exchange-rates/notice/"


@pytest.fixture(autouse=True)
def _clean_marks():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def usd():
    return Currency.objects.get_or_create(code="USD", defaults={"name": "Доллар", "sort_order": 1})[0]


class _Site:
    """cbu.uz stand-in: counts the calls, answers or fails on demand."""

    def __init__(self, monkeypatch, rate_date=None):
        self.calls = 0
        self.down = False
        self.payload = [{"Ccy": "USD", "Rate": "12013.52", "Date": (rate_date or today()).strftime("%d.%m.%Y")}]
        monkeypatch.setattr("httpx.get", self.get)

    def get(self, url, **kwargs):
        self.calls += 1
        if self.down:
            raise ConnectionError("cbu down")
        payload = self.payload

        class Response:
            def raise_for_status(self):
                pass

            def json(self):
                return payload

        return Response()


def today():
    return timezone.localdate()


def _client(email, permissions):
    """A staff member of the own company holding exactly these rights."""
    user = CustomUser.objects.create_user(email=email, username=email, password=None, is_active=True)
    kind, _ = CompanyType.objects.get_or_create(code="SUPPLIER", defaults={"name": "Тип", "sort_order": 20})
    company, created = Company.objects.get_or_create(name="ООО Своя", inn="9700000001")
    if created:
        company.types.add(kind)
    workspace_role, _ = WorkspaceRole.objects.get_or_create(
        code="SALES_MANAGER", defaults={"name": "Менеджер", "sort_order": 20}
    )
    role = CompanyRole.objects.create(company=company, name=f"Роль {email}", permissions=permissions)
    CompanyMember.objects.create(
        user=user,
        company=company,
        role=workspace_role,
        company_roles=[role],
        is_active=True,
        is_primary=True,
        can_sell=True,
    )
    api = APIClient()
    api.force_authenticate(user)
    return api


def rate(currency, days_ago, source="CBU"):
    return ExchangeRate.objects.create(
        currency=currency,
        rate_to_uzs=Decimal("12000"),
        rate_date=today() - datetime.timedelta(days=days_ago),
        source=source,
    )


def test_site_down_in_the_morning_then_up_loads_the_rate_the_same_day(usd, monkeypatch):
    site = _Site(monkeypatch)
    site.down = True
    for _ in range(3):  # three hourly runs; each one retries a few times and gives up
        assert refresh_exchange_rates.apply().failed()
    assert not ExchangeRate.objects.exists()

    site.down = False
    assert refresh_exchange_rates.apply().get() == 1
    assert ExchangeRate.objects.get().rate_date == today()


def test_nothing_is_requested_once_the_day_has_loaded(usd, monkeypatch):
    site = _Site(monkeypatch)
    refresh_exchange_rates.apply().get()
    assert refresh_exchange_rates.apply().get() == 0
    assert site.calls == 1


def test_the_refresh_button_asks_the_site_again(usd, monkeypatch):
    site = _Site(monkeypatch)
    refresh_exchange_rates.apply().get()
    assert refresh_exchange_rates.apply(kwargs={"force": True}).get() == 1
    assert site.calls == 2


def test_yesterdays_success_does_not_stop_todays_load(usd, monkeypatch):
    site = _Site(monkeypatch)
    record_success("cbu_rates", at=timezone.now() - datetime.timedelta(days=1))
    refresh_exchange_rates.apply().get()
    assert site.calls == 1


def test_no_new_publication_on_a_weekend_is_a_success(usd, monkeypatch):
    friday = today() - datetime.timedelta(days=2)
    rate(usd, 2)
    site = _Site(monkeypatch, rate_date=friday)
    refresh_exchange_rates.apply().get()
    refresh_exchange_rates.apply().get()
    assert site.calls == 1
    assert rate_notice() is None


def test_an_empty_answer_is_a_failure(usd, monkeypatch):
    site = _Site(monkeypatch)
    site.payload = []
    assert refresh_exchange_rates.apply().failed()


def test_notice_names_the_last_rate_and_the_day_calculations_stop(usd):
    rate(usd, 3)
    record_failure("cbu_rates", "down")
    assert rate_notice() == {
        "last_rate_date": today() - datetime.timedelta(days=3),
        "stops_on": today() + datetime.timedelta(days=5),  # 7 days of validity, the 8th has no rate
        "stopped": False,
        "currencies": [],
    }


def test_notice_says_when_calculations_have_already_stopped(usd):
    rate(usd, 8)
    record_failure("cbu_rates", "down")
    assert rate_notice()["stopped"] is True


@pytest.mark.parametrize("days_ago", [0, 1])
def test_no_notice_while_the_rate_is_fresh(usd, days_ago):
    rate(usd, days_ago)
    record_failure("cbu_rates", "down")
    assert rate_notice() is None


def test_no_notice_when_loading_works(usd):
    rate(usd, 3)
    record_failure("cbu_rates", "down", at=timezone.now() - datetime.timedelta(hours=2))
    record_success("cbu_rates")
    assert rate_notice() is None


def test_notice_is_gone_after_a_manual_entry(usd, django_user_model):
    rate(usd, 3)
    record_failure("cbu_rates", "down")
    assert rate_notice() is not None
    admin = django_user_model.objects.create_superuser(email="root@fx.test", username="root@fx.test", password="x")
    _, error = set_manual_rate(currency_code="USD", rate_date=today(), rate="12100", actor=admin)
    assert error is None
    assert rate_notice() is None


def test_a_manual_entry_of_one_currency_leaves_the_others_named(usd, django_user_model):
    eur = Currency.objects.get_or_create(code="EUR", defaults={"name": "Евро", "sort_order": 2})[0]
    cny = Currency.objects.get_or_create(code="CNY", defaults={"name": "Юань", "sort_order": 3})[0]
    Currency.objects.get_or_create(code="RUB", defaults={"name": "Рубль", "sort_order": 4})  # never had a rate
    rate(usd, 3)
    rate(eur, 3)
    rate(cny, 5)
    record_failure("cbu_rates", "down")
    assert rate_notice()["currencies"] == ["CNY"]  # old all three, but CNY stops first
    admin = django_user_model.objects.create_superuser(email="root@fx.test", username="root@fx.test", password="x")

    set_manual_rate(currency_code="USD", rate_date=today(), rate="12100", actor=admin)
    notice = rate_notice()
    assert notice["currencies"] == ["CNY"]  # the one that stops first; EUR is the next group
    assert notice["last_rate_date"] == today() - datetime.timedelta(days=5)
    assert notice["stops_on"] == today() + datetime.timedelta(days=3)

    set_manual_rate(currency_code="CNY", rate_date=today(), rate="100", actor=admin)
    assert rate_notice()["currencies"] == ["EUR"]
    set_manual_rate(currency_code="EUR", rate_date=today(), rate="100", actor=admin)
    assert rate_notice() is None


def test_different_dates_never_claim_every_currency(usd):
    eur = Currency.objects.get_or_create(code="EUR", defaults={"name": "Евро", "sort_order": 2})[0]
    rate(usd, 2)
    rate(eur, 9)
    record_failure("cbu_rates", "down")
    notice = rate_notice()
    assert (notice["currencies"], notice["stopped"]) == (["EUR"], True)


def test_a_stale_answer_keeps_the_runs_and_shows_the_line(usd, monkeypatch):
    site = _Site(monkeypatch, rate_date=today() - datetime.timedelta(days=8))
    assert refresh_exchange_rates.apply().get() == 1
    assert rate_notice()["stopped"] is True
    refresh_exchange_rates.apply().get()  # the next hourly run asks again
    assert site.calls == 2


def test_a_partial_answer_keeps_the_runs_and_names_the_missing_currency(usd, monkeypatch):
    eur = Currency.objects.get_or_create(code="EUR", defaults={"name": "Евро", "sort_order": 2})[0]
    rate(eur, 8)
    site = _Site(monkeypatch)  # USD only
    refresh_exchange_rates.apply().get()
    assert rate_notice()["currencies"] == ["EUR"]
    refresh_exchange_rates.apply().get()
    assert site.calls == 2


@pytest.mark.parametrize(("days_ago", "shown"), [(5, False), (6, True)])
def test_a_rate_about_to_stop_is_shown_even_with_loading_switched_off(usd, days_ago, shown):
    rate(usd, days_ago)  # 7 days of validity: 6 days old stops in 2 days
    set_enabled("cbu_rates", False, "test")
    assert (rate_notice() is not None) is shown


def test_todays_rate_is_never_stopping_even_with_a_one_day_limit(usd, monkeypatch):
    monkeypatch.setattr("finance.services.fx.max_rate_age_days", lambda company=None: 1)
    site = _Site(monkeypatch)
    refresh_exchange_rates.apply().get()
    assert rate_notice() is None
    assert day_is_loaded() is True
    refresh_exchange_rates.apply().get()
    assert site.calls == 1


def test_an_answer_without_any_enabled_currency_is_a_failure(usd, monkeypatch):
    site = _Site(monkeypatch)
    site.payload = [{"Ccy": "XYZ", "Rate": "1", "Date": today().strftime("%d.%m.%Y")}]
    assert refresh_exchange_rates.apply().failed()


def test_with_no_enabled_currency_there_is_nothing_to_fail(usd, monkeypatch):
    Currency.objects.update(is_active=False)
    site = _Site(monkeypatch)
    site.payload = [{"Ccy": "XYZ", "Rate": "1", "Date": today().strftime("%d.%m.%Y")}]
    assert refresh_exchange_rates.apply().get() == 0


def test_a_failed_refresh_after_a_success_is_retried_the_same_day(usd, monkeypatch):
    site = _Site(monkeypatch)
    refresh_exchange_rates.apply().get()
    site.down = True
    assert refresh_exchange_rates.apply(kwargs={"force": True}).failed()
    site.down = False
    calls = site.calls
    assert refresh_exchange_rates.apply().get() == 1
    assert site.calls == calls + 1
    assert refresh_exchange_rates.apply().get() == 0


def test_notice_is_for_those_who_can_enter_a_rate(usd):
    rate(usd, 3)
    record_failure("cbu_rates", "down")
    assert _client("manager@fx.test", ["deal.read"]).get(NOTICE).status_code == 403
    body = _client("editor@fx.test", ["settings.edit"]).get(NOTICE).json()
    assert body["notice"]["last_rate_date"] == (today() - datetime.timedelta(days=3)).isoformat()


def test_job_runs_hourly_in_the_day_and_an_existing_daily_row_is_moved():
    hourly = crontab(minute=30, hour="9-20")
    assert app.conf.beat_schedule[JOB]["schedule"] == hourly
    seed_beat_tasks()
    row = PeriodicTask.objects.get(name=JOB)
    assert (row.crontab.minute, row.crontab.hour) == ("30", "9-20")

    row.crontab.hour = "9"
    row.crontab.save()
    ModelEntry.from_entry(JOB, app=app, **app.conf.beat_schedule[JOB])
    row = PeriodicTask.objects.get(name=JOB)
    assert (row.crontab.minute, row.crontab.hour) == ("30", "9-20")

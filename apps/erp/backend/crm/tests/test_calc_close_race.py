"""Гонки «Закрыть заявку» на настоящих соединениях Postgres (REVISE-MOCK).

`close_request` берёт заявку под `select_for_update` (`_locked_deal_or_404`), как «Расчёт готов», «Отправить» и «Исправить».
Первый участник держит блокировку и делает паузу, второй успевает к ней подойти. Итог: ровно один успех, у проигравшего
409 (`CalcError`/`ValueError`), без 500 и без полусостояния заявка/КП.
Мутационная проверка — в описании PR: `_locked_deal_or_404` без `select_for_update` -> все три теста красные."""

from __future__ import annotations

import threading

import pytest

from crm.models import Deal, DealCloseReason, Quote
from crm.services import calculation as calc
from crm.tests.test_calc import _api, _priced, _url, world  # noqa: F401 — фикстура world
from crm.tests.test_quote_revise_before_send import _approved_unsent
from crm.tests.test_quote_withdraw_race import _pause_once, _race, lookups  # noqa: F401 — lookups: autouse-фикстура

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def close_reason(lookups):  # noqa: F811
    """Причина закрытия — данные миграции: транзакционные тесты рядом очищают таблицы, поэтому заводим её сами."""
    DealCloseReason.objects.update_or_create(
        code="ERROR",
        defaults={"name": "Ошибка", "is_active": True, "applies_to_request": True, "allowed_after_quote_sent": False},
    )


def _close(world, reason="ERROR"):  # noqa: F811
    return lambda: calc.close_request(world["deal"].pk, world["supply"], reason)


def _pause_after_deal_lock(monkeypatch, first):
    monkeypatch.setattr(calc, "_locked_deal_or_404", _pause_once(first, calc._locked_deal_or_404))


def test_double_close_is_one_success_and_one_409(world, monkeypatch):  # noqa: F811
    first = threading.Event()
    _pause_after_deal_lock(monkeypatch, first)

    results = _race(_close(world), _close(world), first)

    won = [v for v in results.values() if not isinstance(v, BaseException)]
    lost = [v for v in results.values() if isinstance(v, BaseException)]
    assert len(won) == 1 and len(lost) == 1, results
    assert isinstance(lost[0], calc.CalcError) and lost[0].code == "REQUEST_NOT_CLOSABLE", results
    assert lost[0].status == 409
    assert Deal.objects.get(pk=world["deal"].pk).stage.code == "CLOSED_LOST"


@pytest.mark.parametrize("close_first", [True, False], ids=["close_first", "deliver_first"])
def test_close_and_send_quote_leave_no_half_state(world, monkeypatch, close_first):  # noqa: F811
    from sales.services import quote_auto_send

    quote, _goods = _approved_unsent(world)
    first = threading.Event()
    sent = []
    for place in ("_shared", "lifecycle_gates"):
        monkeypatch.setattr(
            f"crm.services.quotes.{place}.resolve_quote_recipient", lambda q: ("c@example.test", "Клиент")
        )
    monkeypatch.setattr("crm.tasks.send_quote_email", type("T", (), {"delay": staticmethod(sent.append)}))
    deliver = lambda: quote_auto_send.deliver(quote.pk, "email", world["supply"])  # noqa: E731
    if close_first:
        _pause_after_deal_lock(monkeypatch, first)
        results = _race(_close(world), deliver, first)
        closed, delivered = results["first"], results["second"]
    else:
        checks = dict(quote_auto_send._CHECKS)
        checks["email"] = _pause_once(first, checks["email"])
        monkeypatch.setattr(quote_auto_send, "_CHECKS", checks)
        results = _race(deliver, _close(world), first)
        delivered, closed = results["first"], results["second"]

    deal = Deal.objects.select_related("stage").get(pk=world["deal"].pk)
    status = Quote.objects.select_related("status").get(pk=quote.pk).status.code
    if close_first:
        assert not isinstance(closed, BaseException), results
        assert isinstance(delivered, ValueError), results
        assert sent == [] and status == "CLOSED" and deal.stage.code == "CLOSED_LOST"
    else:
        assert not isinstance(delivered, BaseException), results
        assert isinstance(closed, calc.CalcError) and closed.code == "REASON_NOT_ALLOWED_AFTER_QUOTE", results
        assert len(sent) == 1 and status == "SENT" and deal.stage.code != "CLOSED_LOST"


@pytest.mark.parametrize("close_first", [True, False], ids=["close_first", "ready_first"])
def test_close_and_mark_ready_leave_no_half_state(world, monkeypatch, close_first):  # noqa: F811
    goods_id, service_id = _priced(world)
    assert _api(world["supply"]).post(_url(world, f"lines/{goods_id}/visa/")).status_code == 200
    assert _api(world["engineer"]).post(_url(world, f"lines/{service_id}/visa/")).status_code == 200
    first = threading.Event()
    ready = lambda: calc.mark_ready(world["deal"].pk, world["supply"])  # noqa: E731
    _pause_after_deal_lock(monkeypatch, first)

    if close_first:
        results = _race(_close(world), ready, first)
        closed, readied = results["first"], results["second"]
    else:
        results = _race(ready, _close(world), first)
        readied, closed = results["first"], results["second"]

    deal = Deal.objects.select_related("stage").get(pk=world["deal"].pk)
    status = Quote.objects.select_related("status").get(deal=deal).status.code
    if close_first:
        assert not isinstance(closed, BaseException), results
        assert isinstance(readied, calc.CalcError) and readied.code == "DEAL_NOT_IN_CALCULATION", results
        assert deal.stage.code == "CLOSED_LOST" and status != "PENDING_APPROVAL"
    else:
        # «КП готово» ушло директору первым; закрытие после него закрывает и это КП: у закрытой заявки КП «у директора» нет
        assert not isinstance(readied, BaseException), results
        assert not isinstance(closed, BaseException), results
        assert deal.stage.code == "CLOSED_LOST" and status == "CLOSED"

"""Гонки «Исправить» до отправки на настоящих соединениях Postgres (REVISE-BEFORE-SEND, раунд 2).

Порядок блокировок тот же, что у отзыва и отправки: сначала заявка, потом КП. Первый участник держит блокировки и делает
паузу, второй успевает к ним подойти. Итог: ровно одна новая версия; письмо после «Исправить» не уходит.
Мутационная проверка — в описании PR: убрать блокировку КП (`select_for_update`) в `revise_before_send` -> две версии 2."""

from __future__ import annotations

import threading

import pytest

from crm.models import Quote
from crm.services import calculation as calc
from crm.tests.test_calc import world  # noqa: F401 — фикстура world
from crm.tests.test_quote_revise_before_send import _approved_unsent
from crm.tests.test_quote_withdraw_race import _pause_once, _race, lookups  # noqa: F401 — lookups: autouse-фикстура

pytestmark = pytest.mark.django_db(transaction=True)


def test_two_parallel_revises_make_one_new_version(world, monkeypatch):  # noqa: F811
    quote, _goods = _approved_unsent(world)
    first = threading.Event()
    monkeypatch.setattr(calc, "calc_quote", _pause_once(first, calc.calc_quote, skip=1))
    revise = lambda: calc.revise_before_send(world["deal"].pk, world["supply"], quote.pk)  # noqa: E731

    results = _race(revise, revise, first)

    won = [v for v in results.values() if not isinstance(v, BaseException)]
    lost = [v for v in results.values() if isinstance(v, BaseException)]
    assert len(won) == 1 and len(lost) == 1, results
    assert getattr(lost[0], "code", None) == "QUOTE_NOT_READY_TO_SEND", results
    assert list(Quote.objects.filter(deal=world["deal"]).order_by("version").values_list("version", flat=True)) == [1, 2]
    assert Quote.objects.get(pk=quote.pk).status.code == "CLOSED"


@pytest.mark.parametrize("revise_first", [True, False], ids=["revise_first", "deliver_first"])
def test_revise_and_manual_delivery_never_send_a_replaced_quote(world, monkeypatch, revise_first):  # noqa: F811
    """«Отправить» после «Исправить» упирается в статус КП: письма нет. Отправка раньше — «Исправить» отказывает."""
    from sales.services import quote_auto_send

    quote, _goods = _approved_unsent(world)
    first = threading.Event()
    sent = []
    for place in ("_shared", "lifecycle_gates"):
        monkeypatch.setattr(f"crm.services.quotes.{place}.resolve_quote_recipient", lambda q: ("c@example.test", "Клиент"))
    monkeypatch.setattr("crm.tasks.send_quote_email", type("T", (), {"delay": staticmethod(sent.append)}))
    deliver = lambda: quote_auto_send.deliver(quote.pk, "email", world["supply"])  # noqa: E731
    revise = lambda: calc.revise_before_send(world["deal"].pk, world["supply"], quote.pk)  # noqa: E731
    if revise_first:
        monkeypatch.setattr(calc, "calc_quote", _pause_once(first, calc.calc_quote, skip=1))
        results = _race(revise, deliver, first)
        revised, delivered = results["first"], results["second"]
        assert not isinstance(revised, BaseException), results
        assert isinstance(delivered, ValueError) and str(delivered) == "INVALID_STATUS", results
        assert sent == [], "письмо по заменённой версии не уходит"
    else:
        checks = dict(quote_auto_send._CHECKS)
        checks["email"] = _pause_once(first, checks["email"])
        monkeypatch.setattr(quote_auto_send, "_CHECKS", checks)
        results = _race(deliver, revise, first)
        delivered, revised = results["first"], results["second"]
        assert not isinstance(delivered, BaseException), results
        import traceback
        if isinstance(revised, BaseException):
            traceback.print_exception(revised)
        assert getattr(revised, "code", None) == "QUOTE_ALREADY_SENT", results
        assert Quote.objects.filter(deal=world["deal"]).count() == 1

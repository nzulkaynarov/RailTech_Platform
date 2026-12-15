"""Гонки «Отозвать и исправить» с принятием в Кабинете и с ручной отправкой на настоящих соединениях Postgres.

Порядок блокировок один для всех путей, меняющих КП или заявку: сначала заявка, потом КП (`lock_deal_then_quote`). Иначе
две транзакции ждут друг друга и Postgres обрывает одну (`deadlock detected`, 500 вместо 409). Первый участник держит
блокировки и делает паузу, второй успевает к ним подойти; выигрывает ровно один (или оба по очереди, если не мешают друг
другу), `OperationalError` нет. Мутационная проверка — в описании PR: старый порядок в `deliver` / `_locked_quote` -> deadlock."""

from __future__ import annotations

import threading
import time

import pytest
from django.db import OperationalError, connection, connections, transaction

from crm.models import Quote
from crm.services import calculation as calc
from crm.services.quotes import lifecycle_accept
from crm.tests.test_calc import world  # noqa: F401 — фикстура world
from crm.tests.test_quote_withdraw_revise import REASON, _sent

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def lookups():
    """Транзакционный тест после себя очищает таблицы: справочники, которые трогает цепочка, заводим заново."""
    from core.seeds.accounts import seed_roles
    from core.seeds.catalog import seed_catalog_lookups
    from core.seeds.parties import seed_company_types
    from core.seeds.sales import seed_sales_lookups

    seed_sales_lookups()
    seed_catalog_lookups()
    seed_company_types()
    seed_roles()


def _run(results, name, call):
    try:
        results[name] = call()
    except BaseException as exc:  # noqa: BLE001 — исход потока разбирает тест
        results[name] = exc
    finally:
        connection.close()


def _pause_once(first, original, skip=0):
    """Пауза после `skip + 1`-го вызова: первые `skip` — незаблокированное чтение до блокировок."""
    calls = []

    def wrapper(*args, **kwargs):
        found = original(*args, **kwargs)
        calls.append(1)
        if len(calls) > skip and not first.is_set():
            first.set()
            time.sleep(1.5)  # первый уже держит блокировки: второй успевает к ним подойти
        return found

    return wrapper


def _race(first_call, second_call, first):
    results: dict = {}
    a = threading.Thread(target=_run, args=(results, "first", first_call))
    b = threading.Thread(target=_run, args=(results, "second", second_call))
    a.start()
    assert first.wait(timeout=30)
    b.start()
    for thread in (a, b):
        thread.join(timeout=60)
    assert not any(isinstance(v, OperationalError) for v in results.values()), results
    return results


@pytest.mark.parametrize("client_first", [True, False], ids=["client_first", "withdraw_first"])
def test_withdraw_and_cabinet_acceptance_never_deadlock(world, monkeypatch, client_first):  # noqa: F811
    quote, _goods, _raw = _sent(world, link=False)
    first = threading.Event()
    accept = lambda: lifecycle_accept.perform_quote_acceptance(quote.pk, contact_email="i@c.uz")  # noqa: E731
    withdraw = lambda: calc.withdraw_and_revise(world["deal"].pk, world["supply"], REASON, quote.pk)  # noqa: E731
    if client_first:
        monkeypatch.setattr(lifecycle_accept, "_locked_quote", _pause_once(first, lifecycle_accept._locked_quote))
        results = _race(accept, withdraw, first)
        client, staff = results["first"], results["second"]
    else:
        monkeypatch.setattr(calc, "calc_quote", _pause_once(first, calc.calc_quote, skip=1))
        results = _race(withdraw, accept, first)
        client, staff = results["second"], results["first"]

    final = Quote.objects.select_related("status").get(pk=quote.pk).status.code
    won = [name for name, value in (("client", client), ("staff", staff)) if not isinstance(value, BaseException)]
    assert len(won) == 1, results
    if client_first:
        assert won == ["client"] and final == "APPROVED"
        assert isinstance(staff, calc.CalcError) and staff.code == "QUOTE_NOT_AWAITING_CLIENT"
        assert Quote.objects.filter(deal=world["deal"]).count() == 1
    else:
        assert won == ["staff"] and final == "WITHDRAWN"
        assert isinstance(client, ValueError)
        assert Quote.objects.get(deal=world["deal"], version=2).status.code == "DRAFT"


@pytest.mark.parametrize("deliver_first", [True, False], ids=["deliver_first", "withdraw_first"])
def test_withdraw_and_manual_delivery_never_deadlock(world, monkeypatch, deliver_first):  # noqa: F811
    """«Отправить вручную» (`quote_auto_send.deliver`) берёт КП и пишет в журнал со ссылкой на заявку: с отзывом, который
    берёт заявку, а потом КП, это был взаимный deadlock."""
    from sales.services import quote_auto_send

    quote, _goods, _raw = _sent(world, link=False)
    first = threading.Event()
    sent = []
    monkeypatch.setattr("crm.services.quotes._shared.resolve_quote_recipient", lambda q: ("c@example.test", "Клиент"))
    monkeypatch.setattr("crm.tasks.send_quote_email", type("T", (), {"delay": staticmethod(sent.append)}))
    deliver = lambda: quote_auto_send.deliver(quote.pk, "email", world["supply"])  # noqa: E731
    withdraw = lambda: calc.withdraw_and_revise(world["deal"].pk, world["supply"], REASON, quote.pk)  # noqa: E731
    if deliver_first:
        checks = dict(quote_auto_send._CHECKS)
        checks["email"] = _pause_once(first, checks["email"])
        monkeypatch.setattr(quote_auto_send, "_CHECKS", checks)
        results = _race(deliver, withdraw, first)
        delivered, withdrawn = results["first"], results["second"]
    else:
        monkeypatch.setattr(calc, "calc_quote", _pause_once(first, calc.calc_quote, skip=1))
        results = _race(withdraw, deliver, first)
        delivered, withdrawn = results["second"], results["first"]

    final = Quote.objects.select_related("status").get(pk=quote.pk).status.code
    if deliver_first:
        assert not isinstance(delivered, BaseException), results  # КП ещё SENT: отправка проходит, затем отзыв
        assert not isinstance(withdrawn, BaseException) and final == "WITHDRAWN", results
    else:
        assert not isinstance(withdrawn, BaseException) and final == "WITHDRAWN", results
        assert isinstance(delivered, ValueError) and str(delivered) == "INVALID_STATUS", results


@pytest.mark.parametrize("mail_first", [True, False], ids=["mail_first", "withdraw_first"])
def test_withdraw_and_mail_result_never_deadlock(world, monkeypatch, mail_first):  # noqa: F811
    """Итог письма с КП (`mail_bus._apply_quote_result`) пишет журнал КП со ссылкой на заявку: с отзывом, который берёт
    заявку, а потом КП, это был взаимный deadlock (500 у сотрудника)."""
    from django.db import transaction

    import crm.services.quotes._shared as shared
    from notifications import mail_bus

    quote, _goods, _raw = _sent(world, link=False)
    Quote.objects.filter(pk=quote.pk).update(send_report={"requested": ["email"], "sent_via": ["email"]})
    first = threading.Event()

    def mail():
        with transaction.atomic():
            mail_bus._apply_quote_result(quote.pk, True, {"sent_at": "2026-12-15T10:00:00Z"})

    withdraw = lambda: calc.withdraw_and_revise(world["deal"].pk, world["supply"], REASON, quote.pk)  # noqa: E731
    if mail_first:
        original = shared._log_quote

        def paused(*args, **kwargs):
            if not first.is_set():
                first.set()
                time.sleep(1.5)  # итог письма держит заявку и КП и подходит к журналу
            return original(*args, **kwargs)

        monkeypatch.setattr(shared, "_log_quote", paused)
        results = _race(mail, withdraw, first)
    else:
        monkeypatch.setattr(calc, "calc_quote", _pause_once(first, calc.calc_quote, skip=1))
        results = _race(withdraw, mail, first)
    assert not isinstance(results["first"], BaseException), results
    assert not isinstance(results["second"], BaseException), results
    assert Quote.objects.get(pk=quote.pk).status.code == "WITHDRAWN"


def _in_other_connection(fn):
    """Выполнить `fn` на отдельном соединении (настоящая вторая транзакция)."""
    out = {}

    def run():
        try:
            out["value"] = fn()
        except BaseException as exc:  # noqa: BLE001
            out["value"] = exc
        finally:
            connections["default"].close()

    thread = threading.Thread(target=run)
    thread.start()
    thread.join(30)
    return out.get("value")


def _deal_is_locked_by_another(deal_id):
    from crm.models import Deal

    def probe():
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute(
                f'SELECT id FROM "{Deal._meta.db_table}" WHERE id = %s FOR NO KEY UPDATE NOWAIT',  # noqa: S608
                [deal_id],
            )
        return False

    value = _in_other_connection(probe)
    if isinstance(value, BaseException) and not isinstance(value, OperationalError):
        raise value
    return isinstance(value, OperationalError)


def test_lock_helper_refuses_when_the_quote_moved_and_releases_both_deals(world):  # noqa: F811
    """КП перенесли на другую заявку между блокировкой заявки и блокировкой КП: хелпер не ждёт новую заявку, держа
    прежнюю (встречный порядок = deadlock), а отказывает `QUOTE_DEAL_CHANGED`; после отката свободны обе заявки."""
    from crm.models import Deal
    from crm.services.quotes._shared import QuoteDealChanged, lock_deal_then_quote

    quote, _goods, _raw = _sent(world, link=False)
    deal_a = world["deal"]
    other = Deal.objects.get(pk=deal_a.pk)
    other.pk = other.id = None
    for field in ("number_year", "number_seq", "crm_request_id"):
        if hasattr(other, field):
            setattr(other, field, None)
    other.save()
    table = Deal._meta.db_table
    moved = []

    def wrapper(execute, sql, params, many, context):
        result = execute(sql, params, many, context)
        if "FOR NO KEY UPDATE" in sql and f'FROM "{table}"' in sql and not moved:
            moved.append(other.pk)
            _in_other_connection(lambda: Quote.objects.filter(pk=quote.pk).update(deal_id=other.pk))
        return result

    with pytest.raises(QuoteDealChanged):
        with transaction.atomic(), connection.execute_wrapper(wrapper):
            lock_deal_then_quote(quote.pk)
    assert moved == [other.pk]
    assert not _deal_is_locked_by_another(deal_a.pk), "прежняя заявка осталась заблокированной после отказа"
    assert not _deal_is_locked_by_another(other.pk), "новая заявка заблокирована после отказа"

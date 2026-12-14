"""Гонка «Отозвать и исправить» и принятия КП клиентом на настоящих соединениях Postgres: порядок блокировок один
(заявка → КП), выигрывает ровно один, проигравший получает отказ словами (409), а не `deadlock detected` (500)."""

from __future__ import annotations

import threading
import time

import pytest
from django.db import OperationalError, connection

from crm.models import Quote
from crm.services import calculation as calc
from crm.services.quotes import lifecycle_accept
from crm.tests.test_calc import world  # noqa: F401 — фикстура world
from crm.tests.test_quote_withdraw_revise import REASON, _sent

pytestmark = pytest.mark.django_db(transaction=True)


def _run(results, name, call):
    try:
        results[name] = call()
    except BaseException as exc:  # noqa: BLE001 — исход потока разбирает тест
        results[name] = exc
    finally:
        connection.close()


def _second_deal(world):  # noqa: F811
    """Вторая заявка с тем же расчётом: транзакционный тест после сброса базы не получает справочники заново, поэтому оба
    порядка гонки идут в одном тесте — каждый на своей заявке."""
    import uuid
    from datetime import date, datetime, timezone
    from decimal import Decimal

    from sales.models import DealStage

    from crm.models import Deal
    from crm.services import calc_tasks

    deal = Deal.objects.create(
        title="Вторая заявка",
        company=world["deal"].company,
        manager=world["supply"],
        stage=DealStage.objects.get(code="RFQ_OPEN"),
        notes="Те же позиции",
    )
    calc_tasks.apply_resolution(
        deal,
        eds_letter_id=uuid.UUID("0b1f5c0e-9a51-4c43-8a0e-3c1f0a2d5e02"),
        letter_number="ВХ-105/26",
        letter_subject="Запрос КП",
        text="Рассчитать",
        due=date(2026, 10, 30),
        min_margin_pct=Decimal("15"),
        decided_by_crm_user_id=3,
        decided_by_name="Демо Директоров",
        decided_at=datetime(2026, 10, 27, 6, 30, tzinfo=timezone.utc),
        assignees=[calc_tasks.Assignment(11, "goods"), calc_tasks.Assignment(12, "services")],
    )
    return {**world, "deal": deal}


def _race(world, monkeypatch, client_first):  # noqa: F811
    quote, _goods, _raw = _sent(world, link=False)
    first = threading.Event()

    def pause_once(original):
        def wrapper(*args, **kwargs):
            found = original(*args, **kwargs)
            if not first.is_set():
                first.set()
                time.sleep(1.5)  # первый уже держит блокировки: второй успевает к ним подойти
            return found

        return wrapper

    if client_first:
        monkeypatch.setattr(lifecycle_accept, "_locked_quote", pause_once(lifecycle_accept._locked_quote))
    else:
        monkeypatch.setattr(calc, "calc_quote", pause_once(calc.calc_quote))

    results: dict = {}
    client = threading.Thread(
        target=_run,
        args=(results, "client", lambda: lifecycle_accept.perform_quote_acceptance(quote.pk, contact_email="i@c.uz")),
    )
    staff = threading.Thread(
        target=_run,
        args=(results, "staff", lambda: calc.withdraw_and_revise(world["deal"].pk, world["supply"], REASON)),
    )
    a, b = (client, staff) if client_first else (staff, client)
    a.start()
    assert first.wait(timeout=30)
    b.start()
    for thread in (a, b):
        thread.join(timeout=60)

    assert not any(isinstance(v, OperationalError) for v in results.values()), results
    final = Quote.objects.select_related("status").get(pk=quote.pk).status.code
    won = [name for name, value in results.items() if not isinstance(value, BaseException)]
    assert len(won) == 1, results
    if client_first:
        assert won == ["client"] and final == "APPROVED"
        assert isinstance(results["staff"], calc.CalcError) and results["staff"].code == "QUOTE_NOT_AWAITING_CLIENT"
        assert Quote.objects.filter(deal=world["deal"]).count() == 1
    else:
        assert won == ["staff"] and final == "WITHDRAWN"
        assert isinstance(results["client"], ValueError)
        assert Quote.objects.get(deal=world["deal"], version=2).status.code == "DRAFT"


def test_withdraw_and_cabinet_acceptance_never_deadlock(world, monkeypatch):  # noqa: F811
    with monkeypatch.context() as patch:
        _race(world, patch, client_first=True)
    with monkeypatch.context() as patch:
        _race(_second_deal(world), patch, client_first=False)

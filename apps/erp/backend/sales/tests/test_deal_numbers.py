"""ERP-09 (W16-D1-2): номер заявки ЗВ-ГГГГ-NNN без пропусков, ПР с тем же NNN после принятия КП, поиск сделок по номеру.

Конкурентность: параллельные создатели сделок получают разные номера подряд — счётчик года берётся `SELECT … FOR UPDATE`.
Мутационная проверка (ORCHESTRATOR §4.1): без `select_for_update` в `deal_numbers._next_seq` тест
`test_parallel_deals_get_distinct_numbers_without_gaps` краснеет (оба потока читают одно значение счётчика, второй
падает на уникальности `(number_year, number_seq)`), с блокировкой — зеленеет; итог — в описании PR.
"""

from __future__ import annotations

import threading
import time

import pytest
from django.db import connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory
from sales.models import DealNumberCounter
from sales.services import deal_numbers

from accounts.models import Company
from crm.constants import DealStageCode
from crm.models import Deal
from crm.services.deals import transition_deal_stage
from crm.views.deals.search import DealSearchFilter


def _year() -> int:
    """Год на момент вызова, не при сборе тестов (ЧАСЫ-1)."""
    return timezone.localdate().year


def _deal(title="Заявка"):
    return Deal.objects.create(title=title)


@pytest.mark.django_db
def test_new_deals_get_request_numbers_in_a_row():
    first, second = _deal(), _deal()

    assert first.number == f"RQ-{_year()}-001" and (first.number_year, first.number_seq) == (_year(), 1)
    assert second.number == f"RQ-{_year()}-002"
    assert DealNumberCounter.objects.get(year=_year()).last_value == 2


@pytest.mark.django_db
def test_rolled_back_deal_returns_its_number():
    """Без пропусков: откат транзакции создания возвращает номер — следующая заявка получает тот же NNN."""
    _deal()
    with pytest.raises(RuntimeError), transaction.atomic():
        _deal("откатится")
        raise RuntimeError("rollback")

    assert _deal().number == f"RQ-{_year()}-002"


@pytest.mark.django_db
def test_existing_number_is_kept_on_save():
    deal = _deal()
    deal.title = "Новое название"
    deal.save()
    deal.refresh_from_db()
    assert deal.number == f"RQ-{_year()}-001"


@pytest.mark.django_db
@pytest.mark.parametrize("stage", [DealStageCode.CONTRACT_SIGNED, DealStageCode.CLOSED_WON])
def test_project_stage_turns_the_request_into_a_project_with_the_same_number(stage):
    deal = _deal()

    _, error = transition_deal_stage(deal, stage, validate_fsm=False)

    assert error is None
    deal.refresh_from_db()
    assert deal.number == f"PRJ-{_year()}-001" and deal.number_seq == 1
    assert deal.is_project, "стадия — полем, а не по префиксу (задача «Н»)"
    assert deal_numbers.promote_to_project(deal) is False, "повтор ничего не меняет"


@pytest.mark.django_db
def test_request_number_stays_rq_after_the_project_number_is_issued():
    """A3 (стенд 24): после принятия КП `Deal.number` — PRJ, а «Заявка …» и «Расчёт по заявке …» несут номер заявки."""
    deal = _deal()
    request_number = deal.number
    assert request_number.startswith("RQ-")

    transition_deal_stage(deal, DealStageCode.CLOSED_WON, validate_fsm=False)
    deal.refresh_from_db()

    assert deal.number == f"PRJ-{_year()}-001"
    assert deal_numbers.request_number_of(deal) == request_number == f"RQ-{_year()}-001"


@pytest.mark.django_db
def test_new_deal_is_a_request_and_a_numberless_deal_still_becomes_a_project():
    deal = _deal()
    assert deal.is_project is False
    type(deal).objects.filter(pk=deal.pk).update(number="", number_seq=None, number_year=None)
    deal.refresh_from_db()
    assert deal_numbers.promote_to_project(deal) is False, "номера нет — номер не меняется"
    deal.refresh_from_db()
    assert deal.is_project and deal.number == ""


@pytest.mark.parametrize(
    ("text", "parsed"),
    [
        ("ЗВ-2026-104", (2026, 104)),
        ("ПР-2026-104", (2026, 104)),
        ("zv 2026 4", (2026, 4)),
        ("pr-2026-0104", (2026, 104)),
        ("2026-104", (2026, 104)),
        ("КП-2026-104", None),
        ("RQ-2026-104", (2026, 104)),
        ("prj 2026 104", (2026, 104)),
        ("QT-2026-104", None),
        ("рельсы", None),
        ("", None),
    ],
)
@pytest.mark.django_db  # метки заявки и проекта читаются из схемы нумерации
def test_parse_query(text, parsed):
    assert deal_numbers.parse_query(text) == parsed


class _View:
    search_fields = ["number", "title", "company__name"]


def _search(text):
    request = Request(APIRequestFactory().get("/api/v1/crm/deals/", {"search": text}))
    return list(DealSearchFilter().filter_queryset(request, Deal.objects.order_by("id"), _View()))


@pytest.mark.django_db
def test_search_finds_deals_by_number_under_either_prefix_and_by_title():
    rails = _deal("Рельсы Р65")
    project = _deal("Стрелочные переводы")
    transition_deal_stage(project, DealStageCode.CONTRACT_SIGNED, validate_fsm=False)

    assert _search(f"ЗВ-{_year()}-002") == [project], "заявка стала проектом — ищется и по старому префиксу"
    assert _search(f"пр {_year()} 2") == [project]
    assert _search(f"zv-{_year()}-1") == [rails]
    assert _search("рельсы") == [rails]
    assert _search(f"ЗВ-{_year()}-777") == []


def _create_in_thread(results, errors, index, barrier):
    try:
        barrier.wait(timeout=10)
        with transaction.atomic():
            results[index] = Deal.objects.create(title=f"Параллельная {index}").number_seq
    except Exception as exc:  # noqa: BLE001 — упавший поток проваливает тест, а не вешает его
        errors.append(exc)
    finally:
        connections.close_all()


@pytest.mark.django_db(transaction=True)
def test_parallel_deals_get_distinct_numbers_without_gaps(monkeypatch):
    """Четыре сделки одновременно: номера 1–4 без повторов и пропусков. Между чтением и записью счётчика — пауза,
    чтобы без блокировки потоки гарантированно прочитали одно значение (мутационная проверка)."""
    DealNumberCounter.objects.create(year=_year(), last_value=0)
    original_save = DealNumberCounter.save

    def slow_save(self, *args, **kwargs):
        time.sleep(0.3)
        return original_save(self, *args, **kwargs)

    monkeypatch.setattr(DealNumberCounter, "save", slow_save)
    count = 4
    barrier = threading.Barrier(count)
    results, errors = [None] * count, []
    threads = [threading.Thread(target=_create_in_thread, args=(results, errors, i, barrier)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert not errors, errors
    assert sorted(results) == [1, 2, 3, 4]
    assert DealNumberCounter.objects.get(year=_year()).last_value == 4


@pytest.mark.django_db(transaction=True)
def test_0008_numbers_old_deals_by_creation_order_and_sets_the_counter():
    """Миграция 0008 на данных: старые сделки получают NNN по порядку создания в году, проект — префикс ПР."""
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate([("sales", "0007_deal_number_process_auto_send")])
    old = executor.loader.project_state([("sales", "0007_deal_number_process_auto_send")]).apps
    OldDeal = old.get_model("sales", "Deal")
    Stage = old.get_model("sales", "DealStage")
    first = OldDeal.objects.create(title="старая 1")
    # Транзакционный тест до этого мог очистить справочник стадий — нужная стадия создаётся, если её нет.
    signed, _ = Stage.objects.get_or_create(code="CONTRACT_SIGNED", defaults={"name": "Договор подписан"})
    second = OldDeal.objects.create(title="старая 2", stage=signed)

    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate([("sales", "0008_backfill_deal_numbers")])
    at_0008 = executor.loader.project_state([("sales", "0008_backfill_deal_numbers")]).apps
    Deal8 = at_0008.get_model("sales", "Deal")

    assert Deal8.objects.get(pk=first.pk).number == f"ЗВ-{_year()}-001"
    assert Deal8.objects.get(pk=second.pk).number == f"ПР-{_year()}-002"
    assert at_0008.get_model("sales", "DealNumberCounter").objects.get(year=_year()).last_value == 2

    _migrate_to_latest()
    assert _deal().number == f"RQ-{_year()}-003"


def _migrate_to_latest():
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.mark.django_db(transaction=True)
def test_0016_marks_existing_projects_by_their_number():
    """Миграция 0016: стадия номера — полем; существующие проекты (`ПР-…`) отмечены, заявки — нет."""
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate([("sales", "0015_official_signing")])
    old = executor.loader.project_state([("sales", "0015_official_signing")]).apps
    OldDeal = old.get_model("sales", "Deal")
    request = OldDeal.objects.create(title="заявка", number=f"ЗВ-{_year()}-901")
    project = OldDeal.objects.create(title="проект", number=f"ПР-{_year()}-902")

    _migrate_to_latest()

    assert Deal.objects.get(pk=request.pk).is_project is False
    assert Deal.objects.get(pk=project.pk).is_project is True


@pytest.mark.django_db
def test_texts_that_say_request_carry_the_request_number_of_a_project():
    """NUM-TAILS: уведомления и строка «Заявка» в КП у проекта (`Deal.number` — PRJ) несут номер заявки, не проекта."""
    from datetime import timedelta
    from unittest.mock import patch

    from accounts.models import CustomUser
    from crm.models import CalcTask
    from crm.services import assignment, calc_tasks
    from crm.services.documents.rt_documents import quote_request_number
    from notifications.models import Notification
    from notifications.signals import notify_new_request
    from notifications.text_format import request_ref

    deal = _deal()
    request_number = deal.number
    transition_deal_stage(deal, DealStageCode.CLOSED_WON, validate_fsm=False)
    deal.refresh_from_db()
    assert deal.number != request_number

    assert request_ref(deal) == request_number
    assert quote_request_number(deal) == request_number

    user = CustomUser.objects.create_user(username="seller-tails", email="seller-tails@example.test", password="x")
    assignment._notify_assignee(deal, user)
    assert request_number in Notification.objects.get(user=user, event_code="deal.assigned").message
    assert deal.number not in Notification.objects.get(user=user, event_code="deal.assigned").message

    task = CalcTask(letter_number="IN-1", due=timezone.now() + timedelta(days=1))
    subject = calc_tasks._subject(deal, task, False)
    pk = calc_tasks._notify(user.pk, deal, task, title="Задание на расчёт", message=subject, code=calc_tasks.ASSIGNED)
    message = Notification.objects.get(pk=pk).message
    assert request_number in message and deal.number not in message

    # без номера (старая запись) — как раньше, подпись из `deal_ref`
    old = _deal("Насосы")
    Deal.objects.filter(pk=old.pk).update(number="", number_seq=None, number_year=None)
    old.refresh_from_db()
    assert request_ref(old) == "Насосы"

    with (
        patch("crm.services.deal_recipients.deal_event_recipients", return_value=[user.pk]),
        patch("notifications.signals.notify_new_rfq_by_email"),
        patch("notifications.signals.push_notification_ws"),
    ):
        deal.company = Company.objects.create(name="Buyer")  # a request always has a client
        notify_new_request(deal)
    team = Notification.objects.get(user=user, event_code="rfq.new").message
    assert request_number in team and deal.number not in team

"""ИМП-2А (ADR-0034 §3, §6): окно проверки импорта — отметки строк, «уже есть» только по точной паре «изготовитель +
артикул», правка на месте, применение с началом `import`, завершённый импорт только для чтения, отмена закрыта,
если созданное использовано."""

from __future__ import annotations

import time
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from ai.models import ImportDraft, ImportDraftRow
from ai.services import review
from parties.models import CompanyType
from rest_framework.test import APIClient

from catalog.models import Manufacturer, Product, ProductStatus, SupplierOffer
from core.models import FieldOrigin
from core.tests.rights import grant_all_rights

pytestmark = pytest.mark.django_db

IMPORT_ID = uuid.UUID("5b9d2f10-7c3e-4a68-8e41-0a1f6d3c9b27")


@pytest.fixture(autouse=True)
def _lookups():
    from catalog.models import StockStatus
    from master_data.models import Currency, UnitOfMeasure

    Currency.objects.get_or_create(code="UZS", defaults={"name": "Сум", "symbol": "сўм"})
    StockStatus.objects.get_or_create(code="IN_STOCK", defaults={"name": "В наличии"})
    ProductStatus.objects.get_or_create(code="DRAFT", defaults={"name": "Черновик"})
    UnitOfMeasure.objects.get_or_create(code="PCS", defaults={"name": "шт"})


@pytest.fixture(autouse=True)
def _clean_cache():
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def admin(user_factory):
    return grant_all_rights(user_factory(email="boss@example.com", username="boss", is_superuser=True))


@pytest.fixture
def client(admin):
    api = APIClient()
    api.force_authenticate(admin)
    return api


@pytest.fixture
def supplier(company_factory):
    company = company_factory(name="Plant", inn="720000001")
    company.types.add(CompanyType.objects.get_or_create(code="MANUFACTURER", defaults={"name": "Изготовитель"})[0])
    return company


def row(name="Реле", brand="Siemens", mpn="S-1", price="10", origin="document", **extra):
    values = {
        "Наименование": name,
        "Бренд": brand,
        "Артикул производителя": mpn,
        "Цена": price,
        "Валюта": "UZS",
        **extra,
    }
    return {"origin": origin, "values": values}


def make_draft(*rows, state=ImportDraft.STATE_REVIEW, type_code="price_list"):
    draft = ImportDraft.objects.create(
        import_id=IMPORT_ID,
        number="IMP-2026-0007",
        state=state,
        proposed_type_code=type_code,
        file_name="price.xlsx",
        file_sha256="a" * 64,
        source_kind="platform",
        author_kind="employee",
        author_ref=5,
        rows_count=len(rows),
    )
    for position, data in enumerate(rows, start=1):
        ImportDraftRow.objects.create(draft=draft, position=position, data=data)
    return draft


def url(suffix=""):
    return f"/api/v1/ai/imports/{IMPORT_ID}/{suffix}"


def card(name, brand, mpn):
    maker, _ = Manufacturer.objects.get_or_create(name=brand)
    return Product.objects.create(name=name, brand=maker, manufacturer_part_number=mpn)


def test_review_marks_origin_and_failed_checks(client):
    make_draft(
        row(),
        row(name="", mpn="S-2"),
        row(price="abc", mpn="S-3", origin="proposed"),
        row(mpn="S-4", price="10", **{"Количество": "3", "Сумма": "31"}),
    )

    body = client.get(url("review/")).json()

    assert body["editable"] is True and body["can_apply"] is True
    assert [r["problems"] for r in body["rows"]] == [[], ["name_missing"], ["price_invalid"], ["sum_mismatch"]]
    assert [r["origin"] for r in body["rows"]][:3] == ["document", "document", "proposed"]
    assert body["counts"] == {
        "rows": 4,
        "proposed": 1,
        "problems": 3,
        "exists": 0,
        "similar": 0,
        "accepted": 3,
        "units_missing": 0,
        "matched": 0,
    }


def test_exists_only_on_exact_manufacturer_and_article_pair(client):
    found = card("Реле Siemens", "Siemens", "S-1")
    card("Реле Siemens", "Siemens", "S-1X")  # двойник названия, другой артикул
    card("Реле Siemens", "Schneider", "S-9")  # тот же артикул у другого изготовителя не нужен: S-9 только у Schneider
    make_draft(
        row(name="Реле Siemens", mpn="S-1"), row(name="Реле Siemens", mpn="S-9"), row(name="Реле Siemens", mpn="")
    )

    assert [r["match"] for r in client.get(url("review/")).json()["rows"]] == [
        None
    ] * 3  # чтение окна подбор не считает
    review.fill_matches(IMPORT_ID)
    rows = client.get(url("review/")).json()["rows"]

    assert rows[0]["match"]["status"] == "exists" and rows[0]["match"]["product"]["id"] == found.pk
    # Siemens + S-9: пары нет (S-9 у Schneider) — «новая», двойники названий только «похожие»
    assert rows[1]["match"]["status"] == "new" and rows[1]["match"]["product"] is None
    assert rows[1]["match"]["similar"], "похожие по названию предлагаются отдельно"
    assert rows[2]["match"]["status"] == "new"


def test_compare_shows_differing_fields(client):
    product = card("Реле старое", "Siemens", "S-1")
    draft = make_draft(row(name="Реле новое"))
    row_id = draft.rows.get().pk

    body = client.get(url(f"rows/{row_id}/compare/") + f"?product_id={product.pk}").json()

    by_field = {f["field"]: f for f in body["fields"]}
    assert by_field["name"]["differs"] is True and by_field["mpn"]["differs"] is False


def test_edit_row_in_place_remembers_the_edit_and_keeps_the_proposed_mark(client):
    draft = make_draft(row(origin="proposed", price="abc"))
    row_id = draft.rows.get().pk

    body = client.patch(url(f"rows/{row_id}/"), {"values": {"Цена": "12,5"}}, format="json").json()

    assert body["origin"] == "proposed" and body["accepted"] is True and body["edited"] == ["Цена"]
    assert body["problems"] == []
    assert draft.rows.get().data["values"]["Цена"] == "12,5"


def test_add_and_delete_row_and_accept_all(client):
    draft = make_draft(row(origin="proposed"), row(mpn="S-2", origin="proposed"))

    added = client.post(url("rows/"), {"values": {"Наименование": "Контактор"}}, format="json")
    assert added.status_code == 201 and added.json()["origin"] == "manual" and added.json()["position"] == 3
    assert client.post(url("accept/"), {}, format="json").json() == {"accepted": 2}
    first = draft.rows.get(position=1).pk
    assert client.delete(url(f"rows/{first}/")).status_code == 204

    draft.refresh_from_db()
    assert draft.rows_count == 2 and draft.proposals_count == 1


def test_unreadable_and_closed_imports_are_not_editable(client):
    draft = make_draft(row(), state=ImportDraft.STATE_APPLIED)
    row_id = draft.rows.get().pk

    response = client.patch(url(f"rows/{row_id}/"), {"values": {"Цена": "1"}}, format="json")

    assert response.status_code == 409 and response.json()["detail"] == "import_closed"
    assert client.get(url("review/")).json()["editable"] is False


def test_apply_creates_cards_and_prices_with_import_origin_and_is_idempotent(client, supplier):
    make_draft(row(mpn="S-1"), row(mpn="S-2", price="20"))
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")

    first = client.post(url("apply/"))
    second = client.post(url("apply/"))

    assert first.status_code == 200 and first.json()["state"] == "applied"
    assert second.json() == first.json()
    assert Product.objects.count() == 2 and SupplierOffer.objects.count() == 2
    product = Product.objects.get(manufacturer_part_number="S-2")
    assert (product.origin_kind, product.origin_ref) == ("import", {"import_id": str(IMPORT_ID)})
    assert FieldOrigin.objects.filter(record_type="catalog.supplieroffer", field="base_price", value="20.00").exists()
    assert client.get(url("review/")).json()["editable"] is False


def test_apply_names_the_reason_for_each_skipped_row(client, supplier):
    """G5: строка с неизвестным наличием пропущена, а в ответе `apply` есть её номер и настоящая причина (код и значение)."""
    make_draft(row(mpn="S-1"), row(mpn="S-2", **{"Наличие": "нет такого статуса"}))
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")

    body = client.post(url("apply/")).json()

    assert body["state"] == "applied"
    assert body["result"]["skipped"] == 1 and body["result"]["created"] == 1
    [error] = body["result"]["errors"]
    assert error["row"] and error["message"].startswith("UNKNOWN_STOCK_STATUS:")
    assert "НЕТ ТАКОГО СТАТУСА" in error["message"]


@pytest.fixture
def queue(monkeypatch):
    """Фоновая задача записывается, а не уходит в брокер: тест сам запускает её тело (`run_job`) там, где нужен итог."""
    from ai import tasks

    sent = []
    monkeypatch.setattr(tasks.run_import_job, "apply_async", lambda args, task_id: sent.append((args, task_id)))
    return sent


def run_job(sent, admin, index=-1):
    from ai.services import import_jobs

    (kind, import_id, _user, *_type), _task = sent[index]
    return import_jobs.run(kind, uuid.UUID(import_id), admin)


def start(client, kind):
    response = client.post(url("jobs/"), {"kind": kind}, format="json")
    assert response.status_code == 202, response.content
    return response.json()["task_id"]


def test_check_names_the_reason_per_row_before_apply_and_writes_nothing(client, admin, supplier, queue):
    """Gap 5: «Проверить» называет причину по строке окна (id строки), годные строки не блокирует; ни карточек, ни цен, ни
    состояния черновика (мутация: убрать `dry_run=True` — карточки появятся, тест краснеет)."""
    draft = make_draft(row(mpn="S-1"), row(mpn="S-2", **{"Наличие": "нет такого статуса"}))
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")

    start(client, "check")
    outcome = run_job(queue, admin)

    assert outcome["status"] == "success" and outcome["kind"] == "check"
    body = outcome["payload"]
    bad = draft.rows.get(position=2)
    [found] = body["rows"]
    assert found["row_id"] == str(bad.pk) and found["errors"][0].startswith("UNKNOWN_STOCK_STATUS:")
    assert body["report"]["dry_run"] is True and body["report"]["created"] == 1 and body["report"]["skipped"] == 1
    assert Product.objects.count() == 0 and SupplierOffer.objects.count() == 0
    draft.refresh_from_db()
    assert draft.state == ImportDraft.STATE_REVIEW
    start(client, "apply")
    assert run_job(queue, admin)["payload"]["result"]["created"] == 1  # годная применяется, ошибочная пропущена


def test_check_needs_a_supplier_and_a_price_list(client, admin, queue):
    make_draft(row())
    start(client, "check")
    assert run_job(queue, admin) == {"status": "error", "kind": "check", "message": "SUPPLIER_REQUIRED"}


def test_job_answers_at_once_and_refuses_what_is_not_a_price_list(client, queue):
    make_draft(row(), type_code="request")
    response = client.post(url("jobs/"), {"kind": "check"}, format="json")
    assert response.status_code == 422 and queue == []
    assert client.post(url("jobs/"), {"kind": "nonsense"}, format="json").status_code == 422


def test_long_price_applies_in_the_background_as_the_synchronous_path_would(client, admin, supplier, queue):
    """Прайс в 300+ строк: задача доходит до итога и пишет то же, что синхронный `review.apply`; проверка до этого
    ничего не пишет."""
    make_draft(*[row(name=f"Реле {n}", mpn=f"S-{n}") for n in range(320)])
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")

    start(client, "check")
    checked = run_job(queue, admin)["payload"]
    assert checked["report"]["created"] == 320 and checked["rows"] == []
    assert Product.objects.count() == 0

    start(client, "apply")
    applied = run_job(queue, admin)
    assert applied["status"] == "success" and applied["payload"]["state"] == "applied"
    assert applied["payload"]["result"]["created"] == 320
    assert Product.objects.count() == 320 and SupplierOffer.objects.count() == 320


def test_failed_apply_writes_nothing_and_can_be_started_again(client, admin, supplier, queue, monkeypatch):
    """Отказ даёт причину и ничего не записывает; после него запуск возможен снова, итог тот же."""
    make_draft(row(mpn="S-1"))
    start(client, "apply")
    assert run_job(queue, admin)["message"] == "SUPPLIER_REQUIRED"
    assert Product.objects.count() == 0 and SupplierOffer.objects.count() == 0

    fake(monkeypatch, ready=True, error=True)  # первая работа завершилась отказом: шапку снова можно править
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")
    start(client, "apply")
    assert len(queue) == 2  # после отказа повтор ставится заново
    assert run_job(queue, admin)["payload"]["result"]["created"] == 1


class FakeResult:
    """Состояние задачи в хранилище результатов: `state` — PENDING/PROGRESS/SUCCESS, `info` — метка хода."""

    revoked = 0

    def __init__(self, ready=False, error=False, state="PENDING", info=None, value=None):
        self._ready, self.state, self.info = ready, state, info
        self.result = value if value is not None else ({"status": "error"} if error else None)
        self.status = state

    def ready(self):
        return self._ready

    def failed(self):
        return False

    def revoke(self):
        FakeResult.revoked += 1

    def forget(self):
        pass


def fake(monkeypatch, **kwargs):
    monkeypatch.setattr("ai.services.import_jobs.AsyncResult", lambda task_id: FakeResult(**kwargs))


def test_second_apply_while_the_first_runs_queues_nothing_more(client, queue, monkeypatch):
    """Повторное «Создать», пока первое идёт, возвращает ту же задачу и второй записи не создаёт (мутация: убрать
    ранний возврат в `enqueue` — в очереди окажутся две задачи, тест краснеет)."""
    make_draft(row())
    fake(monkeypatch, ready=False, state="PROGRESS", info={"beat": time.time()})

    first = start(client, "apply")
    second = start(client, "apply")

    assert first == second and len(queue) == 1


def test_newest_check_wins_and_the_older_is_revoked(client, queue, monkeypatch):
    make_draft(row())
    FakeResult.revoked = 0
    fake(monkeypatch, ready=False, state="PROGRESS", info={"beat": time.time()})

    first = start(client, "check")
    second = start(client, "check")

    assert first != second and len(queue) == 2 and FakeResult.revoked == 1


def test_job_status_is_read_by_anyone_who_sees_the_import_not_only_the_one_who_started_it(
    client, admin, supplier, queue, monkeypatch, user_factory
):
    """Второй сотрудник, которому виден импорт, видит ту же работу; посторонний без права — отказ; чужой импорт — 404."""
    make_draft(row())
    task_id = start(client, "check")
    done = {"status": "success", "kind": "check", "payload": {"rows": []}}
    fake(monkeypatch, ready=True, state="SUCCESS", value=done)

    other = APIClient()
    other.force_authenticate(user_factory(email="second@example.com", username="second", is_superuser=True))
    body = other.get(url(f"jobs/{task_id}/")).json()
    assert body["result"] == done

    stranger = APIClient()
    stranger.force_authenticate(user_factory(email="nobody@example.com", username="nobody"))
    assert stranger.get(url(f"jobs/{task_id}/")).status_code == 403
    assert client.get(url("jobs/import-check-ffffffff-0000-4000-8000-000000000000-abcdef01/")).status_code == 404


def test_lost_job_is_failed_with_a_reason_and_can_be_started_again(client, queue, monkeypatch):
    """Задача, что не началась за срок или перестала отмечать ход, — `JOB_LOST`, а не вечное «идёт»; повтор сразу возможен
    (мутация: убрать проверку срока в `lost` — опрос вечно «идёт», тест краснеет)."""
    from ai.models import ImportTask
    from ai.services import import_jobs
    from django.utils import timezone

    make_draft(row())
    task_id = start(client, "apply")

    fake(monkeypatch, ready=False, state="PENDING")  # поставлена и ждёт
    assert client.get(url(f"jobs/{task_id}/")).json()["result"] is None
    lost_at = timezone.now() - import_jobs.START_GRACE - timedelta(seconds=5)
    ImportTask.objects.filter(celery_task_id=task_id).update(created_at=lost_at)
    assert client.get(url(f"jobs/{task_id}/")).json()["restarted"] is True  # первая потеря — один автоперезапуск
    assert len(queue) == 2
    monkeypatch.setattr(import_jobs, "RESTART_SETTLE", 0)
    ImportTask.objects.filter(celery_task_id=task_id).update(created_at=lost_at)
    assert client.get(url(f"jobs/{task_id}/")).json()["result"]["message"] == "JOB_LOST"  # вторая подряд — отказ
    assert len(queue) == 2
    assert start(client, "apply") == task_id and len(queue) == 3  # потерянную можно запустить снова

    fake(monkeypatch, ready=False, state="PROGRESS", info={"beat": time.time()})
    assert client.get(url(f"jobs/{task_id}/")).json()["result"] is None  # идёт


def test_restarted_job_keeps_the_type_it_was_started_with(client, queue, monkeypatch):
    """Автоперезапуск потерянной задачи передаёт тип запуска: сменили тип между потерей и перезапуском — работа отказывает
    `type_changed` (мутация: перезапуск без `expected_type` — тест краснеет)."""
    from ai.models import ImportTask
    from ai.services import import_jobs
    from django.utils import timezone

    make_draft(row())
    task_id = start(client, "apply")
    fake(monkeypatch, ready=False, state="PENDING")
    lost_at = timezone.now() - import_jobs.START_GRACE - timedelta(seconds=5)
    ImportTask.objects.filter(celery_task_id=task_id).update(created_at=lost_at)
    assert client.get(url(f"jobs/{task_id}/")).json()["restarted"] is True
    first, again = queue[0][0], queue[-1][0]
    assert again[-1] == first[-1], (first, again)  # тот же тип запуска, что и у первой постановки


def test_job_without_a_known_launch_type_is_not_restarted(client, queue, monkeypatch):
    from ai.models import ImportTask
    from ai.services import import_jobs
    from django.core.cache import cache
    from django.utils import timezone

    make_draft(row())
    task_id = start(client, "apply")
    cache.delete(f"import-type:{task_id}")
    fake(monkeypatch, ready=False, state="PENDING")
    ImportTask.objects.filter(celery_task_id=task_id).update(
        created_at=timezone.now() - import_jobs.START_GRACE - timedelta(seconds=5)
    )
    assert client.get(url(f"jobs/{task_id}/")).json()["result"]["message"] == "JOB_LOST"
    assert len(queue) == 1


def test_redelivery_after_a_worker_loss_writes_once(client, admin, supplier, queue):
    """Воркер потерян посреди работы, сообщение выдано снова: применение под блокировкой, вторая доставка отдаёт прежний
    итог и ничего не дописывает."""
    from ai.tasks import run_import_job

    assert run_import_job.acks_late and run_import_job.reject_on_worker_lost
    make_draft(row(mpn="S-1"), row(mpn="S-2"))
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")
    start(client, "apply")
    first = run_job(queue, admin)
    again = run_job(queue, admin)
    assert first["payload"]["result"]["created"] == 2
    assert again == first
    assert Product.objects.count() == 2 and SupplierOffer.objects.count() == 2


def test_stale_check_leaves_early_and_writes_nothing(client, admin, supplier, queue, monkeypatch):
    """Устаревшая проверка не доходит до конца: на отметке хода видит, что запущена более поздняя, и выходит с откатом
    (мутация: не проверять `is_latest_check` в отметке — проверка идёт до конца, тест краснеет)."""
    from ai.services import import_jobs
    from django.core.cache import cache

    make_draft(*[row(name=f"Реле {n}", mpn=f"S-{n}") for n in range(1200)])
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")
    old = start(client, "check")
    newer = start(client, "check")
    assert cache.get(f"import-check:{IMPORT_ID}") == newer

    class Task:
        def __init__(self, task_id):
            self.request = type("R", (), {"id": task_id})()
            self.beats = 0

        def update_state(self, **_):
            self.beats += 1

    stale = Task(old)
    assert import_jobs.run("check", IMPORT_ID, admin, task=stale)["message"] == "SUPERSEDED"
    assert stale.beats == 0 and Product.objects.count() == 0  # вышла сразу, ничего не считала

    # отметка хода посреди прогона: сначала «последняя», потом нет — выход на втором же отсчёте, не на 1200 строках
    answers = iter([True, False])
    monkeypatch.setattr(import_jobs, "is_latest_check", lambda *_: next(answers, False))
    middle = Task(old)
    outcome = import_jobs.run("check", IMPORT_ID, admin, task=middle)
    assert outcome["message"] == "SUPERSEDED"
    assert 0 < middle.beats < 3 and Product.objects.count() == 0


def test_edit_while_applying_is_refused_at_once_not_after_the_lock(client, queue, monkeypatch):
    """Пока идёт запись, правка строки и отмена отвечают 409 сразу; чтение и сама запись не страдают."""
    draft = make_draft(row())
    start(client, "apply")
    fake(monkeypatch, ready=False, state="PROGRESS", info={"beat": time.time()})
    row_id = draft.rows.get().pk
    refused = client.patch(url(f"rows/{row_id}/"), {"values": {"Цена": "12"}}, format="json")
    assert (refused.status_code, refused.json()["detail"]) == (409, "import_applying")
    assert client.post(url("cancel/")).status_code == 409
    assert client.get(url("review/")).status_code == 200
    fake(
        monkeypatch, ready=True, state="SUCCESS", value={"status": "success"}
    )  # запись кончилась — правка снова возможна
    assert client.patch(url(f"rows/{row_id}/"), {"values": {"Цена": "12"}}, format="json").status_code == 200


def test_apply_needs_a_supplier(client):
    make_draft(row())
    # поставщик не выбран: цены без владельца не создаются
    assert client.post(url("apply/")).status_code == 422


def test_apply_without_a_supplier_says_which_thing_is_missing_not_that_rights_are_missing(client):
    """Без поставщика ответ — «Выберите поставщика» (`SUPPLIER_REQUIRED`), а не «нет прав» пути продавца."""
    make_draft(row())
    response = client.post(url("apply/"))
    assert (response.status_code, response.json()["detail"]) == (422, "SUPPLIER_REQUIRED")


def test_applied_event_names_the_author_of_the_draft_even_when_someone_else_applies_it(client, supplier):
    """Итог для реестра EDS: автор в событии — автор импорта (так реестр узнаёт «своё»); применил его снабжение."""
    from integration.tests import bus_support

    make_draft(row(mpn="S-1"))
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")

    assert client.post(url("apply/")).status_code == 200

    events = [e for e in bus_support.published() if e["type"] == "uz.railtech.erp.import.applied.v1"]
    assert [e["data"]["author_ref"] for e in events] == [5]


def test_cancel_removes_unused_import_records_and_keeps_the_journal(client, supplier):
    make_draft(row())
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")
    client.post(url("apply/"))
    journal = FieldOrigin.objects.count()

    response = client.post(url("cancel/"))

    assert response.status_code == 200 and response.json()["state"] == "cancelled", response.json()
    assert Product.objects.count() == 0 and SupplierOffer.objects.count() == 0
    assert FieldOrigin.objects.count() == journal


def _cancelled_events():
    from integration.tests import bus_support

    return [e["data"] for e in bus_support.published() if e["type"] == "uz.railtech.erp.import.cancelled.v1"]


def test_cancel_reaches_the_register_with_who_cancelled_and_the_removed_records(client, supplier, admin):
    """Реестр EDS узнаёт об отмене по событию: автор черновика, кто отменил, какие записи (вид и id) удалены."""
    from integration.models import CrmUserMapping

    CrmUserMapping.objects.create(user=admin, crm_user_id=9)  # отменяет не автор черновика (5), а снабжение
    make_draft(row(mpn="S-1"))
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")
    client.post(url("apply/"))
    ids = {("catalog_item", str(Product.objects.get().pk)), ("supplier_price", str(SupplierOffer.objects.get().pk))}

    assert client.post(url("cancel/")).status_code == 200

    (event,) = _cancelled_events()
    assert (event["author_ref"], event["cancelled_by"]) == (5, 9)
    assert event["cancelled_at"]
    assert {(r["kind"], r["id"]) for r in event["removed_records"]} == ids
    assert not Product.objects.exists() and not SupplierOffer.objects.exists()
    # повторная отмена — тот же итог без второго события
    assert client.post(url("cancel/")).status_code == 200
    assert len(_cancelled_events()) == 1


def test_cancel_event_names_only_deleted_records_not_the_existing_card_the_import_updated(client, supplier):
    """Прайс обновил чужую карточку по паре «изготовитель + артикул»: отмена её не удаляет и в событии её нет —
    иначе реестр потерял бы ссылку на живую запись."""
    existing = card("Реле Siemens", "Siemens", "S-1")
    make_draft(row(mpn="S-1"), row(name="Новое", mpn="S-2"))
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")
    client.post(url("apply/"))

    assert client.post(url("cancel/")).status_code == 200

    (event,) = _cancelled_events()
    removed = {(r["kind"], r["id"]) for r in event["removed_records"]}
    assert ("catalog_item", str(existing.pk)) not in removed
    assert Product.objects.filter(pk=existing.pk).exists()
    created = [r for r in event["removed_records"] if r["kind"] == "catalog_item"]
    assert len(created) == 1 and created[0]["id"] != str(existing.pk)


def test_refused_cancel_publishes_nothing(client, supplier):
    """Отмена закрыта (опубликованная карточка) — реестр не узнаёт о ней, запись остаётся «Завершён»."""
    from integration.tests import bus_support

    make_draft(row())
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")
    client.post(url("apply/"))
    published, _ = ProductStatus.objects.get_or_create(code="PUBLISHED", defaults={"name": "Опубликован"})
    Product.objects.update(status=published)

    assert client.post(url("cancel/")).status_code == 409
    assert not [e for e in bus_support.published() if e["type"] == "uz.railtech.erp.import.cancelled.v1"]


def test_cancel_is_closed_when_a_created_price_is_used_in_a_quote(client, supplier):
    from sales.models import Quote, QuoteItem

    make_draft(row())
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")
    client.post(url("apply/"))
    offer = SupplierOffer.objects.get()
    from crm.models import Deal, DealStage

    stage = DealStage.objects.first()
    deal = Deal.objects.create(company=supplier, stage=stage, title="Сделка")
    quote = Quote.objects.create(deal=deal, version=1, total_incl_vat=Decimal("0"))
    QuoteItem.objects.create(
        quote=quote, display_type="ITEM", quantity=1, position=1, offer=offer, product=offer.product
    )

    response = client.post(url("cancel/"))

    assert response.status_code == 409 and response.json()["detail"] == "import_in_use"
    assert {u["kind"] for u in response.json()["used"]} == {"quote_line"}
    assert SupplierOffer.objects.count() == 1 and Product.objects.count() == 1
    assert ImportDraft.objects.get().state == "applied"


def test_cancel_is_closed_for_a_published_card(client, supplier):
    make_draft(row())
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")
    client.post(url("apply/"))
    published, _ = ProductStatus.objects.get_or_create(code="PUBLISHED", defaults={"name": "Опубликован"})
    Product.objects.update(status=published)

    assert client.post(url("cancel/")).status_code == 409
    assert Product.objects.count() == 1


def test_confirm_type_rereads_when_there_were_no_rows(client, monkeypatch):
    from ai.services import imports

    jobs = []
    monkeypatch.setattr(imports, "enqueue_parse", jobs.append)
    make_draft(type_code=None)

    from django.test import TestCase  # noqa: F401  (on_commit в pytest-django выполняется захватом ниже)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("django.db.transaction.on_commit", lambda fn, *a, **k: fn())
        body = client.put(url("type/"), {"type_code": "request"}, format="json").json()

    assert body["type"]["confirmed"] == "request" and body["state"] == "parsing"
    assert jobs == [IMPORT_ID]
    assert client.put(url("type/"), {"type_code": "other"}, format="json").status_code in (409, 422)


def test_roles_without_supply_or_prices_are_refused(user_factory):
    make_draft(row())
    api = APIClient()
    api.force_authenticate(user_factory(email="x@example.com", username="x"))

    assert api.get(url("review/")).status_code == 403
    assert review.effective_type(ImportDraft.objects.get()) == "price_list"


def test_product_provenance_shows_beginning_and_previous_values(client, supplier):
    make_draft(row(mpn="S-1"))
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")
    client.post(url("apply/"))
    product = Product.objects.get()

    body = client.get(f"/api/v1/catalog/products/{product.pk}/provenance/").json()

    assert body["beginning"]["kind"] == "import" and body["beginning"]["ref"] == {"import_id": str(IMPORT_ID)}
    name = next(f for f in body["fields"] if f["field"] == "name")
    assert name["current"]["origin"]["ref"] == {"import_id": str(IMPORT_ID)} and name["current"]["how"] == "document"
    assert body["prices"] and body["prices"][0]["fields"]
    # ссылки на справочники — словами, а не номерами строк справочника
    brand = next(f for f in body["fields"] if f["field"] == "brand")
    assert brand["current"]["value"] == str(product.brand) == "Siemens"
    owner = next(f for f in body["prices"][0]["fields"] if f["field"] == "supplier")
    assert owner["current"]["value"] == str(supplier)


def test_provenance_shows_lookup_names_without_codes_and_the_approver_by_name(client, supplier, admin):
    """Справочник — названием без кода в скобках; «Кто утвердил» — имя сотрудника, а не номер пользователя."""
    make_draft(row(mpn="S-1"))
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")
    client.post(url("apply/"))
    product = Product.objects.get()
    admin.first_name, admin.last_name = "Анна", "Каримова"
    admin.save()
    for field, approver in (("name", str(admin.pk)), ("brand", "999999")):  # у второго сотрудника с таким номером нет
        last = FieldOrigin.objects.filter(record_type="catalog.product", record_id=str(product.pk), field=field).last()
        FieldOrigin.objects.create(
            record_type=last.record_type,
            record_id=last.record_id,
            field=field,
            value=last.value,
            how=last.how,
            origin_kind=last.origin_kind,
            origin_ref=last.origin_ref,
            author_kind=last.author_kind,
            author_ref=last.author_ref,
            approved_by=approver,
        )

    body = client.get(f"/api/v1/catalog/products/{product.pk}/provenance/").json()

    fields = {f["field"]: f["current"] for f in body["fields"]}
    assert fields["name"]["approved_by"] == "Анна Каримова"
    assert fields["brand"]["approved_by"] is None
    shown = [f["current"]["value"] for f in body["fields"] + body["prices"][0]["fields"]]
    assert not [
        v for v in shown if isinstance(v, str) and v.endswith(")") and "(" in v and v.rsplit("(", 1)[1][:-1].isupper()
    ]
    uom = [f for f in body["fields"] + body["prices"][0]["fields"] if f["field"] in ("uom", "currency")]
    assert uom and all("(" not in str(f["current"]["value"]) for f in uom)


def test_provenance_of_an_imported_card_names_the_person_without_a_manual_approver(client, supplier, admin):
    """Карточка, созданная импортом: в журнале `approved_by` пуст, но человек известен по `author.ref` — «Кто» и «Кто
    утвердил» называют его по имени, а не словом «Сотрудник»."""
    make_draft(row(mpn="S-1"))
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")
    client.post(url("apply/"))
    product = Product.objects.get()
    admin.first_name, admin.last_name = "Анна", "Каримова"
    admin.save()
    journal = FieldOrigin.objects.filter(record_type="catalog.product", record_id=str(product.pk))
    assert journal.exists() and not journal.exclude(approved_by="").exists()

    body = client.get(f"/api/v1/catalog/products/{product.pk}/provenance/").json()

    assert body["beginning"]["author"]["name"] == "Анна Каримова"
    for field in body["fields"] + body["prices"][0]["fields"]:
        assert field["current"]["author"]["name"] == "Анна Каримова"
        assert field["current"]["approved_by"] == "Анна Каримова"


def test_review_header_carries_the_supplier_name_for_the_closed_window(client, supplier):
    """Название поставщика приходит с шапкой: после перезагрузки и в «Только просмотр» его не восстановить из разбора."""
    make_draft(row())
    assert client.get(url("review/")).json()["header"].get("supplier_name") is None
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")
    assert client.get(url("review/")).json()["header"]["supplier_name"] == supplier.name


# ───────────────────────────── review fixes (IMP-2A) ─────────────────────────────


def test_apply_saves_only_accepted_rows_and_drops_unaccepted_proposals(client, supplier):
    make_draft(row(mpn="S-1"), row(name="Предложено", mpn="S-77", origin="proposed"))
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")

    assert client.post(url("apply/")).status_code == 200

    assert list(Product.objects.values_list("manufacturer_part_number", flat=True)) == ["S-1"]
    assert SupplierOffer.objects.count() == 1


def test_apply_takes_a_proposal_once_it_is_accepted(client, supplier):
    make_draft(row(mpn="S-1"), row(name="Предложено", mpn="S-77", origin="proposed"))
    client.post(url("accept/"), {}, format="json")
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")

    assert client.post(url("apply/")).status_code == 200

    assert sorted(Product.objects.values_list("manufacturer_part_number", flat=True)) == ["S-1", "S-77"]


def test_nothing_to_apply_while_only_unaccepted_proposals_remain(client, supplier):
    make_draft(row(mpn="S-77", origin="proposed"))
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")

    assert client.get(url("review/")).json()["can_apply"] is False
    assert client.post(url("apply/")).status_code == 422
    assert Product.objects.count() == 0


def _applied_card(client, supplier):
    make_draft(row())
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")
    assert client.post(url("apply/")).status_code == 200
    return Product.objects.get()


def test_cancel_is_closed_when_another_supplier_priced_the_same_card(client, supplier, company_factory):
    product = _applied_card(client, supplier)
    other = company_factory(name="Other", inn="720000002")
    SupplierOffer.objects.create(product=product, supplier=other, base_price=Decimal("9"))

    response = client.post(url("cancel/"))

    assert response.status_code == 409 and response.json()["detail"] == "import_in_use"
    assert {(u["kind"], u["model"]) for u in response.json()["used"]} == {("card_link", "catalog.supplieroffer")}
    assert SupplierOffer.objects.count() == 2 and Product.objects.count() == 1
    assert ImportDraft.objects.get().state == "applied"


def test_cancel_is_closed_for_stock_records_instead_of_a_server_error(client, supplier):
    from inventory.models import StockBalance, Warehouse

    product = _applied_card(client, supplier)
    StockBalance.objects.create(product=product, warehouse=Warehouse.objects.create(name="Основной", code="M"))

    response = client.post(url("cancel/"))

    assert response.status_code == 409 and response.json()["detail"] == "import_in_use"
    assert Product.objects.count() == 1


def test_author_without_supply_rights_opens_and_edits_own_import(user_factory):
    from integration.models import CrmUserMapping

    make_draft(row())
    author = user_factory(email="author@example.com", username="author")
    stranger = user_factory(email="stranger@example.com", username="stranger")
    CrmUserMapping.objects.create(user=author, crm_user_id=5)
    mine, other = APIClient(), APIClient()
    mine.force_authenticate(author)
    other.force_authenticate(stranger)
    row_id = str(ImportDraftRow.objects.get().pk)

    assert mine.get(url("review/")).status_code == 200
    assert mine.patch(url(f"rows/{row_id}/"), {"values": {"Цена": "11"}}, format="json").status_code == 200
    assert other.get(url("review/")).status_code == 403
    assert other.patch(url(f"rows/{row_id}/"), {"values": {"Цена": "12"}}, format="json").status_code == 403


def test_review_returns_the_recognized_header_kept_by_the_read(client):
    from ai.services import imports
    from ai.services.recognition import Recognition

    draft = make_draft(state=ImportDraft.STATE_PARSING, type_code="request")
    header = {"party": {"candidates": [{"company_id": 1, "reason": "tax_id"}]}, "tax_ids": ["720000001"]}

    imports.finish(draft.import_id, Recognition(ImportDraft.STATE_REVIEW, "request", rows=[], header=header))

    assert client.get(url("review/")).json()["recognized_header"] == header


def test_access_follows_the_same_gate_as_the_review_window(client, user_factory, monkeypatch):
    """STAND22-FIX N2: `access/` отвечает тем же правилом, что окно: чужой без снабжения — нет; снабжение без цен
    поставщика на прайсе — нет, на заявке — да; автор — да."""
    from ai import views_imports
    from integration.models import CrmUserMapping

    draft = make_draft(row())
    reader = user_factory(email="reader@example.com", username="reader")
    author = user_factory(email="author2@example.com", username="author2")
    CrmUserMapping.objects.create(user=author, crm_user_id=5)
    api_reader, api_author = APIClient(), APIClient()
    api_reader.force_authenticate(reader)
    api_author.force_authenticate(author)
    monkeypatch.setattr(views_imports, "staff_has_permission", lambda user, perms: user == reader)
    assert client.get(url("access/")).json()["can_review"] is True  # суперпользователь
    monkeypatch.setattr(views_imports, "can_view_supplier_prices", lambda user: False)

    assert api_author.get(url("access/")).json()["can_review"] is True
    assert api_reader.get(url("access/")).json()["can_review"] is False  # прайс без цен поставщика
    assert api_reader.get(url("review/")).status_code == 403  # окно отказывает так же
    draft.proposed_type_code = "request"
    draft.save()
    assert api_reader.get(url("access/")).json()["can_review"] is True
    assert client.get(f"/api/v1/ai/imports/{uuid.uuid4()}/access/").status_code == 404


def test_a_refusal_names_who_can_review_this_import(user_factory, monkeypatch):
    """WAY-OUT-3: the clerk who uploaded «Заявка клиента» and may not create a request is told who reviews it — the
    holders of the type's right, by name."""
    from ai import views_imports
    from integration.models import CrmUserMapping

    draft = make_draft(row(), type_code="request")
    clerk = user_factory(email="clerk@example.com", username="clerk")
    boss = user_factory(email="calc@example.com", username="calc", first_name="Вера", last_name="Расчётова")
    CrmUserMapping.objects.create(user=clerk, crm_user_id=5)
    api = APIClient()
    api.force_authenticate(clerk)
    monkeypatch.setattr(views_imports, "staff_has_permission", lambda user, perms: False)
    asked = []
    monkeypatch.setattr(views_imports, "holders_of", lambda perm: asked.append(perm) or [boss])

    body = api.get(url("access/")).json()

    assert body["can_review"] is False
    assert [person["name"] for person in body["who_can"]] == ["Вера Расчётова"]
    assert asked == ["quote.build"]
    assert api.get(url("review/")).status_code == 403
    draft.proposed_type_code = "price_list"
    draft.save()
    asked.clear()
    monkeypatch.setattr(views_imports, "can_view_supplier_prices", lambda user: False)
    monkeypatch.setattr(views_imports, "assigners", lambda: [clerk])
    # a price list: a holder without purchase prices cannot review, so the one who can give the right is named
    # (the author opens their own price list, so a stranger asks here)
    stranger = APIClient()
    stranger.force_authenticate(user_factory(email="other@example.com", username="other"))
    body = stranger.get(url("access/")).json()
    assert asked == ["supply.manage"] and body["who_can"][0]["assign"] is True


def test_pulse_from_the_wrapper_thread_reaches_the_task_and_never_lands_over_the_result(monkeypatch, admin):
    """Настоящая обёртка задачи с потоком: отметка из потока доходит до ЭТОЙ задачи (у Celery `request` свой на поток —
    без явного `task_id` она ушла бы в никуда), а после возврата поток остановлен и ничего поверх итога не пишет
    (мутация: убрать `task_id` в потоке — отметка перестаёт расти, тест краснеет)."""
    import threading

    from ai.services import import_jobs
    from ai.tasks import run_import_job

    monkeypatch.setattr(import_jobs, "BEAT_EVERY", 0.05)
    task_id = f"import-apply-pulse-{uuid.uuid4()}"  # свежий id: в Redis от прошлых прогонов ничего не остаётся
    seen = {}

    def slow(kind, import_id, user, task=None, tally=None, expected_type=None):
        result = run_import_job.AsyncResult(task_id)
        seen["first"] = result.info["beat"]
        time.sleep(0.5)
        seen["state"], seen["later"] = result.state, run_import_job.AsyncResult(task_id).info["beat"]
        return {"status": "success", "kind": kind, "payload": {}}

    monkeypatch.setattr(import_jobs, "run", slow)
    run_import_job.apply(args=["apply", str(IMPORT_ID), admin.pk], task_id=task_id)

    assert seen["state"] == "PROGRESS" and seen["later"] > seen["first"]  # поток отмечает ход этой задачи
    assert not [t for t in threading.enumerate() if t.name == "import-job-pulse"]
    run_import_job.backend.store_result(
        task_id, {"status": "success"}, "SUCCESS"
    )  # как это делает Celery после возврата
    time.sleep(0.3)
    assert run_import_job.AsyncResult(task_id).state == "SUCCESS"  # запоздавшая отметка итог не перетирает
    run_import_job.backend.forget(task_id)


def test_progress_counts_rows_looked_at_including_failed_ones(client, admin, supplier):
    """Прайс, где почти все строки ошибочные, тоже отмечает ход (раньше — только по успешным строкам)."""
    from ai.services import import_jobs

    make_draft(*[row(name=f"Реле {n}", mpn=f"S-{n}", **{"Наличие": "нет такого статуса"}) for n in range(1100)])
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")

    class Task:
        request = type("R", (), {"id": "import-check-x"})()
        beats = 0
        last: dict = {}

        def update_state(self, **kwargs):
            Task.beats += 1
            Task.last = kwargs["meta"]
            assert kwargs["task_id"] == "import-check-x"

    outcome = import_jobs.run("check", IMPORT_ID, admin, task=Task())
    assert outcome["payload"]["report"]["error_count"] == 1100
    # ход идёт по просмотренным строкам, хотя успешных нет: 1100 // 25 отметок с числами «N из M»; подбор «Похоже» идёт
    # отдельной фоновой задачей и в счётчик проверки не пишет (у проверки он от нуля до числа строк, без отката)
    assert Task.beats == 1100 // 25
    assert Task.last["total"] == 1100 and Task.last["done"] % 25 == 0

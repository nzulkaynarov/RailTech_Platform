"""IMPORT-REVIEW-FAST: окно проверки прайса открывается быстро на большом прайсе и каталоге, проверка и запись дают одни
числа, потерянная задача один раз запускается снова и пишет ровно один раз."""

from __future__ import annotations

import time
import uuid

import pytest
from ai.models import ImportDraft, ImportDraftRow
from ai.services import import_jobs, review
from parties.models import CompanyType
from rest_framework.test import APIClient

from catalog.models import Manufacturer, Product, ProductStatus, SupplierOffer
from core.tests.rights import grant_all_rights

pytestmark = pytest.mark.django_db

IMPORT_ID = uuid.UUID("7c1e8a52-3b4d-4f60-9a17-5d2e6b8c0f13")


@pytest.fixture(autouse=True)
def _own_import_id(monkeypatch):
    """Идентификатор задачи несёт номер импорта, а хранилище результатов Celery общее: у каждого теста свой номер, иначе
    параллельные прогоны делили бы одну задачу."""
    monkeypatch.setattr(f"{__name__}.IMPORT_ID", uuid.uuid4())


@pytest.fixture(autouse=True)
def _lookups():
    from django.core.cache import cache

    from catalog.models import StockStatus
    from master_data.models import Currency, UnitOfMeasure

    cache.clear()
    Currency.objects.get_or_create(code="UZS", defaults={"name": "Сум", "symbol": "сўм"})
    StockStatus.objects.get_or_create(code="IN_STOCK", defaults={"name": "В наличии"})
    ProductStatus.objects.get_or_create(code="DRAFT", defaults={"name": "Черновик"})
    UnitOfMeasure.objects.get_or_create(code="PCS", defaults={"name": "шт"})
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


def values(name, mpn, price="10", brand="Acme"):
    return {"Наименование": name, "Бренд": brand, "Артикул производителя": mpn, "Цена": price, "Валюта": "UZS"}


def make_draft(rows):
    draft = ImportDraft.objects.create(
        import_id=IMPORT_ID,
        number="IMP-2026-0099",
        state=ImportDraft.STATE_REVIEW,
        proposed_type_code="price_list",
        file_name="price.xlsx",
        file_sha256="b" * 64,
        source_kind="platform",
        author_kind="employee",
        author_ref=5,
        rows_count=len(rows),
    )
    ImportDraftRow.objects.bulk_create(
        ImportDraftRow(draft=draft, position=n, data={"origin": "document", "values": row})
        for n, row in enumerate(rows, start=1)
    )
    return draft


def url(suffix=""):
    return f"/api/v1/ai/imports/{IMPORT_ID}/{suffix}"


def test_window_read_is_bounded_by_the_page_not_by_the_price_or_the_catalog(client, django_assert_max_num_queries):
    """1000 строк прайса при 5000 карточках каталога: чтение окна — ограниченное число запросов и меньше секунды; подбор
    «Похоже» посчитан заранее и лежит у строки (мутация: считать подбор в чтении — запросов станет сотни, тест краснеет).
    """
    maker = Manufacturer.objects.create(name="Acme")
    Product.objects.bulk_create(
        Product(
            name=f"Деталь {n} тип {n % 97}",
            brand=maker,
            manufacturer_part_number=f"C-{n}",
            sku=f"SKU-{n}",
            origin_kind="before_provenance",
        )
        for n in range(5000)
    )
    make_draft([values(f"Деталь {n % 20} тип {n % 97}", f"P-{n}") for n in range(1000)])  # 20 названий: подбор недолог
    review.fill_matches(IMPORT_ID)
    client.get(url("review/"))  # первый запрос прогревает вход и справочники

    with django_assert_max_num_queries(12):
        started = time.monotonic()
        body = client.get(url("review/")).json()
        elapsed = time.monotonic() - started

    assert elapsed < 1.0, f"окно читается {elapsed:.2f} с"
    assert len(body["rows"]) == review.PAGE_DEFAULT and body["counts"]["rows"] == 1000
    assert body["counts"]["matched"] == 1000 and body["counts"]["similar"] > 0
    assert body["rows"][0]["match"]["similar"], "подбор лежит у строки"


def test_rows_come_by_pages_and_totals_cover_all_rows(client):
    # строка с ошибкой (позиция 11) лежит ВНЕ запрошенной страницы: итог по страницам её бы не увидел
    make_draft([values(f"Деталь {n}", f"P-{n}", price="abc" if n == 10 else "10") for n in range(300)])

    page = client.get(url("review/") + "?offset=200&limit=60").json()

    assert [r["position"] for r in page["rows"]] == list(range(201, 261)) and page["offset"] == 200
    assert page["counts"]["rows"] == 300 and page["counts"]["problems"] == 1
    assert client.get(url("review/") + "?limit=junk&offset=-1").json()["rows"].__len__() == review.PAGE_DEFAULT
    first = client.get(url("review/")).json()["revision"]
    ImportDraftRow.objects.filter(draft__import_id=IMPORT_ID, position=1).update(
        data={"origin": "document", "values": values("Другое", "P-0")}
    )
    assert client.get(url("review/")).json()["revision"] != first


def test_header_save_does_not_wait_for_matching(client, supplier, django_assert_max_num_queries):
    make_draft([values(f"Деталь {n}", f"P-{n}") for n in range(600)])

    with django_assert_max_num_queries(
        16
    ):  # roles of the actor (RESP-OWNER-1) and of the types offered (IMPORT-TRUE-1)
        response = client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")

    assert response.status_code == 200 and response.json()["header"]["supplier_company_id"] == supplier.pk


def test_edit_recomputes_the_match_of_that_row_only(client):
    Product.objects.create(name="Реле", brand=Manufacturer.objects.create(name="Acme"), manufacturer_part_number="R-1")
    draft = make_draft([values("Реле", "R-9"), values("Другое", "Z-1")])
    review.fill_matches(IMPORT_ID)
    row_id = draft.rows.get(position=1).pk

    body = client.patch(url(f"rows/{row_id}/"), {"values": {"Артикул производителя": "R-1"}}, format="json").json()

    assert body["match"]["status"] == "exists"
    assert draft.rows.get(position=2).data["match"]["status"] == "new"


def test_an_archived_card_is_not_proposed_as_a_match(client):
    """Архивную карточку не предлагают ни как точное совпадение, ни как похожую."""
    from catalog.models import ProductStatus

    archived = ProductStatus.objects.get_or_create(code="ARCHIVED", defaults={"name": "Архив", "sort_order": 90})[0]
    Product.objects.create(
        name="Реле старое",
        brand=Manufacturer.objects.create(name="Acme"),
        manufacturer_part_number="R-1",
        status=archived,
    )
    draft = make_draft([values("Реле старое", "R-1")])
    review.fill_matches(IMPORT_ID)
    match = draft.rows.get(position=1).data["match"]
    assert match["status"] == "new" and match["similar"] == []
    single = review.match_of(review.PRICE_LIST_TYPE, values("Реле старое", "R-1"))
    assert single["status"] == "new" and single["similar"] == []


def test_duplicate_empty_price_and_existing_rows_are_named_in_the_row(client, admin, supplier):
    """Повтор строки внутри файла и пустая цена названы в строке, а не молча."""
    make_draft([values("Реле", "R-1"), values("Реле", "R-1", "11"), values("Клапан", "K-1", "")])
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")

    checked = import_jobs.run("check", IMPORT_ID, admin)["payload"]

    notes = {note["row_id"]: note["warnings"] for note in checked["rows"]}
    rows = {r.position: str(r.pk) for r in ImportDraftRow.objects.filter(draft__import_id=IMPORT_ID)}
    assert notes[rows[2]] == ["DUPLICATE_ROW:1"]  # номер строки окна, не файла
    assert notes[rows[3]] == ["NO_PRICE"]


def test_check_report_equals_apply_report_on_the_same_file(client, admin, supplier):
    """Предпросмотр = итог: файл с повторами, пустой ценой, текстом вместо цены и уже существующими позициями — каждый
    счётчик отчёта проверки равен счётчику записи (мутация: в тестовом прогоне не заводить изготовителя — повтор строки
    считается новым, «создано» расходится, тест краснеет)."""
    maker = Manufacturer.objects.create(name="Acme")
    Product.objects.create(name="Старое", brand=maker, manufacturer_part_number="OLD-1")
    make_draft(
        [
            values("Новое 1", "N-1"),
            values("Новое 1", "N-1", "12"),  # повтор внутри файла
            values("Новое 2", "N-2", "x"),  # текст вместо цены
            values("Новое 3", "N-3", ""),  # нет цены
            values("Старое", "OLD-1", "7"),  # уже есть в каталоге
            values("Новое 4", "N-4", "-3"),  # не больше нуля
            values("Другой", "O-2", brand="Newbrand"),
            values("Другой", "O-2", brand="Newbrand"),  # повтор нового изготовителя
        ]
    )
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")

    checked = import_jobs.run("check", IMPORT_ID, admin)["payload"]["report"]
    assert (
        not Product.objects.filter(manufacturer_part_number="N-1").exists()
        and not Manufacturer.objects.filter(name="Newbrand").exists()
    ), "проверка ничего не пишет"
    applied = import_jobs.run("apply", IMPORT_ID, admin)["payload"]["result"]

    for counter in (
        "created",
        "updated",
        "offers_created",
        "offers_updated",
        "offers_upserted",
        "skipped",
        "error_count",
        "warning_count",
        "proposal_count",
        "unpublishable",
    ):
        assert checked[counter] == applied[counter], counter
    # создано N-1, N-3, Newbrand/O-2; обновлено: повтор N-1, OLD-1, повтор O-2; ошибки — «x» (строка файла 4) и «-3» (7)
    assert applied["created"] == 3 and applied["updated"] == 3 and applied["skipped"] == 2
    assert [w["row"] for w in applied["warnings"]] == [w["row"] for w in checked["warnings"]]
    assert [e["row"] for e in applied["errors"]] == [4, 7]


def test_lost_job_restarts_once_and_writes_once_with_the_real_wrapper(client, admin, supplier, monkeypatch):
    """Задача потеряна (воркер перезапущен, отметки хода нет): опрос один раз ставит её снова, настоящая обёртка задачи
    пишет итог, повторная доставка ничего не дописывает; вторая потеря подряд — отказ (мутация: убрать защиту
    `cache.add` — перезапусков будет сколько опросов, тест краснеет)."""
    from ai import tasks

    sent = []
    monkeypatch.setattr(tasks.run_import_job, "apply_async", lambda args, task_id: sent.append((args, task_id)))
    make_draft([values("Реле", "R-1"), values("Клапан", "K-1")])
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")
    task_id = client.post(url("jobs/"), {"kind": "apply"}, format="json").json()["task_id"]
    backend = tasks.run_import_job.backend
    backend.store_result(task_id, {"beat": time.time() - import_jobs.BEAT_LOST - 5}, "PROGRESS")

    first = client.get(url(f"jobs/{task_id}/")).json()
    second = client.get(url(f"jobs/{task_id}/")).json()  # второй опрос сразу: перезапуск не удваивается

    assert first["restarted"] is True and second["restarted"] is True and len(sent) == 2
    ran = tasks.run_import_job.apply(args=["apply", str(IMPORT_ID), admin.pk], task_id=task_id).get()
    again = tasks.run_import_job.apply(
        args=["apply", str(IMPORT_ID), admin.pk], task_id=task_id
    ).get()  # повторная доставка
    assert ran["payload"]["result"]["created"] == 2 and again == ran
    assert Product.objects.count() == 2 and SupplierOffer.objects.count() == 2
    backend.forget(task_id)


def test_second_loss_in_a_row_is_a_refusal_the_employee_can_retry(client, admin, supplier, monkeypatch):
    from ai import tasks

    sent = []
    monkeypatch.setattr(tasks.run_import_job, "apply_async", lambda args, task_id: sent.append((args, task_id)))
    monkeypatch.setattr(import_jobs, "RESTART_SETTLE", 0)
    make_draft([values("Реле", "R-1")])
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")
    task_id = client.post(url("jobs/"), {"kind": "apply"}, format="json").json()["task_id"]
    stale = {"beat": time.time() - import_jobs.BEAT_LOST - 5}
    backend = tasks.run_import_job.backend
    backend.store_result(task_id, stale, "PROGRESS")

    assert client.get(url(f"jobs/{task_id}/")).json()["restarted"] is True
    backend.store_result(task_id, stale, "PROGRESS")
    assert client.get(url(f"jobs/{task_id}/")).json()["result"]["message"] == "JOB_LOST"
    assert len(sent) == 2
    again = client.post(url("jobs/"), {"kind": "apply"}, format="json").json()
    assert again["task_id"] == task_id and len(sent) == 3  # «Запустить ещё раз»
    backend.forget(task_id)


def test_status_carries_rows_done_of_total(client, admin, supplier, monkeypatch):
    from ai import tasks

    monkeypatch.setattr(tasks.run_import_job, "apply_async", lambda args, task_id: None)
    make_draft([values("Реле", "R-1")])
    task_id = client.post(url("jobs/"), {"kind": "check"}, format="json").json()["task_id"]
    backend = tasks.run_import_job.backend
    backend.store_result(task_id, {"beat": time.time(), "done": 40, "total": 300}, "PROGRESS")

    body = client.get(url(f"jobs/{task_id}/")).json()

    assert body["progress"] == {"done": 40, "total": 300} and body["result"] is None
    backend.forget(task_id)


def test_apply_joined_while_it_runs_says_so(client, supplier, monkeypatch):
    from ai import tasks

    monkeypatch.setattr(tasks.run_import_job, "apply_async", lambda args, task_id: None)
    make_draft([values("Реле", "R-1")])
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")
    first = client.post(url("jobs/"), {"kind": "apply"}, format="json").json()
    tasks.run_import_job.backend.store_result(first["task_id"], {"beat": time.time()}, "PROGRESS")

    second = client.post(url("jobs/"), {"kind": "apply"}, format="json").json()

    assert first["joined"] is False and second == {"task_id": first["task_id"], "joined": True}
    tasks.run_import_job.backend.forget(first["task_id"])


def test_one_beat_failure_does_not_stop_the_pulse():
    """Сбой одной отметки хода не гасит метроном: иначе живую задачу объявили бы потерянной (мутация: убрать try/except —
    поток умирает на первой отметке, тест краснеет)."""
    import threading

    calls = []

    class Task:
        def update_state(self, **kwargs):
            calls.append(kwargs["state"])
            if len(calls) == 1:
                raise ConnectionError("result store blinked")

    stop = threading.Event()
    thread = threading.Thread(
        target=import_jobs.pulse_loop, args=(Task(), "import-check-x", import_jobs.Progress(), stop, 0.01)
    )
    thread.start()
    deadline = time.time() + 5
    while len(calls) < 3 and time.time() < deadline:
        time.sleep(0.01)
    stop.set()
    thread.join(5)

    assert len(calls) >= 3 and thread.is_alive() is False


def test_matching_is_one_calculation_per_import_started_from_parse_read_and_check(client, supplier, monkeypatch):
    """Разбор, чтение окна и проверка просят подбор одним и тем же ключом: в очередь уходит одна задача, пока она не
    закончилась (мутация: вернуть расчёт в `check()` и в разбор — задач будет три)."""
    from ai import tasks
    from ai.services import imports

    queued = []
    monkeypatch.setattr(tasks.import_matches, "delay", lambda import_id: queued.append(import_id))
    make_draft([values("Реле", "R-1"), values("Клапан", "K-1")])
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")

    imports.fill_matches_safely(IMPORT_ID)  # разбор
    client.get(url("review/"))  # чтение окна
    client.get(url("review/"))
    import_jobs.ensure_matches(IMPORT_ID)  # проверка просит тем же входом

    assert queued == [str(IMPORT_ID)]
    tasks.import_matches(str(IMPORT_ID))  # задача отработала и сняла метку
    assert ImportDraftRow.objects.filter(draft__import_id=IMPORT_ID, data__has_key="match").count() == 2
    import_jobs.ensure_matches(IMPORT_ID)
    assert len(queued) == 2


def test_matching_saves_in_chunks_so_the_counter_grows(client, monkeypatch):
    """Подбор сохраняется пачками по ходу счёта: «N из M» в окне растёт между пачками, а не стоит на нуле до конца
    (мутация: сохранять после полного расчёта — все замеры нули)."""
    monkeypatch.setattr(review, "MATCH_CHUNK", 3)
    make_draft([values(f"Деталь {n}", f"P-{n}") for n in range(10)])
    seen = []
    real = review.similar_to

    def spy(name, **kwargs):
        seen.append(client.get(url("review/")).json()["counts"]["matched"])
        return real(name, **kwargs)

    monkeypatch.setattr(review, "similar_to", spy)
    monkeypatch.setattr(import_jobs, "ensure_matches", lambda import_id: None)

    review.fill_matches(IMPORT_ID)

    assert seen == sorted(seen) and seen[0] == 0 and max(seen) >= 6 and len(set(seen)) >= 3
    assert client.get(url("review/")).json()["counts"]["matched"] == 10


def test_unavailable_cache_means_refusal_not_restart_on_every_poll(admin, monkeypatch, settings):
    """Кэш недоступен — «уже перезапускали» не проверить: потерянная задача не перезапускается (4 потери — 0 перезапусков),
    а даёт отказ JOB_LOST с повтором вручную (мутация: убрать `fail_closed()` — `add` отвечает «можно», 4 перезапуска).
    """
    from ai import tasks
    from ai.models import ImportTask

    sent = []
    monkeypatch.setattr(tasks.run_import_job, "apply_async", lambda args, task_id: sent.append(task_id))
    task_id = f"import-apply-{IMPORT_ID}"
    ImportTask.objects.create(celery_task_id=task_id, owner=admin, task_type="CATALOG_IMPORT")
    backend = tasks.run_import_job.backend
    settings.CACHES = {
        "default": {
            "BACKEND": "core.cache.ResilientRedisCache",
            "LOCATION": "redis://127.0.0.1:1/0",
            "OPTIONS": {"socket_connect_timeout": 1, "socket_timeout": 1},
        }
    }
    answers = []
    for _ in range(4):
        backend.store_result(task_id, {"beat": time.time() - import_jobs.BEAT_LOST - 5}, "PROGRESS")
        answers.append(import_jobs.status_of(task_id))

    assert sent == [] and all(a["result"]["message"] == "JOB_LOST" for a in answers)
    backend.forget(task_id)


def test_check_lists_card_changes_and_apply_gives_the_same_list(client, admin, supplier):
    """IMPORT-PRICE-2: проверка называет, что изменится в чужих карточках («карточка · поле · было → стало»), ничего не
    записывая; после записи список тот же, а в карточках лежат предложения на одобрение (мутация: убрать список
    расхождений из отчёта — тест краснеет)."""
    from catalog.models import ProductFieldProposal as FieldProposal  # noqa: PLC0415

    ProductStatus.objects.get_or_create(code="PUBLISHED", defaults={"name": "Опубликована"})
    maker = Manufacturer.objects.create(name="Acme")
    Product.objects.create(
        name="Реле старое",
        brand=maker,
        manufacturer_part_number="R-1",
        status=ProductStatus.objects.get(code="PUBLISHED"),
    )
    make_draft([{**values("Реле новое", "R-1", "9"), "Ед. изм.": "PCS"}, values("Клапан", "K-1")])
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")

    checked = import_jobs.run("check", IMPORT_ID, admin)["payload"]["report"]
    assert not FieldProposal.objects.exists(), "проверка предложений не оставляет"
    applied = import_jobs.run("apply", IMPORT_ID, admin)["payload"]["result"]

    fields = {p["field"] for p in checked["proposals"]}
    assert {"name", "uom"} <= fields
    name = next(p for p in checked["proposals"] if p["field"] == "name")
    assert (name["product_name"], name["current"], name["proposed"]) == ("Реле старое", "Реле старое", "Реле новое")
    assert name["product_mpn"] == "R-1" and name["product_id"]
    assert checked["proposal_count"] == len(checked["proposals"])
    strip = [{k: v for k, v in p.items() if k != "row"} for p in checked["proposals"]]
    assert strip == [{k: v for k, v in p.items() if k != "row"} for p in applied["proposals"]]
    assert FieldProposal.objects.count() == len(applied["proposals"])


def test_long_values_are_cut_in_the_report_but_kept_in_the_proposal(client, admin, supplier):
    from catalog.models import ProductFieldProposal  # noqa: PLC0415
    from sourcing.catalog_import import REPORTED_VALUE_MAX  # noqa: PLC0415

    ProductStatus.objects.get_or_create(code="PUBLISHED", defaults={"name": "Опубликована"})
    maker = Manufacturer.objects.create(name="Acme")
    Product.objects.create(
        name="Реле", brand=maker, manufacturer_part_number="R-1", status=ProductStatus.objects.get(code="PUBLISHED")
    )
    long_text = "д" * 5000
    make_draft([{**values("Реле", "R-1"), "Описание": long_text}])
    client.put(url("header/"), {"supplier_company_id": supplier.pk}, format="json")

    applied = import_jobs.run("apply", IMPORT_ID, admin)["payload"]["result"]

    [proposal] = applied["proposals"]
    assert len(proposal["proposed"]) == REPORTED_VALUE_MAX
    assert ProductFieldProposal.objects.get().proposed_value == long_text

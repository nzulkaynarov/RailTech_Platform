"""Синхронизация ТН ВЭД: обход по частям в пределах лимита, upsert, закрытие исчезнувших кодов, предохранитель."""

import datetime
import json

import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone

from master_data import tnved, tnved_crawl
from master_data.models import HSCode

pytestmark = pytest.mark.django_db


def _row(code, name="Товар", unit="кг", extra="шт"):
    return [code, name, unit, extra]


@pytest.fixture
def small_floor(monkeypatch):
    """Тестам не нужны 10 тыс. строк — опускаем предохранитель до 3."""
    monkeypatch.setattr(tnved, "MIN_EXPECTED_CODES", 3)


def test_initial_sync_creates_codes_without_valid_from(small_floor):
    summary = tnved.sync_tnved_codes(
        rows=[
            _row("0101210000", "Лошади:чистопородные племенные животные"),
            _row("0101 29 100 0", "Лошади:прочие:убойные"),  # разделители вычищаются
            _row("8607191000", "Оси ж/д", "кг", ""),
        ]
    )
    assert summary["created"] == 3 and summary["closed"] == 0
    horse = HSCode.objects.get(code="0101291000")
    assert horse.level == 10
    assert horse.unit_name == "кг" and horse.extra_unit_name == "шт"
    assert horse.valid_from is None  # первичное наполнение — коды действовали и раньше
    assert horse.source == tnved.TNVED_SOURCE


def test_resync_updates_reopens_closes_and_stamps_valid_from(small_floor):
    tnved.sync_tnved_codes(rows=[_row("0101210000"), _row("0101291000"), _row("8607191000")])
    # промежуточный уровень из CSV-редакции — выгрузка notarif его закрывать не должна
    csv_heading = HSCode.objects.create(code="8607", name="Части подвижного состава", level=4)
    HSCode.objects.filter(code="8607191000").update(valid_until=datetime.date(2025, 1, 1))

    summary = tnved.sync_tnved_codes(
        rows=[
            _row("0101210000", "Лошади: новое наименование"),
            _row("8607191000"),  # вернулся в редакцию → открывается заново
            _row("9999999999"),  # новый код
        ]
    )
    assert summary["created"] == 1 and summary["closed"] == 1
    assert HSCode.objects.get(code="0101210000").name == "Лошади: новое наименование"
    assert HSCode.objects.get(code="8607191000").valid_until is None
    vanished = HSCode.objects.get(code="0101291000")
    assert vanished.valid_until == datetime.date.today()  # закрыт, не удалён
    assert HSCode.objects.get(code="9999999999").valid_from == datetime.date.today()
    csv_heading.refresh_from_db()
    assert csv_heading.valid_until is None  # уровень 4 не тронут
    # иерархия: 10-значный получил родителя-позицию
    assert HSCode.objects.get(code="8607191000").parent_id == csv_heading.pk


def test_sync_is_idempotent(small_floor):
    rows = [_row("0101210000"), _row("0101291000"), _row("8607191000")]
    tnved.sync_tnved_codes(rows=rows)
    summary = tnved.sync_tnved_codes(rows=rows)
    assert summary["created"] == 0 and summary["updated"] == 0 and summary["closed"] == 0


def test_truncated_response_aborts_without_touching_db(small_floor):
    tnved.sync_tnved_codes(rows=[_row("0101210000"), _row("0101291000"), _row("8607191000")])
    with pytest.raises(ValueError):
        tnved.sync_tnved_codes(rows=[_row("0101210000")])
    assert HSCode.objects.filter(valid_until__isnull=True).count() == 3  # ничего не закрыто


def test_bad_rows_are_skipped(small_floor):
    summary = tnved.sync_tnved_codes(
        rows=[
            _row("0101210000"),
            _row("0101291000"),
            _row("8607191000"),
            _row("", "Без кода"),
            _row("123", "Нечётная длина"),
            ["8607999000", ""],  # без наименования
        ]
    )
    assert summary["skipped"] == 3 and summary["fetched"] == 3


TREE = {
    "": [("01", "Живые животные"), ("86", "Locomotives")],
    "01": [("0101", "Лошади, ослы"), ("0102", "Крупный рогатый скот")],
    "0101": [("010121", "– Лошади:"), ("010129", "– прочие")],
    "0102": [("010221", "– чистопородные")],
    "86": [("8607", "Части ж/д")],
    "8607": [("860719", "– оси")],
    "010121": [("0101210000", "– – чистопородные племенные животные")],
    "010129": [("0101291000", "– – убойные"), ("0101299000", "– – прочие")],
    "010221": [("0102210000", "чистопородные")],
    "860719": [("8607191000", "оси колёсные")],
}


class _FakeSite:
    """notarif.customs.uz на httpx.MockTransport: cookie сессии, Referer, язык, сбои по сценарию."""

    def __init__(self):
        self.requests = []  # (method, path, q, cookie, referer)
        self.language = None
        self.session_no = 0
        self.valid_session = None
        self.fail_next = []  # коды ответов на ближайшие hstree-запросы
        self.expire_once = False
        self.tree_calls = 0
        self.rate_limit_from = None  # с какого по счёту запроса дерева сайт отвечает 429

    def handler(self, request):
        import httpx

        q = request.url.params.get("q")
        self.requests.append(
            (request.method, request.url.path, q, request.headers.get("cookie"), request.headers.get("referer"))
        )
        if request.url.path.endswith("/notarif/") and request.method == "GET":
            self.session_no += 1
            self.valid_session = f"S{self.session_no}"
            return httpx.Response(200, headers={"set-cookie": f"JSESSIONID={self.valid_session}; Path=/"})
        if request.headers.get("referer") != tnved.NOTARIF_BASE_URL:
            return httpx.Response(403)
        if f"JSESSIONID={self.valid_session}" not in (request.headers.get("cookie") or ""):
            return httpx.Response(401)
        if request.url.path.endswith("langT"):
            self.language = request.content.decode().split("lang=")[1]
            return httpx.Response(200)
        if self.expire_once:
            self.expire_once = False
            return httpx.Response(401)
        self.tree_calls += 1
        if self.rate_limit_from is not None and self.tree_calls >= self.rate_limit_from:
            return httpx.Response(429, json={"rateLimited": True, "blockType": "day"})
        if self.fail_next:
            return httpx.Response(self.fail_next.pop(0))
        return httpx.Response(200, json=[{"code": c, "name": n} for c, n in TREE.get(q, [])])


@pytest.fixture
def site(monkeypatch):
    import httpx

    fake = _FakeSite()
    real_client = httpx.Client
    monkeypatch.setattr(
        "httpx.Client",
        lambda **kw: real_client(transport=httpx.MockTransport(fake.handler), **kw),
    )
    sleeps = []
    monkeypatch.setattr(tnved.time, "sleep", sleeps.append)
    fake.sleeps = sleeps
    return fake


@pytest.fixture
def crawl_env(settings, tmp_path):
    """Состояние обхода — файл в хранилище; в тестах это каталог tmp_path, кэш чистый."""
    from django.core.cache import cache

    settings.MEDIA_ROOT = str(tmp_path)
    cache.clear()
    yield tmp_path
    cache.clear()


def _tree_requests(site):
    return [r[2] for r in site.requests if r[1].endswith("hscodeSearch")]


def _crawl(budget=100):
    return tnved_crawl.run_crawl(budget)


# Полный цикл на тестовом дереве: 1 запрос групп + 6 запросов группы 01 + 3 запроса группы 86 = 10 запросов
# дерева и 2 запроса на открытие сессии.
FULL_TREE_REQUESTS = 10


def test_crawl_walks_tree_and_builds_path_names(site, crawl_env, small_floor):
    result = _crawl()
    assert result["status"] == "complete" and result["requests"] == FULL_TREE_REQUESTS + 2
    by_code = {code.code: code for code in HSCode.objects.all()}
    assert sorted(c for c in by_code if len(c) == 10) == [
        "0101210000",
        "0101291000",
        "0101299000",
        "0102210000",
        "8607191000",
    ]
    # путь — от товарной позиции, без названия группы, без «–» и хвостового «:»
    assert by_code["0101210000"].name == "Лошади, ослы:Лошади:чистопородные племенные животные"
    assert by_code["8607191000"].name == "Части ж/д:оси:оси колёсные"


def test_russian_language_is_requested_before_the_tree(site, crawl_env, small_floor):
    _crawl()
    assert site.language == "RU"
    paths = [path for _, path, *_ in site.requests]
    assert paths.index("/notarif/langT") < paths.index("/notarif/hscodeSearch")


def test_every_request_carries_cookie_and_referer(site, crawl_env, small_floor):
    _crawl()
    followups = [r for r in site.requests if r[1] != "/notarif/" or r[0] != "GET"]
    assert len(followups) > 10
    assert all(r[4] == tnved.NOTARIF_BASE_URL for r in followups)
    assert all("JSESSIONID=S1" in r[3] for r in followups)


def test_requests_are_paused_between_each_other(site, crawl_env, small_floor):
    _crawl()
    assert len(site.sleeps) == len(site.requests)
    assert min(site.sleeps) >= 0.2


def test_server_error_is_retried_then_succeeds(site, crawl_env, small_floor):
    site.fail_next = [502, 503]
    assert _crawl()["status"] == "complete"
    assert any(delay == tnved.TNVED_RETRY_PAUSE for delay in site.sleeps)


def test_server_error_gives_up_after_three_retries_and_keeps_state(site, crawl_env):
    site.fail_next = [500] * 10
    with pytest.raises(tnved.TnvedSourceError):
        _crawl()
    assert len(_tree_requests(site)) == 1 + tnved.TNVED_MAX_RETRIES
    assert tnved_crawl.load_state()["phase"] == "crawling"  # цикл не потерян, завтра продолжится


def test_expired_session_is_reopened_once(site, crawl_env, small_floor):
    site.expire_once = True
    assert _crawl()["status"] == "complete"
    assert site.session_no == 2 and site.language == "RU"


def test_refused_access_after_reopen_is_an_explained_error(site, crawl_env):
    site.handler = lambda request: __import__("httpx").Response(403)
    with pytest.raises(tnved.TnvedSourceError, match="отказал в доступе"):
        _crawl()


def test_request_budget_is_respected(site, crawl_env):
    result = _crawl(budget=5)
    assert result["status"] == "budget"
    assert result["requests"] == 5 and len(site.requests) == 5


def test_rate_limit_stops_the_run_and_keeps_the_position(site, crawl_env, small_floor):
    site.rate_limit_from = 5  # 4 запроса дерева проходят, пятый — 429
    result = _crawl()
    assert result["status"] == "rate_limited"
    assert len(_tree_requests(site)) == 5  # после 429 больше ни одного запроса
    state = tnved_crawl.load_state()
    assert state["phase"] == "crawling" and state["queue"] and state["leaves"]

    site.rate_limit_from = None
    assert _crawl()["status"] == "complete"
    # пятый запрос повторён один раз, всё пройденное до него — не перекачано
    assert len(_tree_requests(site)) == FULL_TREE_REQUESTS + 1


def test_next_run_continues_from_the_saved_place(site, crawl_env, small_floor):
    first = _crawl(budget=6)  # сессия (2) + группы + 3 запроса дерева
    assert first["status"] == "budget" and first["groups_done"] == 0
    second = _crawl(budget=100)
    assert second["status"] == "complete"
    assert len(_tree_requests(site)) == FULL_TREE_REQUESTS  # ни одного повторного запроса
    assert HSCode.objects.filter(level=10).count() == 5


def test_partial_write_saves_finished_groups_without_closing_anything(site, crawl_env):
    HSCode.objects.create(code="9999999999", name="Ушедший", level=10, source=tnved.TNVED_SOURCE)
    # сессия (2) + группы (1) + вся группа 01 (6) = 9 запросов; группа 86 остаётся
    result = _crawl(budget=9)
    assert result["status"] == "budget" and result["flushed_groups"] == 1
    assert HSCode.objects.filter(code__startswith="01", level=10).count() == 4
    assert not HSCode.objects.filter(code="8607191000").exists()
    assert HSCode.objects.get(code="9999999999").valid_until is None  # неполный обход ничего не закрывает
    assert HSCode.objects.get(code="0101210000").valid_from is None


def test_full_cycle_closes_vanished_codes(site, crawl_env, small_floor):
    HSCode.objects.create(code="9999999999", name="Ушедший", level=10, source=tnved.TNVED_SOURCE)
    assert _crawl()["status"] == "complete"
    assert HSCode.objects.get(code="9999999999").valid_until is not None


def test_truncated_cycle_does_not_close_codes_and_waits_a_week(site, crawl_env):
    HSCode.objects.create(code="0101210000", name="Старый", level=10)
    with pytest.raises(ValueError):  # пять листьев при настоящем пороге — обрыв
        _crawl()
    assert HSCode.objects.get(code="0101210000").valid_until is None
    assert _crawl()["status"] == "waiting"


def test_groups_from_the_catalog_go_first(site, crawl_env, small_floor, monkeypatch):
    monkeypatch.setattr(tnved_crawl, "catalog_group_codes", lambda: {"86"})
    _crawl()
    assert _tree_requests(site)[:3] == ["", "86", "8607"]


def test_catalog_group_codes_come_from_product_cards(db):
    from accounts.models import Company
    from catalog.models import Product

    company = Company.objects.create(name="ООО Каталог", inn="9600000002")
    Product.objects.create(name="Ось", owner_company=company, hs_code="8607 19 100 0")
    Product.objects.create(name="Без кода", owner_company=company)
    assert tnved_crawl.catalog_group_codes() == {"86"}
    assert tnved_crawl.order_groups(["01", "86", "02"]) == ["86", "01", "02"]


def test_new_cycle_starts_not_earlier_than_seven_days_after_the_last(site, crawl_env, small_floor):
    assert _crawl()["status"] == "complete"
    requests_before = len(site.requests)
    assert _crawl()["status"] == "waiting" and len(site.requests) == requests_before  # сайт не тронут

    state = tnved_crawl.load_state()
    state["finished_at"] = (timezone.now() - datetime.timedelta(days=6, hours=23)).isoformat()
    tnved_crawl.save_state(state)
    assert _crawl()["status"] == "waiting"

    state["finished_at"] = (timezone.now() - datetime.timedelta(days=7, minutes=1)).isoformat()
    tnved_crawl.save_state(state)
    assert _crawl()["status"] == "complete"
    assert len(site.requests) > requests_before
    assert HSCode.objects.filter(level=10).count() == 5  # повторный цикл дублей не плодит


def test_progress_summary_is_cached_for_the_status_card(site, crawl_env):
    from django.core.cache import cache

    _crawl(budget=9)
    progress = cache.get(tnved_crawl.PROGRESS_CACHE_KEY)
    assert progress["active"] and (progress["groups_done"], progress["groups_total"]) == (1, 2)


def test_missing_units_keep_stored_ones(small_floor):
    tnved.sync_tnved_codes(rows=[_row("0101210000", "A", "кг", "шт"), _row("0101291000"), _row("8607191000")])
    tnved.sync_tnved_codes(rows=[["0101210000", "A: новое", None, None], _row("0101291000"), _row("8607191000")])
    code = HSCode.objects.get(code="0101210000")
    assert code.name == "A: новое" and code.unit_name == "кг" and code.extra_unit_name == "шт"


def test_sync_command_loads_saved_response(small_floor, tmp_path):
    dump = tmp_path / "dump.json"
    dump.write_text(
        json.dumps({"aaData": [_row("0101210000"), _row("0101291000"), _row("8607191000")]}),
        encoding="utf-8",
    )
    call_command("sync_tnved", from_file=str(dump))
    assert HSCode.objects.count() == 3

    broken = tmp_path / "broken.json"
    broken.write_text('{"nope": 1}', encoding="utf-8")
    with pytest.raises(CommandError):
        call_command("sync_tnved", from_file=str(broken))


def test_sync_command_runs_one_crawl_step(site, crawl_env, small_floor, capsys):
    call_command("sync_tnved", budget=9)
    out = capsys.readouterr().out
    assert "групп 1 из 2" in out and "записано 4 листьев" in out


def test_crawl_without_the_site_fixture_cannot_reach_the_network(crawl_env):
    """Без MockTransport настоящий запрос к сайту таможни запрещён conftest'ом: понятная ошибка, не сеть."""
    with pytest.raises(AssertionError, match="пошёл в сеть к notarif.customs.uz"):
        _crawl()


def test_second_concurrent_run_is_busy_and_makes_no_requests(site, crawl_env, small_floor):
    from django.core.cache import cache

    assert cache.add(tnved_crawl.LOCK_KEY, "other-run", tnved_crawl.TNVED_LOCK_TTL)  # первый запуск «в работе»
    assert _crawl() == {"status": "busy", "requests": 0}
    assert site.requests == []
    assert cache.get(tnved_crawl.LOCK_KEY) == "other-run"  # чужую блокировку не снимаем
    cache.delete(tnved_crawl.LOCK_KEY)
    assert _crawl()["status"] == "complete"
    assert cache.get(tnved_crawl.LOCK_KEY) is None  # своя снята


def test_lock_is_released_when_the_run_fails(site, crawl_env):
    from django.core.cache import cache

    site.fail_next = [500] * 10
    with pytest.raises(tnved.TnvedSourceError):
        _crawl()
    assert cache.get(tnved_crawl.LOCK_KEY) is None


def test_lock_outlives_the_task_time_limit():
    from master_data.tasks import refresh_tnved_codes

    assert tnved_crawl.TNVED_LOCK_TTL >= refresh_tnved_codes.time_limit


def test_state_survives_a_crash_in_the_middle_of_saving(site, crawl_env, monkeypatch):
    _crawl(budget=6)
    before = tnved_crawl.load_state()
    assert before["queue"]

    storage = tnved_crawl.get_private_storage()
    real_save = storage.save

    def crash(name, content, *args, **kwargs):
        raise OSError("диск пропал посреди записи")

    monkeypatch.setattr(storage, "save", crash)
    with pytest.raises(OSError):
        tnved_crawl.save_state({**before, "queue": []})
    monkeypatch.setattr(storage, "save", real_save)
    assert tnved_crawl.load_state() == before  # прежняя версия цела

    # упавшая уборка старых версий: читается самая новая, лишняя не мешает
    newer = {**before, "groups_total": 77}
    monkeypatch.setattr(storage, "delete", lambda name: (_ for _ in ()).throw(OSError("нет прав")))
    tnved_crawl.save_state(newer)
    assert tnved_crawl.load_state()["groups_total"] == 77
    assert len(tnved_crawl._versions(storage)) == 2


def test_old_state_versions_are_removed_after_a_successful_save(site, crawl_env, small_floor):
    _crawl(budget=6)
    _crawl(budget=8)
    assert len(tnved_crawl._versions(tnved_crawl.get_private_storage())) == 1


def test_retries_count_against_the_request_budget(site, crawl_env):
    site.fail_next = [500] * 10
    result = _crawl(budget=5)  # сессия (2) + 3 попытки: четвёртая упирается в бюджет, а не в лимит повторов
    assert result["status"] == "budget" and result["requests"] == 5


def test_new_codes_of_later_cycles_get_valid_from_today(site, crawl_env, small_floor):
    assert _crawl()["status"] == "complete"
    assert HSCode.objects.get(code="0101210000").valid_from is None  # первое наполнение
    HSCode.objects.filter(code="0102210000").delete()
    state = tnved_crawl.load_state()
    state["finished_at"] = (timezone.now() - datetime.timedelta(days=8)).isoformat()
    tnved_crawl.save_state(state)
    assert _crawl()["status"] == "complete"
    assert HSCode.objects.get(code="0102210000").valid_from == datetime.date.today()

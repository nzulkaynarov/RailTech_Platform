"""Синхронизация ТН ВЭД: пагинация, upsert, закрытие исчезнувших кодов, предохранитель."""

import datetime
import json

import pytest
from django.core.management import CommandError, call_command

from master_data import tnved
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


def test_fetch_walks_tree_and_builds_path_names(site):
    rows = tnved.fetch_tnved_rows()
    by_code = {row[0]: row for row in rows}
    assert sorted(by_code) == ["0101210000", "0101291000", "0101299000", "0102210000", "8607191000"]
    # путь — от товарной позиции, без названия группы, без «–» и хвостового «:»
    assert by_code["0101210000"][1] == "Лошади, ослы:Лошади:чистопородные племенные животные"
    assert by_code["8607191000"][1] == "Части ж/д:оси:оси колёсные"
    assert by_code["0101291000"][2:] == [None, None]  # единиц дерево не отдаёт


def test_russian_language_is_requested_before_the_tree(site):
    tnved.fetch_tnved_rows()
    assert site.language == "RU"
    paths = [path for _, path, *_ in site.requests]
    assert paths.index("/notarif/langT") < paths.index("/notarif/hscodeSearch")


def test_every_request_carries_cookie_and_referer(site):
    tnved.fetch_tnved_rows()
    followups = [r for r in site.requests if r[1] != "/notarif/" or r[0] != "GET"]
    assert len(followups) > 10
    assert all(r[4] == tnved.NOTARIF_BASE_URL for r in followups)
    assert all("JSESSIONID=S1" in r[3] for r in followups)


def test_requests_are_paused_between_each_other(site):
    tnved.fetch_tnved_rows()
    assert len(site.sleeps) == len(site.requests)
    assert min(site.sleeps) >= 0.2


def test_server_error_is_retried_then_succeeds(site):
    site.fail_next = [502, 503]
    rows = tnved.fetch_tnved_rows()
    assert len(rows) == 5
    assert any(delay == tnved.TNVED_RETRY_PAUSE for delay in site.sleeps)


def test_server_error_gives_up_after_three_retries(site):
    site.fail_next = [500] * 10
    with pytest.raises(tnved.TnvedSourceError):
        tnved.fetch_tnved_rows()
    tree_requests = [r for r in site.requests if r[1].endswith("hscodeSearch")]
    assert len(tree_requests) == 1 + tnved.TNVED_MAX_RETRIES


def test_expired_session_is_reopened_once(site):
    site.expire_once = True
    rows = tnved.fetch_tnved_rows()
    assert len(rows) == 5
    assert site.session_no == 2
    assert site.language == "RU"


def test_refused_access_after_reopen_is_an_explained_error(site):
    site.valid_session = None
    site.handler = lambda request: __import__("httpx").Response(403)
    with pytest.raises(tnved.TnvedSourceError, match="отказал в доступе"):
        tnved.fetch_tnved_rows()


def test_daily_rate_limit_stops_the_walk_without_retries(site):
    site.fail_next = [429]
    with pytest.raises(tnved.TnvedSourceError, match="лимит запросов"):
        tnved.fetch_tnved_rows()
    assert len([r for r in site.requests if r[1].endswith("hscodeSearch")]) == 1


def test_truncated_walk_does_not_close_codes(site):
    # живой обход из пяти кодов — при настоящем пороге это обрыв: справочник не тронут
    HSCode.objects.create(code="0101210000", name="Старый", level=10)
    with pytest.raises(ValueError):
        tnved.sync_tnved_codes()
    assert HSCode.objects.get(code="0101210000").valid_until is None


def test_repeated_live_sync_does_not_duplicate(site, small_floor):
    first = tnved.sync_tnved_codes()
    second = tnved.sync_tnved_codes()
    assert first["created"] == 5 and second["created"] == 0 and second["updated"] == 0
    assert HSCode.objects.count() == 5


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

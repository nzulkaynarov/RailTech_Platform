"""Обход классификатора ТН ВЭД по частям, в пределах суточного лимита сайта.

notarif.customs.uz пускает ~500 запросов в сутки с адреса (потом HTTP 429, `blockType: day`), а полный
обход дерева — около 6 тыс. запросов. Поэтому каждый запуск (раз в сутки, beat → `refresh_tnved_codes`)
тратит не больше `TNVED_REQUEST_BUDGET` запросов, сохраняет место и останавливается; следующий запуск
продолжает с него. Один цикл занимает около двух недель, новый начинается не раньше чем через
`TNVED_CYCLE_PAUSE` после конца прошлого.

Состояние (очередь непройденных префиксов и собранные листья) — JSON-файл в приватном хранилище
(S3-бакет `erp-private` через `get_private_storage`, в dev/тестах — MEDIA_ROOT): миграция не нужна. Краткая сводка продвижения
дублируется в кэш — её читает карточка «Состояние», не обращаясь к хранилищу на каждый /health.

Польза сразу: листья завершённой группы пишутся в HSCode по мере обхода (upsert без закрытия
исчезнувших). Закрытие исчезнувших и предохранитель `MIN_EXPECTED_CODES` — только по полному обходу.
Порядок: сначала группы, коды которых уже стоят в карточках товаров, затем остальные.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from datetime import datetime, timedelta

from django.core.cache import cache
from django.core.files.base import ContentFile
from django.utils import timezone

from core.storage import get_private_storage

from .tnved import (
    LEAF_CODE_LENGTH,
    PATH_FROM_LEVEL,
    TNVED_REQUEST_PAUSE,
    TNVED_REQUEST_TIMEOUT,
    BudgetExceeded,
    NotarifSession,
    RateLimited,
    clean_title,
    normalize_hs_code,
    sync_tnved_codes,
)

logger = logging.getLogger(__name__)

STATE_DIR = "system/tnved_crawl"
STATE_PREFIX = "state-"
LOCK_KEY = "tnved:crawl_lock"
#: Срок блокировки не меньше `time_limit` задачи `refresh_tnved_codes` (1800 с): упавший запуск отпускает её сам.
TNVED_LOCK_TTL = 1800 + 120
PROGRESS_CACHE_KEY = "tnved:crawl_progress"
#: Кэш — volatile-lru: запись обязана иметь срок; обновляется каждым запуском (раз в сутки).
PROGRESS_CACHE_TTL = 30 * 24 * 3600
#: Запросов за один запуск (с открытием сессии и повторами) — с запасом под суточный лимит сайта.
TNVED_REQUEST_BUDGET = 400
TNVED_CYCLE_PAUSE = timedelta(days=7)
#: Обход, не продвинувшийся дольше этого срока, карточка «Состояние» показывает как сбой.
TNVED_STALL_AFTER = timedelta(days=3)


def _blank_state() -> dict:
    return {
        "phase": "idle",  # idle | crawling
        "cycle_started_at": None,
        "progress_at": None,
        "finished_at": None,
        "groups_total": 0,
        "queue": None,  # None — список групп ещё не получен; иначе [[префикс, путь-названий], …]
        "leaves": [],  # [[код, наименование-путь], …] текущего цикла
        "flushed": [],  # группы, уже записанные в HSCode
    }


def _versions(storage) -> list[str]:
    try:
        _, files = storage.listdir(STATE_DIR)
    except (FileNotFoundError, NotADirectoryError):
        return []
    return sorted(name for name in files if name.startswith(STATE_PREFIX))


def load_state() -> dict:
    """Последняя версия состояния; пусто — новый цикл с чистого листа."""
    storage = get_private_storage()
    versions = _versions(storage)
    if not versions:
        return _blank_state()
    with storage.open(f"{STATE_DIR}/{versions[-1]}") as stream:
        return {**_blank_state(), **json.loads(stream.read().decode("utf-8"))}


def progress_summary(state: dict) -> dict:
    queue = state.get("queue")
    remaining = {item[0][:2] for item in queue} if queue else set()
    total = state.get("groups_total") or 0
    return {
        "active": state.get("phase") == "crawling",
        "groups_total": total,
        "groups_done": max(total - len(remaining), 0) if queue is not None else 0,
        "progress_at": state.get("progress_at"),
        "finished_at": state.get("finished_at"),
    }


def save_state(state: dict) -> None:
    """Новая версия файла рядом со старой, старые удаляются только после записи новой.

    Заменять один файл (удалить → записать) нельзя: S3-хранилище не перезаписывает (`file_overwrite=False`),
    а падение между «удалить» и «записать» стоило бы всего пройденного. Версия — отдельное имя
    `state-<наносекунды>.json`, читается всегда последняя; упавшая запись оставляет прежнюю версию целой,
    упавшая уборка — лишнюю старую, которую уберёт следующее сохранение."""
    storage = get_private_storage()
    payload = json.dumps(state, ensure_ascii=False).encode("utf-8")
    saved = storage.save(f"{STATE_DIR}/{STATE_PREFIX}{time.time_ns():020d}.json", ContentFile(payload))
    newest = saved.rsplit("/", 1)[-1]
    for name in _versions(storage):
        if name < newest:
            try:
                storage.delete(f"{STATE_DIR}/{name}")
            except Exception:  # noqa: BLE001 — лишняя старая версия безвредна, следующее сохранение уберёт
                logger.warning("ТН ВЭД: не удалось убрать старую версию состояния %s", name, exc_info=True)
    cache.set(PROGRESS_CACHE_KEY, progress_summary(state), PROGRESS_CACHE_TTL)


def cached_progress() -> dict | None:
    """Сводка продвижения для карточки «Состояние»; `None` — кэш пуст (Redis потерян)."""
    return cache.get(PROGRESS_CACHE_KEY)


def _moment(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def catalog_group_codes() -> set[str]:
    """Первые два знака кодов ТН ВЭД, уже внесённых в карточки товаров."""
    from catalog.models import Product

    codes = Product.objects.exclude(hs_code="").values_list("hs_code", flat=True).distinct()
    return {digits[:2] for digits in (normalize_hs_code(code) for code in codes) if len(digits) >= 2}


def order_groups(groups: list[str]) -> list[str]:
    """Сначала группы из каталога, затем остальные; внутри — по возрастанию кода."""
    wanted = catalog_group_codes()
    return sorted(groups, key=lambda code: (code not in wanted, code))


def _flush_group(state: dict, group: str) -> int:
    rows = [[code, name, None, None] for code, name in state["leaves"] if code[:2] == group]
    if rows:
        sync_tnved_codes(rows, partial=True, initial_load=state.get("finished_at") is None)
    state["flushed"].append(group)
    return len(rows)


def _expand(state: dict, session: NotarifSession, result: dict) -> None:
    """Раскрывает голову очереди: листья — в `leaves`, остальные узлы — в начало очереди."""
    prefix, path = state["queue"][0]
    children = []
    for node in session.tree(prefix):
        code = normalize_hs_code(str(node["code"]))
        if len(code) <= len(prefix) or not code.startswith(prefix):
            continue
        title = clean_title(node.get("name"))
        branch = path + [title] if len(code) >= PATH_FROM_LEVEL and title else path
        if len(code) >= LEAF_CODE_LENGTH:
            state["leaves"].append([code, ":".join(branch)])
        else:
            children.append([code, branch])
    state["queue"][0:1] = children
    state["progress_at"] = timezone.now().isoformat()
    group = prefix[:2]
    if group not in state["flushed"] and all(item[0][:2] != group for item in state["queue"]):
        result["flushed_leaves"] += _flush_group(state, group)
        result["flushed_groups"] += 1
        save_state(state)


def _advance(state: dict, session: NotarifSession, budget: int, result: dict) -> None:
    while True:
        if state["queue"] is not None and not state["queue"]:
            _complete(state, result)
            return
        if session.requests >= budget:
            result["status"] = "budget"
            return
        if state["queue"] is None:
            codes = [normalize_hs_code(str(n["code"])) for n in session.tree("")]
            groups = order_groups([code for code in codes if len(code) == 2])
            state["queue"] = [[code, []] for code in groups]
            state["groups_total"] = len(groups)
            state["progress_at"] = timezone.now().isoformat()
            continue
        _expand(state, session, result)


def _complete(state: dict, result: dict) -> None:
    """Очередь пуста: полный набор листьев — через предохранитель, с закрытием исчезнувших."""
    rows = [[code, name, None, None] for code, name in state["leaves"]]
    try:
        result["summary"] = sync_tnved_codes(rows, initial_load=state.get("finished_at") is None)
        result["status"] = "complete"
    finally:
        # Цикл кончился и при отказе предохранителя: повтор — через `TNVED_CYCLE_PAUSE`, а не каждый день.
        state.update(_blank_state(), finished_at=timezone.now().isoformat(), groups_total=state["groups_total"])


def run_crawl(budget: int = TNVED_REQUEST_BUDGET, *, pause: float = TNVED_REQUEST_PAUSE) -> dict:
    """Один запуск обхода в пределах бюджета запросов. Возвращает сводку (`status`: busy / waiting / budget /
    rate_limited / complete).

    Запуск эксклюзивен (задача beat, `manage.py sync_tnved`): блокировка в кэше со сроком `TNVED_LOCK_TTL`;
    занято — `busy` без единого запроса к сайту и без чтения состояния. Недоступный кэш = «занято»: лучше
    пропустить сутки, чем двойной обход и двойной расход суточного лимита."""
    token = uuid.uuid4().hex
    if not cache.add(LOCK_KEY, token, TNVED_LOCK_TTL):
        logger.info("ТН ВЭД: обход уже идёт (блокировка занята) — запуск пропущен")
        return {"status": "busy", "requests": 0}
    try:
        return _run_locked(budget, pause)
    finally:
        if cache.get(LOCK_KEY) == token:
            cache.delete(LOCK_KEY)


def _run_locked(budget: int, pause: float) -> dict:
    import httpx

    now = timezone.now()
    state = load_state()
    if state["phase"] != "crawling":
        finished = _moment(state.get("finished_at"))
        if finished and now < finished + TNVED_CYCLE_PAUSE:
            return {"status": "waiting", "next_cycle_at": (finished + TNVED_CYCLE_PAUSE).isoformat()}
        state = {
            **_blank_state(),
            "phase": "crawling",
            "cycle_started_at": now.isoformat(),
            "progress_at": now.isoformat(),
            "finished_at": state.get("finished_at"),
        }

    result = {"status": "budget", "requests": 0, "flushed_groups": 0, "flushed_leaves": 0}
    session = None
    try:
        with httpx.Client(timeout=TNVED_REQUEST_TIMEOUT, follow_redirects=True) as client:
            session = NotarifSession(client, pause=pause, budget=budget)
            try:
                session.open()
                _advance(state, session, budget, result)
            except BudgetExceeded:
                result["status"] = "budget"
            except RateLimited as exc:
                logger.warning("ТН ВЭД: %s", exc)
                result["status"] = "rate_limited"
    finally:
        if session is not None:
            result["requests"] = session.requests
        save_state(state)
    result.update(progress_summary(state), leaves=len(state["leaves"]))
    logger.info("ТН ВЭД: запуск обхода: %s", result)
    return result

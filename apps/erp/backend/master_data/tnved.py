"""Синхронизация классификатора ТН ВЭД с notarif.customs.uz (ГТК РУз).

Источник — открытый справочник сайта таможенного тарифа (https://notarif.customs.uz/notarif/),
тот же JSON-поиск `hscodeSearch?action=hstree`, которым питается дерево на его странице.
Запросы идут так же, как у самого сайта (решение владельца 2026-12-14): с cookie сессии и
заголовком Referer его страницы; без них сайт отвечает 401/403. Клиентом остаётся наш httpx,
браузером не представляемся.

Обход: сессия → язык RU → группы (q="") → позиции (q="84") → субпозиции (q="8471") → листья
(q="847130", 10 знаков). Наименование листа собирается из названий родителей от товарной
позиции через «:» («Лошади:чистопородные…:…»): на этом держится триграммный поиск подсказки
(`catalog/hs_suggest.py`). Строки отдаются в формате `[код, наименование, ед., доп.ед.]`, который
понимает `sync_tnved_codes`; единицы дерево не отдаёт (их даёт только карточка `action=search`
по каждому листу — это ещё ~12 тыс. запросов и час сверх обхода), поэтому они `None` =
«не знаем», и уже сохранённые единицы синхронизация не затирает.

Сайт берём бережно: строго последовательно, с паузой `TNVED_REQUEST_PAUSE` между запросами,
сетевая ошибка и 5xx повторяются не больше `TNVED_MAX_RETRIES` раз, при 401/403 сессия
открывается заново один раз, 429 (суточный лимит сайта) прерывает обход сразу. Полный обход — ~7 тыс. запросов, около получаса. Поэтому
синхронизация живёт в еженедельной Celery-задаче на очереди `imports`, а не в request path.

Семантика повторного прогона — как у import_hs_codes: ключ — сам код, наименования
обновляются, дубли не плодятся. Коды, исчезнувшие из выгрузки, НЕ удаляются, а
закрываются `valid_until` (старые документы должны читаться); вернувшийся код
открывается заново. Предохранитель `MIN_EXPECTED_CODES` не даёт урезанному ответу
сервера закрыть полсправочника.
"""

from __future__ import annotations

import logging
import re
import time

logger = logging.getLogger(__name__)

NOTARIF_BASE_URL = "https://notarif.customs.uz/notarif/"
NOTARIF_LANG_URL = NOTARIF_BASE_URL + "langT"
NOTARIF_TREE_URL = NOTARIF_BASE_URL + "hscodeSearch"
TNVED_SOURCE = "notarif.customs.uz"
# Прежний источник (tarif.customs.uz переехал): записи с ним читаются как «свои» — иначе
# карточка «Состояние» не нашла бы свежесть у баз, наполненных до переезда.
TNVED_LEGACY_SOURCES = ("tarif.customs.uz",)
TNVED_SOURCES = (TNVED_SOURCE, *TNVED_LEGACY_SOURCES)
TNVED_LANGUAGE = "RU"
TNVED_REQUEST_TIMEOUT = 30
# Пауза между любыми двумя запросами к сайту (не меньше 0.2 с — условие владельца).
TNVED_REQUEST_PAUSE = 0.25
TNVED_MAX_RETRIES = 3
TNVED_RETRY_PAUSE = 5.0
LEAF_CODE_LENGTH = 10
# Путь в наименовании начинается с товарной позиции (4 знака): название группы («Живые
# животные») слишком общее и только размывает триграммное сходство.
PATH_FROM_LEVEL = 4
# В номенклатуре РУз ~13 тыс. десятизначных кодов. Ответ заметно короче — это обрыв или
# поломка источника, а не реальное сокращение классификатора: такой прогон прерываем.
MIN_EXPECTED_CODES = 10_000

_DIGITS = re.compile(r"\D+")


def normalize_hs_code(raw: str) -> str:
    """Только цифры: вычищает пробелы и точки-разделители («0101 21 000 0» → «0101210000»)."""
    return _DIGITS.sub("", raw or "")


class TnvedSourceError(RuntimeError):
    """Сайт таможни не отдал классификатор: отказ в доступе или сбой после повторов."""


_LEADING_NOISE = re.compile(r"^[\s\-\u2013\u2014]+")


def _clean_title(raw: str) -> str:
    """Название узла без неразрывных пробелов, ведущих тире-отступов и хвостового «:»."""
    text = " ".join(str(raw or "").split())
    return _LEADING_NOISE.sub("", text).rstrip(" :")


class _NotarifSession:
    """Сессия сайта: cookie, русский язык и Referer на каждом запросе, пауза и повторы."""

    def __init__(self, client, pause: float = TNVED_REQUEST_PAUSE):
        self.client = client
        self.pause = pause
        self.requests = 0
        self._headers = {"Referer": NOTARIF_BASE_URL}

    def _send(self, method: str, url: str, **kwargs):
        """Один запрос с паузой, повторами на сетевой ошибке и 5xx; 401/403 отдаёт как есть."""
        import httpx

        last = "нет ответа"
        for attempt in range(TNVED_MAX_RETRIES + 1):
            time.sleep(TNVED_RETRY_PAUSE if attempt else self.pause)
            self.requests += 1
            try:
                response = self.client.request(method, url, headers=self._headers, **kwargs)
            except httpx.TransportError as exc:
                last = f"{type(exc).__name__}: {exc}"
            else:
                if response.status_code < 500:
                    return response
                last = f"HTTP {response.status_code}"
            logger.warning("ТН ВЭД: %s %s — %s (попытка %s)", method, url, last, attempt + 1)
        raise TnvedSourceError(f"notarif.customs.uz не отвечает ({last}) после {TNVED_MAX_RETRIES} повторов.")

    def open(self) -> None:
        """Сессия (cookie) и русский язык: по умолчанию сайт отдаёт узбекскую латиницу."""
        self.client.cookies.clear()
        self._check(self._send("GET", NOTARIF_BASE_URL))
        self._check(self._send("POST", NOTARIF_LANG_URL, data={"lang": TNVED_LANGUAGE}))

    @staticmethod
    def _check(response) -> None:
        if response.status_code == 429:
            # Сайт считает запросы за сутки (JSON `blockType: day`): повторы только углубляют блокировку.
            raise TnvedSourceError(
                "notarif.customs.uz: превышен лимит запросов (HTTP 429, "
                f"{response.text[:120]!r}) — обход прерван, справочник не тронут."
            )
        if response.status_code in (401, 403):
            raise TnvedSourceError(
                f"notarif.customs.uz отказал в доступе (HTTP {response.status_code}): сайт, видимо, "
                "поменял правила сессии или Referer — обход нужно сверить с его страницей."
            )
        response.raise_for_status()

    def tree(self, prefix: str) -> list[dict]:
        """Прямые потомки префикса: `[{code, name}]`. 401/403 — одно переоткрытие сессии."""
        params = {"action": "hstree", "q": prefix}
        response = self._send("GET", NOTARIF_TREE_URL, params=params)
        if response.status_code in (401, 403):
            logger.info("ТН ВЭД: сессия отклонена (HTTP %s) — открываем заново", response.status_code)
            self.open()
            response = self._send("GET", NOTARIF_TREE_URL, params=params)
        self._check(response)
        payload = response.json()
        if not isinstance(payload, list):
            raise TnvedSourceError(f"notarif.customs.uz: для q={prefix!r} ожидался список, пришло {type(payload)}.")
        return [item for item in payload if isinstance(item, dict) and item.get("code")]


def fetch_tnved_rows(pause: float = TNVED_REQUEST_PAUSE, timeout: float = TNVED_REQUEST_TIMEOUT) -> list[list]:
    """Обходит дерево notarif.customs.uz и отдаёт строки `[код, наименование-путь, None, None]`."""
    import httpx

    rows: list[list] = []
    seen: set[str] = set()
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        session = _NotarifSession(client, pause=pause)
        session.open()

        def walk(prefix: str, path: list[str]) -> None:
            for node in session.tree(prefix):
                code = normalize_hs_code(str(node["code"]))
                if len(code) <= len(prefix) or not code.startswith(prefix) or code in seen:
                    continue
                seen.add(code)
                title = _clean_title(node.get("name"))
                # Путь копится от товарной позиции; до неё названия групп/разделов не берём.
                branch = path + [title] if len(code) >= PATH_FROM_LEVEL and title else path
                if len(code) >= LEAF_CODE_LENGTH:
                    rows.append([code, ":".join(branch), None, None])
                else:
                    walk(code, branch)
                    if len(code) == 2:
                        logger.info("ТН ВЭД: группа %s, листьев %s, запросов %s", code, len(rows), session.requests)

        walk("", [])
    return rows


def sync_tnved_codes(rows: list[list] | None = None) -> dict:
    """Синхронизирует HSCode с выгрузкой notarif.customs.uz. Возвращает сводку прогона.

    `rows` позволяет накатить заранее сохранённый ответ (см. `manage.py sync_tnved
    --from-file`) — тот же путь записи без получасового обхода.
    """
    from django.db import transaction
    from django.utils import timezone

    from .models import HSCode

    if rows is None:
        rows = fetch_tnved_rows()

    parsed: dict[str, dict] = {}
    skipped = 0
    for row in rows:
        code = normalize_hs_code(str(row[0]) if row else "")
        name = str(row[1] or "").strip() if len(row) > 1 else ""
        if not code or not name or len(code) % 2:
            skipped += 1
            continue
        parsed[code] = {"name": name}
        # None / нет колонки = «источник единиц не отдал»: сохранённое значение не затираем.
        for index, field in ((2, "unit_name"), (3, "extra_unit_name")):
            if len(row) > index and row[index] is not None:
                parsed[code][field] = str(row[index]).strip()

    if len(parsed) < MIN_EXPECTED_CODES:
        raise ValueError(
            f"ТН ВЭД: источник вернул {len(parsed)} кодов при ожидаемых ≥{MIN_EXPECTED_CODES} — "
            "похоже на оборванный ответ, синхронизация прервана, справочник не тронут."
        )

    today = timezone.localdate()
    now = timezone.now()
    existing = {hs_code.code: hs_code for hs_code in HSCode.objects.all()}
    # На первом наполнении valid_from не проставляем: коды действовали задолго до нас.
    initial_load = not existing

    to_create: list[HSCode] = []
    to_update: list[HSCode] = []
    for code, data in parsed.items():
        current = existing.get(code)
        if current is None:
            to_create.append(
                HSCode(
                    code=code,
                    level=len(code),
                    source=TNVED_SOURCE,
                    valid_from=None if initial_load else today,
                    **{"unit_name": "", "extra_unit_name": "", **data},
                )
            )
            continue
        fresh = {field: data.get(field, getattr(current, field)) for field in ("name", "unit_name", "extra_unit_name")}
        changed = any(getattr(current, field) != value for field, value in fresh.items()) or (
            current.valid_until is not None
        )
        if changed:
            for field, value in fresh.items():
                setattr(current, field, value)
            current.valid_until = None  # код снова в действующей редакции
            current.source = TNVED_SOURCE
            current.updated_at = now
            to_update.append(current)

    # Закрываем только то, за что отвечает эта выгрузка: десятизначные действующие коды.
    # Промежуточные уровни (2/4/6/8) могли прийти из CSV-редакций — их не трогаем.
    vanished_ids = [
        hs_code.pk
        for code, hs_code in existing.items()
        if hs_code.level == 10 and hs_code.valid_until is None and code not in parsed
    ]

    with transaction.atomic():
        HSCode.objects.bulk_create(to_create, batch_size=500)
        HSCode.objects.bulk_update(
            to_update,
            ["name", "unit_name", "extra_unit_name", "valid_until", "source", "updated_at"],
            batch_size=500,
        )
        closed = HSCode.objects.filter(pk__in=vanished_ids).update(valid_until=today, updated_at=now)
        linked = link_hs_parents()

    summary = {
        "fetched": len(parsed),
        "created": len(to_create),
        "updated": len(to_update),
        "closed": closed,
        "skipped": skipped,
        "linked": linked,
    }
    logger.info("ТН ВЭД: синхронизация завершена: %s", summary)
    return summary


def link_hs_parents() -> int:
    """Иерархия выводится из самих кодов: у 10-значного родитель — ближайший более короткий."""
    from .models import HSCode

    by_code = dict(HSCode.objects.values_list("code", "id"))
    linked = 0
    for code, pk in by_code.items():
        parent_id = None
        for cut in range(len(code) - 2, 1, -2):
            parent_id = by_code.get(code[:cut])
            if parent_id:
                break
        if parent_id and parent_id != pk:
            linked += HSCode.objects.filter(pk=pk).exclude(parent_id=parent_id).update(parent_id=parent_id)
    return linked

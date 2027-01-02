"""Расчёт · Заявки в расчёте и расчёт по заявке (контракт: tag `calc`, 0.26.0; D2-1, SPEC-v3 §7.4).

BFF не решает (CONVENTIONS.md §2 п. 2): зону строки, визы, «Расчёт готов» (только со всеми визами),
правку закупки и цены решает ERP (`/api/v1/calc/*`, права `quote.visa_goods`, `quote.visa_services`,
`quote.build`). Здесь — доступ к разделам каталога (чтение — `erp.calc`; начать, «Расчёт готов»,
ИИ-разбор — `erp.calc` полный; строки — `erp.calc.goods` или `erp.calc.services` полный), адресация
заявки по номеру ЗВ/ПР (номер выдаёт ERP, `Deal.number`; заявка ищется отбором `?number=` среди
заявок с заданием расчёта, `id` из номера не разбирается), вырезание полей с ограничением и перевод
ошибок ERP.
"""

import mimetypes
import re
from typing import Annotated, Any, Literal
from urllib.parse import unquote

from fastapi import APIRouter, Body, Path, Query, Request, status
from fastapi.responses import StreamingResponse

from app.calc_guards import Builder, Reader, ZoneHolder
from app.clients.erp_company import Call, ErpCompany, erp_error
from app.deps import Authed
from app.eds_legacy_import import (
    discard_legacy,
    live_legacy_import,
    own_legacy_import,
    register_legacy,
)
from app.erp_request_files import stream_request_file
from app.errors import PlatformError
from app.feeds.models import Reminded
from app.feeds.numbers import deal_number
from app.kept_documents import KEPT_SECONDS
from app.refusal import forbidden_for, name_step_deciders, who_can_of
from app.schemas_eds_imports import LegacyImportRef
from app.schemas_erp_calc import (
    CalcCatalogItem,
    CalcCatalogPage,
    CalcCloseIn,
    CalcCloseReason,
    CalcCloseReasonList,
    CalcContactIn,
    CalcCopyIn,
    CalcCopyResult,
    CalcExecutorIn,
    CalcExecutorOption,
    CalcExecutorOptionList,
    CalcLinePatch,
    CalcLinesIn,
    CalcLostIn,
    CalcParseIn,
    CalcParseJob,
    CalcParseResult,
    CalcPrevious,
    CalcPreviousPage,
    CalcProposalLine,
    CalcRequestCard,
    CalcRequestList,
    CalcReviseIn,
    CalcSheet,
    CalcTermsPatch,
    CalcWithdrawIn,
    CalcZoneCandidate,
    CalcZoneCandidateList,
    CalcZoneExecutorIn,
    to_mismatches,
    to_request_card,
    to_row,
    to_sheet,
    zones_of,
)
from app.single_flight import single_flight

router = APIRouter(prefix="/erp", tags=["calc"])

Number = Annotated[str, Path(min_length=1, max_length=40)]
LineId = Annotated[str, Path(pattern=r"^[0-9]+$", max_length=12)]

ZONE_SECTION = {"goods": "erp.calc.goods", "service": "erp.calc.services"}
#: План 1.1: файл заявки для разбора — предел ERP (`AI_IMPORT_MAX_BYTES`, 10 МБ) и поля формы.
MAX_PARSE_FILE_BYTES = 10 * 1024 * 1024
MAX_PARSE_BODY_BYTES = MAX_PARSE_FILE_BYTES + 64 * 1024
# Отказ правила строки ERP (400) -> поле контракта (`details.fields`).

_FIELD_OF = {
    "FILE_TYPE_UNSUPPORTED": "file",
    "FILE_TOO_LARGE": "file",
    "CLIENT_PRICE_BELOW_COST": "client_price",
    "MARKUP_OUT_OF_RANGE": "client_price",
    "REASON_REQUIRED": "reason",
    "REASON_UNKNOWN": "reason",
    "EXECUTOR_NOT_ELIGIBLE": "executor",
    "ZONE_CANDIDATE_NOT_ELIGIBLE": "executor",
    "COMMENT_REQUIRED": "comment",
    "SERVICE_COST_FROM_CREW": "purchase_price",
    "GOODS_HAVE_NO_CREW": "crew_rate",
    "NAME_REQUIRED": "name",
    "PRODUCT_NOT_FOUND": "product_id",
    "PRODUCT_ARCHIVED": "product_id",
    "UNIT_NOT_FOUND": "unit_code",
    "BAD_CURRENCY": "purchase_currency",
    "KIND_FROM_CATALOG": "kind",
    "VALID_UNTIL_IN_PAST": "valid_until",
}
_MESSAGES = {
    # The screen re-reads the calculation after a zone refusal, so these do not ask to refresh
    "ZONE_TAKEN": "Исполнитель уже назначен.",
    "ZONE_ALREADY_SIGNED": "Расчёт по этой зоне уже подтверждён: исполнитель не нужен.",
    "ZONE_REQUEST_CLOSED": "Заявка закрыта или ушла дальше расчёта: исполнитель не нужен.",
    "ZONE_NOT_NEEDED": "В расчёте нет строк этой зоны: исполнитель не нужен.",
    "AMOUNT_TOO_LARGE": (
        "Сумма строки по курсу слишком велика: проверьте валюту закупки — "
        "сумма в сумах стоит у строки в другой валюте."
    ),
    "VISAS_MISSING": (
        "Не все строки подтверждены: «Расчёт готов» станет доступна после виз всех строк."
    ),
    "QUOTE_NOT_DRAFT": (
        "Расчёт уже на одобрении: строки не правятся, пока КП не вернут на доработку."
    ),
    "QUOTE_FROZEN": "КП уже отправлено клиенту: строки не правятся.",
    "LINE_INCOMPLETE": "Сначала заполните закупку и цену клиенту.",
    "CATALOG_MATCH_PENDING": "Сначала выберите позицию каталога или «Новая позиция».",
    "PURCHASE_REQUIRED": "Сначала укажите закупку: от неё считается наценка.",
    "OFFER_NOT_AVAILABLE": "Цена партнёра уже не действует: выберите другую или запросите цену.",
    "CALC_NOT_STARTED": "Расчёт ещё не начат.",
    "DEAL_NOT_IN_CALCULATION": (
        "Заявка закрыта или ушла дальше расчёта: КП на одобрение отсюда не отправить."
    ),
    "QUOTE_NOT_REJECTED_BY_CLIENT": (
        "Новая версия КП и отказ по заявке доступны, когда клиент отклонил КП и заявка в расчёте."
    ),
    "QUOTE_NOT_AWAITING_CLIENT": (
        "КП уже не ждёт решения клиента: оно принято, отклонено, закрыто или заменено "
        "новой версией. Обновите экран."
    ),
    "REQUEST_NOT_EDITABLE": (
        "Заявка закрыта или стала проектом: исполнителя не сменить. Обновите экран."
    ),
    "QUOTE_ALREADY_SENT": (
        "КП уже отправлено клиенту: используйте «Отозвать и исправить». Обновите экран."
    ),
    "QUOTE_NOT_READY_TO_SEND": (
        "КП уже нельзя исправить так: оно не одобрено или заменено новой версией. Обновите экран."
    ),
    "REQUEST_NOT_CLOSABLE": (
        "Заявку уже нельзя закрыть: она закрыта или стала проектом. Обновите экран."
    ),
    "CONTACT_NOT_OF_COMPANY": "Контакт должен быть человеком компании заявки.",
    "REQUEST_CLOSED": "Заявка закрыта: контакт не сменить.",
    "CONTACT_ARCHIVED": "Этот человек удалён: выберите другого.",
    "REASON_NOT_ALLOWED_AFTER_QUOTE": "КП уже у клиента: выберите другую причину.",
    "AI_DISABLED": "ИИ-разбор выключен в настройках моделей. Добавьте строки вручную.",
    "REQUEST_TEXT_EMPTY": "В заявке нет текста для разбора. Вставьте текст в поле.",
}


class ErpCalc(ErpCompany):
    """Вызовы `/api/v1/calc/*` от имени сотрудника и поиск заявки по номеру ЗВ."""

    def __init__(self, call: Call, authed: Authed | None = None) -> None:
        super().__init__(call)
        self._authed = authed

    async def deal_id(self, number: str, *, any_request: bool = False) -> int:
        """One lookup for the requests a screen sends together (SRV-LIMITS-2): the id of a number
        is kept for a few seconds of the session; «not found» is asked again."""
        wanted = number.strip()
        if self._authed is None or not wanted:
            return await self._look_up(wanted, any_request)
        redis, sid = self._authed.service.redis, self._authed.sid
        key = f"feed:{sid}:data:deal:{int(any_request)}:{wanted}"
        kept = await redis.get(key)
        if kept is not None:
            return int(kept)

        async def load() -> int:
            found = await self._look_up(wanted, any_request)
            await redis.set(key, str(found), ex=KEPT_SECONDS)
            if not any_request:  # a deal with a task is found by the wider lookup too
                await redis.set(f"feed:{sid}:data:deal:1:{wanted}", str(found), ex=KEPT_SECONDS)
            return found

        return await single_flight(key, load)

    async def _look_up(self, wanted: str, any_request: bool) -> int:
        """Заявка по номеру: лёгкий справочник ERP `GET /calc/deals/?number=` (id, номер, создана,
        стадия — без строк и виз). Номер уходит как набран, ERP сам находит сделку (год и порядковый
        номер, обозначение не важно): после принятия КП заявка — проект, и старая ссылка на номер
        заявки, и новая на номер проекта открывают одну сделку. BFF обозначение не разбирает."""
        data = (
            await self.data(
                "GET",
                "calc/deals/",
                params={"number": wanted, **({"any": 1} if any_request else {})},
            )
            if wanted
            else None
        )  # an empty filter would list every deal: never ask ERP with it
        for deal in data.get("results", []) if isinstance(data, dict) else []:
            if isinstance(deal, dict) and deal.get("id") is not None:
                return int(deal["id"])
        raise PlatformError(
            "NOT_FOUND",
            "Заявки нет среди заявок с заданием расчёта.",
            status_code=404,
            source="erp",
            details={"reason": "calc_task_not_found"},
        )

    async def call_calc(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        content: bytes | None = None,
        content_type: str | None = None,
    ) -> Any:
        response = await self._call(
            "erp",
            method,
            f"/api/v1/calc/{path}",
            json=json,
            params=params,
            content=content,
            content_type=content_type,
        )
        if response.status_code >= 400:
            raise calc_error(response)
        return response.json()


def calc_error(response: Any) -> PlatformError:
    """Ответ ERP -> ошибка контракта: 400 — 422 с полем, 409 — `CONFLICT`, 403 и 404 — с
    `details.reason` (код ERP в нижнем регистре)."""
    try:
        body = response.json()
    except ValueError:
        body = None
    code = body.get("detail") if isinstance(body, dict) else None
    if not isinstance(code, str):
        return erp_error(response)
    details: dict[str, Any] = {
        "backend_status": response.status_code,
        "backend_code": code,
        "reason": code.lower(),
    }
    if isinstance(body, dict) and isinstance(body.get("missing"), int):
        details["missing"] = body["missing"]
    if isinstance(body, dict) and isinstance(body.get("executor"), str):
        details["executor"] = body["executor"]  # ZONE-EXEC-1: кто уже ведёт зону
    if response.status_code == 400:
        fields = (
            [_FIELD_OF[code]] if code in _FIELD_OF else sorted(k for k in body if k != "detail")
        )
        if fields:
            details["fields"] = fields
        return PlatformError(
            "VALIDATION_FAILED",
            (
                "Карточка в архиве. Верните её из архива в «Товары → Позиции»."
                if code == "PRODUCT_ARCHIVED"
                else "Проверьте заполнение полей."
            ),
            status_code=422,
            source="erp",
            details=details,
        )
    if response.status_code == 409:
        message = _MESSAGES.get(code, "Действие сейчас недоступно: обновите экран.")
        if code == "ZONE_TAKEN" and "executor" in details:
            message = f"Исполнитель уже назначен: {details['executor']}."
        return PlatformError("CONFLICT", message, status_code=409, source="erp", details=details)
    if response.status_code == 429 and isinstance(body, dict):
        retry = body.get("retry_after_seconds")
        return PlatformError(
            "TOO_MANY_REQUESTS",
            "Напоминание уже отправлено. Повторить можно позже.",
            status_code=429,
            source="erp",
            details={
                **details,
                "reason": "remind_rate_limited",
                **({"retry_after_seconds": retry} if isinstance(retry, int) else {}),
            },
            headers={"Retry-After": str(retry if isinstance(retry, int) else 3600)},
        )
    if response.status_code in (403, 404):
        error = erp_error(response)
        error.body.details = {**(error.body.details or {}), "reason": code.lower()}
        if response.status_code == 403 and isinstance(body, dict):
            # RESP-CALC: общий отказ {reason, who_can[], next?}: имя и должность, без контактов
            who = body.get("who_can")
            if isinstance(who, list):
                error.body.who_can = who_can_of([p for p in who if isinstance(p, dict)]) or []
        return error
    return erp_error(response)


def _erp(authed: Authed) -> ErpCalc:
    return ErpCalc(authed.call, authed)


async def _sheet(
    authed: Authed, number: str, method: str, suffix: str, json: Any = None
) -> CalcSheet:
    erp = _erp(authed)
    deal_id = await erp.deal_id(number)
    raw = await erp.call_calc(method, f"{deal_id}/{suffix}", json=json)
    sheet = to_sheet(raw, authed.fields, authed.access)
    await name_step_deciders(authed.call, sheet.waiting)
    return sheet


@router.get(
    "/calc/requests",
    response_model=CalcRequestList,
    response_model_exclude_unset=True,
    operation_id="listCalcRequests",
)
async def list_requests(
    authed: Reader,
    mine: Annotated[bool, Query()] = False,
    state: Annotated[Literal["open", "closed", "all"] | None, Query()] = None,
    q: Annotated[str, Query(max_length=200)] = "",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CalcRequestList:
    """Реестр заявок: без `state` — как раньше (в работе, одним списком); с `state` — вкладки
    «В работе / Закрытые / Все», поиск `q` и страницы. Видимость — права `erp.calc` и правила ERP,
    шире не становится."""
    params: dict[str, Any] = {}
    if mine:
        params["mine"] = 1
    if state is not None:
        params.update({"state": state, "q": q.strip(), "limit": limit, "offset": offset})
    data = await _erp(authed).call_calc("GET", "tasks/", params=params or None)
    total = data.get("count") if isinstance(data, dict) else None
    return CalcRequestList(
        items=[to_row(row) for row in data.get("results", [])],
        total=total if isinstance(total, int) else None,
    )


@router.get(
    "/calc/catalog",
    response_model=CalcCatalogPage,
    operation_id="searchCalcCatalog",
)
async def search_catalog(
    authed: Reader,
    q: Annotated[str, Query(min_length=1, max_length=200)],
    asked: Annotated[str, Query(max_length=500)] = "",
) -> CalcCatalogPage:
    params = {"q": q, **({"asked": asked} if asked else {})}
    rows = (await _erp(authed).call_calc("GET", "catalog/", params=params)).get("results", [])
    return CalcCatalogPage(
        items=[
            CalcCatalogItem(
                id=str(row["id"]),
                name=row["name"],
                article=row.get("article") or "",
                kind=row["kind"],
                on_hand=row.get("on_hand") or 0,
                supplier_name=row.get("supplier_name"),
                lead_days=row.get("lead_days"),
                mismatch=to_mismatches(row.get("mismatch")),
            )
            for row in rows
        ]
    )


@router.get(
    "/calc-jobs/{job_id}",
    response_model=CalcParseResult,
    response_model_exclude_unset=True,
    operation_id="getCalcParse",
)
async def get_parse(
    authed: Builder, job_id: Annotated[str, Path(pattern=r"^[A-Za-z0-9-]+$", max_length=64)]
) -> CalcParseResult:
    response = await authed.call("erp", "GET", f"/api/v1/sourcing/ai-status/{job_id}/")
    if response.status_code == 403:
        raise PlatformError("NOT_FOUND", "Разбор не найден.", status_code=404, source="erp")
    if response.status_code >= 400:
        raise calc_error(response)
    data = response.json()
    result = data.get("result") if isinstance(data, dict) else None
    if not isinstance(result, dict):
        return CalcParseResult(status="pending", lines=[])
    if "proposal" in result:
        return CalcParseResult(
            status="done",
            lines=[
                CalcProposalLine(**{**row, "unit_code": str(row.get("unit_code") or "")})
                for row in result["proposal"]
            ],
            recognized=int(result.get("recognized") or 0),
            truncated=bool(result.get("truncated")),
        )
    reason = result.get("error") or result.get("message") or "ai_job_failed"
    return CalcParseResult(status="failed", lines=[], reason=str(reason).lower())


@router.get(
    "/calc/{number}",
    response_model=CalcSheet,
    response_model_exclude_unset=True,
    operation_id="getCalcSheet",
)
async def get_sheet(authed: Reader, number: Number) -> CalcSheet:
    return await _sheet(authed, number, "GET", "")


@router.get(
    "/calc/{number}/request-files/{file_id}",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/octet-stream": {}}}},
    operation_id="downloadCalcRequestFile",
)
async def download_request_file(
    authed: Reader, number: Number, file_id: Annotated[int, Path(ge=1, le=2**31 - 1)]
) -> StreamingResponse:
    """Файл заявки клиента (СЦ-10) потоком, всегда как вложение; права на файл — у ERP."""
    deal_id = await _erp(authed).deal_id(number, any_request=True)  # и файл черновика без расчёта
    return await stream_request_file(authed, deal_id, file_id)


@router.post(
    "/calc/{number}/start",
    response_model=CalcSheet,
    response_model_exclude_unset=True,
    operation_id="startCalc",
)
async def start(authed: Builder, number: Number) -> CalcSheet:
    return await _sheet(authed, number, "POST", "start/")


@router.post(
    "/calc/{number}/lines",
    response_model=CalcSheet,
    response_model_exclude_unset=True,
    operation_id="addCalcLines",
)
async def add_lines(authed: Builder, number: Number, body: CalcLinesIn) -> CalcSheet:
    # Зона строки по каталогу Платформы: строка без карточки — по `kind`, с карточкой — любая
    # зона (тип задаёт каталог ERP). Окончательно решает ERP.
    for line in body.lines:
        if line.product_id is None:
            section = ZONE_SECTION[line.kind or "goods"]
            if section not in authed.access or authed.access[section] != "full":
                raise await forbidden_for(authed.call, section, "full")
    if not any(authed.access.get(s) == "full" for s in ZONE_SECTION.values()):
        raise await forbidden_for(authed.call, "erp.calc.goods", "full")
    rows: list[dict[str, Any]] = []
    for item in body.lines:
        row = item.model_dump(exclude_none=True)
        if "product_id" in row:
            row["product_id"] = int(row["product_id"])
        rows.append(row)
    payload: dict[str, Any] = {"lines": rows}
    if (import_id := await own_legacy_import(authed, body.import_id, "request")) is not None:
        payload["import_id"] = import_id
    return await _sheet(authed, number, "POST", "lines/", payload)


async def _previous(authed: Authed, deal_id: int) -> list[dict[str, Any]]:
    data = await _erp(authed).call_calc("GET", f"{deal_id}/previous/")
    return [row for row in (data.get("results") or []) if isinstance(row, dict)]


@router.get(
    "/calc/{number}/previous",
    response_model=CalcPreviousPage,
    operation_id="listCalcPrevious",
)
async def list_previous(authed: Builder, number: Number) -> CalcPreviousPage:
    """План 1.5: прошлые расчёты того же клиента для «Как в прошлой заявке» (новые сверху)."""
    deal_id = await _erp(authed).deal_id(number)
    return CalcPreviousPage(
        items=[
            CalcPrevious(
                number=deal_number(row) or str(row.get("number") or ""),
                title=str(row.get("title") or ""),
                created_at=row["created_at"],
                lines=int(row.get("lines") or 0),
                names=[str(name) for name in row.get("names") or []],
            )
            for row in await _previous(authed, deal_id)
        ]
    )


@router.post(
    "/calc/{number}/copy",
    response_model=CalcCopyResult,
    response_model_exclude_unset=True,
    status_code=status.HTTP_201_CREATED,
    operation_id="copyCalcLines",
)
async def copy_lines(authed: ZoneHolder, number: Number, body: CalcCopyIn) -> CalcCopyResult:
    """План 1.5: состав прошлого расчёта того же клиента, цены сегодняшние. Прошлая заявка ищется
    только среди прошлых расчётов этого клиента — чужой клиент невозможен по построению."""
    erp = _erp(authed)
    deal_id = await erp.deal_id(number)
    source = next(
        (
            row
            for row in await _previous(authed, deal_id)
            if (deal_number(row) or str(row.get("number") or "")) == body.source
        ),
        None,
    )
    if source is None:
        raise PlatformError(
            "NOT_FOUND",
            "Прошлого расчёта с таким номером у клиента нет.",
            status_code=404,
            source="erp",
            details={"reason": "previous_not_found"},
        )
    raw = await erp.call_calc(
        "POST", f"{deal_id}/copy/", json={"from_deal_id": int(source["deal_id"])}
    )
    return CalcCopyResult(
        sheet=to_sheet(raw, authed.fields, authed.access), skipped=int(raw.get("skipped") or 0)
    )


@router.patch(
    "/calc/{number}/lines/{line_id}",
    response_model=CalcSheet,
    response_model_exclude_unset=True,
    operation_id="updateCalcLine",
)
async def update_line(
    authed: ZoneHolder, number: Number, line_id: LineId, body: Annotated[CalcLinePatch, Body()]
) -> CalcSheet:
    patch = body.model_dump(exclude_unset=True)
    if not patch:
        raise PlatformError(
            "VALIDATION_FAILED",
            "Проверьте заполнение полей.",
            status_code=422,
            details={"reason": "nothing_to_change"},
        )
    cost_fields = sorted({"purchase_price", "purchase_currency", "offer_id"} & set(patch))
    # Закупку товара правит тот, кто её видит: `cost_margin` или держатель зоны товаров (Q-D2-1-2).
    if (
        cost_fields
        and "cost_margin" not in authed.fields
        and "goods" not in zones_of(authed.access)
    ):
        raise PlatformError(
            "VALIDATION_FAILED",
            "Закупку правит сотрудник с доступом к себестоимости.",
            status_code=422,
            details={"reason": "cost_forbidden", "fields": cost_fields},
        )
    margin_fields = sorted({"markup_pct", "margin_pct", "price_mode"} & set(patch))
    if margin_fields and "cost_margin" not in authed.fields:
        raise PlatformError(
            "VALIDATION_FAILED",
            "Наценку и маржу правит сотрудник с доступом к себестоимости.",
            status_code=422,
            details={"reason": "cost_forbidden", "fields": margin_fields},
        )
    if patch.get("product_id") is not None:
        patch["product_id"] = int(patch["product_id"])
    if patch.get("offer_id") is not None:
        patch["offer_id"] = int(patch["offer_id"])
    return await _sheet(authed, number, "PATCH", f"lines/{line_id}/", patch)


@router.delete(
    "/calc/{number}/lines/{line_id}",
    response_model=CalcSheet,
    response_model_exclude_unset=True,
    operation_id="deleteCalcLine",
)
async def delete_line(authed: ZoneHolder, number: Number, line_id: LineId) -> CalcSheet:
    return await _sheet(authed, number, "DELETE", f"lines/{line_id}/")


@router.post(
    "/calc/{number}/lines/{line_id}/visa",
    response_model=CalcSheet,
    response_model_exclude_unset=True,
    operation_id="signCalcLine",
)
async def sign_line(authed: ZoneHolder, number: Number, line_id: LineId) -> CalcSheet:
    return await _sheet(authed, number, "POST", f"lines/{line_id}/visa/")


@router.patch(
    "/calc/{number}/terms",
    response_model=CalcSheet,
    response_model_exclude_unset=True,
    operation_id="updateCalcTerms",
)
async def update_terms(
    authed: Builder, number: Number, body: Annotated[CalcTermsPatch, Body()]
) -> CalcSheet:
    """Условия КП в черновике: оплата, срок действия, срок поставки (FR-16)."""
    patch = body.model_dump(exclude_unset=True, mode="json")
    if not patch:
        raise PlatformError(
            "VALIDATION_FAILED",
            "Проверьте заполнение полей.",
            status_code=422,
            details={"reason": "nothing_to_change"},
        )
    # Пустой текст — очистить: ERP хранит строки без null.
    for key in ("payment_terms", "delivery_note"):
        if key in patch and patch[key] is None:
            patch[key] = ""
    return await _sheet(authed, number, "PATCH", "terms/", patch)


@router.post(
    "/calc/{number}/ready",
    response_model=CalcSheet,
    response_model_exclude_unset=True,
    operation_id="markCalcReady",
)
async def mark_ready(authed: Builder, number: Number) -> CalcSheet:
    return await _sheet(authed, number, "POST", "ready/")


@router.post(
    "/calc/{number}/new-version",
    response_model=CalcSheet,
    response_model_exclude_unset=True,
    operation_id="newCalcQuoteVersion",
)
async def new_version(authed: Builder, number: Number) -> CalcSheet:
    """«Новая версия КП»: клиент отклонил КП — расчёт снова открыт черновиком версии +1 (D26G-3)."""
    return await _sheet(authed, number, "POST", "new-version/")


@router.post(
    "/calc/{number}/withdraw",
    response_model=CalcSheet,
    response_model_exclude_unset=True,
    operation_id="withdrawCalcQuote",
)
async def withdraw_quote(
    authed: Builder, number: Number, body: Annotated[CalcWithdrawIn, Body()]
) -> CalcSheet:
    """«Отозвать и исправить»: мы отзываем отправленное КП — версия «Отозвано нами», ссылки клиента
    гаснут, резервы снимаются, заявка в расчёте, черновик версии +1 (QUOTE-WITHDRAW-REVISE)."""
    reason = body.reason.strip()
    if not reason:
        raise PlatformError(
            "VALIDATION_FAILED",
            "Укажите причину отзыва.",
            status_code=422,
            details={"reason": "reason_required", "fields": ["reason"]},
        )
    return await _sheet(
        authed, number, "POST", "withdraw/", {"reason": reason, "quote_id": body.quote_id}
    )


@router.post(
    "/calc/{number}/remind",
    response_model=Reminded,
    operation_id="remindCalcWaiting",
)
async def remind_waiting(authed: Reader, number: Number) -> Reminded:
    """«Напомнить» тем, кого ждёт расчёт заявки (REQ-WAITING): ответственному заявки хватает чтения
    расчёта; право и предел «раз в час на шаг» проверяет ERP."""
    erp = _erp(authed)
    deal_id = await erp.deal_id(number)
    raw = await erp.call_calc("POST", f"{deal_id}/remind/")
    return Reminded.model_validate(raw)


Zone = Literal["goods", "services"]


@router.get(
    "/calc/{number}/zones/{zone}/candidates",
    response_model=CalcZoneCandidateList,
    operation_id="listCalcZoneCandidates",
)
async def list_zone_candidates(authed: Reader, number: Number, zone: Zone) -> CalcZoneCandidateList:
    """Кого можно назначить на свободную зону (ZONE-EXEC-1); кто вправе спрашивать, решает ERP."""
    erp = _erp(authed)
    data = await erp.call_calc("GET", f"{await erp.deal_id(number)}/zones/{zone}/candidates/")
    return CalcZoneCandidateList(
        items=[CalcZoneCandidate(**row) for row in data.get("results") or []]
    )


@router.post(
    "/calc/{number}/zones/{zone}/executor",
    response_model=CalcSheet,
    response_model_exclude_unset=True,
    operation_id="setCalcZoneExecutor",
)
async def set_zone_executor(
    authed: Reader, number: Number, zone: Zone, body: CalcZoneExecutorIn
) -> CalcSheet:
    """«Взять расчёт» и «Назначить исполнителя»: право решает ERP. Взять самому без раздела зоны
    нельзя — расчёт этой зоны сотрудник всё равно не открыл бы на правку."""
    if body.executor is None and zone not in zones_of(authed.access):
        raise await forbidden_for(authed.call, f"erp.calc.{zone}", "full")
    return await _sheet(
        authed, number, "POST", f"zones/{zone}/executor/", body.model_dump(exclude_none=True)
    )


@router.post(
    "/calc/{number}/revise",
    response_model=CalcSheet,
    response_model_exclude_unset=True,
    operation_id="reviseCalcQuote",
)
async def revise_quote(
    authed: Builder, number: Number, body: Annotated[CalcReviseIn, Body()]
) -> CalcSheet:
    """«Исправить» одобренное, но не отправленное КП: версия остаётся в истории, черновик версии +1,
    визы заново; причина необязательна (REVISE-BEFORE-SEND)."""
    payload: dict[str, Any] = {"quote_id": body.quote_id}
    reason = (body.reason or "").strip()
    if reason:
        payload["reason"] = reason
    return await _sheet(authed, number, "POST", "revise/", payload)


@router.post(
    "/calc/{number}/lost",
    response_model=CalcSheet,
    response_model_exclude_unset=True,
    operation_id="loseCalcRequest",
)
async def lose(authed: Builder, number: Number, body: Annotated[CalcLostIn, Body()]) -> CalcSheet:
    """«Отказ по заявке» с причиной после отказа клиента: стадия «Отказ», резервы снимает ERP
    (D26G-3)."""
    reason = body.reason.strip()
    if not reason:
        raise PlatformError(
            "VALIDATION_FAILED",
            "Укажите причину отказа.",
            status_code=422,
            details={"reason": "reason_required", "fields": ["reason"]},
        )
    return await _sheet(authed, number, "POST", "lost/", {"reason": reason})


@router.get(
    "/calc-close-reasons",
    response_model=CalcCloseReasonList,
    operation_id="listCalcCloseReasons",
)
async def list_close_reasons(authed: Reader) -> CalcCloseReasonList:
    """Причины «Закрыть заявку»: справочник ERP `request-close-reasons` как есть."""
    data = await _erp(authed).call_calc("GET", "close-reasons/")
    return CalcCloseReasonList(
        items=[CalcCloseReason.model_validate(row) for row in data.get("results", [])]
    )


@router.get(
    "/calc-request/{number}",
    response_model=CalcRequestCard,
    response_model_exclude_unset=True,
    operation_id="getCalcRequestCard",
)
async def request_card(authed: Reader, number: Number) -> CalcRequestCard:
    """Карточка заявки с заданием расчёта и без: текст, файлы и «Закрыть заявку» (ЛХ-2)."""
    erp = _erp(authed)
    deal_id = await erp.deal_id(number, any_request=True)
    card = to_request_card(await erp.call_calc("GET", f"{deal_id}/request/"))
    await name_step_deciders(authed.call, card.waiting)
    return card


@router.post(
    "/calc/{number}/close",
    response_model=CalcRequestCard,
    response_model_exclude_unset=True,
    operation_id="closeCalcRequest",
)
async def close_request(
    authed: Builder, number: Number, body: Annotated[CalcCloseIn, Body()]
) -> CalcRequestCard:
    """«Закрыть заявку» на любом шаге до проекта (ЛХ-2): причину, право и правила решает ERP."""
    erp = _erp(authed)
    deal_id = await erp.deal_id(number, any_request=True)
    raw = await erp.call_calc(
        "POST",
        f"{deal_id}/close/",
        json={"reason": body.reason.strip(), "comment": body.comment.strip()},
    )
    return to_request_card(raw)


@router.get(
    "/calc-request/{number}/executors",
    response_model=CalcExecutorOptionList,
    operation_id="listCalcExecutors",
)
async def list_executors(authed: Reader, number: Number) -> CalcExecutorOptionList:
    """Кому можно передать заявку: активные сотрудники с правом вести заявки (список — ERP)."""
    erp = _erp(authed)
    deal_id = await erp.deal_id(number, any_request=True)
    data = await erp.call_calc("GET", f"{deal_id}/executors/")
    return CalcExecutorOptionList(
        items=[CalcExecutorOption.model_validate(row) for row in data.get("results", [])]
    )


@router.post(
    "/calc-request/{number}/executor",
    response_model=CalcRequestCard,
    response_model_exclude_unset=True,
    operation_id="setCalcRequestExecutor",
)
async def set_executor(
    authed: Builder, number: Number, body: Annotated[CalcExecutorIn, Body()]
) -> CalcRequestCard:
    """«Передать коллеге»: исполнитель меняется, в журнал — кто и кому. Право (ответственный или
    держатель зоны продаж) и допустимость сотрудника решает ERP; отправленные КП не меняются."""
    erp = _erp(authed)
    deal_id = await erp.deal_id(number, any_request=True)
    raw = await erp.call_calc("POST", f"{deal_id}/executor/", json={"executor": body.executor})
    return to_request_card(raw)


@router.post(
    "/calc/{number}/contact",
    response_model=CalcRequestCard,
    response_model_exclude_unset=True,
    operation_id="setCalcRequestContact",
)
async def set_request_contact(
    authed: Builder, number: Number, body: Annotated[CalcContactIn, Body()]
) -> CalcRequestCard:
    """«Сменить контакт заявки» (REQ-CONTACT): активный человек компании заявки; право, проверку
    и запись в журнал делает ERP."""
    erp = _erp(authed)
    deal_id = await erp.deal_id(number, any_request=True)
    raw = await erp.call_calc(
        "POST", f"{deal_id}/contact/", json={"contact_id": int(body.contact_id)}
    )
    return to_request_card(raw)


@router.post(
    "/calc/{number}/parse",
    response_model=CalcParseJob,
    status_code=status.HTTP_202_ACCEPTED,
    response_model_exclude_unset=True,
    operation_id="parseCalcText",
)
async def parse_text(
    authed: Builder, number: Number, body: Annotated[CalcParseIn | None, Body()] = None
) -> CalcParseJob:
    erp = _erp(authed)
    deal_id = await erp.deal_id(number)
    text = body.text if body is not None and body.text else ""
    registered = await register_legacy(authed, "request", text=text, request_number=number)
    try:
        data = await erp.call_calc(
            "POST", f"{deal_id}/parse/", json={"text": text}, params=_import_params(registered)
        )
    except BaseException:
        await discard_legacy(authed, registered)
        raise
    return _job(data, registered)


def _import_params(registered: LegacyImportRef | None) -> dict[str, Any] | None:
    """Номер импорта реестра для ERP: по нему она сообщит итог чтения (ИМП-1б-2)."""
    return {"import_id": str(registered.import_id)} if registered is not None else None


def _job(data: Any, registered: LegacyImportRef | None) -> CalcParseJob:
    job = CalcParseJob(job_id=str(data["task_id"]))
    if registered is not None:
        job.registered_import = registered
    return job


def _file_too_large() -> PlatformError:
    return PlatformError(
        "VALIDATION_FAILED",
        "Файл больше 10 МБ.",
        status_code=422,
        details={"fields": ["file"], "reason": "file_too_large", "max_bytes": MAX_PARSE_FILE_BYTES},
    )


@router.post(
    "/calc/{number}/parse-file",
    response_model=CalcParseJob,
    status_code=status.HTTP_202_ACCEPTED,
    response_model_exclude_unset=True,
    operation_id="parseCalcFile",
)
async def parse_file(request: Request, authed: Builder, number: Number) -> CalcParseJob:
    """План 1.1: файл заявки (Word, Excel, PDF, изображение, текст) — в ИИ-разбор ERP как есть.

    BFF multipart не разбирает: читает тело потоком до предела и передаёт ERP с тем же
    `Content-Type` (как загрузка документа базы знаний); тип и подпись файла проверяет ERP."""
    content_type = request.headers.get("content-type", "")
    if not content_type.lower().startswith("multipart/form-data"):
        raise PlatformError(
            "VALIDATION_FAILED",
            "Приложите файл к запросу.",
            status_code=422,
            details={"fields": ["file"], "reason": "multipart_required"},
        )
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_PARSE_BODY_BYTES:
        raise _file_too_large()
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_PARSE_BODY_BYTES:
            raise _file_too_large()
    erp = _erp(authed)
    deal_id = await erp.deal_id(number)
    registered = await register_legacy(
        authed, "request", body=bytes(body), content_type=content_type, request_number=number
    )
    try:
        data = await erp.call_calc(
            "POST",
            f"{deal_id}/parse/",
            content=bytes(body),
            content_type=content_type,
            params=_import_params(registered),
        )
    except BaseException:
        await discard_legacy(authed, registered)
        raise
    return _job(data, registered)


def _stored_name(disposition: str) -> str:
    """Имя файла из `Content-Disposition` ERP (`filename*=UTF-8''…` или `filename="…"`)."""
    star = re.search(r"filename\*=UTF-8''([^;]+)", disposition, re.IGNORECASE)
    if star:
        return unquote(star.group(1))
    plain = re.search(r'filename="?([^";]+)"?', disposition, re.IGNORECASE)
    return unquote(plain.group(1)) if plain else "request"


@router.post(
    "/calc/{number}/parse-request-file/{file_id}",  # web-links: ignore (an ERP API path)
    response_model=CalcParseJob,
    status_code=status.HTTP_202_ACCEPTED,
    response_model_exclude_unset=True,
    operation_id="parseCalcRequestFile",
)
async def parse_request_file(
    authed: Builder, number: Number, file_id: Annotated[int, Path(ge=1, le=2**31 - 1)]
) -> CalcParseJob:
    """Файл, уже приложенный к заявке, — в тот же ИИ-разбор по его номеру, без повторной загрузки.

    Как у загруженного файла: BFF сам берёт сохранённый файл у ERP от имени сотрудника (права на
    файл — как у скачивания) и регистрирует его в архиве «Импорт» тем же путём; сотрудник ничего не
    загружает. ERP читает файл из своего хранилища (чужой — 404, тип и размер — как у `parse-file`):
    второй копии в хранилище ERP нет. Пока задание по файлу идёт, повтор возвращает его же номер
    без нового импорта."""
    erp = _erp(authed)
    deal_id = await erp.deal_id(number)
    path = f"{deal_id}/parse-request-file/{file_id}/"  # web-links: ignore (an ERP API path)
    # Разбор файла идёт или готов под живым импортом (второе окно, повтор, возврат): отдаём его
    # задание и импорт; нового импорта, копии файла и повторного вызова модели нет
    state = await erp.call_calc("GET", path)
    outcome = state.get("state")
    if outcome == "lost":
        # Задание потеряно: его импорт никто не закроет — свой живой отменяем до нового
        await discard_legacy(authed, await live_legacy_import(authed, state.get("import_id")))
    if state.get("task_id") and outcome in ("running", "done"):
        # упавшее и потерянное задания не отдаются: новый разбор, прежний импорт окно отменяет
        live = await live_legacy_import(authed, state.get("import_id"))
        if outcome == "running" or live is not None:
            return _job({"task_id": state["task_id"]}, live)
    name, content = await _read_stored_file(authed, deal_id, file_id)
    kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
    registered = await register_legacy(
        authed, "request", file=(name, content, kind), request_number=number
    )
    try:
        data = await erp.call_calc("POST", path, params=_import_params(registered))
    except BaseException:
        await discard_legacy(authed, registered)
        raise
    if data.get("running") is True:
        # Гонка двух окон: задание уже идёт под другим импортом — наш лишний отменяем, берём живой
        await discard_legacy(authed, registered)
        registered = await live_legacy_import(authed, data.get("import_id"))
    return _job(data, registered)


async def _read_stored_file(authed: Builder, deal_id: int, file_id: int) -> tuple[str, bytes]:
    """Сохранённый файл заявки у ERP, не больше `MAX_PARSE_FILE_BYTES`: размер сверяется с
    заголовком до чтения, чтение обрывается на пределе (422 `file_too_large`)."""
    upstream = await authed.call(
        "erp", "GET", f"/api/v1/crm/deals/{deal_id}/request-files/{file_id}/", stream=True
    )
    try:
        if upstream.status_code != 200:
            await upstream.aread()
            raise erp_error(upstream)
        declared = upstream.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_PARSE_FILE_BYTES:
            raise _file_too_large()
        chunks: list[bytes] = []
        total = 0
        async for chunk in upstream.aiter_bytes():
            total += len(chunk)
            if total > MAX_PARSE_FILE_BYTES:
                raise _file_too_large()
            chunks.append(chunk)
        return _stored_name(upstream.headers.get("content-disposition", "")), b"".join(chunks)
    finally:
        await upstream.aclose()

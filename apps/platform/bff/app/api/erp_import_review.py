"""Расчёт · Окно проверки импорта (тег `imports`, `/erp/imports/{id}/…`; ИМП-2А, ADR-0034).

Черновик разбора, отметки, «уже есть» по точной паре «изготовитель + артикул», правка на
месте, применение и отмена живут в ERP (`ai/imports/…`). BFF — права раздела и перевод
отказов ERP с кодом причины; видимость импорта — то же правило, что у реестра: автор и те, кому
реестр показывает весь архив (спрашиваем EDS, своих правил не заводим), остальным не открывается;
завершённый и отменённый импорт ERP отдаёт только для чтения
(409 `import_closed`). Применение создаёт карточки и цены закупки: тому, кому они открыты.
"""

import uuid
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Path, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.api.eds_documents import FileStream
from app.api.erp_catalog import show_prices
from app.clients.erp_company import erp_error
from app.deps import Authed, Rule, require_any
from app.eds_documents import API as EDS_API
from app.eds_documents import EdsProxy
from app.errors import PlatformError
from app.feeds.lang import lang_var
from app.rbac import allows
from app.schemas_erp_import_review import (
    CardProvenance,
    ImportAcceptBody,
    ImportAccepted,
    ImportApplied,
    ImportCompare,
    ImportHeaderBody,
    ImportJob,
    ImportJobBody,
    ImportJobStarted,
    ImportReview,
    ImportReviewRow,
    ImportRowValues,
    ImportTypeBody,
    to_import_job,
)

router = APIRouter(tags=["imports"])

# Раздел — снабжение и расчёт либо возможность «Импорт» (`eds.inbox.register`): её держатель — автор
# своего импорта и без снабжения. Кто из них видит именно этот импорт, решает реестр EDS (`_shown`);
# права на изменения и цены — в ERP (автор или снабжение/расчёт).
_OPEN_RULES: tuple[Rule, ...] = (
    ("erp.stock", "read"),
    ("erp.calc", "read"),
    ("eds.inbox.register", "full"),
)
_CHANGE_RULES: tuple[Rule, ...] = (
    ("erp.stock", "full"),
    ("erp.calc", "full"),
    ("eds.inbox.register", "full"),
)
# Файл справочника — тем, кто правит справочники вручную (`api/dictionaries.py`): только импорт типа
# «справочник» (тип называет реестр EDS); раздела снабжения и расчёта им не нужно.
_DICT_OPEN_RULES: tuple[Rule, ...] = (("company.settings", "read"), ("admin", "read"))
_DICT_CHANGE_RULES: tuple[Rule, ...] = (("company.settings", "full"), ("admin", "full"))
AnyOpen = Annotated[Authed, Depends(require_any(*_OPEN_RULES, *_DICT_OPEN_RULES))]
AnyChange = Annotated[Authed, Depends(require_any(*_CHANGE_RULES, *_DICT_CHANGE_RULES))]
ImportId = Annotated[uuid.UUID, Path(alias="id")]


def _has(authed: Authed, rules: tuple[Rule, ...]) -> bool:
    return any(allows(authed.access, resource, need) for resource, need in rules)


async def _visible(
    request: Request,
    import_id: uuid.UUID,
    authed: Authed,
    rules: tuple[Rule, ...],
    dictionary_rules: tuple[Rule, ...],
) -> Authed:
    """Импорт виден тому, кому его показывает реестр EDS (автор, читающий письма, «Импорт»).
    Без снабжения, расчёта и «Импорта» — только импорт справочника (право на справочники)."""
    found = await EdsProxy(authed.call).request("GET", f"{EDS_API}/imports/{import_id}")
    request.state.import_type = found.get("type_code") if isinstance(found, dict) else None
    request.state.import_state = found.get("state") if isinstance(found, dict) else None
    if not _has(authed, rules) and not (
        _has(authed, dictionary_rules) and request.state.import_type == "dictionary"
    ):
        raise PlatformError(
            "FORBIDDEN", "Раздел или действие не положены вашей роли.", status_code=403
        )
    return authed


def _may_move_to(authed: Authed, target: str) -> None:
    """Смена типа: право на ЦЕЛЕВОЙ тип (справочник — настройки, прайс и заявка — снабжение
    или расчёт); тип, который назвал реестр, чужого права не открывает. Окончательно
    решает ERP — по типу черновика в своей базе."""
    rules = _DICT_CHANGE_RULES if target == "dictionary" else _CHANGE_RULES
    if not _has(authed, rules):
        raise PlatformError(
            "FORBIDDEN", "Раздел или действие не положены вашей роли.", status_code=403
        )


async def _shown(request: Request, import_id: ImportId, authed: AnyOpen) -> Authed:
    return await _visible(request, import_id, authed, _OPEN_RULES, _DICT_OPEN_RULES)


async def _shown_for_change(request: Request, import_id: ImportId, authed: AnyChange) -> Authed:
    return await _visible(request, import_id, authed, _CHANGE_RULES, _DICT_CHANGE_RULES)


Reader = Annotated[Authed, Depends(_shown)]
Writer = Annotated[Authed, Depends(_shown_for_change)]
RowId = Annotated[uuid.UUID, Path(alias="row")]
StockReader = Annotated[Authed, Depends(require_any(("erp.stock", "read")))]
CardReader = Annotated[Authed, Depends(require_any(("erp.stock", "read"), ("erp.calc", "read")))]
ItemId = Annotated[str, Path(alias="id", pattern=r"^[0-9]{1,18}$")]

#: Отказы ERP окна проверки: код причины → (код контракта, текст для сотрудника).
_REFUSALS: dict[str, str] = {
    "import_closed": "Импорт завершён или отменён: он открыт только для просмотра.",
    "import_parsing": "Файл ещё читается. Подождите немного.",
    "import_in_use": "Созданное этим импортом уже используется — отмена закрыта.",
    "apply_not_supported": (
        "Из документа этого типа записи не создаются. Нажмите «Изменить тип» и выберите "
        "«Прайс», «Заявка клиента» или «Справочник»."
    ),
    "no_rows": "В импорте нет строк.",
    "counterparty_required": "Выберите компанию заявки из найденных или из списка.",
    "unit_required": "У каждой строки должна быть единица из справочника: выберите её в «Ед.».",
    "proposals_unaccepted": "Примите предложенные строки.",
    "company_not_found": "Такой компании нет.",
    "contact_not_found": "Такого человека нет в этой компании.",
    "cancel_not_supported": (
        "Записанное импортом отменой не убрать: исправьте в самом справочнике "
        "или закройте заявку в ней самой."
    ),
    "SUPPLIER_REQUIRED": "Выберите поставщика.",
    "import_applying": "Идёт запись: править можно будет, когда она закончится.",
    "apply_in_background": "Запись идёт фоном: используйте запуск работы.",
    "dictionary_kind_required": "Выберите справочник.",
    "dictionary_kind_invalid": "Такого справочника нет.",
    "dictionary_errors": "В файле есть ошибки: исправьте их и загрузите файл снова.",
    "dictionary_rejected": "Справочник не принял строку: ничего не записано.",
}


def _fail(response: httpx.Response) -> PlatformError:
    try:
        body = response.json()
    except ValueError:
        body = None
    reason = body.get("detail") if isinstance(body, dict) else None
    if response.status_code in (409, 422) and isinstance(reason, str) and reason in _REFUSALS:
        details: dict[str, Any] = {"backend_status": response.status_code, "reason": reason}
        if reason == "import_in_use":
            details["used"] = body.get("used", [])
        return PlatformError(
            "CONFLICT" if response.status_code == 409 else "VALIDATION_FAILED",
            _REFUSALS[reason],
            status_code=response.status_code,
            source="erp",
            details=details,
        )
    if response.status_code == 404 and reason == "import_not_found":
        # у импорта нет окна проверки (завершён прежним входом) — отличается от «нет доступа» (403)
        return PlatformError(
            "NOT_FOUND",
            "У этого импорта нет окна проверки.",
            status_code=404,
            source="erp",
            details={"backend_status": 404, "reason": reason},
        )
    return erp_error(response)


async def _send[M: BaseModel](
    authed: Authed, model: type[M] | None, method: str, path: str, **kwargs: Any
) -> M | None:
    response = await authed.call("erp", method, f"/api/v1/{path}", **kwargs)
    if response.status_code >= 400:
        raise _fail(response)
    return None if model is None else model.model_validate(response.json())


def _need_prices(authed: Authed) -> None:
    if not show_prices(authed):
        raise PlatformError(
            "FORBIDDEN",
            "Прайс создаёт тот, кому открыты цены поставщиков.",
            status_code=403,
            details={"restricted": "supplier_prices"},
        )


def _body(model: BaseModel) -> dict[str, Any]:
    return model.model_dump(mode="json")


@router.get(
    "/erp/imports/price-template",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/octet-stream": {}}}},
    operation_id="downloadImportPriceTemplate",
)
async def price_template(authed: StockReader) -> Response:
    """Шаблон xlsx прайса (колонки, которые движок читает без модели): окно «Импорт» отдаёт его до
    загрузки."""
    response = await authed.call(
        "erp",
        "GET",
        "/api/v1/sourcing/catalog-template/",
        stream=True,
        headers={"Accept-Language": lang_var.get()},  # the template comes in the interface language
    )
    if response.status_code != 200:
        try:
            await response.aread()
            raise erp_error(response)
        finally:
            await response.aclose()
    headers = {
        "Content-Disposition": 'attachment; filename="price-template.xlsx"',
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    }
    return FileStream(response, headers, "application/octet-stream")


@router.get("/erp/imports/{id}/review", response_model=ImportReview, operation_id="getImportReview")
async def get_review(
    import_id: ImportId,
    authed: Reader,
    offset: Annotated[
        int, Query(ge=0, le=5000, description="С какой строки отдавать страницу")
    ] = 0,
    limit: Annotated[int, Query(ge=1, le=5000, description="Сколько строк отдавать")] = 100,
) -> ImportReview:
    """Окно проверки: шапка, страница строк, итоги по всем строкам."""
    return await _send(  # type: ignore[return-value]
        authed,
        ImportReview,
        "GET",
        f"ai/imports/{import_id}/review/",
        params={"offset": offset, "limit": limit},
    )


@router.post(
    "/erp/imports/{id}/rows",
    response_model=ImportReviewRow,
    status_code=status.HTTP_201_CREATED,
    operation_id="addImportRow",
)
async def add_row(import_id: ImportId, body: ImportRowValues, authed: Writer) -> ImportReviewRow:
    return await _send(
        authed, ImportReviewRow, "POST", f"ai/imports/{import_id}/rows/", json=_body(body)
    )  # type: ignore[return-value]


@router.patch(
    "/erp/imports/{id}/rows/{row}", response_model=ImportReviewRow, operation_id="editImportRow"
)
async def edit_row(
    import_id: ImportId, row_id: RowId, body: ImportRowValues, authed: Writer
) -> ImportReviewRow:
    return await _send(  # type: ignore[return-value]
        authed, ImportReviewRow, "PATCH", f"ai/imports/{import_id}/rows/{row_id}/", json=_body(body)
    )


@router.delete(
    "/erp/imports/{id}/rows/{row}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    operation_id="deleteImportRow",
)
async def delete_row(import_id: ImportId, row_id: RowId, authed: Writer) -> Response:
    await _send(authed, None, "DELETE", f"ai/imports/{import_id}/rows/{row_id}/")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/erp/imports/{id}/rows/{row}/compare",
    response_model=ImportCompare,
    operation_id="compareImportRow",
)
async def compare_row(
    import_id: ImportId,
    row_id: RowId,
    authed: Reader,
    product_id: Annotated[int, Query(ge=1)],
) -> ImportCompare:
    return await _send(  # type: ignore[return-value]
        authed,
        ImportCompare,
        "GET",
        f"ai/imports/{import_id}/rows/{row_id}/compare/",
        params={"product_id": product_id},
    )


@router.post(
    "/erp/imports/{id}/accept", response_model=ImportAccepted, operation_id="acceptImportProposals"
)
async def accept_proposals(
    import_id: ImportId, body: ImportAcceptBody, authed: Writer
) -> ImportAccepted:
    return await _send(
        authed, ImportAccepted, "POST", f"ai/imports/{import_id}/accept/", json=_body(body)
    )  # type: ignore[return-value]


@router.put("/erp/imports/{id}/type", response_model=ImportReview, operation_id="confirmImportType")
async def confirm_type(import_id: ImportId, body: ImportTypeBody, authed: Writer) -> ImportReview:
    _may_move_to(authed, body.type_code)
    return await _send(
        authed, ImportReview, "PUT", f"ai/imports/{import_id}/type/", json=_body(body)
    )  # type: ignore[return-value]


@router.post(
    "/erp/imports/{id}/manual", response_model=ImportReview, operation_id="startManualImport"
)
async def start_manual(import_id: ImportId, body: ImportTypeBody, authed: Writer) -> ImportReview:
    _may_move_to(authed, body.type_code)
    return await _send(
        authed, ImportReview, "POST", f"ai/imports/{import_id}/manual/", json=_body(body)
    )  # type: ignore[return-value]


@router.put("/erp/imports/{id}/header", response_model=ImportReview, operation_id="setImportHeader")
async def set_header(import_id: ImportId, body: ImportHeaderBody, authed: Writer) -> ImportReview:
    return await _send(
        # только присланные ключи: срок не должен сбрасывать выбранную компанию
        authed,
        ImportReview,
        "PUT",
        f"ai/imports/{import_id}/header/",
        json=body.model_dump(mode="json", exclude_unset=True),
    )  # type: ignore[return-value]


@router.post(
    "/erp/imports/{id}/jobs",
    response_model=ImportJobStarted,
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="startImportJob",
)
async def start_job(
    request: Request, import_id: ImportId, body: ImportJobBody, authed: Writer
) -> ImportJobStarted:
    """Проверка (без записи) или применение прайса фоном: ответ сразу, итог — по `GET …/jobs/{job}`.
    Повторное применение, пока идёт первое, отдаёт ту же работу."""
    if request.state.import_type != "dictionary":
        _need_prices(authed)  # цены закупки нужны прайсу; справочнику хватает права на настройки
    response = await authed.call(
        "erp", "POST", f"/api/v1/ai/imports/{import_id}/jobs/", json={"kind": body.kind}
    )
    if response.status_code >= 400:
        raise _fail(response)
    answer = response.json()
    return ImportJobStarted(
        job_id=str(answer["task_id"]), kind=body.kind, joined=answer.get("joined") is True
    )


@router.get("/erp/imports/{id}/jobs/{job}", response_model=ImportJob, operation_id="getImportJob")
async def get_job(
    import_id: ImportId,
    job: Annotated[str, Path(pattern=r"^import-(check|apply)-[0-9a-f-]{36}(-[0-9a-f]{8})?$")],
    authed: Reader,
) -> ImportJob:
    """Состояние работы (`JOB_LOST` — потеряна, можно запустить снова); видна, кому виден импорт."""
    response = await authed.call("erp", "GET", f"/api/v1/ai/imports/{import_id}/jobs/{job}/")
    if response.status_code >= 400:
        raise _fail(response)
    return to_import_job(response.json())


@router.post("/erp/imports/{id}/apply", response_model=ImportApplied, operation_id="applyImport")
async def apply_import(import_id: ImportId, authed: Writer) -> ImportApplied:
    review = await _send(
        authed, ImportReview, "GET", f"ai/imports/{import_id}/review/", params={"limit": 1}
    )
    kind = review.type.code if review is not None else None
    if kind not in ("request", "dictionary"):
        # Цены закупки нужны только прайсу: заявку создаёт и тот, кому они закрыты. Тип знает ERP.
        _need_prices(authed)
    if kind in ("price_list", "dictionary"):
        # Только фоном (`POST …/jobs`): длинный прайс не укладывается в таймаут запроса.
        raise PlatformError(
            "CONFLICT",
            _REFUSALS["apply_in_background"],
            status_code=409,
            details={"reason": "apply_in_background"},
        )
    return await _send(authed, ImportApplied, "POST", f"ai/imports/{import_id}/apply/")  # type: ignore[return-value]


@router.post(
    "/erp/imports/{id}/cancel-created",
    response_model=ImportReview,
    operation_id="cancelImportCreated",
)
async def cancel_created(request: Request, import_id: ImportId, authed: Writer) -> ImportReview:
    # Отмена применённого прайса убирает цены и карточки: её держит снабжение, не автор с одним
    # «Импортом». Свой ещё не применённый импорт отменяет и автор. Решает ERP — по состоянию в базе.
    if (
        request.state.import_state == "done"
        and request.state.import_type == "price_list"
        and not _has(authed, (("erp.stock", "full"),))
    ):
        raise PlatformError(
            "FORBIDDEN", "Раздел или действие не положены вашей роли.", status_code=403
        )
    return await _send(authed, ImportReview, "POST", f"ai/imports/{import_id}/cancel/")  # type: ignore[return-value]


@router.get(
    "/erp/catalog/items/{id}/provenance",
    response_model=CardProvenance,
    operation_id="getCatalogItemProvenance",
)
async def card_provenance(item_id: ItemId, authed: CardReader) -> CardProvenance:
    return await _send(authed, CardProvenance, "GET", f"catalog/products/{item_id}/provenance/")  # type: ignore[return-value]

"""Сервисные маршруты для других систем (не сотрудника) — ADR-0026.

`GET /api/v1/service/files/{file_id}?created_by=` — файл письма по заявке, пока он ещё ни к чему не привязан (РЕЗ-1).
`GET /api/v1/service/imports/{import_id}/file` — исходный файл зарегистрированного импорта для разбора в ERP (ИМП-1б,
ADR-0034 §4 п. 2): только файл, которым владеет запись реестра импортов, только чтение.
`GET /api/v1/service/letters/{document_id}/pdf` — итоговый PDF отправленного исходящего письма для кабинета контрагента.
`GET /api/v1/service/letters/{record_id}/party` — отправитель входящего или адресат исходящего письма (ссылка на
компанию ERP и ИНН): по нему ERP перепроверяет, в чьём кабинете стоит строка письма.
Зовёт только ERP по `Authorization: Bearer <SERVICE_TOKEN_ERP_TO_EDS>` (до двух токенов при ротации). Кому письмо и
видит ли его компания, решает ERP по своей проекции; EDS отдаёт только то, что уже ушло адресату: `letter_out` в статусе
`sent`, с номером ИСХ и файлом: итоговым PDF из текста письма или, у письма без текста, приложенным PDF. Файла нет —
404; итоговый PDF ещё строится — 409 (повтор позже); всё остальное — 404 без подробностей.
"""

import datetime as dt
import hmac
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from app.api.deps import get_container, get_storage
from app.errors import conflict, invalid_fields, not_found, unauthorized
from app.models import Document, DocumentRender, Employee, FileVersion, Letter, StoredFile
from app.schemas.common import Amount, Currency
from app.schemas.letters import LetterParty
from app.schemas.signing import KindCode, PaperSignerCheck, PaperSignerCheckIn, PaperSignerOptions, SignedDocumentRef
from app.services import files, renders, signing_paper, signing_registry
from app.services.storage import ObjectStorage

router = APIRouter(prefix="/api/v1/service", tags=["documents"])
signing_router = APIRouter(prefix="/api/v1/service/signing", tags=["signing"])
_bearer = HTTPBearer(auto_error=False)


def erp_service(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
) -> None:
    """Сервисный токен ERP; сравнение за постоянное время, пустой список токенов закрывает путь."""
    if credentials is None:
        raise unauthorized("missing")
    tokens = get_container(request).settings.erp_service_tokens
    presented = credentials.credentials.encode()
    if not any(hmac.compare_digest(presented, token.encode()) for token in tokens):
        raise unauthorized("invalid")


@router.get(
    "/letters/{record_id}/party",
    response_model=LetterParty,
    operation_id="getLetterPartyForErp",
    dependencies=[Depends(erp_service)],
)
async def get_letter_party(record_id: uuid.UUID, request: Request) -> LetterParty:
    """Входящее письмо по id или исходящее `letter_out` по id документа; другое — `found = false`: ответ 200, чтобы
    ERP не спутала «записи нет» с EDS без этого пути (404)."""
    async with get_container(request).session_factory() as session:
        letter = await session.get(Letter, record_id)
        if letter is not None:
            return LetterParty(
                found=True, direction="in", erp_company_id=letter.erp_company_id, inn=letter.sender_inn or None
            )
        document = await session.get(Document, record_id)
        if document is None or document.kind != "letter_out":
            return LetterParty(found=False, direction=None, erp_company_id=None, inn=None)
        return LetterParty(
            found=True,
            direction="out",
            erp_company_id=document.recipient_company_id,
            inn=document.recipient_inn or None,
        )


@router.get(
    "/letters/{document_id}/pdf",
    response_class=StreamingResponse,
    operation_id="downloadSentLetterPdfForErp",
    dependencies=[Depends(erp_service)],
)
async def download_sent_letter_pdf(
    document_id: uuid.UUID, request: Request, storage: Annotated[ObjectStorage, Depends(get_storage)]
) -> StreamingResponse:
    container = get_container(request)
    async with container.session_factory() as session:
        document = await session.get(Document, document_id)
        if document is None or document.kind != "letter_out" or document.status != "sent" or not document.number:
            raise not_found("Документ не найден.")
        number = document.number
        if document.body is None:
            # Письмо внесено готовым файлом без текста блоками (бумага, курьер, ЭДО): отдаём приложенный PDF;
            # PDF нет — файла у письма нет и не будет (404, ERP запомнит и перестанет предлагать «Скачать»).
            attached = await renders.attached_pdf(session, document)
            if attached is None:
                raise not_found("У письма нет файла.")
            return await _pdf_response(storage.stream(attached.s3_key), number, attached.sha256)
        render = await session.get(DocumentRender, document.pdf_hash) if document.pdf_hash else None
        if render is None or not render.final or render.status != "ready":
            # Письмо ушло, а итогового PDF нет (отправлено до выдачи итогового PDF, рендер упал): строим из
            # сохранённого текста; пока файл готовится или нет бланка — 409, повтор запроса отдаст его.
            await session.refresh(document, with_for_update=True)
            render = await renders.ensure_final(session, document)
            await session.commit()
            await container.defer_render(renders.take_pending(session))
        if render is not None and renders.gave_up(render):
            # asked again above, but it has failed every attempt: ERP must not tell the recipient to wait
            raise conflict("pdf_failed", "PDF письма подготовить не удалось.")
        if render is None or not render.final or render.status != "ready":
            raise conflict("pdf_not_ready", "PDF письма ещё готовится.")
    return await _pdf_response(renders.stream(storage, render), number, render.hash)


async def _pdf_response(chunks: AsyncIterator[bytes], number: str, etag: str) -> StreamingResponse:
    first = await anext(chunks)  # ошибка хранилища — до начала ответа, а не обрыв посреди файла
    name = quote(f"{number.replace('/', '-')}.pdf")

    async def body() -> AsyncIterator[bytes]:
        yield first
        async for chunk in chunks:
            yield chunk

    return StreamingResponse(
        body(),
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename*=UTF-8''{name}", "ETag": f'"{etag}"'},
    )


@router.get(
    "/files/{file_id}",
    response_class=StreamingResponse,
    operation_id="downloadRequestFileForErp",
    dependencies=[Depends(erp_service)],
)
async def download_request_file(
    file_id: uuid.UUID,
    created_by: Annotated[int, Query(ge=1)],
    request: Request,
    storage: Annotated[ObjectStorage, Depends(get_storage)],
) -> StreamingResponse:
    """Файл письма по заявке для ERP без резолюции (РЕЗ-1): непривязанный файл, загруженный `created_by`, либо файл
    входящего письма, которое `created_by` ведёт (видит файл по правилам EDS: чтение писем или участник поручений).
    Файл документа, поручения и чужого письма — 404."""
    async with get_container(request).session_factory() as session:
        stored = await session.get(StoredFile, file_id)
        if stored is None:
            raise not_found("Файл не найден.")
        if not (stored.letter_id or stored.document_id or stored.instruction_id or stored.import_id):
            allowed = stored.created_by == created_by
        elif stored.letter_id and not (stored.document_id or stored.instruction_id or stored.import_id):
            employee = (
                await session.execute(
                    select(Employee).where(Employee.crm_user_id == created_by, Employee.is_active.is_(True))
                )
            ).scalar_one_or_none()
            allowed = employee is not None and await files.can_view_file(session, employee, stored)
        else:
            allowed = False
        if not allowed:
            raise not_found("Файл не найден.")
        found = (
            await session.execute(
                select(FileVersion).where(FileVersion.file_id == file_id).order_by(FileVersion.version.desc()).limit(1)
            )
        ).scalar_one_or_none()
        if found is None:
            raise not_found("Файл не найден.")
        name, content_type, size, key = found.name, found.content_type, found.size, found.s3_key
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
        "Content-Length": str(size),
        "X-Content-Type-Options": "nosniff",
    }
    return StreamingResponse(storage.stream(key), media_type=content_type, headers=headers)


@router.get(
    "/imports/{import_id}/file",
    response_class=StreamingResponse,
    operation_id="downloadImportFileForErp",
    dependencies=[Depends(erp_service)],
)
async def download_import_file(
    import_id: uuid.UUID, request: Request, storage: Annotated[ObjectStorage, Depends(get_storage)]
) -> StreamingResponse:
    """Исходный файл импорта: главный файл (самый ранний из файлов импорта; части письма создаются позже), его
    последняя версия. Нет импорта или у него нет файла — 404;
    файл письма, документа и поручения этим путём не выдаётся: условие — `files.import_id`."""
    async with get_container(request).session_factory() as session:
        found = (
            await session.execute(
                select(FileVersion)
                .join(StoredFile, StoredFile.id == FileVersion.file_id)
                .where(StoredFile.import_id == import_id)
                .order_by(StoredFile.created_at, FileVersion.version.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if found is None:
            raise not_found("Файл не найден.")
        name, content_type, size, key, sha256 = found.name, found.content_type, found.size, found.s3_key, found.sha256
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
        "Content-Length": str(size),
        "ETag": f'"{sha256}"',
        "X-Content-Type-Options": "nosniff",
    }
    return StreamingResponse(storage.stream(key), media_type=content_type, headers=headers)


@signing_router.get(
    "/paper-signers",
    response_model=PaperSignerOptions,
    operation_id="listPaperSignersForErp",
    dependencies=[Depends(erp_service)],
)
async def list_paper_signers(
    request: Request,
    kind: Annotated[KindCode, Query()],
    amount: Annotated[Amount | None, Query()] = None,
    currency: Annotated[Currency | None, Query()] = None,
    on_date: Annotated[dt.date | None, Query()] = None,
    object_id: Annotated[int | None, Query(ge=1)] = None,
    version: Annotated[int | None, Query()] = None,
) -> PaperSignerOptions:
    """OBL-1: из кого ERP предлагает выбрать подписанта бумажного оригинала договора (вид, сумма, дата)."""
    _validate_amount(amount, currency)
    async with get_container(request).session_factory() as session:
        return await signing_paper.paper_signers(
            session,
            kind=kind,
            amount=None if amount is None else Decimal(amount),
            currency=currency,
            on_date=on_date or signing_registry.today(),
            document=None if object_id is None else SignedDocumentRef(object_id=object_id, version=version),
        )


@signing_router.post(
    "/paper-signers/check",
    response_model=PaperSignerCheck,
    operation_id="checkPaperSignerForErp",
    dependencies=[Depends(erp_service)],
)
async def check_paper_signer(body: PaperSignerCheckIn, request: Request) -> PaperSignerCheck:
    """OBL-1: вправе ли выбранный подписать оригинал вида X на сумму Y в день D; отказ — с причиной словами."""
    _validate_amount(body.amount, body.currency)
    async with get_container(request).session_factory() as session:
        return await signing_paper.check_paper_signer(
            session,
            crm_user_id=body.signer.crm_user_id,
            erp_person_id=body.signer.erp_person_id,
            kind=body.kind,
            amount=None if body.amount is None else Decimal(body.amount),
            currency=body.currency,
            on_date=body.on_date or signing_registry.today(),
            document=body.document,
        )


def _validate_amount(amount: str | None, currency: str | None) -> None:
    if (amount is None) != (currency is None):
        raise invalid_fields("Сумма задаётся вместе с валютой.", **{"currency" if amount else "amount": "required"})
    if amount is not None and Decimal(amount) <= 0:
        raise invalid_fields("Сумма должна быть больше нуля.", amount="must_be_positive")

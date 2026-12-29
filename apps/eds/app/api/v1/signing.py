"""Реестр полномочий подписи (`/api/v1/signing…`, eds.yaml, тег `signing`; SIGN-2, ADR-0024 п. 1–2, 8); правила —
`services/signing_registry.py`, подбор подписанта — `services/signing_resolve.py`.

Ведёт реестр держатель права `signing.manage` (код каталога ролей `eds.signing.manage`, ADR-0012). Подбор «кто вправе
подписать» экрану настроек нужен для проверки правил; шаг подписи маршрута зовёт тот же сервис напрямую, без HTTP.
"""

import datetime as dt
import uuid
from collections.abc import Callable, Coroutine
from decimal import Decimal
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_session, get_storage, require_permission
from app.errors import invalid_fields
from app.models import Employee
from app.schemas.common import Amount, Currency
from app.schemas.signing import (
    KindCode,
    OffSystemHolder,
    SigningAuthorityDetail,
    SigningAuthorityIn,
    SigningAuthorityList,
    SigningAuthorityPatch,
    SigningDeputyVisa,
    SigningPeople,
    SigningReplacementGap,
    SigningResolution,
    SigningRevokeIn,
    SigningSetupHint,
    SigningWaiting,
    SigningWaitingPerson,
    StatusFilter,
)
from app.security.permissions import EdsPermission as P
from app.services import commercial_signing, dictionaries, files, persons, signing_registry, signing_resolve
from app.services.storage import ObjectStorage


class SizeGuardRoute(APIRoute):
    """413 по `Content-Length` до разбора multipart (как у загрузки файлов документов)."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def guarded(request: Request) -> Response:
            declared = request.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > files.MAX_BYTES + MULTIPART_OVERHEAD:
                raise files.too_large()
            return await handler(request)

        return guarded


MULTIPART_OVERHEAD = 1024 * 1024  # границы и поля multipart сверх самого файла
CHUNK = 1024 * 1024


async def read_limited(upload: UploadFile) -> bytes:
    """Прочитать загруженное, остановившись на первом байте сверх лимита (413)."""
    data = bytearray()
    while chunk := await upload.read(CHUNK):
        data += chunk
        if len(data) > files.MAX_BYTES:
            raise files.too_large()
    return bytes(data)


router = APIRouter(prefix="/api/v1/signing", tags=["signing"])
upload_router = APIRouter(prefix="/api/v1/signing", tags=["signing"], route_class=SizeGuardRoute)

Manager = Annotated[Employee, Depends(require_permission(P.SIGNING_MANAGE))]
Session = Annotated[AsyncSession, Depends(get_session)]
Storage = Annotated[ObjectStorage, Depends(get_storage)]
AuthorityId = uuid.UUID


@router.get("/authorities", response_model=SigningAuthorityList, operation_id="listSigningAuthorities")
async def list_authorities(
    _: Manager,
    session: Session,
    status: Annotated[StatusFilter, Query()] = "all",
    crm_user_id: Annotated[int | None, Query()] = None,
) -> SigningAuthorityList:
    return await signing_registry.list_authorities(session, status=status, crm_user_id=crm_user_id)


@router.get("/mine", response_model=SigningAuthorityList, operation_id="listMySigningAuthorities")
async def list_my_authorities(
    employee: Annotated[Employee, Depends(require_permission())], session: Session
) -> SigningAuthorityList:
    """Мои полномочия подписи (ДОСТ-1, «Мои возможности»): только записи самого сотрудника, права реестра не нужны."""
    return await signing_registry.list_authorities(session, status="all", crm_user_id=employee.crm_user_id)


@router.post(
    "/authorities", response_model=SigningAuthorityDetail, status_code=201, operation_id="createSigningAuthority"
)
async def create_authority(body: SigningAuthorityIn, employee: Manager, session: Session) -> SigningAuthorityDetail:
    async with session.begin():
        return await signing_registry.create(session, employee.crm_user_id, body)


@router.get("/authorities/{authority_id}", response_model=SigningAuthorityDetail, operation_id="getSigningAuthority")
async def get_authority(authority_id: AuthorityId, _: Manager, session: Session) -> SigningAuthorityDetail:
    return await signing_registry.detail(session, authority_id)


@router.patch(
    "/authorities/{authority_id}", response_model=SigningAuthorityDetail, operation_id="updateSigningAuthority"
)
async def update_authority(
    authority_id: AuthorityId, body: SigningAuthorityPatch, employee: Manager, session: Session
) -> SigningAuthorityDetail:
    async with session.begin():
        return await signing_registry.update(session, employee.crm_user_id, authority_id, body)


@router.post(
    "/authorities/{authority_id}/revoke", response_model=SigningAuthorityDetail, operation_id="revokeSigningAuthority"
)
async def revoke_authority(
    authority_id: AuthorityId, body: SigningRevokeIn, employee: Manager, session: Session
) -> SigningAuthorityDetail:
    async with session.begin():
        return await signing_registry.revoke(session, employee.crm_user_id, authority_id, body.reason)


@upload_router.post(
    "/authorities/{authority_id}/basis-file",
    response_model=SigningAuthorityDetail,
    operation_id="uploadSigningBasisFile",
)
async def upload_basis_file(
    authority_id: AuthorityId,
    employee: Manager,
    session: Session,
    storage: Storage,
    file: Annotated[UploadFile, File()],
) -> SigningAuthorityDetail:
    item = files.Upload(name=file.filename or "", content_type=file.content_type or "", data=await read_limited(file))
    async with session.begin():
        return await signing_registry.set_file(session, storage, employee.crm_user_id, authority_id, item)


@router.get("/authorities/{authority_id}/basis-file", operation_id="downloadSigningBasisFile")
async def download_basis_file(
    authority_id: AuthorityId,
    _: Manager,
    session: Session,
    storage: Storage,
    version: Annotated[int | None, Query(ge=1)] = None,
) -> StreamingResponse:
    found = await signing_registry.file_version(session, authority_id, version)
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(found.name)}",
        "ETag": f'"{found.sha256}"',
        "Content-Length": str(found.size),
        "X-Content-Type-Options": "nosniff",
    }
    return StreamingResponse(storage.stream(found.s3_key), media_type=found.content_type, headers=headers)


@router.get("/resolve", response_model=SigningResolution, operation_id="resolveSigners")
async def resolve_signers(
    _: Manager,
    session: Session,
    kind: Annotated[KindCode, Query()],
    amount: Annotated[Amount | None, Query()] = None,
    currency: Annotated[Currency | None, Query()] = None,
    on_date: Annotated[dt.date | None, Query()] = None,
) -> SigningResolution:
    """Кто вправе подписать `kind` на сумму `amount` на `on_date` (по умолчанию — сегодня) с учётом замещения."""
    if (amount is None) != (currency is None):
        raise invalid_fields("Сумма задаётся вместе с валютой.", **{"currency" if amount else "amount": "required"})
    if amount is not None and Decimal(amount) <= 0:
        raise invalid_fields("Сумма должна быть больше нуля.", amount="must_be_positive")
    item = await dictionaries.find(session, signing_registry.KINDS, kind, active_only=False)
    return await signing_resolve.resolve(
        session,
        kind=kind,
        amount=None if amount is None else Decimal(amount),
        currency=currency,
        on_date=on_date or signing_registry.today(),
        kind_label=item.name_ru if item else None,
    )


AnyEmployee = Annotated[Employee, Depends(require_permission())]


@router.get("/waiting", response_model=SigningWaiting, operation_id="getSigningWaiting")
async def get_waiting(
    viewer: AnyEmployee,
    session: Session,
    kind: KindCode,
    object_id: Annotated[int, Query(ge=1)],
) -> SigningWaiting:
    waiting = await commercial_signing.waiting_on(session, viewer, kind, object_id)

    def person(pair: tuple[int, str]) -> SigningWaitingPerson:
        return SigningWaitingPerson(crm_user_id=pair[0], full_name=pair[1])

    return SigningWaiting(
        step=waiting.step,
        people=[person(p) for p in waiting.people],
        approval_id=waiting.approval_id,
        deputies=[person(p) for p in waiting.deputies],
        block=waiting.block,
        visas=[
            SigningDeputyVisa(permission=v.permission, by=person(v.by), on_behalf_of=person(v.on_behalf_of))
            for v in waiting.visas
        ],
    )


@router.get("/replacement-gap", response_model=SigningReplacementGap, operation_id="getSigningReplacementGap")
async def get_replacement_gap(
    _: AnyEmployee,
    session: Session,
    crm_user_id: Annotated[int, Query(ge=1)],
    deputy_crm_user_id: Annotated[int, Query(ge=1)],
    date_from: dt.date | None = None,
    date_to: dt.date | None = None,
) -> SigningReplacementGap:
    start = date_from or signing_registry.today()
    gap = await signing_resolve.replacement_gap(
        session, crm_user_id, deputy_crm_user_id, start, max(start, date_to or start)
    )
    if gap is None:
        return SigningReplacementGap(gap=False, grant_by=[])
    return SigningReplacementGap(
        gap=True,
        cause=gap.cause,
        limit_amount=None if gap.limit_amount is None else f"{gap.limit_amount:.2f}",
        limit_currency=gap.limit_currency,
        grant_by=await signing_resolve.grant_managers(session),
    )


@router.get("/setup-hint", response_model=SigningSetupHint, operation_id="getSigningSetupHint")
async def get_setup_hint(_: Manager, session: Session) -> SigningSetupHint:
    return await signing_registry.setup_hint(session)


@router.get("/people", response_model=SigningPeople, operation_id="listSigningPeople")
async def list_signing_people(_: Manager, session: Session) -> SigningPeople:
    """Люди своей компании из справочника людей (PTY-16) — из кого выбрать держателя полномочия без учётной записи."""
    found = await persons.own_company_people(session)
    return SigningPeople(
        items=[OffSystemHolder(erp_person_id=p.erp_person_id, full_name=p.name, position=p.position) for p in found]
    )

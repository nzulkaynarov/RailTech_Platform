"""Доступ поставщика в кабинет: блок «Доступ в кабинет» карточки поставщика (контракт BFF, тег
`erp-catalog`; PART-1).

BFF проксирует к ERP `catalog/supplier-access/{id}/` с токеном сотрудника и проверяет раздел
каталога `erp.stock` (чтение — `read`, изменения — `full`); приглашение контакта допускает и
`crm.clients: full`, как приглашение контакта клиента. Право на изменения решает ERP
(`supply.manage`, для приглашения ещё и `quote.send`); письмо с кодом входа партнёру отправляет ERP
тем же механизмом, что клиенту,
ссылки и кода в ответах нет.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, status

from app.clients.erp_company import ErpCompany
from app.deps import Authed, require, require_any
from app.schemas_supplier_access import (
    SupplierCabinetAccess,
    SupplierCabinetContact,
    SupplierCabinetContactCreate,
    SupplierCabinetContactUpdate,
    SupplierCabinetInvite,
    SupplierCabinetResponsibleOptions,
    SupplierCabinetRightsUpdate,
    invite_to_erp,
    to_access,
    to_contact,
    to_responsible_options,
)
from app.service_accounts import (
    is_service_person,
    service_crm_ids,
    service_refusal,
    without_service,
)

router = APIRouter(tags=["erp-catalog"])

Reader = Annotated[Authed, Depends(require("erp.stock", "read"))]
Writer = Annotated[Authed, Depends(require("erp.stock", "full"))]
# Приглашение контакта партнёра, как клиента: достаточно записи по клиентам CRM (INVITE-PATH).
Inviter = Annotated[Authed, Depends(require_any(("erp.stock", "full"), ("crm.clients", "full")))]
SupplierId = Annotated[str, Path(pattern=r"^[0-9]+$")]
ContactId = Annotated[str, Path(pattern=r"^[0-9]+$")]


def _erp(authed: Authed) -> ErpCompany:
    return ErpCompany(authed.call)


def _path(id: str, tail: str = "") -> str:
    return f"catalog/supplier-access/{id}/{tail}"


@router.get(
    "/erp/catalog/suppliers/{id}/cabinet-access",
    response_model=SupplierCabinetAccess,
    operation_id="getSupplierCabinetAccess",
)
async def get_access(id: SupplierId, authed: Reader) -> SupplierCabinetAccess:
    return to_access(await _erp(authed).data("GET", _path(id)))


@router.post(
    "/erp/catalog/suppliers/{id}/cabinet-access/contacts",
    response_model=SupplierCabinetContact,
    status_code=status.HTTP_201_CREATED,
    operation_id="createSupplierCabinetContact",
)
async def create_contact(
    id: SupplierId, body: SupplierCabinetContactCreate, authed: Writer
) -> SupplierCabinetContact:
    raw = await _erp(authed).data("POST", _path(id, "contacts/"), json=body.sent())
    return to_contact(raw)


@router.patch(
    "/erp/catalog/suppliers/{id}/cabinet-access/contacts/{contact_id}",
    response_model=SupplierCabinetContact,
    operation_id="updateSupplierCabinetContact",
)
async def update_contact(
    id: SupplierId, contact_id: ContactId, body: SupplierCabinetContactUpdate, authed: Writer
) -> SupplierCabinetContact:
    raw = await _erp(authed).data("PATCH", _path(id, f"contacts/{contact_id}/"), json=body.sent())
    return to_contact(raw)


@router.patch(
    "/erp/catalog/suppliers/{id}/cabinet-access/relationship",
    response_model=SupplierCabinetAccess,
    operation_id="updateSupplierCabinetRights",
)
async def update_rights(
    id: SupplierId, body: SupplierCabinetRightsUpdate, authed: Writer
) -> SupplierCabinetAccess:
    sent = body.sent()
    if sent.get("responsible_id") is not None:
        await _refuse_service_account(authed, id, sent["responsible_id"])
    raw = await _erp(authed).data("PATCH", _path(id, "relationship/"), json=sent)
    return to_access(raw)


async def _refuse_service_account(authed: Authed, id: str, person_id: int) -> None:
    """Служебную запись ответственным не назначают; CRM недоступна — запись не пропускаем."""
    options = await _erp(authed).data("GET", _path(id, "responsible-options/"))
    row = next((r for r in options.get("results") or [] if r.get("id") == person_id), None)
    if row is not None and is_service_person(row, await service_crm_ids(authed)):
        raise service_refusal("responsible_id")


@router.get(
    "/erp/catalog/suppliers/{id}/cabinet-access/responsible-options",
    response_model=SupplierCabinetResponsibleOptions,
    operation_id="listSupplierResponsibleOptions",
)
async def responsible_options(id: SupplierId, authed: Reader) -> SupplierCabinetResponsibleOptions:
    """Кому можно поручить поставщика: активные сотрудники своей компании (список — ERP)."""
    raw = await _erp(authed).data("GET", _path(id, "responsible-options/"))
    rows = without_service(raw.get("results") or [], await service_crm_ids(authed))
    return to_responsible_options({"results": rows})


@router.post(
    "/erp/catalog/suppliers/{id}/cabinet-access/invite",
    response_model=SupplierCabinetAccess,
    operation_id="inviteSupplierToCabinet",
)
async def invite(
    id: SupplierId, body: SupplierCabinetInvite, authed: Inviter
) -> SupplierCabinetAccess:
    raw = await _erp(authed).data("POST", _path(id, "invite/"), json=invite_to_erp(body.sent()))
    return to_access(raw)


@router.post(
    "/erp/catalog/suppliers/{id}/cabinet-access/suspend",
    response_model=SupplierCabinetAccess,
    operation_id="suspendSupplierCabinetAccess",
)
async def suspend(id: SupplierId, authed: Writer) -> SupplierCabinetAccess:
    return to_access(await _erp(authed).data("POST", _path(id, "suspend/")))


@router.post(
    "/erp/catalog/suppliers/{id}/cabinet-access/crm-client/confirm",
    response_model=SupplierCabinetAccess,
    operation_id="confirmSupplierCrmClient",
)
async def confirm_crm_client(id: SupplierId, authed: Writer) -> SupplierCabinetAccess:
    """«Да, это та же компания» (PART-CRM): сопоставление проверено, заявки уходят."""
    return to_access(await _erp(authed).data("POST", _path(id, "crm-client/confirm/")))


@router.post(
    "/erp/catalog/suppliers/{id}/cabinet-access/crm-client/reject",
    response_model=SupplierCabinetAccess,
    operation_id="rejectSupplierCrmClient",
)
async def reject_crm_client(id: SupplierId, authed: Writer) -> SupplierCabinetAccess:
    """«Нет, другая компания» (PART-CRM): сопоставление снято, CRM получает отказ."""
    return to_access(await _erp(authed).data("POST", _path(id, "crm-client/reject/")))

"""Подпись письма (SIG-3): просмотр набора и переключение под «Отправить».

BFF только проксирует CRM с токеном сотрудника. Просмотр ответа лиду открыт тем, кто отвечает лиду,
ответа на письмо — кто видит письмо (решает CRM), письма с документом — любому сотруднику:
отправляют такие письма из разных разделов, а выбирается одна из двух подписей компании.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import Response

from app.api.crm_messages import LeadParam, Worker
from app.api.inbound_mail import MailId, Member
from app.api.inbound_mail import _json as inbound_json
from app.clients.crm_proxy import CrmProxy
from app.deps import Authed, require_any_section
from app.errors import PlatformError
from app.feeds.numbers import lead_id_of
from app.schemas_mail_signature import (
    SignatureChoiceIn,
    SignaturePreview,
    SignatureRevealIn,
)

router = APIRouter(tags=["mail"])

API = "/api/v1"
Staff = Annotated[Authed, Depends(require_any_section)]


def _preview(raw: Any) -> SignaturePreview:
    return SignaturePreview.model_validate(raw)


@router.get(
    "/crm/messages/{lead}/signature",
    response_model=SignaturePreview,
    operation_id="getCrmLeadSignature",
)
async def lead_signature(lead: LeadParam, authed: Worker) -> SignaturePreview:
    found = lead_id_of(lead)
    if found is None:
        raise PlatformError("NOT_FOUND", "Лид не найден.", status_code=status.HTTP_404_NOT_FOUND)
    return _preview(await CrmProxy(authed.call).request("GET", f"{API}/leads/{found}/signature"))


@router.get(
    "/inbound-mail/{id}/signature",
    response_model=SignaturePreview,
    operation_id="getInboundMailSignature",
)
async def mail_signature(
    authed: Member, id: MailId, to: Annotated[str | None, Query(max_length=255)] = None
) -> SignaturePreview:
    params = {"to": to} if to else None
    return _preview(
        await inbound_json(authed, "GET", f"{API}/inbound-mail/{id}/signature", params=params)
    )


@router.get("/mail-signature", response_model=SignaturePreview, operation_id="getDocumentSignature")
async def document_signature(
    authed: Staff,
    to: Annotated[list[str], Query(min_length=1, max_length=20)],
    language: Annotated[str, Query(pattern="^(ru|uz|en)$")] = "ru",
    executor_id: Annotated[int | None, Query(ge=1)] = None,
) -> SignaturePreview:
    params: dict[str, Any] = {"to": to, "language": language}
    if executor_id is not None:
        params["executor_id"] = executor_id
    return _preview(
        await CrmProxy(authed.call).request("GET", f"{API}/mail-signature", params=params)
    )


@router.post(
    "/mail-signature/reveal",
    response_model=SignaturePreview,
    operation_id="revealDocumentSignature",
)
async def reveal_signature(body: SignatureRevealIn, authed: Staff) -> SignaturePreview:
    """Открытый выбор: строки с телефоном и почтой другого сотрудника; журнал пишет CRM."""
    return _preview(
        await CrmProxy(authed.call).request(
            "POST", f"{API}/mail-signature/reveal", json=body.model_dump(), preparatory=True
        )
    )


@router.put("/mail-signature", status_code=204, operation_id="chooseMailSignature")
async def choose_signature(body: SignatureChoiceIn, authed: Staff) -> Response:
    sent = body.model_dump()
    if body.about.kind == "lead":
        # Платформа называет лид номером «L-2041», CRM — своим числом
        found = lead_id_of(body.about.id)
        if found is None:
            raise PlatformError(
                "NOT_FOUND", "Лид не найден.", status_code=status.HTTP_404_NOT_FOUND
            )
        sent["about"]["id"] = str(found)
    await CrmProxy(authed.call).request("PUT", f"{API}/mail-signature", json=sent, expected=204)
    return Response(status_code=204)

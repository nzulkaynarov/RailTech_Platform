"""Служебные маршруты для других систем (не сотрудника): письмо, переданное в единый импорт (ИМП-4,
ADR-0034 §4 п. 5).

`GET /api/v1/service/mail/{import_id}` — письмо (заголовок, текст без цитаты и подписи, список
вложений);
`GET /api/v1/service/mail/{import_id}/attachments/{index}` — файл вложения. Только чтение. Зовёт
только EDS по
`Authorization: Bearer <SERVICE_TOKEN_EDS_TO_CRM>` (до двух токенов при ротации); письмо, которое
сотрудник не
передавал в импорт, не отдаётся (нет `import_id` — 404). Прямой записи EDS в CRM нет.
"""

import hmac
import uuid
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.api.deps import ContainerDep, get_container
from app.domain.errors import AuthError
from app.schemas.inbound_mail_import import ServiceMailLetter

router = APIRouter(prefix="/api/v1/service", tags=["service"])
_bearer = HTTPBearer(auto_error=False)


def eds_service(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
) -> None:
    """Сервисный токен EDS; сравнение за постоянное время, пустой список токенов закрывает путь."""
    if credentials is None:
        raise AuthError("service token is missing")
    tokens = get_container(request).settings.eds_service_tokens
    presented = credentials.credentials.encode()
    if not any(hmac.compare_digest(presented, token.encode()) for token in tokens):
        raise AuthError("service token is invalid")


@router.get(
    "/mail/{import_id}",
    response_model=ServiceMailLetter,
    operation_id="readImportedMailForEds",
    dependencies=[Depends(eds_service)],
)
async def read_imported_mail(import_id: uuid.UUID, container: ContainerDep) -> ServiceMailLetter:
    """Письмо по `import_id`, назначенному кнопкой «Импорт»."""
    return await container.inbound_mail_import.letter(import_id)


@router.get(
    "/mail/{import_id}/attachments/{index}",
    response_class=Response,
    responses={200: {"content": {"application/octet-stream": {}}}},
    operation_id="readImportedMailAttachmentForEds",
    dependencies=[Depends(eds_service)],
)
async def read_imported_mail_attachment(
    import_id: uuid.UUID,
    index: Annotated[int, Path(ge=0, lt=50)],
    container: ContainerDep,
) -> Response:
    """Файл вложения; картинки подписи (inline) не отдаются."""
    data, name, mime = await container.inbound_mail_import.attachment(import_id, index)
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    }
    return Response(data, media_type=mime, headers=headers)

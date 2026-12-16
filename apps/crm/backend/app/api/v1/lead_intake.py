"""Новые источники лидов (M3-CRM-05): публичная форма «Запрос» с сайта и «Новый лид» вручную.

Эндпоинты `/leads/web*` — без аутентификации (их вызывает страница входа Cabinet, CORS —
`CABINET_ORIGIN`); защита — антиспам в `services/lead_intake.py`. `POST /leads` — admin/manager
с правом `leads:create`.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, File, Request, UploadFile, status

from app.api.deps import ContainerDep, client_ip, require
from app.bot.attachments import MAX_ATTACHMENT_BYTES
from app.schemas.errors import ErrorOut
from app.schemas.kb_admin import Created
from app.schemas.lead_intake import ManualLeadIn, WebFormToken, WebLeadAccepted, WebLeadIn
from app.security.principal import Principal

router = APIRouter(prefix="/api/v1", tags=["leads"])

Creator = Annotated[Principal, Depends(require("leads", "create"))]


@router.get("/leads/web/token", response_model=WebFormToken)
async def web_lead_token(container: ContainerDep) -> WebFormToken:
    """Токен формы «Запрос»: получить при показе формы, отправить в `form_token`.

    Без аутентификации. Отправка раньше `min_fill_seconds` или после `expires_at` отклоняется.
    """
    return await container.lead_intake.form_token()


@router.post(
    "/leads/web",
    response_model=WebLeadAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        429: {
            "model": ErrorOut,
            "description": "Too many requests from this address (`details.reason=rate_limited`)",
        }
    },
)
async def web_lead(body: WebLeadIn, request: Request, container: ContainerDep) -> WebLeadAccepted:
    """Форма «Запрос» со страницы входа Cabinet → лид CRM с источником `web` (ARCHITECTURE §17).

    Без аутентификации. Нужны телефон или e-mail и `consent: true` (согласие на обработку ПДн,
    Q-12). Ошибки: 422 `validation_failed` с `details.reason` (`consent_required` |
    `form_token_invalid` | `form_too_fast` | `form_token_expired` | `contact_required` |
    `email_required` (пустая почта при включённой «почте обязательна» или при `reply_to=email`) |
    `invalid_phone` | `invalid_email`; у несуществующего почтового домена ещё `domain_missing`,
    при сбое DNS заявка принимается), 429 `rate_limited` (окно по IP расходуют только запросы,
    прошедшие проверку контакта). Телефон Узбекистана — `+998` и 9 цифр.
    Повторный запрос известного контакта дополняет существующую карточку. Необязательные факты
    об источнике (`form`, `page`, `referrer`, `utm`, `landing_language`) сохраняются в лиде. Ответ
    для экрана «Что дальше»: `request_number` и `first_response_minutes`.
    `reply_to` (`email` | `telegram`) — куда прислать ответ; при `telegram` и новой заявке в ответе
    `telegram_url` — подписанная ссылка на бота (14 дней). Повтор известного контакта, контакт
    клиента и отброшенный запрос ссылки не получают.
    """
    return await container.lead_intake.submit_web(body, client_ip(request))


@router.post("/leads", response_model=Created, status_code=status.HTTP_201_CREATED)
async def create_lead(body: ManualLeadIn, who: Creator, container: ContainerDep) -> Created:
    """«Новый лид» вручную: звонок, письмо, рекомендация; создавший становится ответственным.

    409 `conflict` с `details.reason=lead_exists` (`lead_id`, `display_name`) или
    `client_exists` (`client_id`, `client_name`) — такой телефон/почта уже есть: откройте карточку.
    """
    return Created(id=await container.lead_intake.create_manual(who, body))


@router.post("/leads/{lead_id}/files", response_model=Created, status_code=status.HTTP_201_CREATED)
async def attach_lead_file(
    lead_id: int, file: Annotated[UploadFile, File()], who: Creator, container: ContainerDep
) -> Created:
    """Файл клиента к лиду, заведённому вручную (ЛИД-ФАЙЛ-1): вложение сообщения клиента в
    переписке лида. Только ответственный лида (403), до 20 МБ (413); `id` — сообщение."""
    data = await file.read(MAX_ATTACHMENT_BYTES + 1)
    return Created(
        id=await container.lead_files.attach(
            who,
            lead_id,
            file.filename or "file",
            file.content_type or "application/octet-stream",
            data,
        )
    )

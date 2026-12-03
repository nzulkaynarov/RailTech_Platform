"""Письмо из почты CRM для импорта (ADR-0034 §4 п. 5, ИМП-4; L2): чтение по публичному API CRM, только чтение.

Сотрудник нажал «Импорт» у письма: CRM назначила `import_id` и опубликовала `crm.import.submitted`. EDS читает письмо
и вложения у CRM по служебному токену (`SERVICE_TOKEN_EDS_TO_CRM`, `GET /api/v1/service/mail/{import_id}`), прямой
записи CRM в EDS нет. Письмо, которое CRM не отдаёт (404), — не сбой: повторять незачем. Сеть и 5xx — исключение,
шина повторит событие.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from urllib.parse import unquote
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.config import Settings

TIMEOUT_SECONDS = 20.0
#: Больше вложений в письме не читаем: остальное пропущено (часть можно пропустить, ADR-0034 §2).
MAX_ATTACHMENTS = 20


class CrmUnavailableError(Exception):
    """CRM или сеть временно недоступны: событие повторится."""


class MailAttachment(BaseModel):
    model_config = ConfigDict(extra="ignore")

    index: int = Field(ge=0)
    name: str
    content_type: str
    size: int = Field(ge=0)


class MailLetter(BaseModel):
    """Письмо как его отдаёт CRM: заголовок, текст без цитаты и подписи, вложения (без картинок подписи)."""

    model_config = ConfigDict(extra="ignore")

    mail_id: int
    message_id: str
    from_email: str = ""
    from_name: str = ""
    to: list[str] = Field(default_factory=list)
    cc: list[str] = Field(default_factory=list)
    subject: str = ""
    sent_at: datetime | None = None
    received_at: datetime
    text: str = ""
    attachments: list[MailAttachment] = Field(default_factory=list)


@dataclass(frozen=True)
class AttachmentFile:
    name: str
    content_type: str
    data: bytes


class MailReader(Protocol):
    async def letter(self, import_id: UUID) -> MailLetter | None: ...

    async def attachment(self, import_id: UUID, index: int) -> AttachmentFile | None: ...


class HttpMailReader:
    """Читатель CRM по HTTP; адрес и токен — из настроек EDS."""

    def __init__(self, settings: Settings) -> None:
        self._base = settings.crm_internal_url.rstrip("/")
        self._tokens = settings.crm_service_tokens

    def _headers(self) -> dict[str, str]:
        if not self._tokens:
            raise CrmUnavailableError("SERVICE_TOKEN_EDS_TO_CRM is not set")
        return {"Authorization": f"Bearer {self._tokens[0]}"}

    async def _get(self, path: str) -> httpx.Response:
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
                response = await client.get(f"{self._base}{path}", headers=self._headers())
        except httpx.HTTPError as exc:
            raise CrmUnavailableError(type(exc).__name__) from exc
        if response.status_code == 404:
            return response
        if response.status_code != 200:
            raise CrmUnavailableError(f"HTTP {response.status_code}")
        return response

    async def letter(self, import_id: UUID) -> MailLetter | None:
        response = await self._get(f"/api/v1/service/mail/{import_id}")
        return None if response.status_code == 404 else MailLetter.model_validate(response.json())

    async def attachment(self, import_id: UUID, index: int) -> AttachmentFile | None:
        response = await self._get(f"/api/v1/service/mail/{import_id}/attachments/{index}")
        if response.status_code == 404:
            return None
        disposition = response.headers.get("content-disposition", "")
        marker = "filename*=UTF-8''"
        name = unquote(disposition.split(marker, 1)[1]) if marker in disposition else f"attachment-{index}"
        content_type = response.headers.get("content-type", "application/octet-stream")
        return AttachmentFile(name=name, content_type=content_type, data=response.content)


def letter_text(letter: MailLetter) -> str:
    """Текст письма для распознавания: заголовок строками, затем тело. Адреса отправителя и получателей остаются в
    тексте, чтобы единый сопоставитель контрагентов нашёл компанию по адресу и домену."""

    def addresses(items: Sequence[str]) -> str:
        return ", ".join(items)

    sender = f"{letter.from_name} <{letter.from_email}>" if letter.from_name else letter.from_email
    lines = [f"From: {sender}", f"To: {addresses(letter.to)}"]
    if letter.cc:
        lines.append(f"Cc: {addresses(letter.cc)}")
    moment = letter.sent_at or letter.received_at
    lines += [f"Subject: {letter.subject}", f"Date: {moment.isoformat()}", f"Message-ID: {letter.message_id}", ""]
    lines.append(letter.text)
    return "\n".join(lines)

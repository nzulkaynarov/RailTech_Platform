"""Файл клиента при заведении лида вручную (ЛИД-ФАЙЛ-1).

«+ → Лид» принимает файл: он ложится в переписку лида вложением сообщения клиента — туда же,
где лежат файлы письма и бота; «В заявку» и форма заявки видят его без повторной загрузки.

Файл кладётся в то же хранилище вложений, что вложения бота; беседа — своя, канала `staff`,
закрытая: ни бот, ни ответ по почте её не используют. Файл прикладывает только тот, кто завёл
лид (ответственный лида).
"""

import uuid

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.attachments import MAX_ATTACHMENT_BYTES
from app.domain.errors import (
    ForbiddenError,
    NotFoundError,
    PayloadTooLargeError,
    ValidationFailedError,
)
from app.domain.inbound_mail import ALLOWED_TYPES
from app.integrations.s3 import ObjectStorage
from app.models.leads import Conversation
from app.repositories import leads as leads_repo
from app.security.principal import Principal
from app.services import message_log

logger = structlog.get_logger(__name__)

STAFF_CHANNEL = "staff"


class LeadFileService:
    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], storage: ObjectStorage, bucket: str
    ) -> None:
        self._sessions = sessions
        self._storage = storage
        self._bucket = bucket

    async def attach(self, who: Principal, lead_id: int, name: str, mime: str, data: bytes) -> int:
        """Файл в переписку лида; возвращает номер сообщения."""
        if not data:
            raise ValidationFailedError("empty file")
        # Файл уйдёт в EDS как письмо клиента: тот же перечень типов, что у вложений почты
        if mime.split(";")[0].strip().lower() not in ALLOWED_TYPES:
            raise ValidationFailedError("file type is not accepted")
        if len(data) > MAX_ATTACHMENT_BYTES:
            raise PayloadTooLargeError("file is too large")
        safe = name.replace("/", "_").replace("\\", "_").strip()[-120:] or "file"
        key = f"lead-files/{lead_id}/{uuid.uuid4().hex}/{safe}"
        async with self._sessions() as session, session.begin():
            lead = await leads_repo.get_lead(session, lead_id)
            if lead is None or lead.erased_at is not None:
                raise NotFoundError("lead not found")
            if lead.assigned_user_id != who.user_id:
                raise ForbiddenError(
                    "only the owner of the lead attaches its files", resource="leads"
                )
            conversation = Conversation(lead_id=lead.id, channel=STAFF_CHANNEL, is_open=False)
            session.add(conversation)
            await session.flush()
            await self._storage.put(self._bucket, key, data, mime)
            message = await message_log.add(
                session,
                conversation,
                role="lead",
                text="",
                attachments=[
                    {
                        "kind": "file",
                        "name": safe,
                        "mime": mime,
                        "size": len(data),
                        "stored": True,
                        "storage_key": key,
                    }
                ],
                meta={"channel": STAFF_CHANNEL, "added_by_user_id": who.user_id},
            )
            message_id = message.id
        logger.info("lead_file_attached", lead_id=lead_id, message_id=message_id, size=len(data))
        return message_id

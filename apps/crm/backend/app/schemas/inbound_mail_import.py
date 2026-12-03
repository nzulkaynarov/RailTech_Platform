"""Письмо в единый импорт (ИМП-4, ADR-0034 §4 п. 5): ответ кнопки «Импорт» и чтение письма службой
EDS."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class InboundMailImportOut(BaseModel):
    """Итог «Импорт» у письма: `import_id` — постоянный ключ; номер придёт из реестра EDS позже."""

    import_id: uuid.UUID
    import_number: str | None = Field(
        default=None, description="Номер импорта, если реестр EDS уже ответил; иначе пусто"
    )
    created: bool = Field(description="false — письмо уже передано, второго импорта нет")


class ServiceMailAttachment(BaseModel):
    index: int = Field(ge=0)
    name: str
    content_type: str
    size: int = Field(ge=0)


class ServiceMailLetter(BaseModel):
    """Письмо для регистрации импорта в EDS: заголовок, текст без цитаты и подписи, вложения (без
    картинок подписи)."""

    import_id: uuid.UUID
    mail_id: int
    message_id: str
    from_email: str
    from_name: str
    to: list[str]
    cc: list[str]
    subject: str
    sent_at: datetime | None
    received_at: datetime
    text: str
    attachments: list[ServiceMailAttachment]

"""Окно «Отправка» (OUTBOX): что уходит, кому, как, от кого, на каком языке (счёт, договор, акт).

Описание строит ERP (`crm.services.outbox.window`) из того же кода, которым документ уходит на
самом деле; экран правил не имеет. `token` — подпись показанного: запрос отправки без неё или
с устаревшей ERP отклоняет.
"""

import datetime as dt
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas_client_receives import ClientReceivesPerson


class OutboxUnreachable(BaseModel):
    """Кого ничем не достать: нет почты, Telegram и доступа в Кабинет."""

    name: str
    address: str = ""


class OutboxRecipient(ClientReceivesPerson):
    # SIG-3: этому человеку уходит письмо с документом, то есть с подписью сотрудника
    document_letter: bool = False


class OutboxWindow(BaseModel):
    kind: Literal["invoice", "contract", "act"]
    number: str = ""
    title: str  # тема письма — ровно та, что увидит получатель
    recipients: list[OutboxRecipient]
    channels: list[str]
    reaches_nobody: bool = False
    company_id: int | None = None  # ERP: компания, в чьей карточке добавляют получателя
    request_number: str | None = None  # WAY-2: заявка сделки — в окне меняют её контакт
    unreachable: list[OutboxUnreachable] = Field(default_factory=list)
    last_sent_on: dt.date | None = None  # акт: когда отправляли в последний раз
    from_name: str = ""  # исполнитель сделки; пусто — подпишет компания
    signature_executor_id: int | None = None  # CRM id того, кто подпишет письмо; нет — компания
    reply_to: list[str] = Field(default_factory=list)
    reply_to_company_mailbox: bool = True
    language: str = "ru"
    attachment_pdf: bool = True
    token: str


class OutboxSendIn(BaseModel):
    """Подтверждение окна: `send_token` из `OutboxWindow`."""

    model_config = ConfigDict(extra="forbid")

    send_token: str = Field(min_length=8, max_length=200)

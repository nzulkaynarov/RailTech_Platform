"""Итог сообщений клиенту и приглашения в кабинет в карточках лида и клиента (D1-9).

`status`: `queued` (в очереди или письмо ещё идёт), `sent`, `failed`, `skipped` (слать
некуда/нечем). `error` — код
причины, `error_text` — те же слова для менеджера (`domain/notice_errors.py`). Для приглашения
добавляются каналы:
что можно выбрать для «Отправить повторно другим каналом» и какой канал разумно предложить.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

NoticeStatus = Literal["queued", "sent", "failed", "skipped"]
NoticeChannel = Literal["telegram", "email", "both", "none"]
InviteChannel = Literal["email", "telegram", "both"]


class NoticeOut(BaseModel):
    id: int
    channel: NoticeChannel
    status: NoticeStatus
    error: str | None = None
    error_text: str | None = None
    created_at: datetime
    sent_at: datetime | None = None


class InvitationOut(NoticeOut):
    """Приглашение клиента в кабинет: последняя попытка и что можно сделать дальше."""

    contact_id: int | None = None
    contact_name: str | None = None
    # Каналы, по которым приглашение реально ушло или передано боту (`telegram` — итог доставки в
    # `status`).
    sent_via: list[Literal["email", "telegram"]] = Field(default_factory=list)
    # Каналы, доступные у контакта сейчас: есть e-mail / Telegram, который знает бот.
    available_channels: list[Literal["email", "telegram"]] = Field(default_factory=list)
    # Канал для «Отправить повторно другим каналом»: отличный от неудачного, если он доступен.
    suggested_channel: InviteChannel | None = None
    # Клиент уже в ERP — иначе приглашать некуда (повторная отправка недоступна).
    can_resend: bool = False
    # Приглашение письмом ушло и ещё не использовано — его ссылку можно погасить («Отозвать»).
    can_revoke: bool = False
    # Когда менеджер отозвал последнее приглашение; статус попытки не меняется.
    revoked_at: datetime | None = None


class InviteRequest(BaseModel):
    channel: InviteChannel
    contact_id: int | None = None


BounceReason = Literal["domain_not_found", "mailbox_not_found", "mailbox_full", "rejected", "other"]


class EmailUndeliverableOut(BaseModel):
    """Mail servers return letters to this address (delivery reports): the card shows «letters do
    not arrive» with the reason in plain words and the date. Absent — nothing known."""

    kind: Literal["permanent", "soft"]
    reason: BounceReason
    last_at: datetime
    reports: int


class EmailBounceOut(BaseModel):
    """A delivery report of this letter in the mail log: why it did not arrive."""

    reason: BounceReason
    status: str | None = None
    at: datetime

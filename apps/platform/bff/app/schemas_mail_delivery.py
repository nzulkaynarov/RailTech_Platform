"""SEND-TRUE-1: один словарь состояния письма (`MailState`, `MailRefusalReason` в контракте) для
переписки, сотрудников и, дальше, документов. «Доставлено» не говорится: известно только, что
почтовый сервер принял письмо."""

from datetime import date
from typing import Literal

from pydantic import BaseModel

MailState = Literal["queued", "sent", "failed"]
MailRefusalReason = Literal[
    "refused",
    "mailbox_not_found",
    "domain_not_found",
    "mailbox_full",
    "unreachable",
    "not_configured",
    "other",
]


class ThreadMail(BaseModel):
    """Письмо ответа менеджера; `id` — строка журнала для «Отправить ещё раз»."""

    id: str
    state: MailState
    reason: MailRefusalReason | None
    can_resend: bool


class AccessMail(BaseModel):
    """Письмо сотруднику со ссылкой входа."""

    kind: Literal["invite", "password_reset"]
    state: MailState
    reason: MailRefusalReason | None
    link_expired: bool = False


class LetterMail(BaseModel):
    """SEND-TRUE-2: письмо на самом объекте (счёт, акт, решение по карточке партнёра)."""

    state: MailState
    reason: MailRefusalReason | None
    queued_on: date | None

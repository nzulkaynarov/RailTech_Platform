"""SEND-TRUE-1: one vocabulary for the state of a letter, and the words of a refusal.

The mail journal (`email_log`) is the only source: `queued` (also while a temporary error is being
retried), `sent` (the mail server accepted it - never «delivered»), `failed` (refused, returned by a
delivery report, or never handed over). Conversations and employee cards use these states and
reason codes; the Platform words them. Pure functions, no I/O.
"""

from dataclasses import dataclass
from datetime import timedelta
from typing import Final, Literal

State = Literal["queued", "sent", "failed"]
Reason = Literal[
    "refused",
    "mailbox_not_found",
    "domain_not_found",
    "mailbox_full",
    "unreachable",
    "not_configured",
    "other",
]

#: The letters whose refusal is told to the person who asked for them.
LEAD_REPLY: Final = "lead_reply"
INVITE: Final = "invite"
PASSWORD_RESET: Final = "password_reset"  # noqa: S105 - a template name, not a secret
ACCESS_LETTERS: Final = (INVITE, PASSWORD_RESET)

NOTICE_KIND: Final = "mail_refused"

#: The head of `email_log.error` (an SMTP error kind or a code of our own) -> reason.
_ERRORS: Final[dict[str, Reason]] = {
    "rejected": "refused",
    "unavailable": "unreachable",
    "auth_failed": "unreachable",
    "tls_failed": "unreachable",
    "invalid_host": "unreachable",
    "smtp_not_configured": "not_configured",
    "secrets_key_missing": "not_configured",
    "secrets_key_changed": "not_configured",
}
_BOUNCES: Final[dict[str, Reason]] = {
    "mailbox_not_found": "mailbox_not_found",
    "domain_not_found": "domain_not_found",
    "mailbox_full": "mailbox_full",
    "rejected": "refused",
}


@dataclass(frozen=True, slots=True)
class Delivery:
    state: State
    reason: Reason | None = None


#: `email_log.error` of a letter that waited for mail settings and left the batch: an employee
#: dropped it («Не отправлять»), or the invitation was issued again by «Отправить».
NOT_CONFIGURED_ERROR: Final = "smtp_not_configured"
CANCELLED_ERROR: Final = "cancelled_by_staff"
REISSUED_ERROR: Final = "reissued"

#: Resends of lead replies to one address within `RESEND_WINDOW`.
RESENDS_PER_HOUR: Final = 3
RESEND_WINDOW: Final = timedelta(hours=1)


def delivery_of(status: str, error: str | None, refusal_reason: str | None) -> Delivery:
    """`refusal_reason` is written once, by a final delivery report (`services/bounces`)."""
    if refusal_reason is not None:
        return Delivery("failed", _BOUNCES.get(refusal_reason, "other"))
    if status == "sent":
        return Delivery("sent")
    if status == "queued":
        return Delivery("queued")
    head = (error or "").partition(":")[0].strip()
    return Delivery("failed", _ERRORS.get(head, "other"))


def lead_notice_key(lead_id: str, email_log_id: int) -> str:
    return f"{NOTICE_KIND}:lead:{lead_id}:{email_log_id}"


def employee_notice_prefix(user_id: int) -> str:
    """All notices about access letters of one employee: a newer letter reads them."""
    return f"{NOTICE_KIND}:employee:{user_id}"


_REASONS: Final[dict[str, dict[Reason, str]]] = {
    "ru": {
        "refused": "Почтовый сервер не принял письмо",
        "mailbox_not_found": "Такого почтового ящика нет",
        "domain_not_found": "Такого почтового домена нет",
        "mailbox_full": "Почтовый ящик переполнен",
        "unreachable": "Почтовый сервер не отвечает",
        "not_configured": "Почта не подключена",
        "other": "Письмо не удалось отправить",
    },
    "uz": {
        "refused": "Poçta serveri xatni qabul qilmadi",
        "mailbox_not_found": "Bunday poçta qutisi yöq",
        "domain_not_found": "Bunday poçta domeni yöq",
        "mailbox_full": "Poçta qutisi tölib qolgan",
        "unreachable": "Poçta serveri javob bermayapti",
        "not_configured": "Poçta ulanmagan",
        "other": "Xatni yuborib bölmadi",
    },
    "en": {
        "refused": "The mail server refused the letter",
        "mailbox_not_found": "There is no such mailbox",
        "domain_not_found": "There is no such mail domain",
        "mailbox_full": "The mailbox is full",
        "unreachable": "The mail server does not answer",
        "not_configured": "Mail is not connected",
        "other": "The letter could not be sent",
    },
}
_TITLES: Final[dict[str, dict[str, str]]] = {
    "ru": {
        LEAD_REPLY: "Письмо лиду {who} не дошло",
        INVITE: "Приглашение не дошло: {who}",
        PASSWORD_RESET: "Письмо для сброса пароля не дошло: {who}",
    },
    "uz": {
        LEAD_REPLY: "{who} lidiga xat yetib bormadi",
        INVITE: "Taklif xati yetib bormadi: {who}",
        PASSWORD_RESET: "Parolni tiklaş xati yetib bormadi: {who}",
    },
    "en": {
        LEAD_REPLY: "The letter to lead {who} was not delivered",
        INVITE: "The invitation was not delivered: {who}",
        PASSWORD_RESET: "The password reset letter was not delivered: {who}",
    },
}
_NEXT: Final[dict[str, dict[str, str]]] = {
    "ru": {"lead": "Откройте переписку", "employee": "Отправьте ещё раз из карточки"},
    "uz": {"lead": "Yozişmani oçing", "employee": "Kartoçkadan qayta yuboring"},
    "en": {"lead": "Open the conversation", "employee": "Send it again from the card"},
}


def notice_words(language: str, template: str, who: str, reason: Reason) -> tuple[str, str]:
    """(title, subtitle) of the bell row."""
    lang = language if language in _TITLES else "ru"
    where = "lead" if template == LEAD_REPLY else "employee"
    return (
        _TITLES[lang][template].format(who=who),
        f"{_REASONS[lang][reason]}. {_NEXT[lang][where]}",
    )

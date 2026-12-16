"""Сборка письма строки журнала перед отправкой (M3-CRM-08, W18A-P1): тело, HTML, вложения.

Строка `email_log` хранит тело, HTML и ссылки на вложения шифртекстом `SECRETS_KEY`; здесь они
открываются, вложения скачиваются по ссылкам (`app/integrations/mail_attachments.py`), и письмо
уходит транспортом SMTP. Простое письмо CRM (только текст) идёт прежним вызовом транспорта.
"""

import json
import re
from dataclasses import dataclass
from typing import Any

from app.integrations.mail_attachments import AttachmentError, AttachmentFetcher, AttachmentRef
from app.integrations.smtp import MailAttachment, SmtpConnection, SmtpProbeError, SmtpTransport
from app.models.email import EmailLog
from app.security.secrets_store import SecretCipher, SecretsKeyError


@dataclass(frozen=True, slots=True)
class Outgoing:
    """Что отправить: расшифрованное тело и ссылки на вложения строки журнала."""

    to: str
    subject: str
    body: str
    html: str | None
    reply_to: str | None
    refs: tuple[AttachmentRef, ...]
    headers: tuple[tuple[str, str], ...] = ()
    cc: tuple[str, ...] = ()


#: Заголовки цепочки, которые строка журнала может нести (ответ на входящее письмо, W18A-P2).
THREAD_HEADERS = frozenset({"In-Reply-To", "References"})


#: Копия («Ответить всем», W18A-P2-3) лежит в `thread_headers` под этим ключом, но уходит не общим
#: заголовком, а полем `cc` отправки: заголовок `Cc` и получатели конверта.
CC_KEY = "Cc"
_ADDRESS = re.compile(r"^[^\s<>,;\"]+@[^\s<>,;\"]+$")


def parse_cc(raw: str | None) -> tuple[str, ...]:
    """Адреса копии из строки журнала; всё, что не похоже на адрес, отбрасывается."""
    items = [part.strip() for part in (raw or "").split(",")]
    return tuple(dict.fromkeys(a for a in items if _ADDRESS.match(a)))[:20]


_PLAIN_ADDRESS = re.compile(
    r"[^\s@<>,;:\"'()\[\]\\]+@[^\s@<>,;:\"'()\[\]\\]+\.[^\s@<>,;:\"'()\[\]\\]+"
)


def clean_address(value: str | None) -> str | None:
    """Один обычный адрес для заголовка письма или `None`.

    Ровно одна `@`, без пробелов и управляющих знаков (CR/LF), запятой, точки с запятой, скобок,
    кавычек и
    обратной косой черты. Список адресов и «Имя <адрес>» — не адрес. Та же проверка — в ERP
    (`notifications/mail_address.py`)."""
    text = (value or "").strip()
    if len(text) > 255 or text.count("@") != 1 or not _PLAIN_ADDRESS.fullmatch(text):
        return None
    domain = text.rpartition("@")[2]
    if domain.startswith(".") or domain.endswith(".") or ".." in domain:
        return None
    return text


def merge_reply_to(own: str | None, mailbox: str | None) -> str | None:
    """«Адрес для ответа» письма документа контрагенту (DOC-REPLY-TO, DECISIONS 2026-12-15).

    Адрес исполнителя заявки (его просит ERP) и общий ящик компании — публичный адрес
    отправителя карточки «Почта»: ответ видят и человек, и Платформа. Каждый адрес проверяется
    строго (`clean_address`), негодный отбрасывается, а не искажает заголовок; список через
    запятую от ERP — не адрес. Нет исполнителя — только ящик; нет ящика — только исполнитель.
    Без повторов (регистр не важен), порядок: исполнитель, ящик."""
    seen: dict[str, str] = {}
    for candidate in (own, mailbox):
        address = clean_address(candidate)
        if address is not None:
            seen.setdefault(address.lower(), address)
    return ", ".join(seen.values()) or None


class UndeliverableError(Exception):
    """Письмо этой строки уже не отправить: итог `failed` с причиной (без повтора)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def decode(row: EmailLog, cipher: SecretCipher | None) -> Outgoing:
    if row.body_ciphertext is None:
        raise UndeliverableError("body_expired")
    if cipher is None:
        raise UndeliverableError("smtp_not_configured")
    try:
        body = cipher.decrypt(row.body_ciphertext)
        html = cipher.decrypt(row.html_ciphertext) if row.html_ciphertext else None
        links = json.loads(cipher.decrypt(row.links_ciphertext)) if row.links_ciphertext else []
    except SecretsKeyError as exc:
        raise UndeliverableError("secrets_key_changed") from exc
    meta = list(row.attachments or [])
    if len(links) != len(meta):
        raise UndeliverableError("attachment_unavailable")
    refs = tuple(
        AttachmentRef(
            url=str(link),
            filename=str(item["filename"]),
            content_type=str(item["content_type"]),
            size=int(item["size"]),
            sha256=str(item["sha256"]),
        )
        for link, item in zip(links, meta, strict=True)
    )
    headers = tuple(
        (name, str(value))
        for name, value in (row.thread_headers or {}).items()
        if name in THREAD_HEADERS and value
    )
    cc = parse_cc((row.thread_headers or {}).get(CC_KEY))
    return Outgoing(row.to_email, row.subject, body, html, row.reply_to or None, refs, headers, cc)


async def download(
    fetcher: AttachmentFetcher | None, refs: tuple[AttachmentRef, ...]
) -> tuple[MailAttachment, ...]:
    if not refs:
        return ()
    if fetcher is None:
        raise AttachmentError("attachment_unavailable", "no fetcher", permanent=True)
    files = []
    for ref in refs:
        content = await fetcher.fetch(ref)
        files.append(MailAttachment(ref.filename, ref.content_type, content))
    return tuple(files)


async def send(
    transport: SmtpTransport,
    connection: SmtpConnection,
    outgoing: Outgoing,
    files: tuple[MailAttachment, ...],
) -> str | None:
    """Send; the Message-ID of the letter as it went out (None — the transport does not tell)."""
    # Простое письмо — прежний вызов: подмены транспорта в тестах о новых полях не знают.
    extra: dict[str, Any] = {}
    if outgoing.html:
        extra["html"] = outgoing.html
    if outgoing.reply_to:
        extra["reply_to"] = outgoing.reply_to
    if files:
        extra["attachments"] = files
    if outgoing.headers:
        extra["headers"] = outgoing.headers
    if outgoing.cc:
        extra["cc"] = outgoing.cc
    sent = await transport.send(connection, outgoing.to, outgoing.subject, outgoing.body, **extra)
    return sent if isinstance(sent, str) else None


def error_text(exc: SmtpProbeError | AttachmentError) -> str:
    if isinstance(exc, AttachmentError):
        return f"{exc.reason}: {exc.detail}" if exc.detail else exc.reason
    return f"{exc.kind}: {exc.detail}" if exc.detail else exc.kind

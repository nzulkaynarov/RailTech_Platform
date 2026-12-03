"""Письмо из почты CRM → импорт в реестре EDS (ADR-0034 §4 п. 5, ИМП-4; L2).

`crm.import.submitted` — действие сотрудника «Импорт» у письма. EDS читает письмо и вложения у CRM, регистрирует импорт
**с тем же `import_id`** (источник `mail`, ключ — `mail:<id письма>`), сохраняет оригиналы: текст письма с заголовком —
главный файл (тип-подсказка `letter_in`), каждое вложение — часть `/n`. Дальше путь общий для любого источника:
`eds.import.registered` → ERP читает файл, распознаёт единой службой и предлагает шапку и контрагента.

Автор — тот, кто нажал кнопку, и только если у него есть возможность «Импорт» (её проверяет и CRM): нет сотрудника или
возможности — импорт не заводится, событие подтверждается (повтор ничего не изменит). Повтор события и повторная
доставка с тем же `import_id` вторых номера, файлов и события не дают. Опись вложений события (`attachments[]` с
sha256) сверяется с байтами, полученными от CRM: не совпало или не объявлено — вложение пропускается. Вложение,
которое нельзя принять (тип не из списка, больше предела, пусто), пропускается: письмо и остальные части не теряются.
"""

import uuid
from typing import Any

import structlog
from rt_bus.sqlalchemy import AsyncBus
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import EdsError
from app.models import Employee, Import
from app.services import files, imports
from app.services.crm_mail import MAX_ATTACHMENTS, MailLetter, MailReader, letter_text
from app.services.storage import ObjectStorage

log = structlog.get_logger(__name__)

LETTER_TYPE = "letter_in"
SOURCE_KIND = "mail"


def source_ref(mail_id: int) -> str:
    return f"mail:{mail_id}"


def _letter_source(letter: MailLetter) -> imports.Source:
    subject = files.clean_name(letter.subject.replace("/", "-"))[:120]
    name = f"{subject if letter.subject.strip() else 'letter'}.txt"
    return imports.Source(name=name, content_type=imports.TEXT_TYPE, data=letter_text(letter).encode(), is_text=True)


async def register_from_mail(
    session: AsyncSession,
    bus: AsyncBus,
    storage: ObjectStorage,
    reader: MailReader,
    data: dict[str, Any],
) -> bool:
    """Обработать `crm.import.submitted`; `True` — заведён, `False` — пропущен."""
    import_id = uuid.UUID(str(data["import_id"]))
    mail_id = int(data["mail"]["id"])
    author_ref = int(data["author"]["ref"])
    if await session.get(Import, import_id) is not None:
        return False  # повтор: ни чтения CRM, ни второго номера
    employee = (
        await session.execute(select(Employee).where(Employee.crm_user_id == author_ref, Employee.is_active.is_(True)))
    ).scalar_one_or_none()
    if employee is None:
        log.warning("mail_import_skipped", reason="author_unknown", import_id=str(import_id))
        return False
    letter = await reader.letter(import_id)
    if letter is None or letter.mail_id != mail_id:
        log.warning("mail_import_skipped", reason="letter_not_found", import_id=str(import_id))
        return False
    announced = {int(a["index"]): str(a["sha256"]) for a in data.get("attachments") or []}
    parts: list[imports.Source] = []
    for item in letter.attachments[:MAX_ATTACHMENTS]:
        if item.index not in announced:
            log.warning("mail_import_part_skipped", import_id=str(import_id), index=item.index, code="not_announced")
            continue
        attachment = await reader.attachment(import_id, item.index)
        if attachment is None:
            continue
        if files.digest(attachment.data) != announced[item.index]:  # байты не те, что передал сотрудник
            log.warning("mail_import_part_skipped", import_id=str(import_id), index=item.index, code="sha256_mismatch")
            continue
        part = imports.Source(name=attachment.name, content_type=attachment.content_type, data=attachment.data)
        try:
            imports.check_part(part)
        except EdsError as exc:
            log.info("mail_import_part_skipped", import_id=str(import_id), index=item.index, code=exc.body.code)
            continue
        parts.append(part)
    try:
        _, created = await imports.register(
            session,
            bus,
            storage,
            employee,
            _letter_source(letter),
            import_id=import_id,
            type_hint=data.get("type_hint") or LETTER_TYPE,
            source_kind=SOURCE_KIND,
            source_ref=source_ref(mail_id),
            parts=parts,
        )
    except EdsError as exc:  # нет возможности «Импорт» и подобное: повтор не поможет
        log.warning("mail_import_skipped", reason=exc.body.code, import_id=str(import_id))
        return False
    log.info("mail_import_registered", import_id=str(import_id), parts=len(parts), created=created)
    return created

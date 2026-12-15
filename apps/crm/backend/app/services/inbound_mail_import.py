"""Письмо в единый импорт (ИМП-4, ADR-0034 §4 п. 5; L2): кнопка «Импорт» и чтение письма службой
EDS.

Передаёт письмо в импорт **действие сотрудника**: само по приходу письмо в импорт не уходит, номера
и расход ИИ на
рассылки не тратятся. CRM назначает `import_id`, берёт письмо в работу и публикует
`crm.import.submitted` в той же
транзакции (откат — нет события). Распознаёт одна служба (`recognition` в ERP), реестр и оригинал
файлов — EDS: он
читает письмо и вложения по публичному API CRM (`GET /api/v1/service/mail/{import_id}`, служебный
токен EDS → CRM),
прямой записи CRM в EDS нет. Повтор нажатия возвращает прежний `import_id` и не публикует второго
события.
Пришедший `eds.import.registered` лишь дописывает письму номер импорта: второго обращения не
заводится.
"""

import hashlib
import uuid
from datetime import UTC, datetime

import structlog
from rt_bus import Event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bus import events as bus_events
from app.bus import snapshots
from app.domain.errors import ForbiddenError, NotFoundError, UpstreamUnavailableError
from app.models.inbound_mail import InboundMail
from app.repositories import inbound_mail as repo
from app.repositories import platform_roles as roles_repo
from app.schemas import inbound_mail_import as dto
from app.security import audit
from app.security.principal import Principal
from app.services import inbound_mail_work as work
from app.services.inbound_mail import Storage

logger = structlog.get_logger(__name__)

#: Код типа документа «входящее письмо» в справочнике ERP — подсказка точки входа (ADR-0034 §1).
LETTER_TYPE = "letter_in"
IMPORT_CAPABILITY = "imports.manage"
IMPORT_REGISTERED = "uz.railtech.eds.import.registered.v1"


class InboundMailImport:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        storage: Storage,
        bucket: str,
    ) -> None:
        self._sessions = sessions
        self._storage = storage
        self._bucket = bucket

    async def submit(self, who: Principal, mail_id: int) -> dto.InboundMailImportOut:
        """«Импорт» у письма: возможность «Импорт» обязательна (её проверяет и EDS при
        регистрации)."""
        now = datetime.now(UTC)
        async with self._sessions() as session, session.begin():
            await self._require_capability(session, who)
            row = await work.lock(session, mail_id)
            if row.import_id is not None:
                return dto.InboundMailImportOut(
                    import_id=row.import_id, import_number=row.import_number, created=False
                )
            await work.claim(session, row, who, now)
            row.import_id = uuid.uuid4()
            row.import_by, row.import_at = who.user_id, now
            inventory = await self._inventory(row)
            await bus_events.import_submitted(
                session,
                import_id=row.import_id,
                mail_id=row.id,
                message_id=row.message_id,
                author_user_id=who.user_id,
                type_hint=LETTER_TYPE,
                attachments=inventory,
            )
            await audit.record(
                session,
                who.actor,
                "inbound_mail.import",
                "inbound_mail",
                row.id,
                after={"import_id": str(row.import_id)},
            )
            logger.info(
                "inbound_mail_import_submitted", mail_id=mail_id, import_id=str(row.import_id)
            )
            return dto.InboundMailImportOut(
                import_id=row.import_id, import_number=None, created=True
            )

    async def _inventory(self, row: InboundMail) -> list[dict[str, object]]:
        """Опись вложений для события: sha256 по байтам хранилища на момент нажатия.

        Хранилище недоступно — 502, нажатие откатывается целиком (события и взятия в работу нет).
        """
        out: list[dict[str, object]] = []
        for index, item in enumerate(row.attachments or []):
            if item.get("inline"):
                continue
            try:
                data = await self._storage.get(self._bucket, str(item["storage_key"]))
            except Exception as exc:
                logger.warning(
                    "import_inventory_read_failed", mail_id=row.id, error=type(exc).__name__
                )
                raise UpstreamUnavailableError("attachment storage unavailable") from exc
            out.append(
                {
                    "index": index,
                    "name": str(item["name"])[:500],
                    "content_type": str(item["content_type"])[:200],
                    "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            )
        return out

    @staticmethod
    async def _require_capability(session: AsyncSession, who: Principal) -> None:
        # действующие права — личная строка, а не наборы
        roles = await roles_repo.roles_of_user(session, who.user_id)
        if IMPORT_CAPABILITY not in snapshots.eds_permissions(roles, is_active=True):
            raise ForbiddenError("the import capability is required", resource=IMPORT_CAPABILITY)

    async def accept_registered(self, session: AsyncSession, event: Event) -> None:
        """`eds.import.registered` с источником «почта»: письму дописывается номер импорта (повтор
        — тот же итог)."""
        data = event.data if isinstance(event.data, dict) else {}
        source = data.get("source")
        if not isinstance(source, dict) or source.get("kind") != "mail":
            return
        try:
            import_id = uuid.UUID(str(data.get("import_id")))
        except ValueError:
            return
        row = await repo.get_by_import_id(session, import_id, for_update=True)
        number = str(data.get("number") or "")[:64] or None
        if row is None or number is None:
            logger.warning("inbound_mail_import_unknown", import_id=str(import_id))
            return
        row.import_number = number
        logger.info("inbound_mail_import_numbered", mail_id=row.id, number=number)

    async def letter(self, import_id: uuid.UUID) -> dto.ServiceMailLetter:
        """Письмо для EDS по `import_id` (служебный путь): не найден или не передавался в импорт —
        404."""
        async with self._sessions() as session:
            row = await repo.get_by_import_id(session, import_id)
        if row is None:
            raise NotFoundError("mail not found")
        return _letter(row, import_id)

    async def attachment(self, import_id: uuid.UUID, index: int) -> tuple[bytes, str, str]:
        async with self._sessions() as session:
            row = await repo.get_by_import_id(session, import_id)
        items = list(row.attachments or []) if row is not None else []
        if row is None or index >= len(items) or items[index].get("inline"):
            raise NotFoundError("attachment not found")
        item = items[index]
        try:
            data = await self._storage.get(self._bucket, str(item["storage_key"]))
        except Exception as exc:  # хранилище недоступно: 502, EDS повторит
            logger.warning(
                "import_attachment_read_failed", import_id=str(import_id), error=type(exc).__name__
            )
            raise UpstreamUnavailableError("attachment storage unavailable") from exc
        return data, str(item["name"]), str(item["content_type"])


def _letter(row: InboundMail, import_id: uuid.UUID) -> dto.ServiceMailLetter:
    return dto.ServiceMailLetter(
        import_id=import_id,
        mail_id=row.id,
        message_id=row.message_id,
        from_email=row.from_email,
        from_name=row.from_name,
        to=list(row.to_addrs or []),
        cc=list(row.cc_addrs or []),
        subject=row.subject,
        sent_at=row.sent_at,
        received_at=row.received_at,
        text=row.text,
        attachments=[
            dto.ServiceMailAttachment(
                index=i,
                name=str(a["name"]),
                content_type=str(a["content_type"]),
                size=int(a["size"]),
            )
            for i, a in enumerate(row.attachments or [])
            if not a.get("inline")
        ],
    )

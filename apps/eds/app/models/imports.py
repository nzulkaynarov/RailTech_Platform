"""Реестр импортов (ADR-0034 §1–2, ИМП-1а): запись импорта, части и ссылки на созданное в других доменах.

EDS владеет только реестром: номер, исходный файл, состояние, ссылки. Строки разбора и каталог — у ERP.
`id` — постоянный `import_id` (ключ связей, событий и повтора); номер — то, что видит человек, его можно изменить.
Код номер не разбирает.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

STATES = ("parsing", "awaiting_review", "awaiting_decision", "done", "unreadable", "cancelled")
SOURCE_KINDS = ("platform", "cabinet", "mail")
AUTHOR_KINDS = ("employee", "cabinet")


def _one_of(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Import(Base):
    __tablename__ = "imports"
    __table_args__ = (
        CheckConstraint(_one_of("state", STATES), name="state"),
        CheckConstraint(_one_of("source_kind", SOURCE_KINDS), name="source_kind"),
        CheckConstraint(_one_of("author_kind", AUTHOR_KINDS), name="author_kind"),
        Index("ix_imports_created_at_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    number: Mapped[str] = mapped_column(String(64), unique=True)
    previous_number: Mapped[str | None] = mapped_column(String(64))
    number_kind: Mapped[str] = mapped_column(String(16), default="import", server_default="import")
    # Проекция справочника типов ERP: код и «подтверждён человеком / предложен»; названия берёт Платформа у ERP.
    type_code: Mapped[str | None] = mapped_column(String(64), index=True)
    type_confirmed: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    state: Mapped[str] = mapped_column(String(24), default="parsing", server_default="parsing", index=True)
    unread_reason: Mapped[str | None] = mapped_column(String(255))
    source_kind: Mapped[str] = mapped_column(String(16))
    source_ref: Mapped[str | None] = mapped_column(String(128))
    author_kind: Mapped[str] = mapped_column(String(16))
    author_ref: Mapped[int] = mapped_column(BigInteger, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ImportPart(Base):
    """Часть импорта (письмо и его вложения): `<номер импорта>/<position>`; файл — ссылка, не копия."""

    __tablename__ = "import_parts"
    __table_args__ = (UniqueConstraint("import_id", "position"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    import_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("imports.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    file_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("files.id", ondelete="RESTRICT"))
    file_version: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))


class ImportLink(Base):
    """Что создано по импорту: запись в чужом домене (идентификатор и тип) и число. Ключ — `import_id` и запись."""

    __tablename__ = "import_links"
    __table_args__ = (UniqueConstraint("import_id", "domain", "record_type", "record_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    import_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("imports.id", ondelete="CASCADE"), index=True)
    domain: Mapped[str] = mapped_column(String(16))
    record_type: Mapped[str] = mapped_column(String(64))
    record_id: Mapped[str] = mapped_column(String(64))
    count: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    # ИМП-1б-2: название записи для показа и «где открывается» (карточка каталога для цены, номер заявки для строки)
    label: Mapped[str | None] = mapped_column(String(200))
    parent_ref: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

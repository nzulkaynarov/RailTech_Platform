"""Сделки клиента (SPEC §5.2, ADR-0019): продукт, сумма, стадия, причина итога."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Numeric,
    String,
    Text,
    Uuid,
)
from sqlalchemy import text as sql
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Deal(TimestampMixin, Base):
    __tablename__ = "deals"
    __table_args__ = (
        CheckConstraint("stage IN ('open', 'won', 'lost')", name="stage"),
        CheckConstraint("amount IS NULL OR amount >= 0", name="amount"),
        Index("ix_deals_client_id", "client_id"),
        Index("ix_deals_lead_id", "lead_id"),
        Index("ix_deals_stage_closed_at", "stage", "closed_at"),
        # Одна заявка ERP — одно зеркало (FIX-33); NULL (локальные сделки) уникальность не нарушают.
        Index("uq_deals_erp_deal_id", "erp_deal_id", unique=True),
        Index("uq_deals_request_key", "request_key", unique=True),
        Index(
            "ix_deals_client_id_invoiced",
            "client_id",
            postgresql_where=sql("invoice_issued_at IS NOT NULL"),
        ),
        CheckConstraint(
            "request_urgency IS NULL OR request_urgency IN ('normal', 'urgent')",
            name="request_urgency",
        ),
        CheckConstraint(
            "request_contact_decision IS NULL "
            "OR request_contact_decision IN ('existing', 'new_person')",
            name="request_contact_decision",
        ),
        CheckConstraint(
            "erp_request_status IS NULL OR erp_request_status IN ('pending', 'done', 'failed')",
            name="erp_request_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"))
    lead_id: Mapped[int | None] = mapped_column(ForeignKey("leads.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(255))
    product_key: Mapped[str | None] = mapped_column(String(64))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    currency: Mapped[str] = mapped_column(CHAR(3), server_default=sql("'UZS'"))
    stage: Mapped[str] = mapped_column(String(8), server_default=sql("'open'"))
    expected_close_date: Mapped[date | None] = mapped_column(Date)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lost_reason: Mapped[str | None] = mapped_column(String(120))
    # Код значения справочника причин закрытия ERP (REF-08, DM-CLOSE-REASONS-1); текст выше —
    # русская подпись-снимок или причина, не совпавшая ни с одним значением (показывается как есть).
    lost_reason_code: Mapped[str | None] = mapped_column(String(50))
    owner_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    erp_deal_id: Mapped[int | None] = mapped_column(BigInteger)
    external_stage: Mapped[str | None] = mapped_column(String(64))
    # `occurred_at` последнего применённого события ERP: более старое событие стадию не откатывает.
    external_stage_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # «Создать заявку» (W16-D1-2, CRM-03): заявка CRM, которая уходит в ERP задачей после коммита
    # (`services/erp_requests.py`); номер ЗВ/ПР — из ERP (события обновляют `erp_number`).
    # Ключ идемпотентности формы «Создать заявку» (UNIQUE): повтор с тем же ключом — та же заявка.
    request_key: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    request_summary: Mapped[str | None] = mapped_column(Text)
    request_urgency: Mapped[str | None] = mapped_column(String(8))
    request_letter_file_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    # PARTNER-GUARD: приглашение в кабинет при передаче клиента этой заявкой (выключает сотрудник)
    request_invite: Mapped[bool] = mapped_column(Boolean, server_default=sql("true"))
    request_contact_id: Mapped[int | None] = mapped_column(
        ForeignKey("client_contacts.id", ondelete="SET NULL")
    )
    # Явное решение менеджера о контакте заявки (`existing` | `new_person`) — уходит в ERP.
    request_contact_decision: Mapped[str | None] = mapped_column(String(16))
    erp_request_status: Mapped[str | None] = mapped_column(String(16))
    erp_request_error: Mapped[str | None] = mapped_column(String(500))
    erp_number: Mapped[str | None] = mapped_column(String(32))
    # Когда ERP выставила по сделке первый счёт (`erp/invoice.issued`, B-D18-1): факт, а не стадия —
    # стадия зеркала уходит дальше, а зона переписки «Счета и оплаты» держится за счёт.
    invoice_issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

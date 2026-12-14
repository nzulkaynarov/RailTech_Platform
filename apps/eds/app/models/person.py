"""Проекция «человек» (PTY-16): снимок человека ERP по событию `erp.person.upserted`. Владелец записи — ERP.

EDS хранит только то, что нужно, чтобы показать человека без учётной записи в реестре полномочий подписи: ключ
`erp_person_id`, имя и связи с организациями (должность там). E-mail и телефон не хранятся, пока их не потребует
конкретная функция EDS (минимум персональных данных). Пишет только
обработчик шины; более старый снимок не применяется (`updated_at` — `person.updated_at` события).
"""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Person(Base):
    __tablename__ = "people"

    erp_person_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(String(255))
    # [{erp_company_id, position, archived}] — как в событии; пусто — человек без организации
    links: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))

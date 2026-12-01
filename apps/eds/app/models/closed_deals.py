"""Закрытые заявки (NOT-CLIENT-TAIL): проекция `erp.deal.lost` — заявка закрыта в ERP.

Владелец факта — ERP; EDS держит по заявке «закрыта и когда». Письму закрытой заявки резолюция не нужна:
очередь, колокольчик и повторная подача строятся из этой таблицы (`app/services/letters.py`, `settle_closed_request`),
а не из того, пришло ли событие раньше или позже письма.
"""

from datetime import datetime

from sqlalchemy import BigInteger, DateTime
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ClosedDeal(Base):
    __tablename__ = "closed_deals"

    erp_deal_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    lost_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

"""Projection of the own company's letterhead (MAIL-SIG-1): source of the mail signature, footer.

ERP owns name, contacts and footer text of the own company and publishes the whole snapshot as
`uz.railtech.erp.letterhead.updated.v1`; CRM keeps the last one.
The logo bytes are not stored: the header of a letter (section 8) loads the public company logo by
its fingerprint (`contacts.logo_version`); the signature itself carries no pictures (section 9).
`event_at` is the envelope time: an older snapshot never overwrites a newer one.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class CompanyLetterhead(TimestampMixin, Base):
    __tablename__ = "company_letterhead"

    erp_company_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    letterhead: Mapped[dict[str, Any]] = mapped_column(JSONB)
    event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

"""SQLAlchemy-модели (SPEC §5). Импорт модулей регистрирует таблицы в `Base.metadata`."""

from app.models import (  # noqa: F401
    auth,
    bus,
    clients,
    company_articles,
    deals,
    email,
    external_services,
    inbound_mail,
    integrations,
    kb,
    leads,
    letterhead,
    mail_types,
    notices,
    platform_roles,
    qualification,
    reply_templates,
    responsibility_zones,
    staff_tickets,
    system,
)
from app.models.base import Base

__all__ = ["Base"]

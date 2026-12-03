"""Организация лида из письма (MAIL-COMPANY): подсказка в «Компания», запись не создаётся.

Детектор — `domain/mail_company.py` (единственный). Здесь он сверяется только с тем, что CRM уже
знает локально: налоговый номер компании, адрес контакта компании, домен адресов её контактов.
Однозначное совпадение даёт название записи компании (поле «Компания» найдёт её по названию);
иначе остаётся то, что сказано в письме, как получено. Выбор записи — за человеком; `client_id`
не ставится, межсистемных вызовов нет.
"""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.mail_company import CompanyHint, detect
from app.models.clients import Client, ClientContact
from app.models.inbound_mail import InboundMail

__all__ = ["hint_for", "lead_company"]


async def _only_name(session: AsyncSession, *conditions: object) -> str | None:
    """Название единственной активной компании под условием; нет или несколько — `None`."""
    rows = (
        await session.execute(
            select(Client.id, Client.name)
            .distinct()
            .select_from(ClientContact)
            .join(Client, Client.id == ClientContact.client_id)
            .where(Client.is_active.is_(True), *conditions)  # type: ignore[arg-type]
            .limit(2)
        )
    ).all()
    return str(rows[0][1]) if len(rows) == 1 else None


async def _local_name(session: AsyncSession, hint: CompanyHint, email: str) -> str | None:
    if hint.tax_id:
        names = (
            await session.scalars(
                select(Client.name)
                .where(Client.is_active.is_(True), Client.inn == hint.tax_id)
                .limit(2)
            )
        ).all()
        if len(names) == 1:
            return str(names[0])
    address = email.strip().lower()
    if address and (name := await _only_name(session, func.lower(ClientContact.email) == address)):
        return name
    if hint.domain:
        like = func.lower(ClientContact.email).like(f"%@{hint.domain}")
        return await _only_name(session, like)
    return None


def hint_for(row: InboundMail) -> CompanyHint:
    return detect(
        from_name=row.from_name or "",
        from_email=row.from_email or "",
        subject=row.subject or "",
        text=row.text or "",
        tail=row.text_tail or "",
    )


async def lead_company(session: AsyncSession, row: InboundMail) -> str | None:
    """Значение для `lead.company_name` лида из письма; `None` — о компании нечего сказать."""
    hint = hint_for(row)
    local = await _local_name(session, hint, row.from_email or "")
    value = local or hint.raw
    return value[:255] if value else None

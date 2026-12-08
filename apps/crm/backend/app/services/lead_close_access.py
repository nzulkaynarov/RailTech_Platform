"""Кто может закрыть, отбросить и стереть лида (LEAD-CLOSE-PATH).

Закрыть («Отказ», «Заключено»), отбросить («Спам», «Тест», «Дубль») и стереть («Тест») лида может
его владелец, заместитель, держатель зоны «Первый контакт» или «Продажи» и администратор; у лида
без владельца — любой, у кого есть работа с лидами (право проверяет RBAC до вызова). Закрывает не
владелец — лид сначала переходит к закрывающему, а в историю пишется «закрыл <кто> (вёл <кто>)».
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.errors import ForbiddenError, Reason
from app.domain.stages import OwnerMode, Stage
from app.models.leads import Lead
from app.models.responsibility_zones import ResponsibilityZone
from app.repositories import lead_team
from app.schemas.leads import LeadMyAccess
from app.security.principal import Principal
from app.services import lead_parts, staff_deputy

# Коды зон из реестра (`responsibility_zones`): разбор лидов и продажи.
LEAD_ZONES: Final = ("first_contact", "sales")
_FINAL_STAGES: Final = (Stage.LOST, Stage.WON, Stage.CUSTOMER)
_TZ: Final = ZoneInfo("Asia/Tashkent")


@dataclass(frozen=True, slots=True)
class CloserAccess:
    allowed: bool
    # Владелец, за которого действует заместитель (пишется в журнал как «за владельца»).
    on_behalf: int | None = None
    # Владелец, чей лид закрывает другой человек: попадает в историю «закрыл … (вёл …)».
    led_by: int | None = None


def current_owner(lead: Lead) -> int | None:
    """Кто ведёт лида сейчас: назначенный сотрудник, в том числе при передаче менеджеру (paused).

    Лид без назначенного и закрытый лид «ничьи» — закрыть может любой с правом на лиды.
    """
    if lead.assigned_user_id is None:
        return None
    if lead.owner_mode == OwnerMode.BOT and lead.stage in _FINAL_STAGES:
        return None
    return lead.assigned_user_id


async def holds_lead_zone(session: AsyncSession, user_id: int) -> bool:
    """Ответственный или заместитель действующей зоны «Первый контакт» / «Продажи»."""
    today = datetime.now(_TZ).date()
    stmt = (
        select(ResponsibilityZone.id)
        .where(
            ResponsibilityZone.code.in_(LEAD_ZONES),
            ResponsibilityZone.is_active.is_(True),
            or_(
                ResponsibilityZone.responsible_user_id == user_id,
                ResponsibilityZone.deputy_user_id == user_id,
            ),
            or_(ResponsibilityZone.valid_from.is_(None), ResponsibilityZone.valid_from <= today),
            or_(ResponsibilityZone.valid_to.is_(None), ResponsibilityZone.valid_to >= today),
        )
        .limit(1)
    )
    return (await session.scalar(stmt)) is not None


async def holds_owner_zone(session: AsyncSession, lead: Lead, who: Principal) -> bool:
    """LID-4: the lead of a person from a zone `who` holds — `who` may hand it to a colleague."""
    owner = lead.assigned_user_id
    if owner is None or owner == who.user_id or lead.discarded_kind is not None:
        return False
    if lead.stage in (Stage.LOST, Stage.WON):
        return False
    return await lead_team.is_team_member(session, who.user_id, owner)


async def closer_access(session: AsyncSession, lead: Lead, who: Principal) -> CloserAccess:
    owner = current_owner(lead)
    if owner is None or owner == who.user_id:
        return CloserAccess(True)
    if who.is_admin:
        return CloserAccess(True, led_by=owner)
    if await staff_deputy.acts_for(session, who.user_id, owner):
        return CloserAccess(True, on_behalf=owner)
    if await holds_lead_zone(session, who.user_id):
        return CloserAccess(True, led_by=owner)
    return CloserAccess(False)


async def require_closer(session: AsyncSession, lead: Lead, who: Principal) -> CloserAccess:
    access = await closer_access(session, lead, who)
    if not access.allowed:
        raise ForbiddenError(
            "only the lead owner, a zone holder or an admin can do this",
            reason=Reason.NOT_LEAD_OWNER,
        )
    return access


async def note_other_closer(
    session: AsyncSession, lead: Lead, who: Principal, access: CloserAccess
) -> None:
    """«закрыл <кто> (вёл <кто>)» — заметка в истории лида, когда закрывает не владелец."""
    if access.led_by is None:
        return
    owner = await lead_parts.user_name(session, access.led_by)
    text = f"закрыл {who.full_name} (вёл {owner or access.led_by})"
    lead_parts.add_note(session, lead, who, text, visible_to_bot=False)


async def my_access(session: AsyncSession, lead: Lead, who: Principal) -> LeadMyAccess:
    """Права сотрудника на лида для карточки: закрыть и отбросить решает `closer_access`, «Взять» —
    лид без ведущего. Стадию (закрытый лид) окно проверяет само."""
    access = await closer_access(session, lead, who)
    led_by = access.led_by or access.on_behalf
    return LeadMyAccess(
        close=access.allowed,
        discard=access.allowed and lead.discarded_kind is None,
        take=current_owner(lead) is None and lead.assigned_user_id is None,
        reassign=await holds_owner_zone(session, lead, who),
        led_by_user_id=led_by,
        led_by_name=await lead_parts.user_name(session, led_by) if led_by is not None else None,
    )

"""RESP-3b: «без ответственного» CRM — список и передача одним шагом, только держателю права."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.errors import ForbiddenError, NotFoundError, ValidationFailedError
from app.models.clients import Client
from app.models.deals import Deal
from app.models.inbound_mail import InboundMail
from app.models.leads import Lead
from app.security.audit import Actor
from app.services import unowned
from app.services.users import UserPatch, UserService
from tests.integration.crm_helpers import make_user
from tests.integration.test_resp3b_handover import _seed
from tests.integration.test_team_by_section import staff

pytestmark = pytest.mark.integration


async def test_unowned_objects_are_listed_for_the_holder_only_and_handed_over_by_kind(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    director = await staff(sessions, "r3b-un-dir@railtech.uz", "Директор", ["DIRECTOR"])
    plain = await staff(sessions, "r3b-un-mgr@railtech.uz", "Менеджер", ["tpl:MANAGER"])
    colleague = await staff(sessions, "r3b-un-col@railtech.uz", "Коллега", ["tpl:MANAGER"])
    leaving, _ = await make_user(sessions, "r3b-un-leaving@railtech.uz", ["manager"])
    # человека отключили, а объекты закреплены за ним (роль снята, импорт, служебная запись)
    await UserService(sessions).update(Actor.system(), leaving.id, UserPatch(is_active=False))
    ids = await _seed(sessions, leaving.id)

    async with sessions() as session:
        with pytest.raises(ForbiddenError):
            await unowned.list_unowned(session, plain)
        found = await unowned.list_unowned(session, director)
    kinds = {(i.kind, i.id) for i in found.items}
    assert ("lead", ids["lead"][0]) in kinds
    assert ("client", ids["client"][0]) in kinds
    assert ("deal", ids["deal"][0]) in kinds
    assert all(i.former is not None and i.former.id == leaving.id for i in found.items)

    actor = Actor(director, "user")
    async with sessions() as session, session.begin():
        with pytest.raises(ForbiddenError):
            await unowned.hand_over_one(
                session, Actor(plain, "user"), "client", ids["client"][0], colleague
            )
    async with sessions() as session, session.begin():
        with pytest.raises(ValidationFailedError):
            await unowned.hand_over_one(session, actor, "client", ids["client"][0], leaving.id)
    mail_id = next((i.id for i in found.items if i.kind == "mail"), None)
    async with sessions() as session, session.begin():
        for kind in ("lead", "client", "deal"):
            await unowned.hand_over_one(session, actor, kind, ids[kind][0], colleague)  # type: ignore[arg-type]
        if mail_id is not None:
            await unowned.hand_over_one(session, actor, "mail", mail_id, colleague)

    async with sessions() as session:
        assert (await session.get(Lead, ids["lead"][0])).assigned_user_id == colleague  # type: ignore[union-attr]
        assert (await session.get(Client, ids["client"][0])).owner_user_id == colleague  # type: ignore[union-attr]
        assert (await session.get(Deal, ids["deal"][0])).owner_user_id == colleague  # type: ignore[union-attr]
        if mail_id is not None:
            assert (await session.get(InboundMail, mail_id)).assignee_id == colleague  # type: ignore[union-attr]
        after = await unowned.list_unowned(session, director)
    assert not [i for i in after.items if i.kind in ("lead", "client", "deal")]
    # у объекта с живым ответственным передавать нечего
    async with sessions() as session, session.begin():
        with pytest.raises(NotFoundError):
            await unowned.hand_over_one(session, actor, "client", ids["client"][0], colleague)


async def test_the_listing_proposes_the_deputy_of_the_former_owner(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import update

    from app.models.auth import User

    director = await staff(sessions, "r3b-un-dir2@railtech.uz", "Директор Два", ["DIRECTOR"])
    leaving, _ = await make_user(sessions, "r3b-un-lv2@railtech.uz", ["manager"])
    deputy, _ = await make_user(sessions, "r3b-un-dp2@railtech.uz", ["manager"])
    await UserService(sessions).update(Actor.system(), leaving.id, UserPatch(is_active=False))
    ids = await _seed(sessions, leaving.id)
    today = datetime.now(UTC).date()
    async with sessions() as session, session.begin():
        await session.execute(
            update(User)
            .where(User.id == leaving.id)
            .values(
                deputy_user_id=deputy.id,
                deputy_from=today - timedelta(days=1),
                deputy_to=today + timedelta(days=3),
            )
        )
    async with sessions() as session:
        found = await unowned.list_unowned(session, director)
    assert ids["lead"][0] in {i.id for i in found.items}
    assert found.proposed[str(leaving.id)].id == deputy.id

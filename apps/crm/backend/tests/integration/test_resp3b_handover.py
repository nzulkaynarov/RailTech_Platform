"""RESP-3b: отключение сотрудника передаёт ВСЕ его объекты CRM одним действием; принявший уходит в
событие шины и в ERP.

Письма «в работе», лиды, клиенты, открытые сделки — коллеге; без коллеги — предложение системы
(заместитель), иначе письма
возвращаются в «Новые», а объекты остаются свободными. Правило «заместитель действует при
отключённом ведущем» — в
`test_lead_deputy.py`.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.auth import User
from app.models.clients import Client
from app.models.deals import Deal
from app.models.inbound_mail import InboundMail
from app.models.leads import Lead
from app.security.audit import Actor
from app.services.users import UserPatch, UserService
from tests.integration.crm_helpers import make_user
from tests.integration.test_bus_publish import bus, clear_outbox, outbox  # noqa: F401

pytestmark = pytest.mark.integration


def _mail(n: int, status: str, assignee: int | None) -> InboundMail:
    return InboundMail(
        message_id=f"resp3b-{n}@client.test",
        mailbox="INBOX",
        uidvalidity=1,
        uid=n,
        from_email="a@rail.uz",
        subject=f"Письмо {n}",
        status=status,
        assignee_id=assignee,
    )


async def _seed(sessions: async_sessionmaker[AsyncSession], leaving: int) -> dict[str, list[int]]:
    async with sessions() as session, session.begin():
        lead = Lead(display_name="Лид", stage="in_progress", owner_mode="human")
        lead.assigned_user_id = leaving
        client = Client(name="ООО Альфа", owner_user_id=leaving)
        mails = [
            _mail(1, "in_work", leaving),
            _mail(2, "registering", leaving),
            _mail(3, "done", leaving),
        ]
        session.add_all([lead, client, *mails])
        await session.flush()
        deal = Deal(client_id=client.id, owner_user_id=leaving, stage="open", title="Сделка")
        session.add(deal)
        await session.flush()
        return {
            "lead": [lead.id],
            "client": [client.id],
            "deal": [deal.id],
            "mail": [m.id for m in mails],
        }


async def _owners(
    sessions: async_sessionmaker[AsyncSession], ids: dict[str, list[int]]
) -> dict[str, Any]:
    async with sessions() as session:
        mails = {m.id: m for m in await session.scalars(select(InboundMail))}
        return {
            "lead": (await session.get(Lead, ids["lead"][0])).assigned_user_id,  # type: ignore[union-attr]
            "client": (await session.get(Client, ids["client"][0])).owner_user_id,  # type: ignore[union-attr]
            "deal": (await session.get(Deal, ids["deal"][0])).owner_user_id,  # type: ignore[union-attr]
            "in_work": (mails[ids["mail"][0]].assignee_id, mails[ids["mail"][0]].status),
            "registering": (mails[ids["mail"][1]].assignee_id, mails[ids["mail"][1]].status),
            "done": (mails[ids["mail"][2]].assignee_id, mails[ids["mail"][2]].status),
        }


async def test_deactivation_hands_over_every_kind_of_object_to_the_chosen_colleague(
    sessions: async_sessionmaker[AsyncSession],
    bus: Any,  # noqa: F811
) -> None:
    admin, _ = await make_user(sessions, "r3b-admin@railtech.uz", ["admin"])
    leaving, _ = await make_user(sessions, "r3b-leaving@railtech.uz", ["manager"])
    colleague, _ = await make_user(sessions, "r3b-colleague@railtech.uz", ["manager"])
    ids = await _seed(sessions, leaving.id)
    await clear_outbox(sessions)

    await UserService(sessions).update(
        Actor(admin.id, "user"),
        leaving.id,
        UserPatch(is_active=False, transfer_to_user_id=colleague.id),
    )

    owners = await _owners(sessions, ids)
    assert owners["lead"] == owners["client"] == owners["deal"] == colleague.id
    assert owners["in_work"] == (colleague.id, "in_work")  # письмо — тому же статусу, у коллеги
    assert owners["registering"] == (colleague.id, "registering")
    assert owners["done"][0] == leaving.id  # разобранное остаётся в истории
    deactivated = [r for r in await outbox(sessions) if r["type"].endswith("user.deactivated.v1")]
    assert deactivated[0]["envelope"]["data"]["transfer_to_crm_user_id"] == colleague.id


async def test_without_a_colleague_the_system_proposes_the_deputy_and_otherwise_frees_the_mail(
    sessions: async_sessionmaker[AsyncSession],
    bus: Any,  # noqa: F811
) -> None:
    admin, _ = await make_user(sessions, "r3b-admin2@railtech.uz", ["admin"])
    leaving, _ = await make_user(sessions, "r3b-leaving2@railtech.uz", ["manager"])
    deputy, _ = await make_user(sessions, "r3b-deputy@railtech.uz", ["manager"])
    today = datetime.now(UTC).date()
    async with sessions() as session, session.begin():
        await session.execute(
            update(User)
            .where(User.id == leaving.id)
            .values(
                deputy_user_id=deputy.id,
                deputy_from=today - timedelta(days=1),
                deputy_to=today + timedelta(days=5),
            )
        )
    ids = await _seed(sessions, leaving.id)
    await UserService(sessions).update(
        Actor(admin.id, "user"), leaving.id, UserPatch(is_active=False)
    )
    owners = await _owners(sessions, ids)
    assert owners["lead"] == owners["client"] == owners["deal"] == deputy.id
    assert owners["in_work"] == (deputy.id, "in_work")

    # без заместителя: письмо «в работе» возвращается в «Новые», регистрируемое остаётся без
    # исполнителя
    leaving2, _ = await make_user(sessions, "r3b-leaving3@railtech.uz", ["manager"])
    async with sessions() as session, session.begin():
        session.add_all([_mail(11, "in_work", leaving2.id), _mail(12, "registering", leaving2.id)])
    await UserService(sessions).update(
        Actor(admin.id, "user"), leaving2.id, UserPatch(is_active=False)
    )
    async with sessions() as session:
        rows = {
            m.uid: (m.assignee_id, m.status)
            for m in await session.scalars(select(InboundMail).where(InboundMail.uid.in_((11, 12))))
        }
    assert rows == {11: (None, "new"), 12: (leaving2.id, "registering")}


async def test_a_receiver_without_the_leads_right_takes_the_mail_and_the_rest_waits_in_the_list(
    sessions: async_sessionmaker[AsyncSession],
    bus: Any,  # noqa: F811
) -> None:
    """Бухгалтер → бухгалтер: отключение не падает, не взятое принявшим видно в списке."""
    from app.services import unowned
    from tests.integration.test_team_by_section import staff

    director = await staff(sessions, "r3b-hd@railtech.uz", "Директор", ["DIRECTOR"])
    leaving = await staff(sessions, "r3b-acc1@railtech.uz", "Бухгалтер Один", ["tpl:ACCOUNTANT"])
    receiver = await staff(sessions, "r3b-acc2@railtech.uz", "Бухгалтер Два", ["tpl:ACCOUNTANT"])
    async with sessions() as session, session.begin():
        client = Client(name="ООО Склад", owner_user_id=leaving)
        session.add_all([client, _mail(31, "in_work", leaving)])
        await session.flush()
        session.add(Deal(client_id=client.id, owner_user_id=leaving, stage="open", title="Сделка"))
        client_id = client.id

    await UserService(sessions).update(
        Actor.system(), leaving, UserPatch(is_active=False, transfer_to_user_id=receiver)
    )

    async with sessions() as session:
        mail = (await session.scalars(select(InboundMail).where(InboundMail.uid == 31))).one()
        assert mail.assignee_id == receiver  # письма — любому действующему
        assert (await session.get(Client, client_id)).owner_user_id == leaving  # type: ignore[union-attr]
        listed = await unowned.list_unowned(session, director)
    kinds = {(i.kind, i.id) for i in listed.items}
    assert ("client", client_id) in kinds
    assert any(i.kind == "deal" for i in listed.items)


async def test_service_accounts_are_not_people_and_their_objects_are_listed(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    from app.services import unowned
    from tests.integration.test_team_by_section import staff

    director = await staff(sessions, "r3b-hd2@railtech.uz", "Директор Два", ["DIRECTOR"])
    robot, _ = await make_user(sessions, "r3b-robot@railtech.uz", ["manager"])
    human, _ = await make_user(sessions, "r3b-human@railtech.uz", ["manager"])
    async with sessions() as session, session.begin():
        await session.execute(update(User).where(User.id == robot.id).values(is_service=True))
        robot_client = Client(name="Клиент робота", owner_user_id=robot.id)
        human_client = Client(name="Клиент человека", owner_user_id=human.id)
        session.add_all([robot_client, human_client])
        await session.flush()
        robot_id, human_id = robot_client.id, human_client.id
    async with sessions() as session:
        listed = {(i.kind, i.id) for i in (await unowned.list_unowned(session, director)).items}
    assert ("client", robot_id) in listed  # служебная запись — не человек
    assert ("client", human_id) not in listed


class _RecordingErp:
    def __init__(self) -> None:
        self.revoked: list[tuple[int, int | None]] = []

    async def provision_user(self, payload: object) -> int:
        return 1

    async def revoke_sessions(self, crm_user_id: int, transfer_to: int | None = None) -> bool:
        self.revoked.append((crm_user_id, transfer_to))
        return True


async def test_the_receiver_survives_a_retry_of_the_erp_revoke(
    sessions: async_sessionmaker[AsyncSession],
    bus: Any,  # noqa: F811
) -> None:
    """Повтор отзыва без `transfer_to` (`erp_resync`, `AlreadyEnqueued`): принявшего даёт аудит."""
    from app.services.erp_access import ErpAccessService

    admin, _ = await make_user(sessions, "r3b-admin9@railtech.uz", ["admin"])
    leaving, _ = await make_user(sessions, "r3b-leaving9@railtech.uz", ["manager"])
    colleague, _ = await make_user(sessions, "r3b-colleague9@railtech.uz", ["manager"])
    await UserService(sessions).update(
        Actor(admin.id, "user"),
        leaving.id,
        UserPatch(is_active=False, transfer_to_user_id=colleague.id),
    )

    fake = _RecordingErp()
    await ErpAccessService(sessions, fake).revoke(leaving.id)

    assert fake.revoked == [(leaving.id, colleague.id)]


async def test_two_deactivations_in_a_row_do_not_replay_the_old_receiver_to_erp(
    sessions: async_sessionmaker[AsyncSession],
    bus: Any,  # noqa: F811
) -> None:
    from app.services.erp_access import ErpAccessService

    admin, _ = await make_user(sessions, "r3b-admin10@railtech.uz", ["admin"])
    leaving, _ = await make_user(sessions, "r3b-leaving10@railtech.uz", ["manager"])
    colleague, _ = await make_user(sessions, "r3b-colleague10@railtech.uz", ["manager"])
    service = UserService(sessions)
    actor = Actor(admin.id, "user")
    await service.update(
        actor, leaving.id, UserPatch(is_active=False, transfer_to_user_id=colleague.id)
    )
    await service.update(actor, leaving.id, UserPatch(is_active=True))
    await service.update(
        actor, leaving.id, UserPatch(is_active=False)
    )  # на этот раз — никого и без заместителя

    fake = _RecordingErp()
    await ErpAccessService(sessions, fake).revoke(leaving.id)

    assert fake.revoked == [(leaving.id, None)]


async def test_removing_the_sales_role_with_a_receiver_who_cannot_take_leads_is_refused(
    sessions: async_sessionmaker[AsyncSession],
    bus: Any,  # noqa: F811
) -> None:
    from app.domain.errors import ValidationFailedError
    from tests.integration.test_team_by_section import staff

    admin, _ = await make_user(sessions, "r3b-admin11@railtech.uz", ["admin"])
    holder = await staff(sessions, "r3b-holder11@railtech.uz", "Менеджер", ["tpl:MANAGER"])
    accountant = await staff(sessions, "r3b-acc11@railtech.uz", "Бухгалтер", ["tpl:ACCOUNTANT"])
    async with sessions() as session, session.begin():
        session.add(Client(name="ООО Клиент", owner_user_id=holder))
    with pytest.raises(ValidationFailedError) as caught:
        await UserService(sessions).update(
            Actor(admin.id, "user"),
            holder,
            UserPatch(
                platform_role_ids=await _role_ids(sessions, ["tpl:ACCOUNTANT"]),
                transfer_to_user_id=accountant,
            ),
        )
    assert caught.value.details["reason"] == "inactive_colleague"


async def _role_ids(sessions: async_sessionmaker[AsyncSession], codes: list[str]) -> list[int]:
    from app.repositories import platform_roles as prepo

    async with sessions() as session:
        return [r.id for r in await prepo.by_codes(session, codes)]


async def test_a_lead_held_by_the_bot_is_listed_when_the_receiver_cannot_take_leads(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    from app.services import unowned
    from tests.integration.test_team_by_section import staff

    director = await staff(sessions, "r3b-hd12@railtech.uz", "Директор", ["DIRECTOR"])
    leaving, _ = await make_user(sessions, "r3b-leaving12@railtech.uz", ["manager"])
    async with sessions() as session, session.begin():
        await session.execute(update(User).where(User.id == leaving.id).values(is_active=False))
        lead = Lead(display_name="Лид у бота", stage="in_progress", owner_mode="bot")
        lead.assigned_user_id = leaving.id
        session.add(lead)
        await session.flush()
        lead_id = lead.id
    async with sessions() as session:
        listed = {(i.kind, i.id) for i in (await unowned.list_unowned(session, director)).items}
    assert ("lead", lead_id) in listed


async def test_a_waiting_revoke_task_never_replays_the_old_receiver(
    sessions: async_sessionmaker[AsyncSession],
    bus: Any,  # noqa: F811
) -> None:
    """ERP недоступен: отключили с A, включили, отключили с B; вторая задача отброшена
    (`AlreadyEnqueued`), ждёт первая — с аргументом A. Принявшего даёт аудит последнего."""
    from app.services.erp_access import ErpAccessService

    admin, _ = await make_user(sessions, "r3b-admin13@railtech.uz", ["admin"])
    leaving, _ = await make_user(sessions, "r3b-leaving13@railtech.uz", ["manager"])
    first, _ = await make_user(sessions, "r3b-first13@railtech.uz", ["manager"])
    second, _ = await make_user(sessions, "r3b-second13@railtech.uz", ["manager"])
    service = UserService(sessions)
    actor = Actor(admin.id, "user")
    await service.update(
        actor, leaving.id, UserPatch(is_active=False, transfer_to_user_id=first.id)
    )
    await service.update(actor, leaving.id, UserPatch(is_active=True))
    await service.update(
        actor, leaving.id, UserPatch(is_active=False, transfer_to_user_id=second.id)
    )

    fake = _RecordingErp()
    await ErpAccessService(sessions, fake).revoke(
        leaving.id, first.id
    )  # задача со старым аргументом A

    assert fake.revoked == [(leaving.id, second.id)]


async def test_a_repeated_deactivation_writes_nothing_and_hands_nothing_over(
    sessions: async_sessionmaker[AsyncSession],
    bus: Any,  # noqa: F811
) -> None:
    from app.models.auth import AuditLog

    admin, _ = await make_user(sessions, "r3b-admin14@railtech.uz", ["admin"])
    leaving, _ = await make_user(sessions, "r3b-leaving14@railtech.uz", ["manager"])
    colleague, _ = await make_user(sessions, "r3b-colleague14@railtech.uz", ["manager"])
    service = UserService(sessions)
    actor = Actor(admin.id, "user")
    await service.update(
        actor, leaving.id, UserPatch(is_active=False, transfer_to_user_id=colleague.id)
    )

    async def rows() -> int:
        async with sessions() as session:
            found = await session.scalars(
                select(AuditLog).where(
                    AuditLog.action == "user.hand_over", AuditLog.entity_id == str(leaving.id)
                )
            )
            return len(list(found))

    before = await rows()
    await service.update(
        actor, leaving.id, UserPatch(is_active=False)
    )  # повторный PATCH уже отключённого

    assert await rows() == before  # «никого» не записано, передача не запускалась

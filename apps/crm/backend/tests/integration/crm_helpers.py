"""Помощники integration-тестов CRM: пользователи, вход, лид с эскалацией."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pyotp
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.close_reasons import CloseReason
from app.models.qualification import Escalation
from app.models.responsibility_zones import ResponsibilityZone
from app.repositories import leads as repo
from app.security.audit import Actor
from app.services.users import UserService

PASSWORD = "Str0ng-password-42"


def _lead_reason(code: str, ru: str, uz: str, en: str, order: int, **kw: Any) -> CloseReason:
    return CloseReason(
        code=code, name_ru=ru, name_uz=uz, name_en=en, sort_order=order, applies_to_lead=True, **kw
    )


# Справочник причин закрытия ERP (REF-08) так, как его отдаёт ERP после миграции sales 0035.
ERP_CLOSE_REASONS = [
    _lead_reason("PRICE", "Дорого", "Qimmat", "Too expensive", 110),
    _lead_reason(
        "COMPETITOR", "Выбрали конкурента", "Raqobatçini tanladi", "Chose a competitor", 120
    ),
    _lead_reason("NO_BUDGET", "Нет бюджета", "Byudjet yöq", "No budget", 130),
    _lead_reason("NOT_RELEVANT", "Не актуально", "Dolzarb emas", "Not relevant", 140),
    _lead_reason("NO_CONTACT", "Не вышли на связь", "Aloqaga çiqmadi", "Could not be reached", 150),
    _lead_reason("OTHER", "Другое — комментарий", "Boşqa — izoh", "Other — comment", 60),
    CloseReason(code="ERROR", name_ru="Оформлена по ошибке", name_uz="", name_en="", sort_order=10),
]


class FakeCloseReasons:
    """Справочник причин закрытия вместо чтения из ERP (`Container.close_reasons`)."""

    def __init__(self, reasons: list[CloseReason] | None = None) -> None:
        self.reasons = ERP_CLOSE_REASONS if reasons is None else reasons

    async def get(self) -> list[CloseReason]:
        return list(self.reasons)


class FakeSender:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []

    async def send_message(self, chat_id: int, text: str, **_: Any) -> Any:
        self.sent.append((chat_id, text))
        return type("Sent", (), {"message_id": len(self.sent)})()


@dataclass
class Account:
    id: int
    email: str


async def make_user(
    sessions: async_sessionmaker[AsyncSession], email: str, roles: list[str], *, ready: bool = True
) -> tuple[Account, str]:
    """Пользователь; `ready` — пароль уже сменён (иначе — временный пароль)."""
    service = UserService(sessions)
    view, temporary = await service.create(Actor.system(), email, email.split("@")[0], roles)
    if ready:
        await service.change_password(Actor.system(), view.id, temporary, PASSWORD)
        return Account(view.id, view.email), PASSWORD
    return Account(view.id, view.email), temporary


async def seat_zone(
    sessions: async_sessionmaker[AsyncSession],
    responsible: int | None = None,
    deputy: int | None = None,
    curator: int | None = None,
    *,
    code: str = "first_contact",
    **fields: Any,
) -> None:
    """The zone of the lead desk gets these people (LEAD-SIGNAL-1: who receives a lead signal)."""
    values = {
        "responsible_user_id": responsible,
        "deputy_user_id": deputy,
        "curator_user_id": curator,
        **fields,
    }
    async with sessions() as session, session.begin():
        zone = await session.scalar(
            select(ResponsibilityZone).where(ResponsibilityZone.code == code)
        )
        if zone is None:
            zone = ResponsibilityZone(code=code, name_ru=code, name_uz=code, name_en=code)
            session.add(zone)
        for name, value in values.items():
            setattr(zone, name, value)


def login(client: TestClient, email: str, password: str) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    if response.status_code == 202 and response.json().get("enrollment_required"):
        # A holder of money/access sections (DV-4b) enrolls the second factor at the first sign-in.
        challenge = response.json()["challenge"]
        setup = client.post(
            "/api/v1/auth/login/enroll/setup", json={"challenge": challenge, "issuer": "RT"}
        )
        assert setup.status_code == 200, setup.text
        code = pyotp.TOTP(setup.json()["secret"]).now()
        response = client.post(
            "/api/v1/auth/login/enroll", json={"challenge": challenge, "code": code}
        )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def escalated_lead(sessions: async_sessionmaker[AsyncSession], tg_user_id: int = 5001) -> int:
    async with sessions() as session, session.begin():
        lead, _, conversation = await repo.create_lead_with_identity(
            session,
            tg_user_id=tg_user_id,
            username="aziz",
            first_name="Азиз",
            chat_id=tg_user_id,
            language="ru",
            identity=None,
        )
        lead.consent_given_at = datetime.now(UTC)
        lead.display_name = "Азиз"
        lead.stage, lead.owner_mode = "handoff", "paused"
        await repo.add_message(
            session, conversation_id=conversation.id, role="lead", text="Сколько стоит?"
        )
        session.add(
            Escalation(lead_id=lead.id, reason_codes=["price_or_contract_asked"], priority="hot")
        )
        return lead.id


async def make_override_holder(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], email: str
) -> tuple[Account, str]:
    """RESP-1: a person with the capability «распоряжаться чужими лидами» (the Director set);
    the running app reloads its rules, as it does after an admin changes the person's roles."""
    from app.repositories import platform_roles as prepo
    from app.services.user_views import UserPatch
    from app.services.users import UserService

    account, password = await make_user(sessions, email, ["viewer"])
    async with sessions() as session:
        ids = [r.id for r in await prepo.by_codes(session, ["DIRECTOR"])]
    await UserService(sessions).update(Actor.system(), account.id, UserPatch(platform_role_ids=ids))
    rbac = getattr(client.app.state, "rbac", None)  # type: ignore[attr-defined]
    if rbac is not None:
        await rbac.safe_reload()
    return account, password

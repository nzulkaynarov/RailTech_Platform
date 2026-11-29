"""Разовая сверка колокольчика (КОЛОКОЛ-1): задания, которые уже не ждут сотрудника, но их строки «Требуют действия»
остались с прежних времён (строки без ключа уведомления — снимаются по объекту и виду).

Для каждого объекта, чьё задание закрыто (шаг решён или пропущен, круг снят, письмо получило резолюцию, проект письма
не на подписи), публикуется `document.notice_resolved`; CRM помечает строки прочитанными. Идемпотентно: повтор ничего не
меняет. Шаг, который ещё ждёт сотрудника, не трогается: если его вид есть у текущего шага того же круга (две визы
подряд), строки этого вида остаются.
"""

import uuid
from dataclasses import dataclass

from rt_bus.sqlalchemy import AsyncBus
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ApprovalRoute, ApprovalStep, Document, Letter
from app.schemas.approvals import ApprovalTemplate
from app.schemas.documents import DocumentStatus
from app.schemas.letters import LetterStatus
from app.services import document_notices
from app.services.task_notices import kind_of

_SIGN_KINDS = ("letter_sign_requested", "letter_signer_missing")


@dataclass(frozen=True, slots=True)
class Closed:
    object_kind: str
    object_id: uuid.UUID
    kinds: tuple[str, ...]


async def collect(session: AsyncSession) -> list[Closed]:
    """Объекты с закрытыми заданиями: маршруты (КП, подпись, записки), письма на резолюции, исходящие на подписи."""
    found: list[Closed] = []
    steps_by_route: dict[uuid.UUID, list[ApprovalStep]] = {}
    for step in await session.scalars(select(ApprovalStep).order_by(ApprovalStep.approval_id, ApprovalStep.index)):
        steps_by_route.setdefault(step.approval_id, []).append(step)
    routes = list(await session.scalars(select(ApprovalRoute)))
    # Записка: строка колокольчика ссылается на документ, а не на круг, поэтому «ждёт» считается по всем кругам
    # документа (возвращённая и поданная снова записка: шаг круга 1 закрыт, круг 2 ещё ждёт тот же вид задания).
    waiting_by_document: dict[uuid.UUID, set[str]] = {}
    for route in routes:
        if route.document_id is not None and route.template not in (
            ApprovalTemplate.QUOTE.value,
            ApprovalTemplate.SIGNING.value,
        ):
            waiting_by_document.setdefault(route.document_id, set()).update(
                kind_of(route, s) for s in steps_by_route.get(route.id, []) if s.status == "current"
            )
    memo_closed: dict[uuid.UUID, set[str]] = {}
    for route in routes:
        steps = steps_by_route.get(route.id, [])
        waiting = {kind_of(route, s) for s in steps if s.status == "current"}
        kinds = {kind_of(route, s) for s in steps if s.status != "pending"} - waiting
        if route.template in (ApprovalTemplate.QUOTE.value, ApprovalTemplate.SIGNING.value):
            if kinds:
                found.append(Closed("approval", route.id, tuple(sorted(kinds))))
        elif route.document_id is not None:
            memo_closed.setdefault(route.document_id, set()).update(kinds)
    for document_id, kinds in memo_closed.items():
        kinds -= waiting_by_document.get(document_id, set())
        if kinds:
            found.append(Closed("document", document_id, tuple(sorted(kinds))))
    for letter in await session.scalars(select(Letter).where(Letter.status != LetterStatus.AWAITING_RESOLUTION.value)):
        found.append(Closed("letter", letter.id, ("resolve_letter",)))
    for document in await session.scalars(select(Document).where(Document.kind == "letter_out")):
        on_signing = document.status == DocumentStatus.DRAFT.value and document.registration_requested_at is not None
        if not on_signing:
            found.append(Closed("document", document.id, _SIGN_KINDS))
    return found


async def run(session: AsyncSession, bus: AsyncBus, *, apply: bool) -> int:
    """Сколько объектов сверено; без `apply` — только счёт."""
    closed = await collect(session)
    if apply:
        for item in closed:
            await document_notices.resolve(
                session,
                bus,
                reason="done",
                actor_id=None,
                object_kind=item.object_kind,
                object_id=item.object_id,
                kinds=item.kinds,
            )
    return len(closed)

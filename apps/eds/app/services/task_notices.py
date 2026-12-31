"""Сигнал о задаче «Главной» (ГЛ-2): задача пришла к сотруднику — одно уведомление, не заглядывая в очередь.

Строка очереди BFF и сигнал выводятся из одного факта: текущий шаг маршрута (или письмо без резолюции) сейчас ждёт
этого человека. EDS публикует `document.notice_requested`, CRM кладёт строку в колокольчик и пишет в Telegram
(решения — по настройке сотрудника). Один раз на приход: ключ — шаг маршрута или письмо, повтор доставки и повторный
вызов не создают второго уведомления.

* КП (`approve_quote`) — держателям права решения; служебка, заявление, отчёт — шаг «Директор» (`approve_memo`) или
  «Бухгалтер» (`pay_memo`); коммерческий документ — виза (`visa_commercial`) и «Подписать» (`sign_commercial`);
* автору возвращённый документ — `rework_document` (только колокольчик, решение за автором);
* входящее письмо без резолюции — адресату (`resolve_letter`), при регистрации и при каждой повторной подаче
  возвращённого письма (ключ с номером подачи).
Получатели шага — как у `access.step_open_to`: автор не получает шаг по своему документу, если шаг назван на него
или есть другой держатель права; тот, кто запустил шаг или решил предыдущий, получает шаг, который его (задача
видна в «Задачах» — значит, и в колокольчике).
"""

from rt_bus.sqlalchemy import AsyncBus
from sqlalchemy import any_, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ApprovalRoute, ApprovalStep, Document, Employee, Letter
from app.schemas.approvals import ApprovalTemplate
from app.services import access, document_notices
from app.services.access import VISA_PERMISSIONS
from app.services.people import load_directory
from app.services.visa_names import step_name

PAYMENT_PERMISSION = "payments.confirm"


async def _holders(session: AsyncSession, permission: str) -> list[int]:
    found = await session.execute(
        select(Employee.crm_user_id)
        .where(
            Employee.is_active.is_(True),
            Employee.is_service.is_(False),
            literal(permission) == any_(Employee.permissions_eds),
        )
        .order_by(Employee.crm_user_id)
    )
    return [int(i) for i in found.scalars()]


async def _step_recipients(session: AsyncSession, step: ApprovalStep, document: Document | None) -> list[int]:
    """Кому шаг «мой»: тот же состав, что у `access.step_open_to` (строка «Задач»), чтобы колокольчик и очередь не
    расходились. Автор документа не получает шаг по своему документу: шаг на него названо — никогда, «любой с правом»
    — если есть другой держатель. Тот, кто сам запустил шаг или решил предыдущий, получает его, если шаг его."""
    author = document.author_crm_user_id if document is not None else None
    if step.assignee_crm_user_id is not None:
        return [step.assignee_crm_user_id] if step.assignee_crm_user_id != author else []
    permission = step.assignee_permission or ""
    people = await _holders(session, permission)
    if permission in VISA_PERMISSIONS:  # отсутствующего с заместителем заменяет заместитель: сигнал — ему одному
        holds = access.holds_step(permission)
        deputies = await access.deputies_of(session, holds)
        people = sorted({u for u in people if u not in deputies} | {d.crm_user_id for d in deputies.values()})
    if author in people and len(people) > 1:
        people.remove(author)
    return people


def kind_of(route: ApprovalRoute, step: ApprovalStep) -> str:
    if route.template == ApprovalTemplate.QUOTE.value:
        return "approve_quote"
    if route.template == ApprovalTemplate.SIGNING.value:
        return "visa_commercial" if step.assignee_permission in VISA_PERMISSIONS else "sign_commercial"
    return "pay_memo" if step.assignee_permission == PAYMENT_PERMISSION else "approve_memo"


async def step_arrived(
    session: AsyncSession,
    bus: AsyncBus,
    route: ApprovalRoute,
    document: Document | None,
    step: ApprovalStep,
    *,
    actor_id: int | None,
) -> None:
    """Шаг маршрута стал текущим: сигнал тем, кто его решает. Вызывается при открытии круга и при переходе к шагу."""
    kind = kind_of(route, step)
    recipients = await _step_recipients(session, step, document)
    key = f"approval:{route.id}:s{step.index}:{kind}"
    if route.template == ApprovalTemplate.QUOTE.value:
        number = route.quote_number or str(route.id)
        title = f"КП на одобрение: {number} v{route.quote_version}"[:200]
        subtitle = route.deal_number
    elif route.template == ApprovalTemplate.SIGNING.value:
        snap = route.signing_snapshot or {}
        number = str(snap.get("number") or route.id)
        title = (f"Подпишите: {route.title}" if kind == "sign_commercial" else f"Нужна виза: {route.title}")[:200]
        subtitle = step_name(step) if kind == "visa_commercial" else None
        from app.services import commercial_signing  # взаимная зависимость: маршрут подписи открывает задачи здесь

        if (bar := await commercial_signing.signature_bar(session, route, step)) is not None:  # SIGN-DEPUTY-3
            names = ", ".join(p.full_name for p in bar.visas_for)
            title = f"Откройте: {route.title}"[:200]
            subtitle = f"Вы ставили визу за {names}: подписать не можете"[:200]
    else:
        if document is None:
            return
        name = document_notices.name_of(document)
        verb = "Примите к оплате" if kind == "pay_memo" else "Согласуйте"
        directory = await load_directory(session, [document.author_crm_user_id])
        await document_notices.publish_notice(
            session,
            bus,
            kind=kind,
            key=key,
            recipients=recipients,
            title=f"{verb}: {name}",
            subtitle=f"{document.subject} · {directory.name(document.author_crm_user_id)}",
            actor_id=actor_id,
            document=document,
        )
        return
    await document_notices.publish_notice(
        session,
        bus,
        kind=kind,
        key=key,
        recipients=recipients,
        title=title,
        subtitle=subtitle,
        actor_id=actor_id,
        approval={"eds_approval_id": str(route.id), "template": route.template, "number": number[:64]},
    )


def _step_key(route: ApprovalRoute, index: int) -> str:
    return f"approval:{route.id}:s{index}"


async def step_resolved(
    session: AsyncSession,
    bus: AsyncBus,
    route: ApprovalRoute,
    steps: list[ApprovalStep],
    current: ApprovalStep,
    *,
    closed: bool,
    actor_id: int | None,
) -> None:
    """Шаг решён (КОЛОКОЛ-1): у всех, кому он пришёл, строка «Требуют действия» снимается. Круг закрыт решением —
    снимаются и строки ещё не наступивших шагов (их не было бы), но не «Доработайте» автору."""
    indexes = [s.index for s in steps] if closed else [current.index]
    await document_notices.resolve(
        session, bus, reason="done", actor_id=actor_id, notice_keys=[_step_key(route, i) for i in indexes]
    )


async def route_closed(
    session: AsyncSession, bus: AsyncBus | None, route: ApprovalRoute, *, actor_id: int | None = None
) -> None:
    """Круг снят без решения — версия заменена, документ уже подписан, заявка закрыта (КОЛОКОЛ-1): задание отменено."""
    if bus is None:
        return
    indexes = (await session.scalars(select(ApprovalStep.index).where(ApprovalStep.approval_id == route.id))).all()
    await document_notices.resolve(
        session, bus, reason="cancelled", actor_id=actor_id, notice_keys=[_step_key(route, i) for i in indexes]
    )


async def returned_to_author(
    session: AsyncSession,
    bus: AsyncBus,
    route: ApprovalRoute,
    document: Document,
    *,
    comment: str | None,
    actor_id: int,
) -> None:
    """Документ вернули на доработку: автору (колокольчик; строка «Доработать» остаётся в «Задачах»)."""
    directory = await load_directory(session, [actor_id])
    who = directory.name(actor_id)
    await document_notices.publish_notice(
        session,
        bus,
        kind="rework_document",
        key=f"approval:{route.id}:rework_document",
        recipients=[document.author_crm_user_id] if document.author_crm_user_id != actor_id else [],
        title=f"Доработайте: {document_notices.name_of(document)}",
        subtitle=f"Вернул {who}: {comment}" if comment else f"Вернул {who}",
        actor_id=actor_id,
        document=document,
    )


async def letter_decided(session: AsyncSession, bus: AsyncBus, letter: Letter, *, actor_id: int | None) -> None:
    """Письмо получило резолюцию, возвращено или отклонено (КОЛОКОЛ-1): «Наложите резолюцию» у адресата снимается."""
    await document_notices.resolve(
        session,
        bus,
        reason="done",
        actor_id=actor_id,
        notice_keys=[f"letter:{letter.id}:resolve_letter", f"letter:{letter.id}:returned"],
    )


async def letter_awaits_resolution(
    session: AsyncSession,
    bus: AsyncBus,
    letter: Letter,
    *,
    addressee: int | None,
    actor_id: int | None,
    round_no: int = 0,
) -> None:
    """Входящее письмо ждёт резолюции: адресату (директору), если он не сам подаёт. Подача возвращённого письма —
    новый приход строки в очередь, поэтому ключ несёт номер подачи (`round_no`; 0 — регистрация)."""
    sender = letter.sender_name or "отправитель не указан"
    await document_notices.publish_notice(
        session,
        bus,
        kind="resolve_letter",
        key=f"letter:{letter.id}:resolve_letter" + (f":r{round_no}" if round_no else ""),
        recipients=[addressee] if addressee != actor_id else [],
        title=f"Наложите резолюцию: {letter.number}",
        subtitle=f"{sender} · {letter.subject}",
        actor_id=actor_id,
        letter=letter,
    )

"""Подпись письма по переписке (SIG-3): просмотр и переключение набора под «Отправить».

Правило и сборка подписи — только здесь (`services/mail_signature`): экран показывает то, что вернул
сервер. Выбор запоминается по адресу получателя, поэтому действует и на письмо с документом, которое
CRM подписывает при приёме от ERP. Набор — одна из двух подписей компании, поэтому выбирать вправе
любой вошедший сотрудник, который пишет письмо.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from pydantic import StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ContainerDep, require_all
from app.api.dialog_access import dialog
from app.container import Container
from app.domain.signature_sets import LetterFacts
from app.repositories import mail_signature_choices as choices
from app.schemas.mail_signature import (
    SignatureChoiceIn,
    SignaturePreview,
    SignatureRevealIn,
)
from app.security import audit
from app.security.principal import Principal
from app.services.mail_signature import Preview, lead_preview, preview
from app.services.staff_contacts import record_reveal

router = APIRouter(prefix="/api/v1", tags=["mail-signature"])

Staff = Annotated[Principal, Depends(require_all())]
DialogReplier = Annotated[Principal, Depends(dialog("reply"))]


def _out(found: Preview) -> SignaturePreview:
    return SignaturePreview.model_validate(found, from_attributes=True)


@router.get("/leads/{lead_id}/signature", response_model=SignaturePreview)
async def get_lead_signature(
    lead_id: int, who: DialogReplier, container: ContainerDep
) -> SignaturePreview:
    """Подпись ответа лиду письмом: набор по правилу или запомненный и строки обоих наборов."""
    async with container.session_factory() as session:
        found = await lead_preview(session, container.settings_service, lead_id, who.user_id)
    return _out(found)


async def _document(
    session: AsyncSession,
    container: Container,
    viewer: int,
    to: list[str],
    language: str,
    executor_id: int | None,
    *,
    reveal: bool,
) -> Preview:
    """A letter with a document: the executor signs (none: the company), as on acceptance."""
    return await preview(
        session,
        container.settings_service,
        executor_id,
        LetterFacts(is_document=True),
        language,
        to,
        active_only=True,
        viewer_id=viewer,
        reveal=reveal,
    )


@router.get("/mail-signature", response_model=SignaturePreview)
async def get_document_signature(
    who: Staff,
    container: ContainerDep,
    to: Annotated[
        list[Annotated[str, StringConstraints(max_length=254)]], Query(min_length=1, max_length=20)
    ],
    language: Annotated[str, Query(pattern="^(ru|uz|en)$")] = "ru",
    executor_id: Annotated[int | None, Query(ge=1)] = None,
) -> SignaturePreview:
    """Подпись письма с документом (окно «Отправка»): набор каждому адресу. Строки с телефоном и
    почтой другого сотрудника не отдаются — их открывает `POST /mail-signature/reveal`."""
    async with container.session_factory() as session:
        found = await _document(
            session, container, who.user_id, to, language, executor_id, reveal=False
        )
    return _out(found)


@router.post("/mail-signature/reveal", response_model=SignaturePreview)
async def reveal_document_signature(
    body: SignatureRevealIn, who: Staff, container: ContainerDep
) -> SignaturePreview:
    """Выбор открыт: обе подписи целиком. Чужие телефон и почта — только с записью журнала
    `contact.reveal` в той же транзакции (решение 10.11)."""
    async with container.session_factory() as session, session.begin():
        found = await _document(
            session,
            container,
            who.user_id,
            body.to,
            body.language,
            body.executor_id,
            reveal=True,
        )
        if found.disclosed is not None and body.executor_id is not None:
            await record_reveal(session, who.actor, body.executor_id, found.disclosed)
    return _out(found)


@router.put("/mail-signature", status_code=204)
async def choose_signature(
    body: SignatureChoiceIn, who: Staff, container: ContainerDep
) -> Response:
    """Запомнить набор для переписки с этими адресами."""
    entity = body.about.kind
    async with container.session_factory() as session, session.begin():
        count = await choices.remember(session, body.to, body.signature_set, who.user_id)
        await audit.record(
            session,
            who.actor,
            "mail_signature.choose",
            entity,
            body.about.id,
            after={"signature_set": body.signature_set, "addresses": count},  # no addresses: PII
        )
    return Response(status_code=204)

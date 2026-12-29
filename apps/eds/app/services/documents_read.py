"""Чтение документов: карточка с решениями и журналом, страница списка с видимостью «автор или участник»."""

import uuid
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app import clock
from app.config import get_settings
from app.errors import not_found
from app.models import ApprovalRoute, ApprovalStep, Document, DocumentPayment, DocumentRender, Employee, StoredFile
from app.schemas.approvals import Decision
from app.schemas.common import LetterRecipient, Money
from app.schemas.documents import Document as DocumentOut
from app.schemas.documents import (
    DocumentDecision,
    DocumentKind,
    DocumentListItem,
    DocumentMailing,
    DocumentPage,
    DocumentSigning,
    DocumentStatus,
    OutgoingLetter,
    RegistrationRequest,
)
from app.schemas.documents import DocumentPayment as PaymentOut
from app.schemas.pagination import decode_cursor
from app.schemas.registry import RegistryStage
from app.services import (
    access,
    content_mark,
    delivery,
    documents,
    files,
    journal,
    letter_mail,
    paging,
    registry,
    renders,
    reply,
    signing_state,
    status_rank,
)
from app.services.people import Directory, load_directory

_DECISION = {"approved": Decision.APPROVE, "returned": Decision.RETURN, "rejected": Decision.REJECT}


def money_of(document: Document) -> Money | None:
    if document.amount is None or document.currency is None:
        return None
    return Money(amount=f"{document.amount:.2f}", currency=document.currency)


async def get_visible(session: AsyncSession, employee: Employee, document_id: uuid.UUID) -> Document:
    """Документ, если сотрудник автор, участник маршрута или у него `registry.read`; иначе 404."""
    stmt = select(Document).where(Document.id == document_id, access.document_visible(employee))
    document = (await session.execute(stmt)).scalar_one_or_none()
    if document is None:
        raise not_found("Документ не найден.")
    return document


async def _decisions(session: AsyncSession, document_id: uuid.UUID, directory: Directory) -> list[DocumentDecision]:
    rows = await session.execute(
        select(ApprovalRoute.round, ApprovalStep)
        .join(ApprovalStep, ApprovalStep.approval_id == ApprovalRoute.id)
        .where(ApprovalRoute.document_id == document_id, ApprovalStep.decided_at.is_not(None))
        .order_by(ApprovalStep.decided_at)
    )
    return [
        DocumentDecision(
            round=round_no,
            step=step.index,
            decision=_DECISION[step.status],
            comment=step.comment,
            by=directory.person(step.decided_by or 0),
            at=step.decided_at,
        )
        for round_no, step in rows.all()
    ]


async def payment_of(session: AsyncSession, document: Document) -> PaymentOut | None:
    """Факт оплаты служебной записки, если бухгалтер её оплатил."""
    paid = await session.get(DocumentPayment, document.id)
    if paid is None:
        return None
    directory = await load_directory(session, [paid.paid_by_crm_user_id])
    return PaymentOut(
        paid_on=paid.paid_on,
        amount=Money(amount=f"{paid.amount:.2f}", currency=paid.currency),
        receipt_file_id=paid.receipt_file_id,
        note=paid.note,
        paid_by=directory.person(paid.paid_by_crm_user_id),
        recorded_at=paid.created_at,
    )


async def letter_of(
    session: AsyncSession, document: Document, mark: str | None, preview: str | None
) -> OutgoingLetter | None:
    """Письмо на бланке (P4): тело и реквизиты, последний PDF, журнал отправки, передача на регистрацию."""
    if document.kind != DocumentKind.LETTER_OUT.value:
        return None
    mailings = await letter_mail.for_document(session, document.id)
    directory = await load_directory(session, [document.registration_requested_by, *(m.requested_by for m in mailings)])
    render = await session.get(DocumentRender, document.pdf_hash) if document.pdf_hash else None
    requested = (
        RegistrationRequest(
            by=directory.person(document.registration_requested_by), at=document.registration_requested_at
        )
        if document.registration_requested_by is not None and document.registration_requested_at is not None
        else None
    )
    return OutgoingLetter(
        body=document.body,
        recipient_attention=document.recipient_attention,
        recipient_email=document.recipient_email,
        signatory_name=document.signatory_name,
        signatory_position=document.signatory_position,
        signer_crm_user_id=document.chosen_signer_crm_user_id,
        pdf=renders.present(render, mark if render.hash == preview else None)
        if render and not renders.is_unmarked_draft(render)
        else None,
        mailings=[
            DocumentMailing(
                id=m.id,
                to=list(m.recipients),
                status=m.status,
                reason=m.reason,
                requested_by=directory.person_or_none(m.requested_by),
                requested_at=m.requested_at,
                finished_at=m.finished_at,
            )
            for m in mailings
        ],
        registration_requested=requested,
        undelivered=delivery.is_undelivered(document, [m.status for m in mailings]),
        mail_waived_at=document.mail_waived_at,
    )


async def _signing(session: AsyncSession, document: Document, viewer: Employee | None) -> DocumentSigning | None:
    """«Подписать можно?» для открытого черновика письма — тем же `documents.sign_check`, что и само подписание."""
    editable = (DocumentStatus.DRAFT.value, DocumentStatus.RETURNED.value)
    if viewer is None or document.kind != DocumentKind.LETTER_OUT.value or document.status not in editable:
        return None
    check = await documents.sign_check(session, viewer, document, clock.company_date(clock.now()))
    return DocumentSigning(
        can_sign=check.allowed,
        reason=check.reason,
        signer=None if check.signer is None else check.signer.signer,
        signer_position=None if check.signer is None else check.signer.position,
        block=check.block,
    )


async def present(session: AsyncSession, document: Document, viewer: Employee | None = None) -> DocumentOut:
    route_id = (
        await session.execute(
            select(ApprovalRoute.id)
            .where(ApprovalRoute.document_id == document.id)
            .order_by(ApprovalRoute.round.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    routes = (
        await session.execute(
            select(ApprovalStep.decided_by).join(ApprovalRoute).where(ApprovalRoute.document_id == document.id)
        )
    ).scalars()
    directory = await load_directory(
        session,
        [
            document.author_crm_user_id,
            document.addressee_crm_user_id,
            document.signed_by_crm_user_id,
            document.acting_for_crm_user_id,
            *routes,
            *(document.extra_approvers or []),
            *(document.watchers or []),
        ],
    )
    # ACCESS-0, случай A: решения, согласующие и маршрут — тем, кто видит маршрут (автор, участник, администратор).
    route_open = viewer is None or bool(
        (await session.execute(select(access.route_of_document_visible(viewer, document)))).scalar_one()
    )
    decisions = await _decisions(session, document.id, directory) if route_open else []
    entries = await journal.entries(session, "document", document.id, hide_route=not route_open)
    recipient = (
        LetterRecipient(
            name=document.recipient_name,
            inn=document.recipient_inn,
            company_id=document.recipient_company_id,
            contact_id=document.recipient_contact_id,
        )
        if document.kind == DocumentKind.LETTER_OUT.value
        else None
    )
    verification_url = (
        f"https://{get_settings().cabinet_domain}/v/{document.verification_code}"
        if document.verification_code
        else None
    )
    attachments = await files.refs_for(session, document_id=document.id)
    preview = await content_mark.preview_hash(session, document)
    mark = content_mark.digest(document, attachments, preview)
    return DocumentOut(
        content_mark=mark,
        content_changed_at=await content_mark.changed_at(session, document),
        id=document.id,
        kind=DocumentKind(document.kind),
        number=document.number,
        previous_number=document.previous_number,
        status=DocumentStatus(document.status),
        version=document.version,
        subject=document.subject,
        text=document.text,
        author=directory.person(document.author_crm_user_id),
        addressee=directory.person_or_none(document.addressee_crm_user_id),
        approvers=[directory.person(uid) for uid in document.extra_approvers or []] if route_open else [],
        watchers=[directory.person(uid) for uid in document.watchers or []],
        amount=money_of(document),
        due_date=document.due_date,
        invoice_later=bool(document.invoice_later),
        files=attachments,
        source_message_id=document.source_message_id,
        erp_deal_id=document.erp_deal_id,
        deal_number=document.deal_number,
        recipient=recipient,
        in_reply_to=document.in_reply_to,
        reply_to=await reply.reply_to_ref(session, document.in_reply_to),
        letter=await letter_of(session, document, mark if preview else None, preview),
        approval_id=route_id if route_open else None,
        payment=await payment_of(session, document),
        decisions=decisions,
        journal=entries,
        created_at=document.created_at,
        updated_at=document.updated_at,
        archived_at=document.archived_at,
        signed_at=document.signed_at,
        signed_by=directory.person_or_none(document.signed_by_crm_user_id),
        signing_authority_id=document.signing_authority_id,
        signatory_basis=document.signatory_basis,
        signatory_basis_text=document.signatory_basis_text,
        acting_for=directory.person_or_none(document.acting_for_crm_user_id),
        verification_code=document.verification_code,
        verification_url=verification_url,
        dispatch_method=document.dispatch_method,
        signing=await _signing(session, document, viewer),
        awaiting_signature=signing_state.is_awaiting_signature(document),
    )


async def list_page(
    session: AsyncSession,
    employee: Employee,
    *,
    kinds: list[DocumentKind] | None,
    statuses: list[DocumentStatus] | None,
    mine: bool,
    cursor: str | None,
    limit: int,
    stage: RegistryStage | None = None,
    sort: str | None = None,
) -> DocumentPage:
    stmt = select(Document).where(access.document_visible(employee))
    if kinds:
        stmt = stmt.where(Document.kind.in_([k.value for k in kinds]))
    if statuses:
        stmt = stmt.where(Document.status.in_([s.value for s in statuses]))
    if mine:
        stmt = stmt.where(Document.author_crm_user_id == employee.crm_user_id)
    if stage is not None:
        # Тот же словарь конечных статусов, что у реестра (eds.yaml 0.15.0): у всех видов документа он один.
        # Недоставленное письмо — не конец пути (СЦ-1): остаётся в «Исходящих».
        done = and_(Document.status.in_(registry.DONE_STATUSES["memo"]), ~delivery.undelivered())
        stmt = stmt.where(done if stage == RegistryStage.DONE else ~done)
    ordering = paging.parse_sort(sort)
    if ordering is None:
        stmt = paging.apply(stmt, Document.created_at, Document.id, decode_cursor(cursor), limit)
        rows = list((await session.execute(stmt)).scalars().all())
        page, next_cursor = paging.cut(rows, limit, lambda r: r.created_at, lambda r: r.id)
    else:

        def columns(src: Any) -> Any:
            return {
                "number": src.number,
                "subject": src.subject,
                "status": status_rank.rank_expr(src.status, signing_state.awaiting_signature(src)),
                "amount": src.amount,
                "created": src.created_at,
            }[ordering[0]]

        mirror = aliased(Document)
        stmt = paging.apply_sorted(
            stmt,
            columns(Document),
            Document.id,
            ordering,
            cursor,
            limit,
            lambda k: select(columns(mirror)).where(mirror.id == k).scalar_subquery(),
        )
        rows = list((await session.execute(stmt)).scalars().all())
        page, next_cursor = paging.cut_sorted(rows, limit, ordering, lambda r: r.id)
    directory = await load_directory(session, (r.author_crm_user_id for r in page))
    ids = [r.id for r in page]
    count_rows = await session.execute(
        select(StoredFile.document_id, func.count())
        .where(StoredFile.document_id.in_(ids))
        .group_by(StoredFile.document_id)
    )
    counts = dict(count_rows.all())
    paid_rows = await session.execute(
        select(DocumentPayment.document_id, DocumentPayment.paid_on).where(DocumentPayment.document_id.in_(ids))
    )
    paid_on = dict(paid_rows.all())
    stuck = set(
        (await session.execute(select(Document.id).where(Document.id.in_(ids), delivery.undelivered()))).scalars()
    )
    items = [
        DocumentListItem(
            id=r.id,
            kind=DocumentKind(r.kind),
            number=r.number,
            status=DocumentStatus(r.status),
            subject=r.subject,
            author=directory.person(r.author_crm_user_id),
            amount=money_of(r),
            due_date=r.due_date,
            files_count=counts.get(r.id, 0),
            paid_on=paid_on.get(r.id),
            created_at=r.created_at,
            undelivered=r.id in stuck,
            awaiting_signature=signing_state.is_awaiting_signature(r),
        )
        for r in page
    ]
    return DocumentPage(items=items, next_cursor=next_cursor)

"""EDS · Входящие письма и резолюция директора (контракт: tag `letters`, 0.16.0; D1-3).

BFF не решает: статусы письма, права `letters.*`, срок расчёта и «кого можно назначить» проверяет
EDS (и бизнес-правила шины ERP). Здесь — доступ к разделу каталога `eds.inbox` (чтение — список и
карточка, полный — резолюция, возврат, отказ), вызовы EDS с токеном доступа EDS (обмен токена
сотрудника CRM `aud=eds`, `app.auth`), данные заявки из ERP по ссылке письма с частичным ответом
`sources`, адресация письма и по id, и по номеру `ВХ-104/26`, перевод ошибок EDS в формат `Error`.

Кандидаты в исполнители — по **разделам каталога**, а не по кодам ролей (CONVENTIONS.md §2 п. 6):
зона «товары» — `erp.calc.goods`, «услуги» — `erp.calc.services`, «условия оплаты» —
`eds.payments`. Выбор делает CRM (`GET /team?section=&level=full`, D1-8, B-007): он владеет людьми и
матрицами ролей; BFF матрицы не сводит. Право на операцию — чтение сотрудников (`admin` не ниже
чтения): без него выбор пуст и `directory = forbidden`. Зону исполнителя проверяет и EDS при
резолюции (`assignee_zone_mismatch`).
"""

import asyncio
import re
import uuid
from collections.abc import AsyncIterator
from typing import Annotated, Any, Literal

import anyio
import httpx
import structlog
from fastapi import APIRouter, Depends, Header, Path, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ValidationError
from starlette.types import Send

from app.api.inbound_mail import mail_card, mail_registration
from app.clients.crm_proxy import CrmProxy, crm_error
from app.clients.eds import EdsLetters, eds_error
from app.clients.erp_company import counterparty_snapshot
from app.deps import Authed, require, require_any, require_any_section
from app.doc_numbers import DOC_NUMBER_RE as NUMBER_RE
from app.erp_request_files import stream_request_file
from app.errors import PlatformError, backend_unavailable
from app.feeds.feed import Feed
from app.rbac import strip_restricted
from app.rbac_generated import RESOURCE_MODULE
from app.row_logos import attach_client_logos
from app.schemas_eds_letters import (
    BODY_TEXT_MAX,
    UUID_RE,
    ZONES,
    CoExecutorIn,
    EdsStaffList,
    EdsStaffMember,
    HandoverIn,
    InstructionCompleteIn,
    InstructionExtensionDecisionIn,
    InstructionExtensionIn,
    InstructionReturnIn,
    LetterCard,
    LetterCloseIn,
    LetterDuplicate,
    LetterDuplicateCheckIn,
    LetterDuplicateList,
    LetterKindList,
    LetterMarkDuplicateIn,
    LetterPage,
    LetterRegisterIn,
    LetterRejectIn,
    LetterResubmitIn,
    LetterReturnIn,
    LetterStatus,
    LetterZone,
    OfficeResolutionIn,
    ResolutionAssignees,
    ResolutionCandidate,
    ResolutionDraftIn,
    ResolutionIn,
    ResolutionZone,
    letter_path,
    parse_letter,
    to_card,
    to_page,
)

log = structlog.get_logger()

router = APIRouter(prefix="/eds", tags=["letters"])

# P8: регистрация (`eds.inbox.register`) отдельно от резолюции (`eds.inbox: full`); читать письма
# может и тот, у кого только регистрация (как пункт меню `inbox` каталога).
Reader = Annotated[
    Authed, Depends(require_any(("eds.inbox", "read"), ("eds.inbox.register", "full")))
]
Registrar = Annotated[Authed, Depends(require("eds.inbox.register", "full"))]
Resolver = Annotated[Authed, Depends(require("eds.inbox", "full"))]
# P8b: проект резолюции и выбор сотрудников — делопроизводителю и директору.
Drafter = Annotated[
    Authed, Depends(require_any(("eds.inbox.register", "full"), ("eds.inbox", "full")))
]
# P8b (SPEC-v3 §3.2a «Права»): карточку письма, его файлы и действия по поручению получает и
# исполнитель без `eds.inbox` — решает EDS (участник поручения, «ознакомить», автор резолюции).
Participant = Annotated[Authed, Depends(require_any_section)]
LetterId = Annotated[uuid.UUID, Path()]
InstructionId = Annotated[uuid.UUID, Path()]

# «Маржа не ниже, %» — группа `cost_margin` (platform-rbac.yaml `restricted_fields`): без неё BFF
# вырезает поле из ответа EDS до разбора.
MARGIN_RULES = {"cost_margin": ("min_margin_pct",)}

# Зона резолюции -> раздел каталога, который делает сотрудника исполнителем зоны (уровень «полный»):
# снабженец — склад и цены поставщиков, гл. инженер — услуги, бухгалтер — условия оплаты.
ZONE_SECTION: dict[LetterZone, str] = {
    "goods": "erp.calc.goods",
    "services": "erp.calc.services",
    "payment_terms": "eds.payments",
}
for _section in ZONE_SECTION.values():
    if _section not in RESOURCE_MODULE:  # раздел убрали из каталога — заметить при запуске
        raise KeyError(f"нет раздела каталога: {_section}")


def _letters(authed: Authed) -> EdsLetters:
    return EdsLetters(authed.call)


async def _card(authed: Authed, raw: Any) -> LetterCard:
    """Карточка из письма EDS + заявка ERP по ссылке письма (ERP не ответил — без заявки)."""
    letter = parse_letter(strip_restricted(raw, authed.fields, MARGIN_RULES))
    feed = Feed(authed)
    deal: dict[str, Any] | None = None
    deal_id = letter.links.erp_deal_id
    if deal_id is not None and feed.usable("erp"):
        try:
            payload = await feed.get("erp", f"/api/v1/crm/deals/{deal_id}/")
        except PlatformError as exc:
            if exc.status_code != 403:  # 401 — конец сессии, остальное — не наш разбор
                raise
            payload = None
        deal = payload if isinstance(payload, dict) else None
    return to_card(
        letter, deal=deal, sources=feed.sources, show_margin="cost_margin" in authed.fields
    )


def _not_found() -> PlatformError:
    return PlatformError(
        "NOT_FOUND",
        "Письмо не найдено.",
        status_code=404,
        source="eds",
        details={"backend_status": 404},
    )


@router.get(
    "/letters",
    response_model=LetterPage,
    response_model_exclude_unset=True,
    operation_id="listLetters",
)
async def list_letters(
    authed: Reader,
    status: Annotated[list[LetterStatus] | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    on_control: Annotated[bool | None, Query()] = None,
    overdue: Annotated[bool | None, Query()] = None,
    kind: Annotated[str | None, Query(pattern=r"^[a-z][a-z_]{0,31}$")] = None,
    cursor: Annotated[str | None, Query(max_length=500)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> LetterPage:
    params: dict[str, Any] = {"limit": limit}
    if status:
        params["status"] = list(dict.fromkeys(status))
    if q and q.strip():
        params["q"] = q.strip()
    # P8b: фильтры журнала «На контроле» и «Просрочено»
    if on_control is not None:
        params["on_control"] = "true" if on_control else "false"
    if overdue is not None:
        params["overdue"] = "true" if overdue else "false"
    if kind:  # EDS-REG: вид документа из справочника
        params["kind"] = kind
    if cursor:
        params["cursor"] = cursor
    page = to_page(await _letters(authed).page(params))
    await attach_client_logos(authed, page.items)
    return page


@router.post(
    "/letters",
    response_model=LetterCard,
    response_model_exclude_unset=True,
    status_code=201,
    operation_id="registerLetter",
)
async def register_letter(
    body: LetterRegisterIn,
    authed: Registrar,
    idempotency_key: Annotated[
        str | None, Header(alias="Idempotency-Key", min_length=8, max_length=128)
    ] = None,
) -> LetterCard:
    """«Зарегистрировать входящее» (P8, SPEC-v3 §3.2a): ВХ, «Ждёт резолюции», строка директору.

    Из очереди «Входящая почта» (W18A-P2, `source_mail_id`): сначала CRM помечает письмо
    «Регистрируется» и берёт его для этого сотрудника — письмо уже разобрано или в работе у другого,
    409 до EDS, второго ВХ нет (W18A-P2-3); отказ EDS возвращает письмо «в работе». «Разобрано: ВХ»
    ставит событие `letter.registered`."""
    # СУЩ-2.6: отправитель — компания ERP и человек; название и ИНН — снимок карточки (до CRM и EDS)
    sender = await counterparty_snapshot(
        authed.call, body.sender_company_id, body.sender_contact_id, field="sender"
    )
    mail_id = body.source_mail_id
    if mail_id is not None:
        await mail_registration(authed, mail_id, "start")
    try:
        payload = body.for_eds()
        payload["sender"] = {
            "name": sender["name"],
            "inn": sender["inn"],
            "contact": sender["contact_name"],
            "contact_id": sender["contact_id"],
        }
        payload["links"] = {**payload.get("links", {}), "erp_company_id": sender["company_id"]}
        if mail_id is not None:
            text = await _mail_text(authed, mail_id)
            if text:
                payload["source"]["text"] = text
        raw = await _letters(authed).register(payload, idempotency_key)
    except BaseException:
        if mail_id is not None:
            await mail_registration(authed, mail_id, "cancel", quiet=True)
        raise
    return await _card(authed, raw)


async def _mail_text(authed: Authed, mail_id: int) -> str | None:
    """Текст письма для карточки ВХ: исполнитель поручения видит само письмо без раздела «Почта»
    (решение владельца 2026-11-11). CRM не ответил — ВХ регистрируется без текста, как раньше."""
    try:
        card = await mail_card(authed, mail_id)
    except PlatformError as exc:
        if exc.body.code == "SESSION_EXPIRED":
            raise
        return None
    return card.text[:BODY_TEXT_MAX] or None


@router.get("/letter-kinds", response_model=LetterKindList, operation_id="listLetterKinds")
async def list_letter_kinds(authed: Reader) -> LetterKindList:
    raw = await _letters(authed).kinds()
    try:
        return LetterKindList.model_validate(raw)
    except ValidationError as exc:
        raise backend_unavailable("eds", "bad_kinds") from exc


@router.get(
    "/letter-duplicates",
    response_model=LetterDuplicateList,
    response_model_exclude_none=True,
    operation_id="findLetterDuplicates",
)
async def find_letter_duplicates(
    authed: Reader,
    ref_number: Annotated[str, Query(min_length=1, max_length=64)],
    sender_name: Annotated[str | None, Query(max_length=255)] = None,
    crm_client_id: Annotated[int | None, Query(ge=1)] = None,
) -> LetterDuplicateList:
    params: dict[str, Any] = {"ref_number": ref_number.strip() or ref_number}
    if sender_name and sender_name.strip():
        params["sender_name"] = sender_name.strip()
    if crm_client_id is not None:
        params["crm_client_id"] = crm_client_id
    return _duplicates(await _letters(authed).duplicates(params))


@router.post(
    "/letters/duplicates-check",
    response_model=LetterDuplicateList,
    response_model_exclude_none=True,
    operation_id="checkLetterDuplicates",
)
async def check_letter_duplicates(
    body: LetterDuplicateCheckIn, authed: Reader
) -> LetterDuplicateList:
    """EDS-DUP: фоновая проверка формы — то же письмо (`exact`) и похожие, до пяти."""
    raw = await _letters(authed).check_duplicates(body.for_eds())
    return _duplicates(raw)


def _duplicates(raw: Any) -> LetterDuplicateList:
    items = raw.get("items") if isinstance(raw, dict) else None
    found: list[LetterDuplicate] = []
    for item in items if isinstance(items, list) else []:
        try:
            found.append(
                LetterDuplicate.model_validate(
                    {**item, "path": letter_path(str(item.get("number", "")))}
                )
            )
        except (ValidationError, AttributeError) as exc:
            raise backend_unavailable("eds", "bad_duplicates") from exc
    return LetterDuplicateList(items=found)


@router.get(
    "/letters/{id}/similar",
    response_model=LetterDuplicateList,
    response_model_exclude_none=True,
    operation_id="listSimilarLetters",
)
async def list_similar_letters(id: LetterId, authed: Reader) -> LetterDuplicateList:
    """ПОХ-1: блок «Похоже на» карточки входящего; правила — EDS (`letter_dedup`)."""
    return _duplicates(await _letters(authed).similar(str(id)))


@router.post(
    "/letters/{id}/duplicate",
    response_model=LetterCard,
    response_model_exclude_unset=True,
    operation_id="markLetterDuplicate",
)
async def mark_letter_duplicate(
    id: LetterId, body: LetterMarkDuplicateIn, authed: Registrar
) -> LetterCard:
    """«Это дубль ВХ-…» (EDS-DUP): решает EDS — статус, отмена поручений, журнал."""
    return await _card(authed, await _letters(authed).mark_duplicate(str(id), body.for_eds()))


@router.get(
    "/letters/{id}/request-files/{file_id}",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/octet-stream": {}}}},
    operation_id="downloadLetterRequestFile",
)
async def download_letter_request_file(
    id: LetterId, file_id: Annotated[int, Path(ge=1, le=2**31 - 1)], authed: Participant
) -> StreamingResponse:
    """Файл заявки клиента (СЦ-10): письмо видно сотруднику (решает EDS), файл — ERP по сделке
    письма.

    Объявлен раньше `/letters/{ref:path}`, иначе путь заберёт он."""
    letter = parse_letter(await _letters(authed).get(str(id)))
    deal_id = letter.links.erp_deal_id
    if deal_id is None:
        raise _not_found()
    return await stream_request_file(authed, deal_id, file_id)


@router.get(
    "/letters/{ref:path}",
    response_model=LetterCard,
    response_model_exclude_unset=True,
    operation_id="getLetter",
)
async def get_letter(ref: str, authed: Participant) -> LetterCard:
    eds = _letters(authed)
    if UUID_RE.match(ref):
        letter_id: str | None = ref.lower()
    elif NUMBER_RE.match(ref):
        letter_id = await eds.id_by_number(ref)
    else:
        letter_id = None
    if letter_id is None:
        raise _not_found()
    return await _card(authed, await eds.get(letter_id))


@router.post(
    "/letters/{id}/resolution",
    response_model=LetterCard,
    response_model_exclude_unset=True,
    operation_id="resolveLetter",
)
async def resolve_letter(id: LetterId, body: ResolutionIn, authed: Resolver) -> LetterCard:
    if body.min_margin_pct is not None and "cost_margin" not in authed.fields:
        # Порог маржи — внутренняя экономика: без группы `cost_margin` его не читают и не задают.
        raise PlatformError(
            "VALIDATION_FAILED",
            "Порог маржи задаёт роль с доступом к марже.",
            status_code=422,
            details={"fields": ["min_margin_pct"], "reason": "margin_forbidden"},
        )
    return await _card(authed, await _letters(authed).resolve(str(id), body.for_eds()))


@router.post(
    "/letters/{id}/return",
    response_model=LetterCard,
    response_model_exclude_unset=True,
    operation_id="returnLetter",
)
async def return_letter(id: LetterId, body: LetterReturnIn, authed: Resolver) -> LetterCard:
    return await _card(authed, await _letters(authed).send_back(str(id), body.comment))


@router.post(
    "/letters/{id}/submit",
    response_model=LetterCard,
    response_model_exclude_unset=True,
    operation_id="resubmitLetter",
)
async def resubmit_letter(
    id: LetterId, authed: Registrar, body: LetterResubmitIn | None = None
) -> LetterCard:
    edits = (body or LetterResubmitIn()).for_eds()
    return await _card(authed, await _letters(authed).resubmit(str(id), edits))


@router.post(
    "/letters/{id}/reject",
    response_model=LetterCard,
    response_model_exclude_unset=True,
    operation_id="rejectLetter",
)
async def reject_letter(id: LetterId, body: LetterRejectIn, authed: Resolver) -> LetterCard:
    return await _card(authed, await _letters(authed).reject(str(id), body.reason))


# --- P8b: резолюция делопроизводства, поручения, ознакомление ------------------------------------


@router.put(
    "/letters/{id}/resolution-draft",
    response_model=LetterCard,
    response_model_exclude_unset=True,
    operation_id="saveResolutionDraft",
)
async def save_resolution_draft(
    id: LetterId, body: ResolutionDraftIn, authed: Drafter
) -> LetterCard:
    return await _card(authed, await _letters(authed).save_draft(str(id), body.for_eds()))


@router.post(
    "/letters/{id}/office-resolution",
    response_model=LetterCard,
    response_model_exclude_unset=True,
    operation_id="resolveOfficeLetter",
)
async def resolve_office_letter(
    id: LetterId, body: OfficeResolutionIn, authed: Resolver
) -> LetterCard:
    return await _card(authed, await _letters(authed).resolve_office(str(id), body.for_eds()))


@router.post(
    "/letters/{id}/acquaint",
    response_model=LetterCard,
    response_model_exclude_unset=True,
    operation_id="acknowledgeLetter",
)
async def acknowledge_letter(id: LetterId, authed: Participant) -> LetterCard:
    return await _card(authed, await _letters(authed).acknowledge(str(id)))


@router.post(
    "/instructions/{id}/complete",
    response_model=LetterCard,
    response_model_exclude_unset=True,
    operation_id="completeInstruction",
)
async def complete_instruction(
    id: InstructionId, body: InstructionCompleteIn, authed: Participant
) -> LetterCard:
    payload = body.for_eds()
    if body.handed_to is not None:
        payload["handed_to"] = await _handed_to(authed, body.handed_to)
    return await _card(authed, await _letters(authed).complete(str(id), payload))


def _handover_missing() -> PlatformError:
    return PlatformError(
        "VALIDATION_FAILED",
        "Объект, в который передано письмо, не найден.",
        status_code=422,
        details={"fields": {"handed_to": "not_found"}},
    )


async def _handed_to(authed: Authed, handover: HandoverIn) -> dict[str, str]:
    """«Передать в работу» (план 1.9). Заявку клиента BFF проверяет в CRM от имени сотрудника:
    сделка есть и видна ему; номер для людей — номер заявки ERP, пока его нет — номер сделки.
    Служебную записку проверяет EDS: своя, внутренняя, с номером."""
    if handover.kind == "memo":
        return {"kind": "memo", "ref": handover.id, "number": "-"}
    if not handover.id.isdigit() or int(handover.id) < 1:
        raise _handover_missing()
    if handover.kind == "partner_application":
        return await _partner_application(authed, int(handover.id))
    upstream = await CrmProxy(authed.call).raw("GET", f"/api/v1/deals/{int(handover.id)}")
    if upstream.status_code in (403, 404, 422):
        raise _handover_missing()
    if upstream.status_code != 200:
        raise crm_error(upstream)
    try:
        deal = _CrmDeal.model_validate(upstream.json())
    except ValueError as exc:
        raise backend_unavailable("crm", "bad_response") from exc
    number = (deal.erp_number or "").strip()[:32] or str(deal.id)
    return {"kind": "client_request", "ref": str(deal.id), "number": number}


async def _partner_application(authed: Authed, application_id: int) -> dict[str, str]:
    """Заявку партнёра BFF проверяет в ERP от имени сотрудника; номер — название компании."""
    path = f"/api/v1/catalog/partner-applications/{application_id}/"
    upstream = await authed.call("erp", "GET", path)
    if upstream.status_code in (403, 404):
        raise _handover_missing()
    if upstream.status_code != 200:
        raise backend_unavailable("erp", f"http_{upstream.status_code}")
    try:
        found = _ErpApplication.model_validate(upstream.json())
    except ValueError as exc:
        raise backend_unavailable("erp", "bad_response") from exc
    number = found.company_name.strip()[:32] or str(found.id)
    return {"kind": "partner_application", "ref": str(found.id), "number": number}


class _ErpApplication(BaseModel):
    id: int
    company_name: str = ""


class _CrmDeal(BaseModel):
    id: int
    erp_number: str | None = None


@router.post(
    "/letters/{id}/close",
    response_model=LetterCard,
    response_model_exclude_unset=True,
    operation_id="closeLetterWithoutReply",
)
async def close_letter(id: LetterId, body: LetterCloseIn, authed: Participant) -> LetterCard:
    """«Закрыть без ответа» (решение владельца 2026-11-11): ответственного проверяет EDS."""
    return await _card(authed, await _letters(authed).close(str(id), body.for_eds()))


@router.post(
    "/letters/{id}/co-executors",
    response_model=LetterCard,
    response_model_exclude_unset=True,
    operation_id="addCoExecutor",
)
async def add_co_executor(id: LetterId, body: CoExecutorIn, authed: Participant) -> LetterCard:
    """План 1.9: ответственный привлекает соисполнителя; ответственного и срок проверяет EDS."""
    return await _card(authed, await _letters(authed).add_co_executor(str(id), body.for_eds()))


@router.post(
    "/letters/{id}/reopen",
    response_model=LetterCard,
    response_model_exclude_unset=True,
    operation_id="reopenLetter",
)
async def reopen_letter(id: LetterId, authed: Resolver) -> LetterCard:
    """«Вернуть в работу» закрытое без ответа письмо: автора резолюции проверяет EDS."""
    return await _card(authed, await _letters(authed).reopen(str(id)))


@router.post(
    "/instructions/{id}/return",
    response_model=LetterCard,
    response_model_exclude_unset=True,
    operation_id="returnInstructionToAuthor",
)
async def return_instruction(
    id: InstructionId, body: InstructionReturnIn, authed: Participant
) -> LetterCard:
    """«Вернуть автору резолюции»: письмо снова ждёт резолюции."""
    raw = await _letters(authed).return_to_author(str(id), body.for_eds())
    return await _card(authed, raw)


@router.post(
    "/instructions/{id}/extension",
    response_model=LetterCard,
    response_model_exclude_unset=True,
    operation_id="requestInstructionExtension",
)
async def request_instruction_extension(
    id: InstructionId, body: InstructionExtensionIn, authed: Participant
) -> LetterCard:
    raw = await _letters(authed).request_extension(str(id), body.for_eds())
    return await _card(authed, raw)


@router.post(
    "/instructions/{id}/extension/decision",
    response_model=LetterCard,
    response_model_exclude_unset=True,
    operation_id="decideInstructionExtension",
)
async def decide_instruction_extension(
    id: InstructionId, body: InstructionExtensionDecisionIn, authed: Participant
) -> LetterCard:
    raw = await _letters(authed).decide_extension(str(id), body.for_eds())
    return await _card(authed, raw)


# EDS-REG: администратору — люди общих шаблонов резолюций; держателю `eds.signing.manage` — владелец
# полномочия подписи (SIGN-2).
StaffReader = Annotated[
    Authed,
    Depends(
        require_any(
            ("eds.inbox.register", "full"),
            ("eds.inbox", "full"),
            ("admin", "full"),
            ("eds.signing.manage", "full"),
            # Пункт 1.6: автор документа выбирает согласующих и получателей копии
            ("eds.memo.create", "full"),
        )
    ),
]


@router.get("/staff", response_model=EdsStaffList, operation_id="listEdsStaff")
async def list_eds_staff(authed: StaffReader) -> EdsStaffList:
    """Активные сотрудники EDS: адресат, исполнитель, «ознакомить» (P8b)."""
    return _staff_list(await _letters(authed).employees())


def _staff_list(raw: Any) -> EdsStaffList:
    items = raw.get("items") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        raise backend_unavailable("eds", "bad_employees")
    found: list[EdsStaffMember] = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("crm_user_id"), int):
            continue
        name = item.get("full_name")
        position = item.get("position")
        found.append(
            EdsStaffMember(
                id=str(item["crm_user_id"]),
                name=name if isinstance(name, str) and name else f"№{item['crm_user_id']}",
                position=position if isinstance(position, str) and position else None,
            )
        )
    found.sort(key=lambda m: (m.name.casefold(), m.id))
    return EdsStaffList(items=found)


@router.get("/signers", response_model=EdsStaffList, operation_id="listEdsSigners")
async def list_eds_signers(authed: StaffReader) -> EdsStaffList:
    """Кого выбрать подписантом письма (ЕД-6): держатели действующего полномочия на письма."""
    raw = await _letters(authed).signers()
    return _staff_list(raw)


# --- кандидаты в исполнители ---------------------------------------------------------------------


async def _zone_team(
    authed: Authed, zone: LetterZone
) -> list[dict[str, Any]] | Literal["forbidden", "unavailable"]:
    """Сотрудники зоны из CRM (`GET /team?section=&level=full`): список или причина отказа."""
    try:
        response = await authed.call(
            "crm", "GET", "/api/v1/team", params={"section": ZONE_SECTION[zone], "level": "full"}
        )
    except PlatformError as exc:
        if exc.status_code == 503:
            return "unavailable"
        raise
    if response.status_code == 403:
        return "forbidden"
    if response.status_code != 200:
        log.warning("resolution_team_failed", zone=zone, status=response.status_code)
        return "unavailable"
    try:
        body = response.json()
    except ValueError:
        return "unavailable"
    return (
        [row for row in body if isinstance(row, dict)] if isinstance(body, list) else "unavailable"
    )


def _candidates(team: list[dict[str, Any]], author_id: str) -> list[ResolutionCandidate]:
    found: list[ResolutionCandidate] = []
    for member in team:
        if not isinstance(member.get("id"), int) or str(member["id"]) == author_id:
            continue  # автор резолюции не исполнитель собственного задания (по id, не по роли)
        name = str(member.get("full_name") or "")
        position = member.get("position")
        initials = member.get("initials")  # считает CRM (`GET /team`), BFF своих не выдумывает
        found.append(
            ResolutionCandidate(
                id=str(member["id"]),
                name=name,
                initials=initials if isinstance(initials, str) else "",
                position=position if isinstance(position, str) and position else None,
            )
        )
    found.sort(key=lambda c: (c.name.casefold(), c.id))
    return found


@router.get(
    "/resolution/assignees",
    response_model=ResolutionAssignees,
    operation_id="listResolutionAssignees",
)
async def list_resolution_assignees(authed: Resolver) -> ResolutionAssignees:
    teams = await asyncio.gather(*(_zone_team(authed, zone) for zone in ZONES))
    for failure in teams:
        if isinstance(failure, str):
            return ResolutionAssignees(
                zones=[ResolutionZone(zone=z, candidates=[]) for z in ZONES], directory=failure
            )
    author = str(authed.data.user_id)
    zones = [
        ResolutionZone(zone=zone, candidates=_candidates(team, author))
        for zone, team in zip(ZONES, teams, strict=True)
        if not isinstance(team, str)
    ]
    return ResolutionAssignees(zones=zones, directory="ok")


# --- вложения ------------------------------------------------------------------------------------


async def _relay(response: httpx.Response) -> AsyncIterator[bytes]:
    async for chunk in response.aiter_bytes():
        yield chunk


class _FileStream(StreamingResponse):
    """Вложение потоком; ответ EDS закрывается всегда (клиент или EDS оборвали загрузку)."""

    def __init__(self, upstream: httpx.Response, headers: dict[str, str]) -> None:
        super().__init__(_relay(upstream), media_type="application/octet-stream", headers=headers)
        self._upstream = upstream

    async def stream_response(self, send: Send) -> None:
        try:
            await super().stream_response(send)
        finally:
            with anyio.CancelScope(shield=True):
                await self._upstream.aclose()


_ATTACHMENT = re.compile(r"^attachment(;|$)", re.IGNORECASE)


@router.get(
    "/letter-files/{file_id}",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/octet-stream": {}}}},
    operation_id="downloadLetterFile",
)
async def download_letter_file(file_id: uuid.UUID, authed: Participant) -> StreamingResponse:
    response = await _letters(authed).file(str(file_id))
    if response.status_code != 200:
        try:
            await response.aread()
            raise eds_error(response)
        finally:
            await response.aclose()
    disposition = response.headers.get("content-disposition", "")
    return _FileStream(
        response,
        headers={
            # Только вложение: имя и тип не дают браузеру открыть файл как страницу.
            "Content-Disposition": disposition if _ATTACHMENT.match(disposition) else "attachment",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
            "Cache-Control": "private, no-store",
        },
    )

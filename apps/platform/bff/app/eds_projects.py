"""EDS · Проекты (контракт BFF 0.26.0, тег `eds-projects`; D2-5): вызовы ERP и сборка экранов.

BFF не решает: проект, его шаг, статус для клиента, «проблемы», история и действия, доступные
сотруднику, приходят из ERP (`GET /crm/projects/`), а право на действие (`contract.manage`,
`contract.sign`, `fulfillment.act`), допустимый переход статуса договора и акта, тип и размер скана
проверяет ERP. Здесь — разделы каталога (`eds.projects`: чтение и полный), адресация по номеру ПР
или id сделки, **идентификатор документа берётся из карточки проекта, а не из запроса** (чужой
договор по подставленному id не тронуть), номера ПР и ЗВ (у сделки в ERP их нет — B-010), перевод
ошибок ERP в формат `Error` и потоковая выдача файлов.
"""

import json
from collections.abc import Awaitable, Callable
from typing import Any, Literal, cast
from urllib.parse import quote

import httpx
import structlog

from app.deps import Authed
from app.errors import (
    PlatformError,
    backend_code,
    backend_missing_requisites,
    backend_unavailable,
    backend_who_can,
)
from app.kept_documents import KEPT_SECONDS, documents_key
from app.rbac import allows
from app.refusal import who_can_of
from app.row_logos import attach_client_logos
from app.schemas_eds_projects import (
    ActActionIn,
    ClientStatus,
    ContractActionIn,
    ContractRemarksRecordIn,
    DocumentClientLinks,
    InvoiceCreateIn,
    ProjectCard,
    ProjectDeputyVisa,
    ProjectFulfillment,
    ProjectPage,
    ProjectPerson,
    ProjectRow,
    ProjectSigners,
    RawCard,
    RawDocumentClientLinks,
    RawPage,
    RawRow,
    parse,
)
from app.schemas_signing_block import to_bar, to_block
from app.single_flight import single_flight

log = structlog.get_logger()

Call = Callable[..., Awaitable[httpx.Response]]

API = "/api/v1/crm"
# Номер проекта или заявки: `ПР-2026-104`, `ЗВ-2026-104`; латиницей (раскладка) — `PR-`, `ZV-`.
MAX_ID = 2**31 - 1

# Код отказа ERP -> текст для сотрудника. Остальное переводит `project_error` по статусу.
_ERP_REASONS: dict[str, str] = {
    "CONTRACT_TRANSITION_NOT_ALLOWED": "Договор сейчас в другом статусе. Обновите страницу.",
    "ACT_SIGN_NOT_ALLOWED": "Акт сейчас в другом статусе. Обновите страницу.",
    # OBL-1: подписант из реестра полномочий
    "SIGNER_CHOICE_REQUIRED": "Подписать вправе несколько человек: выберите подписанта.",
    "SIGNING_OFF_SYSTEM": "Подписать вправе только человек вне системы: внесите оригинал.",
    "SIGNER_NOT_AUTHORIZED": "Этот человек не вправе подписать: выберите из списка уполномоченных.",
    "SIGN_OURS_VISAS_PENDING": "Договор на визах: подписать от компании можно после виз.",
    # SIGN-DEPUTY-3: the whole words come from EDS
    "SIGNER_OWN_DEPUTY_VISA": "Этот человек ставил визу за замещаемого и подписать не может.",
    "SIGNER_REQUIRED": "Выберите, кто подписал от нашей стороны.",
    "SIGNED_ON_INVALID": "Укажите дату подписания.",
    "SIGNED_ON_IN_FUTURE": "Дата подписания не может быть в будущем.",
    "ACT_ALREADY_EXISTS": "Акт по этому счёту уже есть.",
    # DOC-CANCEL: отмена счёта и акта
    "ACT_CANCEL_NOT_ALLOWED": "Акт уже согласован или аннулирован: отменить нельзя. Обновите.",
    "INVOICE_CANNOT_CANCEL_PAID": "По счёту есть оплата: отменить его нельзя.",
    "INVOICE_ALREADY_CANCELLED": "Счёт уже отменён. Обновите страницу.",
    "SELLER_BANK_DETAILS_REQUIRED": (
        "Счёт не выставлен: заполните реквизиты, ИНН и адрес своей компании."
    ),
    "INVOICE_NO_LINES": "Укажите сумму и назначение счёта.",
    "INVOICE_LINE_INVALID": "Проверьте сумму: она должна быть больше нуля.",
    # «На подпись» (`request-signing`, все 409): каждый отказ называется своими словами
    "NOT_ISSUED": "Документ ещё не выставлен: на подпись уходит только выставленный.",
    "NO_NUMBER": "У документа нет номера.",
    "ALREADY_REQUESTED": "Документ уже на подписи.",
    "ALREADY_SIGNED": "Документ уже подписан. Исправление — новый документ.",
    "SIGNED_BY_US": "Наша подпись уже стоит: ждём подпись клиента.",
    "DOCUMENT_CLOSED": "Документ отменён — подписывать нечего.",
    "CONTRACT_REMARK_OPEN": "Клиент прислал замечания: сначала решите по ним.",
    "AGREED_EDITION_OUTSIDE": (
        "Принята редакция клиента, а в тексте договора её нет: "
        "внесите подписанный оригинал или сделайте новую редакцию."
    ),
    "NO_CRM_USER": "Учётная запись ещё не связана с профилем сотрудника.",
    "ACT_AWAITING_REISSUE": "Акт возвращён заказчиком: выпустите его заново.",
    "ACT_INVALID_INVOICE_STATUS": "Акт можно выпустить по выставленному счёту.",
    "CONTRACT_NEEDS_APPROVAL": "Проект договора можно сформировать только из принятого КП.",
    # ДОК-10: договор по утверждённому шаблону
    "CONTRACT_DEVIATION_PENDING": "Дополнительные условия ждут решения: договор пока не уходит.",
    "CONTRACT_NEEDS_OUR_SIGNATURE": "Сначала подпишите договор от компании.",
    "CONTRACT_OUR_SIGNATURE_REQUIRED": (
        "Договор ещё не подписан от компании: сначала подпись уполномоченного, "
        "затем отметка о подписи клиента."
    ),
    "SEND_CONFIRMATION_REQUIRED": "Отправка подтверждается в окне «Отправка».",
    "SEND_WINDOW_STALE": "Получатели или каналы изменились: откройте окно «Отправка» заново.",
    "SEND_NOT_AVAILABLE": "Документ уже изменился: отправлять сейчас нечего. Обновите страницу.",
    "SEND_NO_RECIPIENTS": "Отправлять некому: у клиента нет ни одного получателя.",
    "SEND_LINK_FAILED": "Ссылку создать не удалось, документ не отправлен. Повторите.",
    "CONTRACT_ALREADY_SENT": "Договор уже ушёл клиенту.",
    "CONTRACT_ALREADY_SIGNED_BY_US": "Договор уже подписан от компании.",
    "CONTRACT_NOT_FROM_TEMPLATE": "Договор собран не по шаблону.",
    "CONTRACT_DEVIATIONS_DISABLED": "Дополнительные условия к договорам в компании отключены.",
    "DEVIATION_ALREADY_REQUESTED": "Запрос по условиям уже подан.",
    "DEVIATION_TEXT_REQUIRED": "Напишите условия.",
    "DEVIATION_TEXT_TOO_LONG": "Текст условий слишком длинный.",
    "DEVIATION_NOT_REQUESTED": "Запроса по условиям уже нет. Обновите страницу.",
    "DEVIATION_DECISION_FORBIDDEN": "Решает держатель «Право».",
    "CONTRACT_TEMPLATE_UNFILLED": "В договоре остались незаполненные места шаблона.",
    "CONTRACT_TEMPLATE_NOT_OFFERED": "Этот шаблон не утверждён для такого контрагента.",
    # ДС-1: срок договора
    "TERM_NOT_SET": "У договора ещё нет срока: он появляется при подписании.",
    "TERM_ALREADY_DECLINED": "От продления уже отказались.",
    "TERM_NOT_AUTO_RENEWING": "Договор не продлевается сам: отказываться не от чего.",
    "TERM_NOTICE_PASSED": "Срок отказа от продления вышел: договор продлится.",
    "TERM_NOT_DECLINED": "Отказа от продления нет или его сделала другая сторона.",
    "TERM_ALREADY_RENEWED": "Срок уже продлён: повторно продлить можно ближе к концу.",
    "TERM_NO_NEW_EDITION": "Новой утверждённой редакции шаблона нет.",
    "TERM_NEW_EDITION_ALREADY_SENT": "Новая редакция уже отправлена на подпись.",
    "COUNTERPARTY_CONTRACT_EXPIRED": "Срок договора вышел: продлите его, затем готовьте КП.",
    # Х-1: до виз договор клиенту не уходит; слова с названием виз ERP присылает в `reason`.
    "CONTRACT_VISAS_REQUIRED": "Договор нельзя отправить клиенту: сначала нужны визы.",
    # A1, A2 волны 18a: решение клиента по КП и согласие с договором записывает сотрудник.
    "QUOTE_NOT_SENT": "КП уже не ждёт решения клиента. Обновите страницу.",
    "QUOTE_EXPIRED": "Срок действия КП истёк: принятие отметить нельзя. Выпустите новую версию КП.",
    "DEAL_STAGE_CONFLICT": "Заявка сейчас не на стадии КП. Обновите страницу.",
    "EVIDENCE_REQUIRED": "Приложите подтверждение клиента: письмо, переписку или скан.",
    "EVIDENCE_INVALID": "Файл не подходит: изображение, PDF или документ до 20 МБ.",
    "OCCURRED_ON_IN_FUTURE": "Дата не может быть в будущем.",
    "OCCURRED_ON_INVALID": "Укажите дату.",
    "COUNTERPARTY_PERSON_REQUIRED": "Укажите, кто со стороны клиента.",
    "COMMENT_REQUIRED": "Заполните комментарий.",
    "CHANNEL_INVALID": "Выберите канал.",
    # КЛИЕНТ-ЗАМЕЧАНИЯ: замечания клиента к договору со слов.
    "CONTRACT_REMARK_NOT_ALLOWED": "Договор не у клиента: замечания не записать. Обновите.",
    "REMARK_OPEN": "Прежние замечания клиента ещё на согласовании. Обновите страницу.",
    # L0-1: отметки доставки клиенту по проекту.
    "DELIVERY_TRANSITION_NOT_ALLOWED": "Доставка сейчас в другом статусе. Обновите страницу.",
    "GOODS_NOT_SHIPPED": "Товар ещё не отгружен со склада: отметки доставки — после отгрузки.",
    "ACT_NOT_DELIVERED": "Акт выпускается после доставки: товар ещё не доставлен.",
    "FULFILLMENT_NOT_READY": "Исполнения по проекту ещё нет: оно появляется после договора.",
    "CONTRACT_NOT_SIGNED": "Отгрузка и отметки ждут: нужно отметить договор подписанным.",
    "INVOICE_NOT_ISSUED": "Отгрузка и отметки ждут счёта: нужно выставить счёт.",
    "DELIVERY_ACTION_INVALID": "Выберите отметку: в пути или доставлено.",
    "DELIVERY_DATE_INVALID": "Укажите дату.",
    "DELIVERY_DATE_IN_FUTURE": "Дата не может быть в будущем.",
    "DELIVERY_DATE_BEFORE_SHIPPED": "Доставка не может быть раньше отправки.",
    "WAYBILL_TOO_LONG": "Номер накладной — не длиннее 128 знаков.",
    "PROOF_INVALID": "Файл не подходит: изображение, PDF или документ до 20 МБ.",
    # КЛИЕНТ-ЗА-2: приёмка, претензия и акт за клиента.
    "DELIVERY_LINE_ALREADY_ACCEPTED": "Приёмка по этой поставке уже записана.",
    "DELIVERY_LINE_ALREADY_DISPUTED": "По этой позиции уже записана претензия.",
    "DELIVERY_LINE_NOT_DELIVERED": (
        "Товар ещё не у клиента: приёмка и претензия — после отметки о поставке."
    ),
    "DELIVERY_LINE_NOT_SHIPPED": (
        "Товар ещё не отгружен полностью: приёмка и претензия — после отгрузки "
        "и отметки о поставке."
    ),
    "DELIVERY_LINE_NOT_DISPUTED": "Открытой претензии по этой позиции нет.",
    "LINE_NOT_FOUND": "Строка не найдена. Обновите страницу.",
    "RECORD_ACTION_INVALID": "Выберите действие.",
    "REASON_REQUIRED": "Опишите претензию.",
    "NOTE_REQUIRED": "Напишите заметку.",
    "RESOLUTION_INVALID": "Выберите итог.",
    "ACCEPT_BASIS_REQUIRED": "Напишите заметку или приложите скан.",
    # КЛИЕНТ-ЗА-1: «Передано клиенту».
    "HOW_INVALID": "Выберите, как передали.",
    "RECIPIENT_NAME_REQUIRED": "Укажите, кому передали.",
    "NOTE_TOO_LONG": "Пометка — не длиннее 200 знаков.",
    "FILE_INVALID": "Файл не подходит: изображение, PDF или документ до 20 МБ.",
}
_FIELD_OF: dict[str, str] = {
    "REASON_REQUIRED": "reason",
    "SCAN_REQUIRED": "file",
    "SCAN_INVALID": "file",
    "DEVIATION_TEXT_REQUIRED": "text",
    "DEVIATION_TEXT_TOO_LONG": "text",
    "NO_FILE_PROVIDED": "file",
    "EVIDENCE_REQUIRED": "file",
    "EVIDENCE_INVALID": "file",
    "OCCURRED_ON_IN_FUTURE": "occurred_on",
    "OCCURRED_ON_INVALID": "occurred_on",
    "COUNTERPARTY_PERSON_REQUIRED": "counterparty_person",
    "COMMENT_REQUIRED": "comment",
    "CHANNEL_INVALID": "channel",
    "DECISION_INVALID": "decision",
    "DELIVERY_ACTION_INVALID": "action",
    "DELIVERY_DATE_INVALID": "on_date",
    "DELIVERY_DATE_IN_FUTURE": "on_date",
    "DELIVERY_DATE_BEFORE_SHIPPED": "on_date",
    "WAYBILL_TOO_LONG": "waybill",
    "PROOF_INVALID": "file",
    "LINE_NOT_FOUND": "line_nos",
    "NOTE_REQUIRED": "note",
    "RESOLUTION_INVALID": "outcome",
    "ACCEPT_BASIS_REQUIRED": "note",
    "HOW_INVALID": "how",
    "RECIPIENT_NAME_REQUIRED": "to_name",
    "NOTE_TOO_LONG": "note",
    "FILE_INVALID": "file",
}


def project_number(raw: RawRow) -> str:
    """Номер сделки, который выдал ERP (`Deal.number`); нет — `D-<id>` (подпись, не ключ).
    BFF номер не составляет: префиксы задаёт владелец в настройках нумерации (задача «Н»)."""
    return raw.number or f"D-{raw.deal_id}"


def not_found() -> PlatformError:
    return PlatformError(
        "NOT_FOUND",
        "Проект не найден.",
        status_code=404,
        source="erp",
        details={"backend_status": 404},
    )


def contract_gone() -> PlatformError:
    """Проект есть, а договора уже нет: отменили, пока окно или карточка были открыты."""
    return PlatformError(
        "CONFLICT",
        "Договор изменился или отменён. Обновите страницу.",
        status_code=409,
        source="erp",
        details={"reason": "document_changed"},
    )


def deal_id_of_ref(ref: str) -> int | None:
    """Адрес проекта — id сделки (цифры); номер (`None`) ищется в ERP: префиксы номера
    задаёт владелец, BFF их не разбирает (задача «Н»)."""
    text = ref.strip()
    return int(text) if text.isdigit() and int(text) <= MAX_ID else None


def _erp_reason_text(response: httpx.Response) -> str | None:
    """Причина словами из тела отказа ERP (`reason`): «Нужны визы: бухгалтер, юрист»."""
    try:
        body = response.json()
    except ValueError:
        return None
    text = body.get("reason") if isinstance(body, dict) else None
    return text.strip() if isinstance(text, str) and text.strip() else None


_SIGNER_CODES = frozenset({"SIGNER_CHOICE_REQUIRED", "SIGNING_OFF_SYSTEM", "SIGNER_NOT_AUTHORIZED"})


def _signers_of(response: httpx.Response) -> list[dict[str, Any]]:
    """Список уполномоченных из отказа ERP: по нему экран предлагает выбрать подписанта (OBL-1b)."""
    try:
        raw = response.json().get("signers")
    except (ValueError, AttributeError):
        return []
    return (
        [_signer(item) for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
    )


def _signer(raw: dict[str, Any]) -> dict[str, Any]:
    """A holder of the registry as the screens get it (`ProjectSigner`)."""
    keys = ("crm_user_id", "erp_person_id", "full_name", "position", "signs_off_system")
    replaced = raw.get("replaced") or {}
    bar = to_bar(raw.get("signature_bar"))
    return {
        **{k: raw.get(k) for k in keys},
        "replaced_by": (replaced.get("by") or {}).get("full_name"),
        "replaced_until": replaced.get("until"),
        "signature_bar": None if bar is None else bar.model_dump(mode="json"),
    }


_DECIDED_CODES = (
    "DELIVERY_LINE_ALREADY_ACCEPTED",
    "DELIVERY_LINE_ALREADY_DISPUTED",
    "DELIVERY_LINE_NOT_DISPUTED",
)
_NOT_YET_CODES = ("DELIVERY_LINE_NOT_DELIVERED", "DELIVERY_LINE_NOT_SHIPPED")


def _decided_by(response: httpx.Response) -> dict[str, str]:
    """Кто и когда уже принял или оспорил строку; сторона — `you` (он сам), `staff`, `client`."""
    try:
        body = response.json()
        name, side = str(body.get("by") or "").strip(), body.get("side")
        at = str(body.get("at") or "")
    except (ValueError, AttributeError):
        return {}
    if not name or "@" in name or side not in ("you", "staff", "client") or not at:
        return {}
    return {"by": name, "side": side, "at": at}


def _raw_card(data: Any) -> RawCard:
    try:
        return parse(RawCard, data, "project")
    except ValueError as exc:
        raise backend_unavailable("erp", "bad_response") from exc


def _documents_of(card: Any) -> dict[str, Any]:
    """`{kind: {id: {client_links?}}}` of a project card as ERP answers it."""

    def keep(rows: list[Any]) -> dict[str, Any]:
        return {
            str(row["id"]): {k: row[k] for k in ("client_links",) if k in row}
            for row in rows
            if isinstance(row, dict) and isinstance(row.get("id"), int)
        }

    return {
        "contract": keep([card.get("contract")]),
        "act": keep([card.get("act")]),
        "invoice": keep(card.get("invoices") or []),
    }


def _document_path(kind: str, document_id: int) -> str:
    slug = {"contract": "contracts", "invoice": "invoices", "act": "acts"}[kind]
    return f"{API}/{slug}/{document_id}"


def project_error(response: httpx.Response) -> PlatformError:
    """Ответ ERP 4xx -> ошибка контракта (`source = erp`): 400 -> 422 с полем, 409 -> `CONFLICT`."""
    code = backend_code(response)
    status = response.status_code
    details: dict[str, Any] = {"backend_status": status}
    if code:
        details["backend_code"] = code
    reason = code.split(":", 1)[0] if code else None
    if reason:
        details["reason"] = reason.lower()
    if status in (400, 422):
        if reason in _FIELD_OF:
            details["fields"] = [_FIELD_OF[reason]]
        if reason == "SELLER_BANK_DETAILS_REQUIRED":
            details["missing"] = backend_missing_requisites(response)
        return PlatformError(
            "VALIDATION_FAILED",
            _ERP_REASONS.get(reason or "", "Проверьте заполнение полей."),
            status_code=422,
            source="erp",
            details=details,
        )
    if status == 403:
        return PlatformError(
            "FORBIDDEN",
            "Действие не положено вашей роли.",
            status_code=403,
            source="erp",
            details=details,
            who_can=backend_who_can("erp", response),  # WAY-1b: имя и должность тех, кто может
        )
    if status == 404:
        return PlatformError(
            "NOT_FOUND", "Не найдено.", status_code=404, source="erp", details=details
        )
    if status == 409:
        message = _ERP_REASONS.get(reason or "", "Объект изменился. Обновите страницу.")
        if reason == "CONTRACT_VISAS_REQUIRED":
            message = _erp_reason_text(response) or message
        if reason in _SIGNER_CODES:
            message = (
                _erp_reason_text(response) if reason == "SIGNER_NOT_AUTHORIZED" else None
            ) or message
            details["signers"] = _signers_of(response)
        if reason in ("SIGNER_OWN_DEPUTY_VISA", "SIGN_OURS_VISAS_PENDING"):
            message = _erp_reason_text(response) or message
        early = reason in ("CONTRACT_NOT_SIGNED", "INVOICE_NOT_ISSUED")
        project = response.json().get("project") if early else None
        # WAY-ACCEPT-1: кто уже решил строку поставки — или кто делает следующий шаг
        if reason in _DECIDED_CODES:
            details.update(_decided_by(response))
        named = early or reason in _NOT_YET_CODES
        return PlatformError(
            "CONFLICT",
            message,
            status_code=409,
            source="erp",
            details=details,
            who_can=backend_who_can("erp", response) if named else None,
            next={"action": "open", "target": f"/eds/projects/{quote(project)}"}
            if project
            else None,
        )
    if reason == "SIGNING_REGISTRY_NOT_CONFIGURED":
        return backend_unavailable("erp", "signing_registry_not_configured")
    if reason == "SIGNING_REGISTRY_UNAVAILABLE":
        return backend_unavailable("erp", "signing_registry")
    return backend_unavailable("erp", f"HTTP {status}")


#: EDS visa rights -> the word of the card
_VISA_OF: dict[str, Literal["finance", "legal"]] = {
    "approvals.visa_finance": "finance",
    "approvals.visa_legal": "legal",
}


def _names(people: list[Any]) -> list[dict[str, Any]]:
    """«Кто может» из карточки ERP: имя и должность, общий фильтр отказов (без почты)."""
    return who_can_of([p.model_dump() for p in people]) or []


class ErpProjects:
    """Проекты ERP от имени сотрудника (токен ERP из сессии)."""

    def __init__(self, call: Call, authed: Authed | None = None) -> None:
        self._call = call
        self._authed = authed

    async def _name_signers(self, card: ProjectCard) -> None:
        """CONTRACT-SIGN-1: «на визе» и «ждёт подписи» называют людей; маршрут и имена — у EDS.
        SIGN-NEXT-1: EDS спрашиваем, пока открыт маршрут подписания (и когда сделка уже ждёт
        другого шага, например отправки клиенту): его шаг решает, виза это или подпись,
        а `approval_id` — вправе ли зритель решить его сейчас. EDS молчит — карточка как есть."""
        waiting = card.awaiting
        contract = card.contract
        if contract is None:
            return
        route_open = contract.signing_state in ("visas", "on_signature")
        asked = waiting is not None and waiting.waits_for in ("visas", "sign", "sign_ours")
        # SIGN-DEPUTY-1: a visa a deputy put stays on the card after the route is closed
        # SIGN-DEPUTY-3: and it may take the right to be named on the paper original
        names_signer = "record_original" in contract.original_actions or (
            contract.template is not None and "sign_ours" in contract.template.actions
        )
        if not (asked or route_open or names_signer or contract.signing_state is not None):
            return
        try:
            response = await self._call(
                "eds",
                "GET",
                "/api/v1/signing/waiting",
                params={"kind": "contract", "object_id": contract.id},
            )
            if response.status_code != 200:
                return
            body = response.json()

            def person(raw: Any) -> ProjectPerson:
                return ProjectPerson(id=raw["crm_user_id"], name=raw["full_name"])

            if contract.signing_state is not None:
                card.deputy_visas = [
                    ProjectDeputyVisa(
                        visa=_VISA_OF[raw["permission"]],
                        by=person(raw["by"]),
                        on_behalf_of=person(raw["on_behalf_of"]),
                    )
                    for raw in body.get("visas", [])
                    if raw["permission"] in _VISA_OF
                ]
            if names_signer and self._authed is not None:
                await self._bar_viewer(card, body.get("visas", []), int(self._authed.data.user_id))
            # SIGN-ORDER-2: nothing is offered for signature while the move is ours
            # (conditions waiting for a decision too: what is signed now would not be applied)
            terms = contract.extra_terms
            held = contract.our_turn or (terms is not None and terms.deviation == "requested")
            if waiting is None or not (asked or route_open) or held:
                return
            people = [person(raw) for raw in body["people"]]
            step = body["step"]
            if not people or step not in ("visa", "sign"):  # no open route: ERP's words stay
                return
            waiting.signing_step = step
            waiting.signing_approval_id = body.get("approval_id")
            waiting.deputies = [person(raw) for raw in body.get("deputies", [])]
            waiting.block = to_block(body.get("block"))
            waiting.signature_bar = to_bar(body.get("signature_bar"))
            if step == "visa" and waiting.waits_for in ("sign", "sign_ours", "send_to_client"):
                waiting.waits_for = "visas"
            elif step == "sign" and waiting.waits_for in ("visas", "send_to_client"):
                waiting.waits_for = "sign"
            if waiting.waits_for in ("visas", "sign", "sign_ours"):
                waiting.who = people
            else:  # the line is about someone else: whose signature is awaited is said beside it
                waiting.signing_who = people
        except (PlatformError, ValueError, KeyError, TypeError):
            log.warning("project_signers_unavailable", contract=contract.id)

    async def _bar_viewer(
        self, card: ProjectCard, visas: list[dict[str, Any]], viewer: int
    ) -> None:
        """SIGN-DEPUTY-3: whoever put a visa for another is told so, and the card stops offering to
        name a signer when there is nobody else to name. EDS decides, asked through ERP about this
        very edition."""
        contract = card.contract
        if contract is None or contract.signed_by_us is True:
            return
        if not any(raw["by"]["crm_user_id"] == viewer for raw in visas):
            return
        response = await self._call("erp", "GET", f"{API}/contracts/{contract.id}/paper-signers/")
        if response.status_code != 200:
            return
        signers = response.json()["signers"]
        mine = next((raw for raw in signers if raw.get("crm_user_id") == viewer), None)
        bar = None if mine is None else to_bar(mine.get("signature_bar"))
        if bar is None:
            return
        card.signer_bar = bar
        if all(raw.get("signature_bar") for raw in signers):
            contract.original_actions = []
            if contract.template is not None:
                contract.template.actions = [
                    a for a in contract.template.actions if a != "sign_ours"
                ]

    async def _with_logo(self, card: ProjectCard) -> ProjectCard:
        """Логотип клиента — в каждой карточке, и после действия: SPA кладёт ответ в кэш."""
        await self._name_signers(card)
        if self._authed is not None:
            if not allows(self._authed.access, "eds.payments", "full"):
                # sending is a write of «Счета и оплаты»: without it the ERP right is unusable
                card.invoices = [i.model_copy(update={"can_send": False}) for i in card.invoices]
            await attach_client_logos(self._authed, [card])
        return card

    async def _json(self, method: str, path: str, ok: tuple[int, ...] = (200,), **kw: Any) -> Any:
        response = await self._call("erp", method, path, **kw)
        if response.status_code not in ok:
            raise project_error(response)
        try:
            return response.json()
        except ValueError as exc:
            raise backend_unavailable("erp", "bad_response") from exc

    async def page(self, params: dict[str, Any]) -> ProjectPage:
        raw = parse(RawPage, await self._json("GET", f"{API}/projects/", params=params), "projects")
        limit = int(params.get("limit", 25))
        offset = int(params.get("offset", 0))
        return ProjectPage(
            items=[row(r) for r in raw.results], total=raw.count, offset=offset, limit=limit
        )

    async def client_status_by_number(self, number: str) -> ClientStatus | None:
        """Слово «что видит клиент» проекта по номеру — как считает ERP (то же видит Кабинет).

        Нет проекта, нет прав или ERP не ответила — `None`: вызывающий оставляет своё значение.
        """
        try:
            raw = parse(
                RawPage,
                await self._json("GET", f"{API}/projects/", params={"number": number, "limit": 5}),
                "projects",
            )
        except PlatformError:
            return None
        return next((r.client_status for r in raw.results if r.number == number), None)

    async def raw_card(self, ref: str) -> RawCard:
        return _raw_card(await self._card_json(ref))

    async def _card_json(self, ref: str) -> Any:
        deal_id = deal_id_of_ref(ref)
        if deal_id is None:
            deal_id = await self._deal_id_by_number(ref)
        response = await self._call("erp", "GET", f"{API}/projects/{deal_id}/")
        if response.status_code == 404:
            raise not_found()
        if response.status_code != 200:
            raise project_error(response)
        try:
            return response.json()
        except ValueError as exc:
            raise backend_unavailable("erp", "bad_response") from exc

    async def _deal_id_by_number(self, number: str) -> int:
        """Номер в адресе -> id сделки через ERP (`?number=`: год и NNN, префикс не важен).
        Не проект — 404."""
        text = number.strip()
        if not text or len(text) > 64:
            raise not_found()
        raw = parse(
            RawPage,
            await self._json("GET", f"{API}/projects/", params={"number": text, "limit": 1}),
            "projects",
        )
        if not raw.results:
            raise not_found()
        return raw.results[0].deal_id

    async def card(self, ref: str) -> ProjectCard:
        key = await self._documents_key(ref)
        data = await self._card_json(ref)
        card = _raw_card(data)
        await self._keep_documents(key, data)
        return await self._with_logo(present(card))

    async def _documents_key(self, ref: str) -> str | None:
        """Taken before the card is read: a write that lands meanwhile moves the session on, so
        what is kept here is never served after it."""
        if self._authed is None:
            return None
        return await documents_key(self._authed.service.redis, self._authed.sid, ref)

    async def _keep_documents(self, key: str | None, card: Any) -> dict[str, Any]:
        """The card's documents (ids and recipient links only, no money), kept for its links."""
        documents = _documents_of(card)
        if self._authed is not None and key is not None:
            await self._authed.service.redis.set(key, json.dumps(documents), ex=KEPT_SECONDS)
        return documents

    async def _fresh_documents(self, ref: str) -> dict[str, Any]:
        key = await self._documents_key(ref)
        data = await self._card_json(ref)
        _raw_card(data)
        return await self._keep_documents(key, data)

    async def _kept_documents(self, ref: str) -> dict[str, Any]:
        """As the card read a moment ago; requests for the same card share one read."""
        if self._authed is None:
            return await self._fresh_documents(ref)
        key = await documents_key(self._authed.service.redis, self._authed.sid, ref)
        kept = await self._authed.service.redis.get(key)
        if kept is not None:
            found: dict[str, Any] = json.loads(kept)
            return found
        return await single_flight(key, lambda: self._fresh_documents(ref))

    # --- действия: id документа — только из карточки проекта -------------------------------

    async def create_contract(self, ref: str) -> ProjectCard:
        card = await self.raw_card(ref)
        if card.contract is not None:
            raise PlatformError(
                "CONFLICT",
                "Проект договора уже сформирован.",
                status_code=409,
                source="erp",
                details={"reason": "contract_exists"},
            )
        quote = card.quote
        if quote is None or not card.can_create_contract:
            raise PlatformError(
                "FORBIDDEN",
                "У вас нет права формировать договор по принятому КП.",
                status_code=403,
                source="erp",
                details={"reason": "contract_create_not_allowed"},
                who_can=_names(card.who_can.request_signing),
            )
        await self._json(
            "POST",
            f"{API}/contracts/generate-from-quote/",
            ok=(201,),
            json={"quote_id": quote.id, "send_to_client": False},
        )
        return await self.card(ref)

    async def contract_action(self, ref: str, body: ContractActionIn) -> ProjectCard:
        card = await self.raw_card(ref)
        if card.contract is None:
            raise contract_gone()
        slug = body.action.replace("_", "-")
        payload: dict[str, Any] = {
            k: v.strip()
            for k, v in (
                ("reason", body.reason),
                ("note", body.note),
                ("channel", body.channel),
                ("counterparty_person", body.counterparty_person),
                ("text", body.text),
                ("agreement_number", body.agreement_number),
            )
            if v and v.strip()
        }
        if body.occurred_on is not None:  # КЛИЕНТ-ЗАМЕЧАНИЯ: когда клиент сообщил
            payload["occurred_on"] = body.occurred_on.isoformat()
        if body.action == "sign_ours":  # OBL-1: подписант из реестра; ушло — «кто отметил»
            if body.signer_crm_user_id is not None:
                payload["signer_crm_user_id"] = body.signer_crm_user_id
            if body.signer_person_id is not None:
                payload["signer_person_id"] = body.signer_person_id
        if body.action == "send_to_client":  # OUTBOX: подтверждённое окно «Отправка»
            payload["send_token"] = body.send_token
        if body.action == "decide_deviation":
            payload["approve"] = bool(body.approve)
        if body.action == "remark_vote":  # ДП-1: «Согласен» / «Не согласен» (слова — в `text`)
            payload = {"agree": bool(body.approve), "comment": (body.text or "").strip()}
        if body.action == "remark_decide":  # ДП-1: решение директора; ответ контрагенту — в `text`
            payload = {"accept": bool(body.approve), "text": (body.text or "").strip()}
        await self._json("POST", f"{API}/contracts/{card.contract.id}/{slug}/", json=payload)
        return await self.card(ref)

    async def contract_send_window(self, ref: str) -> dict[str, Any]:
        """Окно «Отправка» договора: получатели, каналы, исполнитель, язык, подпись (решает ERP)."""
        card = await self.raw_card(ref)
        if card.contract is None:
            raise contract_gone()
        return cast(
            dict[str, Any],
            await self._json("GET", f"{API}/contracts/{card.contract.id}/send-window/"),
        )

    async def record_remarks(self, ref: str, body: ContractRemarksRecordIn) -> ProjectCard:
        """Замечания клиента без Кабинета со слов: слова; своя редакция — `record_remarks_file`."""
        card = await self.raw_card(ref)
        if card.contract is None:
            raise not_found()
        await self._json(
            "POST",
            f"{API}/contracts/{card.contract.id}/record-remark/",
            json=body.model_dump(mode="json"),
        )
        return await self.card(ref)

    async def record_remarks_file(self, ref: str, content: bytes, content_type: str) -> ProjectCard:
        """То же со своей редакцией клиента (DOCX или XLSX): multipart уходит в ERP как есть."""
        card = await self.raw_card(ref)
        if card.contract is None:
            raise not_found()
        await self._json(
            "POST",
            f"{API}/contracts/{card.contract.id}/record-remark/",
            content=content,
            content_type=content_type,
        )
        return await self.card(ref)

    async def contract_scan(self, ref: str, content: bytes, content_type: str) -> ProjectCard:
        card = await self.raw_card(ref)
        if card.contract is None:
            raise not_found()
        await self._json(
            "POST",
            f"{API}/contracts/{card.contract.id}/attach-scan/",
            content=content,
            content_type=content_type,
        )
        return await self.card(ref)

    async def request_signing(
        self, ref: str, kind: str, document_id: int, signer_crm_user_id: int | None = None
    ) -> ProjectCard:
        """На подпись уполномоченному (SIGN-4): документ должен принадлежать этому проекту."""
        card = await self.raw_card(ref)
        allowed = {
            "contract": {card.contract.id} if card.contract else set(),
            "act": {card.act.id} if card.act else set(),
            "invoice": {item.id for item in card.invoices},
        }
        if document_id not in allowed[kind]:
            raise not_found()
        slug = {"contract": "contracts", "invoice": "invoices", "act": "acts"}[kind]
        # ERP отвечает 201 (запрос создан), в контракте `erp-internal` — 200: принимаем оба.
        payload = {"signer_crm_user_id": signer_crm_user_id} if signer_crm_user_id else {}
        await self._json(
            "POST", f"{API}/{slug}/{document_id}/request-signing/", ok=(200, 201), json=payload
        )
        return await self.card(ref)

    async def contract_signers(self, ref: str) -> ProjectSigners:
        """Кто вправе подписать договор от нас (реестр EDS через ERP)."""
        card = await self.raw_card(ref)
        if card.contract is None:
            raise not_found()
        raw = await self._json("GET", f"{API}/contracts/{card.contract.id}/paper-signers/")
        items = [_signer(item) for item in raw.get("signers", [])]
        return parse(ProjectSigners, {"items": items}, "signers")

    async def contract_original(self, ref: str, content: bytes, content_type: str) -> ProjectCard:
        """«Внести подписанный оригинал» (OBL-1): multipart уходит в ERP как есть."""
        card = await self.raw_card(ref)
        if card.contract is None:
            raise not_found()
        await self._json(
            "POST",
            f"{API}/contracts/{card.contract.id}/record-original/",
            content=content,
            content_type=content_type,
        )
        return await self.card(ref)

    async def _own_document(self, ref: str, kind: str, document_id: int) -> str:
        """Путь документа в ERP; документ обязан быть в карточке этого проекта."""
        if str(document_id) not in _documents_of(await self._card_json(ref))[kind]:
            raise not_found()
        return _document_path(kind, document_id)

    async def document_links(self, ref: str, kind: str, document_id: int) -> DocumentClientLinks:
        """Ссылки клиента на документ проекта (ДК-3б); 403 ERP (нет права) — пустой список.
        ERP кладёт их в саму карточку (`client_links`, `null` — нет права), отдельный запрос — лишь
        когда поля там нет."""
        documents = (await self._kept_documents(ref))[kind]
        if str(document_id) not in documents:  # issued after the card was read
            documents = (await self._fresh_documents(ref))[kind]
        if str(document_id) not in documents:
            raise not_found()
        document = documents[str(document_id)]
        if "client_links" in document:
            if document["client_links"] is None:
                return DocumentClientLinks(links=[], can_revoke=False, new_link_possible=False)
            return self._parsed_links(document["client_links"])
        path = _document_path(kind, document_id)
        response = await self._call("erp", "GET", f"{path}/client-links/")
        if response.status_code == 403:
            return DocumentClientLinks(links=[], can_revoke=False, new_link_possible=False)
        return self._links(response)

    async def revoke_document_links(
        self, ref: str, kind: str, document_id: int
    ) -> DocumentClientLinks:
        """«Отозвать ссылку»: ERP гасит ссылки этого документа, пишет журнал и решает право."""
        path = await self._own_document(ref, kind, document_id)
        return self._links(await self._call("erp", "POST", f"{path}/revoke-client-links/"))

    def _links(self, response: httpx.Response) -> DocumentClientLinks:
        if response.status_code != 200:
            raise project_error(response)
        try:
            return self._parsed_links(response.json())
        except ValueError as exc:
            raise backend_unavailable("erp", "bad_response") from exc

    @staticmethod
    def _parsed_links(body: Any) -> DocumentClientLinks:
        try:
            raw = parse(RawDocumentClientLinks, body, "client_links")
        except ValueError as exc:
            raise backend_unavailable("erp", "bad_response") from exc
        return DocumentClientLinks(
            links=raw.links,
            can_revoke=raw.can_revoke,
            new_link_possible=raw.new_link_possible,
        )

    async def act_action(self, ref: str, body: ActActionIn) -> ProjectCard:
        card = await self.raw_card(ref)
        confirmed = {"send_token": body.send_token} if body.send_token else {}
        if body.action == "issue":
            await self._issue_act(card, confirmed)
        else:
            if card.act is None:
                raise not_found()
            if body.action == "return":
                payload = {"reason": (body.reason or "").strip()}
                await self._json("POST", f"{API}/acts/{card.act.id}/record-return/", json=payload)
            elif body.action == "cancel":  # DOC-CANCEL: аннулировать акт; статус и право решает ERP
                payload = {"reason": (body.reason or "").strip()}
                await self._json("POST", f"{API}/acts/{card.act.id}/cancel/", json=payload)
            else:  # reissue и send: подпись окна «Отправка» проверяет ERP
                url = f"{API}/acts/{card.act.id}/{body.action}/"
                await self._json("POST", url, json=confirmed)
        return await self.card(ref)

    async def cancel_invoice(self, ref: str, invoice_id: int, reason: str) -> ProjectCard:
        """DOC-CANCEL: «Отменить счёт» этого проекта; причина — в журнал, оплаты и право — ERP."""
        card = await self.raw_card(ref)
        if all(i.id != invoice_id for i in card.invoices):
            raise not_found()
        await self._json(
            "POST", f"{API}/invoices/{invoice_id}/cancel/", json={"reason": reason.strip()}
        )
        return await self.card(ref)

    async def create_invoice(self, ref: str, body: InvoiceCreateIn) -> ProjectCard:
        """DOC-CANCEL: «Выставить счёт» вручную: одна строка «назначение — сумма».

        НДС (настройка компании), номер (редактор нумерации) и право — ERP. Счёт создаётся и сразу
        выставляется одним вызовом ERP (`issue: true`); не вышло (нет реквизитов) —
        ничего не создаётся, номер не тратится, ответ называет причину."""
        card = await self.raw_card(ref)
        if not card.can_create_invoice:
            raise PlatformError(
                "FORBIDDEN",
                "Выставлять счета может сотрудник с правом на счета, пока проект не выполнен.",
                status_code=403,
                source="erp",
                details={"reason": "invoice_create_not_allowed"},
                who_can=_names(card.who_can.create_invoice),
            )
        payload: dict[str, Any] = {
            "deal": card.deal_id,
            "issue": True,
            "lines": [
                {
                    "description": body.purpose.strip(),
                    "quantity": 1,
                    "unit_price_excl_vat": body.amount,
                }
            ],
        }
        if body.due_days is not None:
            payload["due_days"] = body.due_days
        created = await self._json(
            "POST", f"{API}/invoices/create-manual/", ok=(201,), json=payload
        )
        if not isinstance(created, dict) or not isinstance(created.get("id"), int):
            raise backend_unavailable("erp", "bad_response:invoice")
        return await self.card(ref)

    async def _issue_act(self, card: RawCard, confirmed: dict[str, str]) -> None:
        """Акт выпускается по самому свежему выставленному счёту проекта (статус и право — ERP)."""
        if card.act_blocker == "forbidden":
            raise PlatformError(
                "FORBIDDEN",
                "У вас нет права выпускать акты.",
                status_code=403,
                source="erp",
                details={"reason": "act_issue_not_allowed"},
                who_can=_names(card.who_can.issue_act),
            )
        if card.act_blocker == "act_exists":
            raise PlatformError(
                "CONFLICT",
                "Акт по этому проекту уже есть.",
                status_code=409,
                source="erp",
                details={"reason": "act_already_exists"},
            )
        if card.act_blocker == "not_delivered":
            raise PlatformError(
                "CONFLICT",
                "Акт выпускается после доставки: товар ещё не доставлен.",
                status_code=409,
                source="erp",
                details={"reason": "not_delivered"},
            )
        invoice = self._act_invoice(card)
        url = f"{API}/invoices/{invoice.id}/generate-act/"
        await self._json("POST", url, ok=(201,), json=confirmed)

    @staticmethod
    def _act_invoice(card: RawCard) -> Any:
        """Счёт, по которому выпускается акт: выставленный, последний; нет — 409 `no_invoice`."""
        issuable = [
            i for i in card.invoices if i.status in ("issued", "partial", "paid", "overdue")
        ]
        if not issuable:
            raise PlatformError(
                "CONFLICT",
                "Акт можно выпустить по выставленному счёту: счёта пока нет.",
                status_code=409,
                source="erp",
                details={"reason": "no_invoice"},
            )
        return max(issuable, key=lambda i: i.id)

    async def act_send_window(self, ref: str) -> dict[str, Any]:
        """Окно «Отправка» акта: у проекта без акта — по счёту, иначе по самому акту."""
        card = await self.raw_card(ref)
        if card.act is None:
            url = f"{API}/invoices/{self._act_invoice(card).id}/act-send-window/"
        else:
            url = f"{API}/acts/{card.act.id}/send-window/"
        return dict(await self._json("GET", url))

    async def act_scan(self, ref: str, content: bytes, content_type: str) -> ProjectCard:
        card = await self.raw_card(ref)
        if card.act is None:
            raise not_found()
        await self._json(
            "POST",
            f"{API}/acts/{card.act.id}/attach-scan/",
            content=content,
            content_type=content_type,
        )
        return await self.card(ref)

    async def mark_delivery(self, ref: str, content: bytes, content_type: str) -> ProjectCard:
        """«В пути» / «Доставлено» (L0-1): форма multipart как есть; поля, файл, переход и право
        `fulfillment.manage` проверяет ERP. Ответ ERP — обновлённая карточка."""
        card = await self.raw_card(ref)
        body = await self._json(
            "POST",
            f"{API}/projects/{card.deal_id}/delivery/",
            content=content,
            content_type=content_type,
        )
        return await self._with_logo(present(parse(RawCard, body, "project")))

    async def client_delivery(self, ref: str, content: bytes, content_type: str) -> ProjectCard:
        """«Клиент принял», «Претензия клиента», «Претензия закрыта» (КЛИЕНТ-ЗА-2): форма
        multipart как есть; источник, строки, итог и право `fulfillment.manage` проверяет ERP."""
        card = await self.raw_card(ref)
        body = await self._json(
            "POST",
            f"{API}/projects/{card.deal_id}/delivery-client/",
            content=content,
            content_type=content_type,
        )
        return await self._with_logo(present(parse(RawCard, body, "project")))

    async def act_accepted(self, ref: str, content: bytes, content_type: str) -> ProjectCard:
        """«Клиент принял» акт (КЛИЕНТ-ЗА-2): заметка или скан и источник; id акта — из карточки."""
        card = await self.raw_card(ref)
        if card.act is None:
            raise not_found()
        await self._json(
            "POST",
            f"{API}/acts/{card.act.id}/mark-accepted/",
            content=content,
            content_type=content_type,
        )
        return await self.card(ref)

    async def delivery_proof_path(self, ref: str) -> str:
        """Путь файла подтверждения доставки в ERP: id вложения — из карточки этого проекта."""
        card = await self.raw_card(ref)
        fulfillment = card.fulfillment
        if fulfillment is None or fulfillment.proof_attachment_id is None:
            raise not_found()
        return f"/api/v1/sourcing/attachments/{fulfillment.proof_attachment_id}/download/"

    async def file_path(self, ref: str, kind: str, doc_id: int, variant: str) -> str:
        """Путь файла в ERP: документ обязан быть в карточке этого проекта."""
        card = await self.raw_card(ref)
        if kind == "contract" and card.contract is not None and card.contract.id == doc_id:
            tails = {
                "pdf": "download-pdf",
                "scan": "download-signed",
                "docx": "download-docx",
                "remark": "download-remark",
            }
            ok = (
                variant in ("pdf", "docx")
                or (variant == "scan" and card.contract.has_scan)
                or (
                    variant == "remark"
                    and (shown := card.contract.remark or card.contract.agreed_remark) is not None
                    and shown.has_file
                )
            )
            tail = tails[variant]
            base = "contracts"
        elif kind == "act" and card.act is not None and card.act.id == doc_id:
            ok = variant == "pdf" or card.act.has_scan
            tail = "download-pdf" if variant == "pdf" else "download-signed"
            base = "acts"
        elif kind == "invoice" and variant == "pdf" and any(i.id == doc_id for i in card.invoices):
            ok, tail, base = True, "download-pdf", "invoices"
        else:
            raise not_found()
        if not ok:
            raise not_found()
        return f"{API}/{base}/{doc_id}/{tail}/"


# --- сборка ответов -------------------------------------------------------------------------------


def row(raw: RawRow) -> ProjectRow:
    return ProjectRow(
        number=project_number(raw),
        request_number=raw.request_number
        or project_number(raw),  # номер заявки — поле ERP, не номер проекта
        title=raw.title or raw.company_name or project_number(raw),
        client_name=raw.company_name,
        client_id=raw.company_id,
        is_test=raw.is_test,
        step=raw.step,
        client_status=raw.client_status,
        total=raw.total,
        due_date=raw.due_date,
        manager=raw.manager,
        responsible=raw.responsible,
        documents=raw.documents,
        problems=raw.problems,
        created_at=raw.created_at,
    )


def delivery_proof_url(number: str) -> str:
    return f"/api/v1/eds/projects/{number}/delivery/proof"


def _fulfillment(raw: RawCard, number: str) -> ProjectFulfillment | None:
    f = raw.fulfillment
    if f is None:
        return None
    has_proof = f.proof_attachment_id is not None
    return ProjectFulfillment(
        **f.model_dump(exclude={"proof_attachment_id", "proof_name"}),
        proof_name=(f.proof_name or None) if has_proof else None,
        proof_url=delivery_proof_url(number) if has_proof else None,
    )


def present(raw: RawCard) -> ProjectCard:
    base = row(raw).model_dump()
    return ProjectCard(
        **base,
        quote=raw.quote,
        contract=raw.contract,
        awaiting=raw.awaiting,
        who_can=raw.who_can,
        client_receives=raw.client_receives,
        can_create_contract=raw.can_create_contract,
        invoices=raw.invoices,
        cancelled_invoices=raw.cancelled_invoices,
        cancelled_acts=raw.cancelled_acts,
        can_create_invoice=raw.can_create_invoice,
        act=raw.act,
        act_blocker=raw.act_blocker,
        fulfillment=_fulfillment(raw, base["number"]),
        can_mark_delivery=raw.can_mark_delivery,
        delivery_wait=raw.delivery_wait,
        delivery_can_act=raw.delivery_can_act,
        delivery_order=raw.delivery_order,
        delivery_needs_contract=raw.delivery_needs_contract,
        delivery_closing=raw.delivery_closing,
        delivery_mark=raw.delivery_mark,
        shipment_trackings=raw.shipment_trackings,
        missing_items=raw.missing_items,
        delivery_lines=raw.delivery_lines,
        journal=raw.journal,
        do_not_work=raw.do_not_work,
    )

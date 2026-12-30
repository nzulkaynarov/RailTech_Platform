"""Статусы договора по SPEC-v3 §2.4 (D2-5): договор подписывают ВНЕ платформы, ERP фиксирует статусы и скан.

Подпись кликом (`[MANUAL_MODE]`) в Платформе не предлагается: договор уходит клиенту на согласование редакции, затем его
выставляют у оператора ЭДО, а после подписи обеими сторонами бухгалтер прикрепляет скан — и договор «Подписан».

Слова SPEC и коды ERP (строки словаря `ContractStatus` не переименовываются — на них стоят портал и шов):

| Слово SPEC (`contract_v3_status`) | Код ERP                    | Кто меняет                          |
|-----------------------------------|----------------------------|-------------------------------------|
| `project`                         | `DRAFT`, `PENDING_CLIENT`  | система (из КП), бухгалтер          |
| `client_agreed`                   | `PENDING_MANAGER`          | клиент (кабинет) или бухгалтер      |
| `issued_at_operator`              | `ISSUED_EXTERNAL`          | бухгалтер, директор (`contract.sign`) |
| `signed`                          | `SIGNED`                   | бухгалтер, директор (скан)          |
| `rejected`                        | `REJECTED`                 | бухгалтер (со слов клиента)         |
| `cancelled`                       | `CANCELLED`                | администратор                       |

`DRAFT` — проект не отправлен клиенту; `PENDING_CLIENT` — ушёл на согласование (так рождается договор после акцепта КП).
Допустимые переходы — таблица `TRANSITIONS`; любой другой — `CONTRACT_TRANSITION_NOT_ALLOWED` (HTTP 409). Права: подготовка
(`contract.manage`) — отправить, отметить согласие клиента, отклонить, вернуть в проект; подпись от компании
(`contract.sign`) — «выставлен у оператора» и скан. Проверка и во вьюхе (`required_permissions`), и здесь.

Каждый переход — в одной транзакции: строка договора под `select_for_update`, запись журнала (`ActivityLog`: кто, когда,
что, причина), событие шины `contract.status_changed`. Подписанный скан — PDF или изображение (сигнатура байтов,
`core.validators.validate_scan_upload`); «Подписан» закрывает договор для всех правок и, как раньше при подписи обеими
сторонами, ведёт сделку в `CLOSED_WON` (счёт на предоплату создаётся задачей `auto_invoice_on_closed_won`).
"""

from dataclasses import dataclass
from typing import Optional, Tuple

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from accounts.models import CustomUser
from core.validators import validate_scan_upload

from ..constants import ContractStatusCode as S
from ..models import ActivityLog, Contract
from .document_verification import revoke_verification
from .documents.contract_sheet import save_issue

#: Слово SPEC → коды ERP (обратное сопоставление — `contract_v3_status`).
V3_STATUS = {
    S.DRAFT: "project",
    S.PENDING_CLIENT: "project",
    S.PENDING_MANAGER: "client_agreed",
    S.ISSUED_EXTERNAL: "issued_at_operator",
    S.SIGNED: "signed",
    S.REJECTED: "rejected",
    S.CANCELLED: "cancelled",
}


@dataclass(frozen=True)
class Transition:
    """Один допустимый переход: из каких статусов ERP, в какой, под каким правом, нужна ли причина или файл."""

    action: str
    sources: frozenset
    target: str
    permission: str
    event_code: str
    title: str
    needs_reason: bool = False
    needs_file: bool = False
    #: Действие клиента записывает сотрудник (A2 волны 18a): канал и лицо со стороны клиента обязательны.
    needs_on_behalf: bool = False
    #: «Подписан обеими сторонами» нельзя отметить без нашей подписи (`manager_signed_at`): сначала подписывает компания.
    needs_our_signature: bool = False


TRANSITIONS = {
    t.action: t
    for t in (
        Transition(
            "send_to_client",
            frozenset({S.DRAFT}),
            S.PENDING_CLIENT,
            "contract.manage",
            "contract.sent_to_client",
            "Проект договора отправлен клиенту на согласование",
        ),
        Transition(
            "client_agreed",
            frozenset({S.PENDING_CLIENT}),
            S.PENDING_MANAGER,
            "contract.manage",
            "contract.client_agreed",
            "Редакция договора согласована клиентом",
            needs_on_behalf=True,
        ),
        Transition(
            "reject",
            frozenset({S.PENDING_CLIENT, S.PENDING_MANAGER, S.ISSUED_EXTERNAL}),
            S.REJECTED,
            "contract.manage",
            "contract.rejected",
            "Договор отклонён клиентом",
            needs_reason=True,
        ),
        Transition(
            "revise",
            frozenset({S.REJECTED}),
            S.DRAFT,
            "contract.manage",
            "contract.revised",
            "Проект договора возвращён в работу",
        ),
        Transition(
            "mark_issued",
            frozenset({S.PENDING_MANAGER}),
            S.ISSUED_EXTERNAL,
            "contract.sign",
            "contract.issued_external",
            "Договор выставлен у оператора",
        ),
        Transition(
            "attach_scan",
            frozenset({S.PENDING_MANAGER, S.ISSUED_EXTERNAL}),
            S.SIGNED,
            "contract.sign",
            "contract.scan_attached",
            "Прикреплён скан подписанного договора",
            needs_file=True,
            needs_our_signature=True,
        ),
        # ДП-1: «Отметить: подписан» заметкой, без скана (владелец 2026-11-25: скан ИЛИ заметка).
        Transition(
            "mark_signed",
            frozenset({S.PENDING_MANAGER, S.ISSUED_EXTERNAL}),
            S.SIGNED,
            "contract.sign",
            "contract.marked_signed",
            "Договор отмечен подписанным",
            needs_our_signature=True,
        ),
        # DOC-CANCEL: сотрудник отменяет договор, который ещё не подписан обеими сторонами (раньше — только админ).
        # Подписанный договор расторгается иначе (`force_cancel_contract`, администратор). Причина нужна для журнала.
        Transition(
            "withdraw",
            frozenset({S.DRAFT, S.PENDING_CLIENT, S.PENDING_MANAGER, S.ISSUED_EXTERNAL, S.REJECTED}),
            S.CANCELLED,
            "contract.manage",
            "contract.cancelled",
            "Договор отменён",
            needs_reason=True,
        ),
    )
}


#: ДП-1: «выставлен у оператора» больше не шаг пути (после согласования сразу «Ожидает подписания»); действие осталось
#: в таблице для прежних вызовов и договоров в этом статусе, но сотруднику не предлагается.
RETIRED_ACTIONS = frozenset({"mark_issued"})
#: Переходы в «Подписан» (скан или заметка): срок и событие «подписан» — одним и тем же крючком.
SIGNING_ACTIONS = frozenset({"attach_scan", "mark_signed"})


def _status_code(contract) -> Optional[str]:
    return contract.status.code if contract.status_id else None


def contract_v3_status(contract) -> str:
    """Слово статуса по SPEC-v3 §2.4; неизвестный или пустой код ERP — `project`."""
    return V3_STATUS.get(_status_code(contract) or "", "project")


def signed_by_us(contract) -> bool:
    """Наша подпись стоит: подпись уполномоченного из EDS или подпись от компании до отправки ставят `manager_signed_at`;
    новая редакция (`revise`) его сбрасывает. Единый факт для «отметить подписанным» (сервер, карточка, колокольчик)."""
    return contract.manager_signed_at is not None


def contract_sent_to_client(contract) -> bool:
    """Проект ушёл клиенту (всё, кроме `DRAFT`): клиенту он виден в портале."""
    return _status_code(contract) != S.DRAFT


def _remark_open(contract) -> bool:
    from .signing_outbound import remark_open

    return remark_open(contract)


def _applies(transition: Transition, code: str, contract) -> bool:
    """From its source statuses; «revise» also starts a new edition once the client's edition is accepted."""
    if code in transition.sources:
        return True
    if transition.action != "revise":
        return False
    from .signing_outbound import agreed_outside_the_text

    return agreed_outside_the_text(contract)


def allowed_actions(contract, user) -> list:
    """Действия, доступные сейчас ЭТОМУ пользователю: допустимы из текущего статуса и разрешены его правами.

    Единый источник для карточки проекта: страница не вычисляет сама, что можно (CONVENTIONS Платформы, правило 2).
    """
    code = _status_code(contract)
    actions = [
        t.action
        for t in TRANSITIONS.values()
        if _applies(t, code, contract)
        and may(user, t.permission)
        and is_staff(user)
        and t.action not in RETIRED_ACTIONS
        and (signed_by_us(contract) or not t.needs_our_signature)
    ]
    # Х-1 и ДОК-10: «Отправить клиенту» не предлагается, пока отправка ответит 409 (причина — `send_blocker`).
    if "send_to_client" in actions and send_blocker(contract) is not None:
        actions.remove("send_to_client")
    if "client_agreed" in actions and _remark_open(contract):
        actions.remove("client_agreed")
    return actions


def can_resend(contract, user) -> bool:
    """«Отправить повторно»: договор у клиента на согласовании — та же редакция тем же окном, статус не меняется."""
    return bool(_status_code(contract) == S.PENDING_CLIENT and is_staff(user) and may(user, "contract.manage"))


#: Причины блокировки отправки по правилам шаблона (ДОК-10); визы — коды `contract_visas` (Х-1).
TEMPLATE_BLOCKER_WORDS = {
    "CONTRACT_DEVIATION_PENDING": "Дополнительные условия ждут решения: отправить договор клиенту можно после него.",
    "CONTRACT_NEEDS_OUR_SIGNATURE": "Нужна наша подпись: по правилам компании договор уходит клиенту подписанным.",
}


def send_blocker(contract) -> Optional[dict]:
    """ЕДИНАЯ проверка «можно ли отправить договор клиенту» (`None` — можно) для всех путей: действие `send_to_client`,
    список действий, карточка проекта, «Мои задачи» и Платформа. Результат — `{code, message, missing, ...}`.

    Порядок и правила (ДОК-10 + Х-1, ADR-0025):

    1. договор по утверждённому шаблону без отступления визам не подчиняется (а): ему мешает только наша подпись,
       если компания её требует до отправки (`CONTRACT_NEEDS_OUR_SIGNATURE`);
    2. отступление ждёт решения — своя причина (в): `CONTRACT_DEVIATION_PENDING`;
    3. договор с одобренным отступлением и договор не из утверждённого шаблона (переходный режим, прежние) идут по
       маршруту виз (б): коды `visas_*` из `contract_visas.send_blocker`, недостающие визы названы словами;
    4. после виз — наша подпись, если компания требует её до отправки.
    """
    from . import contract_templates as templates
    from .contract_visas import _blocker
    from .contract_visas import send_blocker as visas_blocker

    def template_blocker(code: str) -> dict:
        return _blocker(code, TEMPLATE_BLOCKER_WORDS[code])

    if templates.terms_pending(contract):
        return _blocker("CONTRACT_DEVIATION_PENDING", templates.pending_words(contract))
    if contract.template_id is None:
        return visas_blocker(contract)  # переходный режим и прежние договоры: маршрут виз Х-1
    if templates.visas_required(contract):
        blocker = visas_blocker(contract)
        if blocker is not None:
            return blocker
    if templates.requires_our_signature(contract):
        return template_blocker("CONTRACT_NEEDS_OUR_SIGNATURE")
    return None


def drop_company_signature(contract, *, cause: str, comment: str) -> list:
    """Our signature does not pass to another edition: the signature, the stamp and the open request go together.
    Returns the fields to save."""
    contract.manager_signed_at = None
    contract.manager_signer = None
    fields = ["manager_signed_at", "manager_signer", *_drop_company_stamp(contract, cause)]
    _close_open_request(contract, comment)
    return fields


def _drop_company_stamp(contract, cause: str) -> list:
    """Х-1: «Доработать» — новая редакция, подписи компании на ней не остаётся.

    Иначе договор, подписанный директором до отправки и отклонённый клиентом, не проходит маршрут заново: «На подпись»
    отвечает `ALREADY_SIGNED`, а визы прежней подписи пропускали бы новую редакцию. Запрос подписи закрывается как
    устаревший, проверка по коду показывает «Отозван»; маршрут «визы → клиенту → подпись» идёт с начала. Подписант
    снимается и там, где кода нет (подпись до отправки, внесённый оригинал): иначе новая редакция называла бы его.
    """
    from integration.models import CommercialSigningRequest as Request

    if contract.verification_code:
        revoke_verification(contract.verification_code, cause)
    Request.objects.filter(kind="contract", object_id=contract.pk, status=Request.Status.SIGNED).update(
        status=Request.Status.STALE, comment=f"{cause}: подпись прежней редакции не переносится."
    )
    contract.verification_code = ""
    contract.signatory_name = ""
    contract.signatory_position = ""
    contract.signatory_basis = ""
    contract.signatory_basis_text = ""
    contract.signed_at = None
    return [
        "verification_code",
        "signatory_name",
        "signatory_position",
        "signatory_basis",
        "signatory_basis_text",
        "signed_at",
    ]


def _close_open_request(
    contract, comment: str = "Договор возвращён в работу: отправьте его на подпись заново."
) -> None:
    """The client declined before our signature: EDS closed its route on that status, so nobody would ever answer the open
    request and «На подпись» would say `ALREADY_REQUESTED` (SIGN-AGAIN-1)."""
    from integration.models import CommercialSigningRequest as Request

    Request.objects.filter(kind="contract", object_id=contract.pk, status=Request.Status.PENDING).update(
        status=Request.Status.STALE, comment=comment
    )


def is_staff(user) -> bool:
    from accounts.services.permissions import is_seller

    return bool(user is None or getattr(user, "is_superuser", False) or is_seller(user))


def may(user, permission: str) -> bool:
    """Право действовать от имени своей компании (администратор — всегда; `None` — внутренний вызов системы)."""
    if user is None:
        return True
    from accounts.services.permissions import member_has_permission
    from core.tenant import own_company_id

    return member_has_permission(user, own_company_id(), permission)


def _publish(contract, actor, *, reason: str = "") -> None:
    """Событие `contract.status_changed` в транзакции перехода (откат изменения — нет события)."""
    from integration.services import events

    events.publish_contract_status_changed(
        contract,
        contract_v3_status(contract),
        sent_to_client=contract_sent_to_client(contract),
        reason=reason or None,
        actor=events.build_actor(actor) if actor is not None else None,
    )


def publish_current_status(contract, actor=None, *, reason: str = "") -> None:
    """Публикует текущий статус договора: после создания и после переходов старых путей (подпись клиента в портале)."""
    _publish(contract, actor, reason=reason)


#: Как клиент сообщил о действии (тот же список, что у КП, `crm/services/quotes/on_behalf.py`).
ON_BEHALF_CHANNELS = ("phone", "email", "messenger", "in_person", "paper")


def _on_behalf_note(transition: Transition, channel: str, person: str) -> Tuple[Optional[dict], Optional[str]]:
    if not transition.needs_on_behalf:
        return None, None
    if channel not in ON_BEHALF_CHANNELS:
        return None, "CHANNEL_INVALID"
    person = (person or "").strip()
    if not person or len(person) > 200:
        return None, "COUNTERPARTY_PERSON_REQUIRED"
    return {"channel": channel, "counterparty_person": person}, None


def on_behalf_attribution(channel: str, person: str, occurred_on) -> Tuple[Optional[dict], Optional[str]]:
    """КЛИЕНТ-ЗАМЕЧАНИЯ: проверенная атрибуция записи «со слов клиента»: канал, кто у клиента, когда сообщил (не позже
    сегодня). Коды: `CHANNEL_INVALID`, `COUNTERPARTY_PERSON_REQUIRED`, `OCCURRED_ON_INVALID`, `OCCURRED_ON_IN_FUTURE`.
    """
    import datetime as dt

    if channel not in ON_BEHALF_CHANNELS:
        return None, "CHANNEL_INVALID"
    person = (person or "").strip()
    if not person or len(person) > 200:
        return None, "COUNTERPARTY_PERSON_REQUIRED"
    if not isinstance(occurred_on, dt.date):
        return None, "OCCURRED_ON_INVALID"
    if occurred_on > timezone.localdate():
        return None, "OCCURRED_ON_IN_FUTURE"
    return {"channel": channel, "person": person, "occurred_on": occurred_on}, None


def on_behalf_words(channel: str, person: str, occurred_on) -> str:
    """«телефон, Ли Вэй, 27.11.2026» — строка для журнала и уведомлений."""
    from supply.models import SOURCE_WORDS

    when = occurred_on.strftime("%d.%m.%Y") if occurred_on else ""
    return ", ".join(part for part in (SOURCE_WORDS.get(channel, channel), person, when) if part)


def _journal(
    contract, transition: Transition, actor, *, reason: str, note: str, before: str, on_behalf: Optional[dict] = None
) -> None:
    ActivityLog.objects.create(
        action=transition.title,
        detail=f"Договор {contract.number} / сделка #{contract.deal_id}",
        event_code=transition.event_code,
        event_params={
            "number": contract.number,
            "deal_id": contract.deal_id,
            "from": before,
            "to": _status_code(contract),
            **({"note": note} if note else {}),
            **({"on_behalf": on_behalf} if on_behalf else {}),
        },
        user=actor,
        level="WARNING" if transition.action in ("reject", "withdraw") else "INFO",
        entity_type="contract",
        entity_id=contract.id,
        reason=reason,
        deal=contract.deal,
        company_id=contract.deal.company_id,
    )


def _check_scan(file_obj) -> Optional[str]:
    if file_obj is None:
        return "SCAN_REQUIRED"
    try:
        validate_scan_upload(file_obj)
    except ValidationError:
        return "SCAN_INVALID"
    return None


#: Слова отказа «подписан без нашей подписи» (HTTP 409, поле `reason`).
OUR_SIGNATURE_WORDS = (
    "Договор ещё не подписан от компании: сначала подпись уполномоченного, затем отметка о подписи клиента."
)


@transaction.atomic
def apply_transition(
    contract_id: int,
    action: str,
    actor: Optional[CustomUser],
    *,
    reason: str = "",
    note: str = "",
    scan=None,
    channel: str = "",
    counterparty_person: str = "",
    send_token: Optional[str] = None,
) -> Tuple[Optional[Contract], Optional[str]]:
    """Перевести договор по действию `action` из `TRANSITIONS`; `(договор, None)` или `(None, код ошибки)`.

    Коды: `CONTRACT_NOT_FOUND`, `MEMBER_REQUIRED_FOR_ACTION` (нет права `contract.*` в своей компании),
    `CONTRACT_TRANSITION_NOT_ALLOWED` (статус не тот), `REASON_REQUIRED` (отклонение без причины), `SCAN_REQUIRED` и
    `SCAN_INVALID` (скан не приложен или не PDF/изображение, больше лимита, подделана сигнатура), `CHANNEL_INVALID` и
    `COUNTERPARTY_PERSON_REQUIRED` («Согласован клиентом» без канала или лица со стороны клиента, A2 волны 18a),
    `CONTRACT_VISAS_REQUIRED` (отправка клиенту до сбора виз, Х-1: HTTP 409, слова — `send_blocker`),
    `CONTRACT_OUR_SIGNATURE_REQUIRED` («подписан»/скан без нашей подписи: HTTP 409, слова — `OUR_SIGNATURE_WORDS`).
    """
    transition = TRANSITIONS.get(action)
    if transition is None:
        return None, "CONTRACT_TRANSITION_NOT_ALLOWED"
    # замок — отдельным запросом: с `select_related` строка, которую ждали, вернулась бы с прежним соединённым статусом
    Contract.objects.select_for_update().filter(pk=contract_id).values_list("pk", flat=True).first()
    contract = (
        Contract.objects.select_related("deal__company", "status", "currency", "quote").filter(pk=contract_id).first()
    )
    if contract is None:
        return None, "CONTRACT_NOT_FOUND"
    if not (is_staff(actor) and may(actor, transition.permission)):
        return None, "MEMBER_REQUIRED_FOR_ACTION"
    before = _status_code(contract) or ""
    if action == "send_to_client" and before == S.PENDING_CLIENT:
        return _resend(contract, actor, send_token)
    if not _applies(transition, before, contract) or (action == "client_agreed" and _remark_open(contract)):
        return None, "CONTRACT_TRANSITION_NOT_ALLOWED"
    if transition.needs_our_signature and not signed_by_us(contract):
        return None, "CONTRACT_OUR_SIGNATURE_REQUIRED"
    if action == "send_to_client":
        blocker = send_blocker(contract)  # одна проверка: шаблон (ДОК-10) и визы (Х-1)
        if blocker:
            return None, blocker["code"] if blocker["code"] in TEMPLATE_BLOCKER_WORDS else "CONTRACT_VISAS_REQUIRED"
        from . import outbox

        # OUTBOX: клиенту договор уходит только после подтверждения окна «Отправка»; автоматически (actor=None) — никогда
        if refusal := outbox.confirmed("contract", contract, send_token if actor is not None else None):
            return None, refusal
    reason = (reason or "").strip()
    note = (note or "").strip()
    if transition.needs_reason and not reason:
        return None, "REASON_REQUIRED"
    if action == "mark_signed" and not note:
        return None, "NOTE_REQUIRED"
    if transition.needs_file:
        error = _check_scan(scan)
        if error:
            return None, error
    on_behalf, error = _on_behalf_note(transition, channel, counterparty_person)
    if error:
        return None, error

    from integration.services import document_events, events

    was_sent = contract_sent_to_client(contract)
    now = timezone.now()
    fields = ["status", "updated_at"]
    with document_events.watch_document_issue(
        "contract", contract
    ):  # `document.created` — когда договор стал виден клиенту
        contract.status = _status_row(transition.target)
        if action == "client_agreed":
            contract.client_signed_at = now
            fields.append("client_signed_at")
        elif action == "revise":
            # Новая редакция: прежние подписи (клиента и продавца) не переносятся, факты листа берутся заново.
            contract.sheet_snapshot = None
            fields.append("sheet_snapshot")
            contract.client_signed_at = None
            contract.client_signer = None
            fields += ["client_signed_at", "client_signer"]
            fields += drop_company_signature(
                contract,
                cause="Новая редакция договора",
                comment="Договор возвращён в работу: отправьте его на подпись заново.",
            )
        elif action == "withdraw":
            # DOC-CANCEL: QR на PDF, который уже у клиента, не должен подтверждать отменённый договор.
            revoke_verification(contract.verification_code, "Договор отменён")
        elif action in SIGNING_ACTIONS:
            if action == "attach_scan":
                contract.signed_file = scan
                fields.append("signed_file")
            contract.manager_signed_at = now
            if contract.client_signed_at is None:
                contract.client_signed_at = now
                fields.append("client_signed_at")
            fields.append("manager_signed_at")
        if action == "revise":
            contract.save(update_fields=fields)  # back to a draft in work: the next issue takes its own facts
        else:
            save_issue(contract, fields)
    _journal(contract, transition, actor, reason=reason, note=note, before=before, on_behalf=on_behalf)
    _publish(contract, actor, reason=reason)
    if action == "send_to_client" and not was_sent:
        from . import outbox

        with outbox.permit("contract", contract.pk):
            _notify_sent(contract)
    if action in SIGNING_ACTIONS:
        from .contract_term import apply_at_signing

        # ДС-1: срок и последний день отказа из правила, до события «подписан». Срок считается в момент отметки
        # «подписан» — скан (`attach_scan`) или заметка (`mark_signed`, ДП-1): крючок один, другого места нет.
        apply_at_signing(contract)
        events.publish_contract_signed(contract, by="both", actor=events.build_actor(actor) if actor else None)
        _after_signed(contract)
    return contract, None


def _resend(contract, actor, send_token: Optional[str]):
    """Повтор отправки: только письмо и ссылка бота — без статуса, событий и нового файла."""
    from . import outbox
    from .document_letters import email_document

    if refusal := outbox.confirmed("contract", contract, send_token if actor is not None else None):
        return None, refusal
    contract.save(update_fields=["updated_at"])  # та же подпись окна второй раз не пройдёт (двойное нажатие)
    with outbox.permit("contract", contract.pk):
        email_document("contract", contract)
    return contract, None


def _status_row(code: str):
    from ..models import ContractStatus

    return ContractStatus.objects.get(code=code)


def _notify_sent(contract) -> None:
    from .contracts import _notify_contract_pending

    _notify_contract_pending(contract)


def _after_signed(contract) -> None:
    """Скан прикреплён: сделка → `CLOSED_WON` (запускает счёт на предоплату), уведомление сторонам, PDF не перерисовывается."""
    from .contracts import _finalize_if_signed

    if contract.supersedes_id:
        return  # новая редакция договора по уже выигранной сделке: стадию и счёт не повторяем
    _finalize_if_signed(contract)


@transaction.atomic
def create_project_contract(quote_id: int, actor: Optional[CustomUser], *, notes: str = ""):
    """«Сформировать проект договора» из принятого КП: договор в статусе `DRAFT`, клиенту не отправляется.

    Обёртка над `generate_contract_from_quote(send_to_client=False)`: те же проверки (сотрудник компании-владельца,
    КП принято — A7), тот же номер и PDF; отличие только в том, что отправляет клиенту бухгалтер отдельным
    действием.
    """
    from .contracts import generate_contract_from_quote

    return generate_contract_from_quote(quote_id, actor=actor, notes=notes, send_to_client=False)

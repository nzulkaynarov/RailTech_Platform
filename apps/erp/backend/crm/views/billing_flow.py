"""Действия сотрудника по договору и акту без подписи кликом (D2-5, SPEC-v3 §2.4): подмешиваются во вьюсеты биллинга.

Договор: `send-to-client`, `client-agreed`, `reject`, `revise`, `mark-issued`, `attach-scan` — переходы
`crm/services/contract_flow.py`. Акт: `attach-scan`, `record-return` — `crm/services/act_flow.py`. Объект берётся
`self.get_object()` (сужение по видимости и объектные права DRF), право на действие объявлено во вьюсете
(`required_permissions`) и проверяется ещё раз сервисом. Ошибка — `{"detail": "<CODE>"}` с кодом статуса из `_HTTP`.
"""

from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from core.permissions import require_action_right
from crm.serializers.projects import (
    ActAcceptedInSerializer,
    ActFlowSerializer,
    ActReturnInSerializer,
    ActScanInSerializer,
    ClientOnBehalfInSerializer,
    ContractConflictSerializer,
    ContractFlowSerializer,
    ContractOriginalInSerializer,
    ContractPaperSignersSerializer,
    ContractRecordRemarkInSerializer,
    ContractRemarkDecideInSerializer,
    ContractRemarkVoteInSerializer,
    ContractScanInSerializer,
    ContractTransitionInSerializer,
    OutboxWindowSerializer,
)
from crm.services import act_flow, contract_flow, contract_visas
from crm.views.request_body import invalid_body_response, is_object_body

_HTTP = {
    "CONTRACT_NOT_FOUND": 404,
    "MEMBER_REQUIRED_FOR_ACTION": 403,
    "CONTRACT_TRANSITION_NOT_ALLOWED": 409,
    "CONTRACT_VISAS_REQUIRED": 409,
    "CONTRACT_OUR_SIGNATURE_REQUIRED": 409,
    "CONTRACT_REMARK_OPEN": 409,
    # OBL-1: подписант оригинала и подписи от компании — из реестра полномочий EDS
    "SIGNER_REQUIRED": 400,
    "SIGNED_ON_INVALID": 400,
    "SIGNED_ON_IN_FUTURE": 400,
    "SIGNER_NOT_AUTHORIZED": 409,
    "SIGN_OURS_VISAS_PENDING": 409,  # SIGN-DEPUTY-3: the open request waits for visas
    "SIGNER_OWN_DEPUTY_VISA": 409,  # SIGN-DEPUTY-3: put a visa for the replaced person, may not sign it
    "SIGNING_REGISTRY_UNAVAILABLE": 424,  # не 5xx: реестр EDS недоступен, сам ERP работает
    "SIGNING_REGISTRY_NOT_CONFIGURED": 424,  # токен ERP → EDS не задан: нужна настройка, повтор не поможет
    "ACT_SIGN_NOT_ALLOWED": 409,
    # ДОК-10: что мешает отправить договор по шаблону клиенту
    "CONTRACT_DEVIATION_PENDING": 409,
    "CONTRACT_NEEDS_OUR_SIGNATURE": 409,
    # OUTBOX: отправка без подтверждённого окна «Отправка»
    "SEND_CONFIRMATION_REQUIRED": 409,
    "SEND_WINDOW_STALE": 409,
    "SEND_NOT_AVAILABLE": 409,
    # ДП-1: замечания контрагента
    "REMARK_NOT_OPEN": 409,
    "REMARK_FORBIDDEN": 403,
    "REMARK_DECISION_FORBIDDEN": 403,
    # КЛИЕНТ-ЗАМЕЧАНИЯ: записано со слов клиента
    "CONTRACT_REMARK_NOT_ALLOWED": 409,
    "REMARK_OPEN": 409,
    "TERM_NOT_SET": 409,
    "TERM_ALREADY_DECLINED": 409,
    "TERM_NOT_AUTO_RENEWING": 409,
    "TERM_NOTICE_PASSED": 409,
    "TERM_NOT_DECLINED": 409,
}
_ERRORS = {
    400: OpenApiResponse(
        description=(
            "REASON_REQUIRED / SCAN_REQUIRED / SCAN_INVALID / NO_FILE_PROVIDED / CHANNEL_INVALID / "
            "COUNTERPARTY_PERSON_REQUIRED / NOTE_REQUIRED / COMMENT_REQUIRED"
        )
    ),
    403: OpenApiResponse(description="MEMBER_REQUIRED_FOR_ACTION / ROLE_NOT_PERMITTED"),
    404: OpenApiResponse(description="Не найдено"),
    409: OpenApiResponse(
        ContractConflictSerializer,
        description=(
            "CONTRACT_TRANSITION_NOT_ALLOWED / ACT_SIGN_NOT_ALLOWED: статус не тот; CONTRACT_DEVIATION_PENDING / "
            "CONTRACT_NEEDS_OUR_SIGNATURE: договор по шаблону ещё нельзя отправить (ДОК-10); CONTRACT_OUR_SIGNATURE_REQUIRED: «подписан» или скан без нашей подписи (в теле `reason`); CONTRACT_VISAS_REQUIRED (Х-1): "
            "отправка договора клиенту до сбора виз — в теле `reason` (причина словами) и `missing` (роли без визы)"
        ),
    ),
}


_FIELD_CODES = {
    "channel": "CHANNEL_INVALID",
    "counterparty_person": "COUNTERPARTY_PERSON_REQUIRED",
    "occurred_on": "OCCURRED_ON_INVALID",
    "comment": "COMMENT_REQUIRED",
    "file": "FILE_INVALID",
}


def _first_error(body) -> str:
    """Код ошибки поля тела «со слов клиента» — те же слова, что у записей КЛИЕНТ-ЗА (`CHANNEL_INVALID`, …)."""
    for name in body.errors:
        return _FIELD_CODES.get(name, "VALIDATION_FAILED")
    return "VALIDATION_FAILED"


def _fail(error: str) -> Response:
    body = {"detail": str(error)}
    if getattr(error, "reason", ""):  # OBL-1: отказ по подписанту — причина словами (`Refusal.reason`)
        body["reason"] = error.reason
    return Response(body, status=_HTTP.get(str(error), 400))


class ContractFlowMixin:
    """Переходы статусов договора (`contract_flow.TRANSITIONS`)."""

    def _transition(self, request, pk, name: str, *, with_file: bool = False):
        contract = self.get_object()  # видимость и объектные права — до сервиса
        if not is_object_body(request):
            return invalid_body_response()
        body = (
            ContractScanInSerializer(data=request.data)
            if with_file
            else ContractTransitionInSerializer(data=request.data)
        )
        if not body.is_valid():
            return Response({"detail": "NO_FILE_PROVIDED" if with_file else "VALIDATION_FAILED"}, status=400)
        data = body.validated_data
        updated, error = contract_flow.apply_transition(
            contract.id,
            name,
            request.user,
            reason=data.get("reason", ""),
            note=data.get("note", ""),
            scan=data.get("file"),
            channel=data.get("channel", ""),
            counterparty_person=data.get("counterparty_person", ""),
            send_token=data.get("send_token"),
        )
        if error == contract_visas.VISAS_REQUIRED:
            blocker = contract_flow.send_blocker(contract) or {}
            return Response(
                {"detail": error, "reason": blocker.get("message", ""), "missing": blocker.get("missing", [])},
                status=409,
            )
        if error == "CONTRACT_OUR_SIGNATURE_REQUIRED":
            return Response({"detail": error, "reason": contract_flow.OUR_SIGNATURE_WORDS}, status=409)
        if error:
            return _fail(error)
        return Response(ContractFlowSerializer(updated, context=self.get_serializer_context()).data)

    @extend_schema(
        summary="Окно «Отправка» для договора: кому, как, от кого, на каком языке (OUTBOX)",
        responses={200: OutboxWindowSerializer, **_ERRORS},
        tags=["CRM"],
    )
    @action(detail=True, methods=["get"], url_path="send-window")
    def send_window(self, request, pk=None):
        from crm.constants import ContractStatusCode
        from crm.services import outbox

        contract = self.get_object()
        require_action_right(request.user, "contract.manage")
        if not (contract_flow.is_staff(request.user) and contract_flow.may(request.user, "contract.manage")):
            return _fail("MEMBER_REQUIRED_FOR_ACTION")
        # уже отправлен, подписан или отменён: действующей «Отправить» у такого договора нет
        if contract.status.code not in (ContractStatusCode.DRAFT, ContractStatusCode.PENDING_CLIENT):
            return Response({"detail": outbox.NOT_SENDABLE}, status=409)
        return Response(outbox.window("contract", contract))

    @extend_schema(
        summary="Отправить проект договора клиенту на согласование редакции (DRAFT → PENDING_CLIENT)",
        request=ContractTransitionInSerializer,
        responses={200: ContractFlowSerializer, **_ERRORS},
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="send-to-client")
    def send_to_client(self, request, pk=None):
        return self._transition(request, pk, "send_to_client")

    @extend_schema(
        summary="Отметить: редакция согласована клиентом (PENDING_CLIENT → PENDING_MANAGER)",
        request=ContractTransitionInSerializer,
        responses={200: ContractFlowSerializer, **_ERRORS},
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="client-agreed")
    def client_agreed(self, request, pk=None):
        return self._transition(request, pk, "client_agreed")

    @extend_schema(
        summary="Записать отклонение договора клиентом (→ REJECTED), причина обязательна",
        request=ContractTransitionInSerializer,
        responses={200: ContractFlowSerializer, **_ERRORS},
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="reject")
    def reject(self, request, pk=None):
        return self._transition(request, pk, "reject")

    @extend_schema(
        summary="Отменить договор, не подписанный обеими сторонами (→ CANCELLED), причина обязательна (DOC-CANCEL)",
        description=(
            "Для сотрудника с правом `contract.manage`; подписанный договор расторгается администратором "
            "(`force-cancel`). Отменённый договор уходит из карточки проекта, новый формируется из того же КП."
        ),
        request=ContractTransitionInSerializer,
        responses={200: ContractFlowSerializer, **_ERRORS},
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="withdraw")
    def withdraw(self, request, pk=None):
        return self._transition(request, pk, "withdraw")

    @extend_schema(
        summary="Вернуть отклонённый проект договора в работу (REJECTED → DRAFT)",
        request=ContractTransitionInSerializer,
        responses={200: ContractFlowSerializer, **_ERRORS},
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="revise")
    def revise(self, request, pk=None):
        return self._transition(request, pk, "revise")

    @extend_schema(
        summary="Отметить: договор выставлен у оператора ЭДО (PENDING_MANAGER → ISSUED_EXTERNAL)",
        request=ContractTransitionInSerializer,
        responses={200: ContractFlowSerializer, **_ERRORS},
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="mark-issued")
    def mark_issued(self, request, pk=None):
        return self._transition(request, pk, "mark_issued")

    @extend_schema(
        summary="Отметить: договор подписан, заметкой без скана (PENDING_MANAGER → SIGNED), ДП-1",
        description=(
            "Заметка обязательна: где и когда подписан, где оригинал. Срок договора считается в момент отметки; "
            "сделка уходит в `CLOSED_WON`, как при скане."
        ),
        request=ContractTransitionInSerializer,
        responses={200: ContractFlowSerializer, **_ERRORS},
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="mark-signed")
    def mark_signed(self, request, pk=None):
        return self._transition(request, pk, "mark_signed")

    @extend_schema(
        summary="Ответ ответственного на замечания контрагента: «Согласен» / «Не согласен» (ДП-1)",
        request=ContractRemarkVoteInSerializer,
        responses={200: ContractFlowSerializer, **_ERRORS},
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="remark-vote")
    def remark_vote(self, request, pk=None):
        from crm.services import contract_remarks

        contract = self.get_object()
        if not is_object_body(request):
            return invalid_body_response()
        body = ContractRemarkVoteInSerializer(data=request.data)
        if not body.is_valid():
            return Response({"detail": "VALIDATION_FAILED"}, status=400)
        updated, error = contract_remarks.vote(
            contract.id,
            request.user,
            agree=body.validated_data["agree"],
            comment=body.validated_data.get("comment", ""),
        )
        if error:
            return _fail(error)
        return Response(ContractFlowSerializer(updated, context=self.get_serializer_context()).data)

    @extend_schema(
        summary="Решение директора при разногласии по замечаниям: принять редакцию контрагента или ответить своей (ДП-1)",
        request=ContractRemarkDecideInSerializer,
        responses={200: ContractFlowSerializer, **_ERRORS},
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="remark-decide")
    def remark_decide(self, request, pk=None):
        from crm.services import contract_remarks

        contract = self.get_object()
        if not is_object_body(request):
            return invalid_body_response()
        body = ContractRemarkDecideInSerializer(data=request.data)
        if not body.is_valid():
            return Response({"detail": "VALIDATION_FAILED"}, status=400)
        updated, error = contract_remarks.decide(
            contract.id, request.user, accept=body.validated_data["accept"], text=body.validated_data.get("text", "")
        )
        if error:
            return _fail(error)
        return Response(ContractFlowSerializer(updated, context=self.get_serializer_context()).data)

    @extend_schema(
        summary="Записать замечания клиента к договору со слов (КЛИЕНТ-ЗАМЕЧАНИЯ)",
        description=(
            "Клиент без Кабинета сообщил замечания письмом, звонком или на бумаге — сотрудник с правом `contract.manage` "
            "вносит их с каналом, лицом у клиента и датой (не позже сегодня), при желании со своей редакцией клиента "
            "(DOCX или XLSX). Путь дальше тот же, что у «Есть замечания» из Кабинета: разбор, уведомление ответственным "
            "(«записал сотрудник: …»), их ответы и решение директора. Только пока договор у клиента (409 "
            "`CONTRACT_REMARK_NOT_ALLOWED`) и нет замечаний на согласовании (409 `REMARK_OPEN`). Multipart или JSON."
        ),
        request={"multipart/form-data": ContractRecordRemarkInSerializer},
        responses={200: ContractFlowSerializer, **_ERRORS},
        tags=["CRM"],
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="record-remark",
        parser_classes=[MultiPartParser, FormParser, JSONParser],
    )
    def record_remark(self, request, pk=None):
        from crm.services import contract_remarks

        contract = self.get_object()
        body = ContractRecordRemarkInSerializer(data=request.data)
        if not body.is_valid():
            return Response({"detail": _first_error(body)}, status=400)
        data = body.validated_data
        _, error = contract_remarks.staff_record_remark(
            contract.id,
            request.user,
            channel=data["channel"],
            person=data["counterparty_person"],
            occurred_on=data["occurred_on"],
            comment=data["comment"],
            upload=request.FILES.get("file"),
        )
        if error:
            return _fail(error)
        return Response(ContractFlowSerializer(self.get_object(), context=self.get_serializer_context()).data)

    @extend_schema(
        summary="Записать отказ клиента от продления со слов (КЛИЕНТ-ЗАМЕЧАНИЯ)",
        description=(
            "Клиент без Кабинета отказался от продления письмом, звонком или на бумаге: сотрудник с правом "
            "`contract.manage` записывает отказ с каналом, лицом у клиента и датой. Правила срока те же, что у отказа из "
            "Кабинета (до последнего дня отказа; 409 `TERM_NOTICE_PASSED`, `TERM_ALREADY_DECLINED`, "
            "`TERM_NOT_AUTO_RENEWING`)."
        ),
        request=ClientOnBehalfInSerializer,
        responses={200: ContractFlowSerializer, **_ERRORS},
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="record-client-decline")
    def record_client_decline(self, request, pk=None):
        return self._record_client_renewal(request, decline=True)

    @extend_schema(
        summary="Записать, что клиент вернул продление, со слов (КЛИЕНТ-ЗАМЕЧАНИЯ)",
        description=(
            "Клиент без Кабинета попросил снять свой отказ от продления: сотрудник с правом `contract.manage` записывает "
            "это с каналом, лицом и датой, пока срок отказа не вышел (409 `TERM_NOTICE_PASSED`; отказа нет или его сделала "
            "компания — 409 `TERM_NOT_DECLINED`)."
        ),
        request=ClientOnBehalfInSerializer,
        responses={200: ContractFlowSerializer, **_ERRORS},
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="record-client-restore")
    def record_client_restore(self, request, pk=None):
        return self._record_client_renewal(request, decline=False)

    def _record_client_renewal(self, request, *, decline: bool):
        from crm.services import contract_term

        contract = self.get_object()
        body = ClientOnBehalfInSerializer(data=request.data)
        if not body.is_valid():
            return Response({"detail": _first_error(body)}, status=400)
        data = body.validated_data
        _, error = contract_term.record_client_renewal(
            contract.id,
            request.user,
            decline=decline,
            channel=data["channel"],
            person=data["counterparty_person"],
            occurred_on=data["occurred_on"],
        )
        if error:
            return _fail(error)
        return Response(ContractFlowSerializer(self.get_object(), context=self.get_serializer_context()).data)

    @extend_schema(
        summary="Прикрепить скан подписанного договора (PENDING_MANAGER или ISSUED_EXTERNAL → SIGNED)",
        description=(
            "PDF или изображение (jpg, png, webp) до 20 МБ; сигнатура байтов должна совпадать с расширением. Договор "
            "становится «Подписан», сделка уходит в `CLOSED_WON` — задача создаёт черновик счёта на предоплату."
        ),
        request={"multipart/form-data": ContractScanInSerializer},
        responses={200: ContractFlowSerializer, **_ERRORS},
        tags=["CRM"],
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="attach-scan",
        parser_classes=[MultiPartParser, FormParser],
    )
    def attach_scan(self, request, pk=None):
        return self._transition(request, pk, "attach_scan", with_file=True)

    @extend_schema(
        summary="Внести подписанный на бумаге оригинал: скан, подписант из реестра полномочий EDS, дата (OBL-1)",
        description=(
            "Скан с обеими подписями, подписант от нашей стороны — `signer_crm_user_id` (с учётной записью) или "
            "`signer_person_id` (без неё), строго из реестра полномочий EDS на вид «договор» и сумму договора, и дата "
            "подписания. Договор становится «Подписан», сделка — выиграна. Визы не блокируют: если не собраны, это "
            "видно в карточке и журнале. Нажавший пишется как «кто внёс». Отказы: `SIGNER_REQUIRED`, "
            "`SIGNER_NOT_AUTHORIZED` и `SIGNER_OWN_DEPUTY_VISA` (в теле `reason`), `SIGNING_REGISTRY_UNAVAILABLE` (424), `SIGNED_ON_INVALID`, "
            "`SIGNED_ON_IN_FUTURE`, `SCAN_REQUIRED`, `SCAN_INVALID`, `CONTRACT_TRANSITION_NOT_ALLOWED`, "
            "`CONTRACT_REMARK_OPEN` (замечания клиента ещё не решены)."
        ),
        request={"multipart/form-data": ContractOriginalInSerializer},
        responses={200: ContractFlowSerializer, **_ERRORS},
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="record-original", parser_classes=[MultiPartParser, FormParser])
    def record_original(self, request, pk=None):
        from crm.services import contract_original

        contract = self.get_object()
        body = ContractOriginalInSerializer(data=request.data)
        if not body.is_valid():
            # ошибка называет своё поле: скан, дата или подписант — а не «дата» на всё
            fields = set(body.errors)
            if "file" in fields:
                return _fail("NO_FILE_PROVIDED")
            if "signed_on" in fields:
                return _fail("SIGNED_ON_INVALID")
            if fields & {"signer_crm_user_id", "signer_person_id"}:
                return _fail("SIGNER_REQUIRED")
            return _fail("VALIDATION_FAILED")
        data = body.validated_data
        updated, error = contract_original.record_original(
            contract.id,
            request.user,
            scan=data["file"],
            signer={"crm_user_id": data.get("signer_crm_user_id"), "erp_person_id": data.get("signer_person_id")},
            signed_on=data["signed_on"],
        )
        if error:
            return _fail(error)
        return Response(ContractFlowSerializer(updated, context=self.get_serializer_context()).data)

    @extend_schema(
        summary="Кто вправе подписать этот договор от нас: из реестра полномочий EDS (OBL-1)",
        description="Уполномоченные на вид «договор» и сумму договора сегодня: с учётной записью и без неё.",
        responses={200: ContractPaperSignersSerializer, **_ERRORS},
        tags=["CRM"],
    )
    @action(detail=True, methods=["get"], url_path="paper-signers")
    def paper_signers(self, request, pk=None):
        from crm.services import contract_original
        from crm.services.contract_flow import is_staff, may

        # список уполномоченных — не для покупателя сделки и не для сотрудника без права подписи: проверка до объекта
        if not (is_staff(request.user) and may(request.user, "contract.sign")):
            return Response({"detail": "MEMBER_REQUIRED_FOR_ACTION"}, status=403)
        signers, error = contract_original.list_signers(self.get_object())
        if error:
            return _fail(error)
        return Response({"signers": signers})


class ActFlowMixin:
    """Скан подписанного акта и возврат, записанные сотрудником (`act_flow`)."""

    @extend_schema(
        summary="Прикрепить скан подписанного акта (ISSUED → SIGNED)",
        description="PDF или изображение (jpg, png, webp) до 20 МБ. Акт становится «Подписан (скан)»; публикуется `act.accepted`.",
        request={"multipart/form-data": ActScanInSerializer},
        responses={200: ActFlowSerializer, **_ERRORS},
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="attach-scan", parser_classes=[MultiPartParser, FormParser])
    def attach_scan(self, request, pk=None):
        act = self.get_object()
        body = ActScanInSerializer(data=request.data)
        if not body.is_valid():
            return Response({"detail": "NO_FILE_PROVIDED"}, status=400)
        updated, error = act_flow.attach_act_scan(act.id, request.user, body.validated_data["file"])
        if error:
            return _fail(error)
        return Response(ActFlowSerializer(updated, context=self.get_serializer_context()).data)

    @extend_schema(
        summary="Клиент принял акт: заметка или скан и источник (ISSUED → SIGNED)",
        description=(
            "Сотрудник записывает приёмку акта клиентом со слов клиента: канал, кто со стороны клиента, дата и заметка "
            "или скан (одно из двух). Последствия те же, что при приёмке в кабинете. Право `fulfillment.act`."
        ),
        request={"multipart/form-data": ActAcceptedInSerializer},
        responses={200: ActFlowSerializer, **_ERRORS},
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="mark-accepted", parser_classes=[MultiPartParser, FormParser])
    def mark_accepted(self, request, pk=None):
        act = self.get_object()
        data = request.data
        updated, error = act_flow.mark_act_accepted(
            act.id,
            request.user,
            channel=_text(data, "channel"),
            counterparty_person=_text(data, "counterparty_person"),
            occurred_on=_text(data, "occurred_on"),
            note=_text(data, "note"),
            scan=request.FILES.get("file"),
        )
        if error:
            return _fail(error)
        return Response(ActFlowSerializer(updated, context=self.get_serializer_context()).data)

    @extend_schema(
        summary="Записать возврат акта заказчиком (ISSUED → DRAFT с причиной)",
        request=ActReturnInSerializer,
        responses={200: ActFlowSerializer, **_ERRORS},
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="record-return")
    def record_return(self, request, pk=None):
        act = self.get_object()
        if not is_object_body(request):
            return invalid_body_response()
        body = ActReturnInSerializer(data=request.data)
        if not body.is_valid():
            return Response({"detail": "REASON_REQUIRED"}, status=400)
        updated, error = act_flow.record_act_return(act.id, request.user, body.validated_data["reason"])
        if error:
            return _fail(error)
        return Response(ActFlowSerializer(updated, context=self.get_serializer_context()).data)


def _text(data, name: str) -> str:
    value = data.get(name)
    return value if isinstance(value, str) else ""


__all__ = ["ActFlowMixin", "ContractFlowMixin"]

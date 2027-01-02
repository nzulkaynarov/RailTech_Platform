"""Расчёт по заявке для Платформы (D2-1, SPEC-v3 §7.4): `/api/v1/calc/*`.

Тонкие обёртки (CONVENTIONS.md §5, Rule 8): проверить тело → вызвать одну функцию `crm.services.calculation` → вернуть.
Право на мутацию объявлено на вьюхе (`RoleGatedViewMixin`), зону строки и прочие правила решает сервис; отказ сервиса —
`{"detail": "<CODE>"}` со статусом из `CalcError`.
"""

import uuid

from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core.permissions import READ_OPEN, SELF_SERVICE, RoleGatedViewMixin

from ..serializers.calc import (
    CalcCatalogSerializer,
    CalcCloseInSerializer,
    CalcCloseReasonListSerializer,
    CalcContactInSerializer,
    CalcCopyInSerializer,
    CalcCopyResultSerializer,
    CalcDealRefListSerializer,
    CalcErrorSerializer,
    CalcExecutorInSerializer,
    CalcExecutorOptionListSerializer,
    CalcJobSerializer,
    CalcLinePatchSerializer,
    CalcLinesCreatedSerializer,
    CalcLinesInSerializer,
    CalcLostInSerializer,
    CalcOrphanListSerializer,
    CalcParseInSerializer,
    CalcParseRequestFileStateSerializer,
    CalcPreviousListSerializer,
    CalcRemindedSerializer,
    CalcRequestCardSerializer,
    CalcReviseInSerializer,
    CalcSheetSerializer,
    CalcTaskListSerializer,
    CalcTermsPatchSerializer,
    CalcWithdrawInSerializer,
    CalcZoneCandidateListSerializer,
    CalcZoneExecutorInSerializer,
    RequestIntakeSerializer,
)
from ..services import calc_waiting, calc_zone_executor
from ..services import calculation as calc
from ..services.calculation import CalcError, LineInput
from ..services.request_executor import executor_options, hand_over
from ..services.user_handover import list_orphans

TAGS = ["Calc"]
ERRORS = {
    400: OpenApiResponse(CalcErrorSerializer, description="Тело не прошло проверку или отказ правила строки"),
    403: OpenApiResponse(CalcErrorSerializer, description="Нет права (зона строки, роль) или не сотрудник"),
    404: OpenApiResponse(CalcErrorSerializer, description="Заявки, задания расчёта или строки нет"),
    409: OpenApiResponse(
        CalcErrorSerializer, description="Состояние не позволяет (КП не черновик, нет виз, ИИ выключен)"
    ),
}
READ_ERRORS = {403: ERRORS[403], 404: ERRORS[404]}
VISA_ZONES = ("quote.visa_goods", "quote.visa_services")


def _fail(exc: CalcError) -> Response:
    return Response({"detail": exc.code, **exc.extra}, status=exc.status)


def _invalid(serializer) -> Response:
    return Response({"detail": "VALIDATION_FAILED", **serializer.errors}, status=status.HTTP_400_BAD_REQUEST)


class CalcTaskListView(APIView):
    """GET /api/v1/calc/tasks/ — «Заявки в расчёте» (и «Мои расчёты» с `mine=1`)."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="calc_tasks_list",
        summary="Заявки с заданием расчёта",
        tags=TAGS,
        parameters=[
            OpenApiParameter("mine", bool, description="Только где сотрудник — исполнитель резолюции"),
            OpenApiParameter("scope", str, enum=["open", "all"], description="open — стадии расчёта; all — все"),
            OpenApiParameter(
                "state",
                str,
                enum=["open", "closed", "all"],
                description="ЗАЯВ-1: реестр заявок — в работе, закрытые (КП ушло, проект, отказ), все; с ним приходит `count`",
            ),
            OpenApiParameter("q", str, description="Поиск: номер, клиент, тема, письмо, текст заявки"),
            OpenApiParameter("limit", int, description="Размер страницы (до 200); с `state`"),
            OpenApiParameter("offset", int, description="Сколько строк пропустить; с `state`"),
            OpenApiParameter(
                "with",
                str,
                enum=["orphans"],
                description="Добавить заявки без действующего ответственного (`/calc/orphans/`) тем же запросом",
            ),
        ],
        responses={200: CalcTaskListSerializer, 403: ERRORS[403]},
    )
    def get(self, request):
        mine = str(request.query_params.get("mine", "")).lower() in ("1", "true", "yes")
        scope = "all" if request.query_params.get("scope") == "all" else "open"
        state = request.query_params.get("state")
        try:
            extra = {}
            if request.query_params.get("with") == "orphans":
                extra["orphans"] = list_orphans(request.user)
            if state is None:
                return Response({"results": calc.list_tasks(request.user, mine=mine, scope=scope), **extra})
            params = request.query_params
            limit = int(params["limit"]) if str(params.get("limit", "")).isdigit() else calc.MAX_ROWS
            offset = int(params["offset"]) if str(params.get("offset", "")).isdigit() else 0
            rows, total = calc.list_tasks_page(
                request.user, mine=mine, state=state, q=params.get("q", ""), limit=limit, offset=offset
            )
        except CalcError as exc:
            return _fail(exc)
        return Response({"results": rows, "count": total, **extra})


class RequestIntakeView(APIView):
    """GET /api/v1/calc/request-intake/ — режим «Резолюция перед расчётом» для формы «Создать заявку» (РЕЗ-1).

    Читает любой сотрудник-продавец: настройки компании ему недоступны, а форма должна честно сказать, что будет дальше.
    """

    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="calc_request_intake",
        summary="Что будет с заявкой сотрудника: резолюция или сразу расчёт",
        tags=TAGS,
        responses={200: RequestIntakeSerializer, 403: ERRORS[403]},
    )
    def get(self, request):
        from ..services import request_resolution

        try:
            calc._require_staff(request.user)
        except CalcError as exc:
            return _fail(exc)
        return Response(request_resolution.intake_info(request.user))


class CalcDealRefsView(APIView):
    """GET /api/v1/calc/deals/[?number=] — лёгкий справочник заявок с заданием расчёта (id, номер, создана, стадия)."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="calc_deal_refs",
        summary="Заявки с заданием расчёта: id, номер, дата создания, стадия",
        tags=TAGS,
        parameters=[
            OpenApiParameter(
                "number",
                str,
                required=False,
                description="Отбор по номеру ЗВ/ПР (`ЗВ-2026-104`, `zv 2026 104`): один NNN года, префикс не важен",
            ),
            OpenApiParameter("any", bool, required=False, description="Не только заявки с заданием расчёта"),
        ],
        responses={200: CalcDealRefListSerializer, 403: ERRORS[403]},
    )
    def get(self, request):
        try:
            any_request = str(request.query_params.get("any", "")).lower() in ("1", "true", "yes")
            rows = calc.deal_refs(request.user, request.query_params.get("number", ""), any_request=any_request)
            return Response({"results": rows})
        except CalcError as exc:
            return _fail(exc)


class CalcSheetView(APIView):
    """GET /api/v1/calc/<deal_id>/ — экран расчёта по заявке."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="calc_sheet",
        summary="Расчёт по заявке",
        tags=TAGS,
        responses={200: CalcSheetSerializer, **READ_ERRORS},
    )
    def get(self, request, deal_id: int):
        try:
            return Response(calc.sheet(deal_id, request.user))
        except CalcError as exc:
            return _fail(exc)


class CalcStartView(RoleGatedViewMixin, APIView):
    """POST /api/v1/calc/<deal_id>/start/ — черновик КП расчёта из строк заявки (повтор — без изменений)."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "quote.build"}

    @extend_schema(
        operation_id="calc_start",
        summary="Начать расчёт: черновик КП из строк заявки",
        tags=TAGS,
        request=None,
        responses={200: CalcSheetSerializer, **ERRORS},
    )
    def post(self, request, deal_id: int):
        try:
            return Response(calc.start(deal_id, request.user))
        except CalcError as exc:
            return _fail(exc)


class CalcLinesView(RoleGatedViewMixin, APIView):
    """POST /api/v1/calc/<deal_id>/lines/ — добавить строки (вручную или подтверждённое предложение ИИ-разбора)."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "quote.build"}

    @extend_schema(
        operation_id="calc_lines_add",
        summary="Добавить строки в расчёт",
        tags=TAGS,
        request=CalcLinesInSerializer,
        responses={201: CalcLinesCreatedSerializer, **ERRORS},
    )
    def post(self, request, deal_id: int):
        serializer = CalcLinesInSerializer(data=request.data)
        if not serializer.is_valid():
            return _invalid(serializer)
        rows = [LineInput(**row) for row in serializer.validated_data["lines"]]
        try:
            return Response(
                calc.add_lines(deal_id, request.user, rows, import_id=serializer.validated_data["import_id"]),
                status=status.HTTP_201_CREATED,
            )
        except CalcError as exc:
            return _fail(exc)


class CalcLineView(RoleGatedViewMixin, APIView):
    """PATCH/DELETE /api/v1/calc/<deal_id>/lines/<item_id>/ — правка и удаление строки (зона строки — в сервисе)."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"PATCH": "quote.build", "DELETE": "quote.build"}

    @extend_schema(
        operation_id="calc_line_update",
        summary="Изменить строку расчёта (виза строки снимается)",
        tags=TAGS,
        request=CalcLinePatchSerializer,
        responses={200: CalcSheetSerializer, **ERRORS},
    )
    def patch(self, request, deal_id: int, item_id: int):
        serializer = CalcLinePatchSerializer(data=request.data, partial=True)
        if not serializer.is_valid():
            return _invalid(serializer)
        try:
            return Response(calc.update_line(deal_id, item_id, request.user, dict(serializer.validated_data)))
        except CalcError as exc:
            return _fail(exc)

    @extend_schema(
        operation_id="calc_line_delete",
        summary="Удалить строку расчёта",
        tags=TAGS,
        responses={200: CalcSheetSerializer, **ERRORS},
    )
    def delete(self, request, deal_id: int, item_id: int):
        try:
            return Response(calc.delete_line(deal_id, item_id, request.user))
        except CalcError as exc:
            return _fail(exc)


class CalcLineVisaView(RoleGatedViewMixin, APIView):
    """POST /api/v1/calc/<deal_id>/lines/<item_id>/visa/ — «Подтвердить» строку (право зоны строки)."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": VISA_ZONES}

    @extend_schema(
        operation_id="calc_line_sign",
        summary="Виза строки расчёта по её зоне",
        tags=TAGS,
        request=None,
        responses={200: CalcSheetSerializer, **ERRORS},
    )
    def post(self, request, deal_id: int, item_id: int):
        try:
            return Response(calc.sign_line(deal_id, item_id, request.user))
        except CalcError as exc:
            return _fail(exc)


class CalcTermsView(RoleGatedViewMixin, APIView):
    """PATCH /api/v1/calc/<deal_id>/terms/ — условия КП: оплата, срок действия, срок поставки (FR-16)."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"PATCH": "quote.build"}

    @extend_schema(
        operation_id="calc_terms_update",
        summary="Изменить условия КП (черновик)",
        tags=TAGS,
        request=CalcTermsPatchSerializer,
        responses={200: CalcSheetSerializer, **ERRORS},
    )
    def patch(self, request, deal_id: int):
        serializer = CalcTermsPatchSerializer(data=request.data, partial=True)
        if not serializer.is_valid():
            return _invalid(serializer)
        try:
            return Response(calc.update_terms(deal_id, request.user, dict(serializer.validated_data)))
        except CalcError as exc:
            return _fail(exc)


class CalcPreviousView(APIView):
    """GET /api/v1/calc/<deal_id>/previous/ — прошлые расчёты того же клиента (план 1.5)."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="calc_previous_list",
        summary="Прошлые расчёты клиента для «Как в прошлой заявке»",
        tags=TAGS,
        responses={200: CalcPreviousListSerializer, **ERRORS},
    )
    def get(self, request, deal_id: int):
        try:
            return Response({"results": calc.previous_calcs(deal_id, request.user)})
        except CalcError as exc:
            return _fail(exc)


class CalcCopyView(RoleGatedViewMixin, APIView):
    """POST /api/v1/calc/<deal_id>/copy/ — «Как в прошлой заявке»: состав прошлого расчёта, цены сегодняшние (план 1.5)."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "quote.build"}

    @extend_schema(
        operation_id="calc_copy",
        summary="Скопировать состав прошлого расчёта клиента",
        tags=TAGS,
        request=CalcCopyInSerializer,
        responses={201: CalcCopyResultSerializer, **ERRORS},
    )
    def post(self, request, deal_id: int):
        serializer = CalcCopyInSerializer(data=request.data)
        if not serializer.is_valid():
            return _invalid(serializer)
        try:
            result = calc.copy_lines(deal_id, request.user, serializer.validated_data["from_deal_id"])
        except CalcError as exc:
            return _fail(exc)
        return Response(result, status=status.HTTP_201_CREATED)


class CalcReadyView(RoleGatedViewMixin, APIView):
    """POST /api/v1/calc/<deal_id>/ready/ — «Расчёт готов → черновик КП директору»."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "quote.build"}

    @extend_schema(
        operation_id="calc_ready",
        summary="Расчёт готов: КП на одобрение директору (все строки завизированы)",
        tags=TAGS,
        request=None,
        responses={200: CalcSheetSerializer, **ERRORS},
    )
    def post(self, request, deal_id: int):
        try:
            return Response(calc.mark_ready(deal_id, request.user))
        except CalcError as exc:
            return _fail(exc)
        except ValueError as exc:  # request_director_approval: КП без клиента
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)


class CalcNewVersionView(RoleGatedViewMixin, APIView):
    """POST /api/v1/calc/<deal_id>/new-version/ — клиент отклонил КП: черновик новой версии, расчёт снова открыт."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "quote.build"}

    @extend_schema(
        operation_id="calc_new_version",
        summary="Новая версия КП после отказа клиента (D26G-3)",
        tags=TAGS,
        request=None,
        responses={200: CalcSheetSerializer, **ERRORS},
    )
    def post(self, request, deal_id: int):
        try:
            return Response(calc.new_version(deal_id, request.user))
        except CalcError as exc:
            return _fail(exc)


class CalcWithdrawView(RoleGatedViewMixin, APIView):
    """POST /api/v1/calc/<deal_id>/withdraw/ — «Отозвать и исправить»: мы отзываем отправленное КП, расчёт открыт заново."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "quote.build"}

    @extend_schema(
        operation_id="calc_withdraw",
        summary="Отозвать отправленное КП и открыть новую версию (QUOTE-WITHDRAW-REVISE)",
        description="КП ждёт решения клиента (ссылка действует или уже отозвана). Версия остаётся в истории «Отозвано "
        "нами» с причиной; ссылки клиента перестают открываться, резервы снимаются, заявка возвращается в расчёт, "
        "открывается черновик версии +1. Письмо клиенту не уходит. Причина обязательна (400 `REASON_REQUIRED`); КП "
        "не ждёт решения клиента (принято, отклонено, закрыто, не последняя версия) — 409 `QUOTE_NOT_AWAITING_CLIENT`.",
        tags=TAGS,
        request=CalcWithdrawInSerializer,
        responses={200: CalcSheetSerializer, **ERRORS},
    )
    def post(self, request, deal_id: int):
        serializer = CalcWithdrawInSerializer(data=request.data)
        if not serializer.is_valid():
            return _invalid(serializer)
        data = serializer.validated_data
        try:
            return Response(calc.withdraw_and_revise(deal_id, request.user, data["reason"], data["quote_id"]))
        except CalcError as exc:
            return _fail(exc)


class CalcZoneCandidatesView(APIView):
    """GET /api/v1/calc/<deal_id>/zones/<zone>/candidates/ — кого можно назначить на свободную зону (ZONE-EXEC-1)."""

    permission_classes = [IsAuthenticated]
    # Читается не по праву области, а по роли `deal.assign` (как само назначение) — решает сервис
    read_area = READ_OPEN

    @extend_schema(
        operation_id="calc_zone_candidates",
        summary="Кого можно назначить исполнителем зоны расчёта",
        description="Только держателю `deal.assign`. Действующие держатели права зоны по роли, известные CRM.",
        tags=TAGS,
        responses={200: CalcZoneCandidateListSerializer, **READ_ERRORS},
    )
    def get(self, request, deal_id: int, zone: str):
        try:
            return Response({"results": calc_zone_executor.list_candidates(deal_id, zone, request.user)})
        except CalcError as exc:
            return _fail(exc)


class CalcZoneExecutorView(RoleGatedViewMixin, APIView):
    """POST /api/v1/calc/<deal_id>/zones/<zone>/executor/ — «Взять расчёт» и «Назначить исполнителя» (ZONE-EXEC-1)."""

    permission_classes = [IsAuthenticated]
    # Берёт держатель права зоны, называет другого держатель `deal.assign` — решает сервис, не одно право.
    required_permissions = {"POST": SELF_SERVICE}

    @extend_schema(
        operation_id="calc_zone_executor_set",
        summary="Взять расчёт свободной зоны или назначить её исполнителя",
        description="Без `executor` (или свой id) — взять самому: нужно право зоны. Чужой id — нужно `deal.assign`, а у "
        "названного право зоны. Повтор того, что уже есть, — 200 без записей. Отказы: 409 `ZONE_TAKEN` (`executor`), "
        "`ZONE_ALREADY_SIGNED`, `ZONE_REQUEST_CLOSED`, `ZONE_NOT_NEEDED`; 400 `ZONE_CANDIDATE_NOT_ELIGIBLE`.",
        tags=TAGS,
        request=CalcZoneExecutorInSerializer,
        responses={200: CalcSheetSerializer, **ERRORS},
    )
    def post(self, request, deal_id: int, zone: str):
        serializer = CalcZoneExecutorInSerializer(data=request.data)
        if not serializer.is_valid():
            return _invalid(serializer)
        try:
            return Response(
                calc_zone_executor.name_executor(deal_id, zone, request.user, serializer.validated_data.get("executor"))
            )
        except CalcError as exc:
            return _fail(exc)


class CalcRemindView(RoleGatedViewMixin, APIView):
    """POST /api/v1/calc/<deal_id>/remind/ — «Напомнить» тем, кого ждёт расчёт (REQ-WAITING)."""

    permission_classes = [IsAuthenticated]
    # Напоминает ответственный за заявку — решает сервис (`calc_waiting.remind`), как у «Передать коллеге».
    required_permissions = {"POST": SELF_SERVICE}

    @extend_schema(
        operation_id="calc_remind",
        summary="Напомнить исполнителям, которых ждёт расчёт заявки",
        description="Только ответственному заявки. Уведомление (колокольчик) уходит исполнителям зон без виз; не чаще раза "
        "в час на шаг — 429 `REMIND_TOO_SOON` с `available_at`. Некому напоминать — 409 `NO_ONE_TO_REMIND`.",
        tags=TAGS,
        request=None,
        responses={
            200: CalcRemindedSerializer,
            **ERRORS,
            429: OpenApiResponse(CalcErrorSerializer, description="Напоминали меньше часа назад"),
        },
    )
    def post(self, request, deal_id: int):
        try:
            return Response(calc_waiting.remind(deal_id, request.user))
        except CalcError as exc:
            return _fail(exc)


class CalcReviseView(RoleGatedViewMixin, APIView):
    """POST /api/v1/calc/<deal_id>/revise/ — «Исправить» одобренное, но не отправленное КП (REVISE-BEFORE-SEND)."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "quote.build"}

    @extend_schema(
        operation_id="calc_revise",
        summary="Исправить одобренное, но не отправленное КП: версия +1 (REVISE-BEFORE-SEND)",
        description="КП одобрено директором и клиенту не уходило. Версия остаётся в истории, открывается черновик версии "
        "+1 с тем же номером, визы собираются заново, резервы снимаются. Причина необязательна. Уже отправленное КП — "
        "409 `QUOTE_ALREADY_SENT` (`use: withdraw` — «Отозвать и исправить»); не одобрено, не последняя версия — 409 "
        "`QUOTE_NOT_READY_TO_SEND`.",
        tags=TAGS,
        request=CalcReviseInSerializer,
        responses={200: CalcSheetSerializer, **ERRORS},
    )
    def post(self, request, deal_id: int):
        serializer = CalcReviseInSerializer(data=request.data)
        if not serializer.is_valid():
            return _invalid(serializer)
        data = serializer.validated_data
        try:
            return Response(calc.revise_before_send(deal_id, request.user, data["quote_id"], data.get("reason", "")))
        except CalcError as exc:
            return _fail(exc)


class CalcLostView(RoleGatedViewMixin, APIView):
    """POST /api/v1/calc/<deal_id>/lost/ — клиент отклонил КП: «Отказ по заявке» с причиной, резервы снимаются."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "quote.build"}

    @extend_schema(
        operation_id="calc_lost",
        summary="Отказ по заявке после отказа клиента от КП (D26G-3)",
        tags=TAGS,
        request=CalcLostInSerializer,
        responses={200: CalcSheetSerializer, **ERRORS},
    )
    def post(self, request, deal_id: int):
        serializer = CalcLostInSerializer(data=request.data)
        if not serializer.is_valid():
            return _invalid(serializer)
        try:
            return Response(calc.lose(deal_id, request.user, serializer.validated_data["reason"]))
        except CalcError as exc:
            return _fail(exc)


class CalcCloseView(RoleGatedViewMixin, APIView):
    """POST /api/v1/calc/<deal_id>/close/ — «Закрыть заявку» на любом шаге до проекта, причина из справочника."""

    permission_classes = [IsAuthenticated]
    # Закрывает ответственный за заявку или держатель `deal.manage` — решает сервис (`can_close_request`), не одно право.
    required_permissions = {"POST": SELF_SERVICE}

    @extend_schema(
        operation_id="calc_close",
        summary="Закрыть заявку с причиной из справочника (ЛХ-2)",
        tags=TAGS,
        request=CalcCloseInSerializer,
        responses={200: CalcRequestCardSerializer, **ERRORS},
    )
    def post(self, request, deal_id: int):
        serializer = CalcCloseInSerializer(data=request.data)
        if not serializer.is_valid():
            return _invalid(serializer)
        try:
            data = serializer.validated_data
            return Response(calc.close_request(deal_id, request.user, data["reason"], data["comment"]))
        except CalcError as exc:
            return _fail(exc)


class CalcContactView(RoleGatedViewMixin, APIView):
    """POST /api/v1/calc/<deal_id>/contact/ — «Сменить контакт заявки» (REQ-CONTACT)."""

    permission_classes = [IsAuthenticated]
    # Как «Закрыть заявку»: ответственный или `deal.manage` — решает сервис (`can_close_request`).
    required_permissions = {"POST": SELF_SERVICE}

    @extend_schema(
        operation_id="calc_contact",
        summary="Сменить контакт заявки на активного человека её компании (REQ-CONTACT)",
        tags=TAGS,
        request=CalcContactInSerializer,
        responses={200: CalcRequestCardSerializer, **ERRORS},
    )
    def post(self, request, deal_id: int):
        serializer = CalcContactInSerializer(data=request.data)
        if not serializer.is_valid():
            return _invalid(serializer)
        try:
            return Response(calc.set_request_contact(deal_id, request.user, serializer.validated_data["contact_id"]))
        except CalcError as exc:
            return _fail(exc)


class CalcExecutorOptionsView(APIView):
    """GET /api/v1/calc/<deal_id>/executors/ — кому можно передать заявку: активные сотрудники с правом."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="calc_executor_options",
        summary="Кому передать заявку: активные сотрудники, которые могут вести заявки",
        tags=TAGS,
        responses={200: CalcExecutorOptionListSerializer, **READ_ERRORS},
    )
    def get(self, request, deal_id: int):
        try:
            return Response({"results": executor_options(deal_id, request.user)})
        except CalcError as exc:
            return _fail(exc)


class CalcOrphansView(APIView):
    """GET /api/v1/calc/orphans/ — открытые заявки «без ответственного» (RESP-3b): исполнитель отключён или служебная запись."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="calc_orphans",
        summary="Заявки без действующего ответственного: их передаёт тот, кто вправе вести заявки",
        tags=TAGS,
        responses={200: CalcOrphanListSerializer, **READ_ERRORS},
    )
    def get(self, request):
        return Response({"results": list_orphans(request.user)})


class CalcExecutorView(RoleGatedViewMixin, APIView):
    """POST /api/v1/calc/<deal_id>/executor/ — «Передать коллеге»: исполнитель заявки (`deal.manager`)."""

    permission_classes = [IsAuthenticated]
    # Передаёт ответственный за заявку или держатель `deal.manage` — решает сервис (`can_hand_over`), как и «Закрыть заявку».
    required_permissions = {"POST": SELF_SERVICE}

    @extend_schema(
        operation_id="calc_executor_set",
        summary="Передать заявку коллеге: он — исполнитель, его контакты в документах",
        tags=TAGS,
        request=CalcExecutorInSerializer,
        responses={200: CalcRequestCardSerializer, **ERRORS},
    )
    def post(self, request, deal_id: int):
        serializer = CalcExecutorInSerializer(data=request.data)
        if not serializer.is_valid():
            return _invalid(serializer)
        try:
            return Response(hand_over(deal_id, request.user, serializer.validated_data["executor"]))
        except CalcError as exc:
            return _fail(exc)


class CalcRequestCardView(APIView):
    """GET /api/v1/calc/<deal_id>/request/ — карточка заявки (с заданием расчёта и без) для «Закрыть заявку»."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="calc_request_card",
        summary="Карточка заявки: текст, файлы, можно ли закрыть",
        tags=TAGS,
        responses={200: CalcRequestCardSerializer, **READ_ERRORS},
    )
    def get(self, request, deal_id: int):
        try:
            return Response(calc.request_card(deal_id, request.user))
        except CalcError as exc:
            return _fail(exc)


class CalcCloseReasonsView(APIView):
    """GET /api/v1/calc/close-reasons/ — действующие причины закрытия заявки."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="calc_close_reasons",
        summary="Причины закрытия заявки (справочник `request-close-reasons`)",
        tags=TAGS,
        responses={200: CalcCloseReasonListSerializer, 403: ERRORS[403]},
    )
    def get(self, request):
        try:
            return Response({"results": calc.close_reasons(request.user)})
        except CalcError as exc:
            return _fail(exc)


def _attach_import_id(request, payload: dict):
    """ИМП-1б-2: импорт реестра EDS, под которым читается заявка (`?import_id=`); итог чтения уйдёт ему
    (`erp.import.parsed`). Неверный или чужой номер — ответ-отказ, иначе `None`."""
    raw_import_id = request.query_params.get("import_id")
    if not raw_import_id:
        return None
    from ai.services.legacy_read import is_registry_owned

    try:
        payload["import_id"] = str(uuid.UUID(raw_import_id))
    except ValueError:
        return Response({"detail": "IMPORT_ID_INVALID"}, status=status.HTTP_400_BAD_REQUEST)
    if is_registry_owned(payload["import_id"]):
        # Импорт читает разбор реестра: чужой итог запросом сотрудника не меняется.
        return Response({"detail": "IMPORT_ID_INVALID"}, status=status.HTTP_400_BAD_REQUEST)
    return None


class CalcParseView(RoleGatedViewMixin, APIView):
    """POST /api/v1/calc/<deal_id>/parse/ — ИИ-разбор текста заявки в строки: задание в очереди ИИ, ответ — предложение
    (`GET /api/v1/sourcing/ai-status/<task_id>/`, результат `{proposal: [...]}`); строки не пишутся."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "quote.build"}

    @extend_schema(
        operation_id="calc_parse",
        summary="ИИ-разбор текста или файла заявки в строки (предложение)",
        tags=TAGS,
        parameters=[
            OpenApiParameter(
                "import_id",
                str,
                required=False,
                description="ИМП-1б-2: импорт реестра EDS, под которым читается заявка",
            )
        ],
        request={
            "application/json": CalcParseInSerializer,
            "application/x-www-form-urlencoded": CalcParseInSerializer,
            "multipart/form-data": CalcParseInSerializer,
        },
        responses={
            202: CalcJobSerializer,
            429: OpenApiResponse(CalcErrorSerializer, description="Дневной лимит ИИ компании"),
            500: OpenApiResponse(CalcErrorSerializer, description="Очередь ИИ недоступна"),
            **ERRORS,
        },
    )
    def post(self, request, deal_id: int):
        from django.conf import settings

        from sourcing.ai_jobs import enqueue_ai_job

        serializer = CalcParseInSerializer(data=request.data)
        if not serializer.is_valid():
            return _invalid(serializer)
        uploaded = serializer.validated_data.get("file")
        try:
            payload = calc.parse_payload(
                deal_id, request.user, serializer.validated_data.get("text"), has_file=uploaded is not None
            )
            if uploaded is not None:
                import base64

                content = uploaded.read()
                calc.parse_file_check(uploaded.name or "", content)
                payload.update(file_b64=base64.b64encode(content).decode(), filename=(uploaded.name or "request")[:200])
        except CalcError as exc:
            return _fail(exc)
        if not getattr(settings, "AI_IMPORT_ENABLED", False):
            # Выключенный ИИ — состояние настроек компании, а не сбой сервиса: 409 (BFF не путает его с «ERP недоступна»).
            return Response({"detail": "AI_DISABLED"}, status=status.HTTP_409_CONFLICT)
        refused = _attach_import_id(request, payload)
        if refused is not None:
            return refused
        return enqueue_ai_job("calc_parse_text", payload, request.user)


class CalcParseRequestFileView(RoleGatedViewMixin, APIView):
    """POST /api/v1/calc/<deal_id>/parse-request-file/<file_id>/ — тот же ИИ-разбор, что `parse/`, но по файлу, уже
    приложенному к заявке: байты читаются из сохранённого файла, второй копии в хранилище нет. Пока первое задание по
    этому файлу идёт, повтор возвращает его же `task_id` (`running: true`); `import_id` — как у `parse/`."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"GET": "quote.build", "POST": "quote.build"}

    @extend_schema(
        tags=TAGS,
        responses={200: CalcParseRequestFileStateSerializer, **READ_ERRORS},
        description="Последний разбор этого файла этим сотрудником (задание и импорт реестра; `running` - идёт ли он), и после завершения, пока не истёк срок метки (сутки). Метку не ставит.",
    )
    def get(self, request, deal_id: int, file_id: int):
        try:
            calc.parse_request_file_check_access(deal_id, request.user, file_id)
        except CalcError as exc:
            return _fail(exc)
        last = calc.parse_request_file_last(deal_id, file_id, request.user)
        return Response(
            {
                "running": bool(last and last["state"] == "running"),
                "state": last["state"] if last else None,
                "task_id": last["task"] if last else None,
                "import_id": last["import"] if last else None,
            }
        )

    @extend_schema(
        operation_id="calc_parse_request_file",
        summary="ИИ-разбор файла, приложенного к заявке, в строки (предложение)",
        tags=TAGS,
        request=None,
        parameters=[
            OpenApiParameter(
                "import_id",
                str,
                required=False,
                description="ИМП-1б-2: импорт реестра EDS, под которым читается заявка",
            )
        ],
        responses={
            202: CalcJobSerializer,
            429: OpenApiResponse(CalcErrorSerializer, description="Дневной лимит ИИ компании"),
            500: OpenApiResponse(CalcErrorSerializer, description="Очередь ИИ недоступна"),
            **ERRORS,
        },
    )
    def post(self, request, deal_id: int, file_id: int):
        from django.conf import settings

        from sourcing.ai_jobs import enqueue_ai_job

        try:
            payload = calc.parse_request_file_payload(deal_id, request.user, file_id)
        except CalcError as exc:
            return _fail(exc)
        if not getattr(settings, "AI_IMPORT_ENABLED", False):
            return Response({"detail": "AI_DISABLED"}, status=status.HTTP_409_CONFLICT)
        refused = _attach_import_id(request, payload)
        if refused is not None:
            return refused
        claim = calc.parse_request_file_claim(deal_id, file_id, request.user)
        if claim.running_task:
            return Response(
                {"task_id": claim.running_task, "running": True, "import_id": claim.running_import},
                status=status.HTTP_202_ACCEPTED,
            )
        if claim.busy:
            return Response({"detail": "PARSE_IN_PROGRESS"}, status=status.HTTP_409_CONFLICT)
        response = enqueue_ai_job("calc_parse_text", payload, request.user, expires=calc.PARSE_QUEUE_WAIT_SECONDS)
        if response.status_code == status.HTTP_202_ACCEPTED:
            calc.parse_request_file_remember(
                deal_id, file_id, request.user, response.data["task_id"], payload.get("import_id")
            )
        else:
            calc.parse_request_file_forget(deal_id, file_id, request.user)
        return response


class CalcCatalogView(APIView):
    """GET /api/v1/calc/catalog/?q= — карточки каталога для сопоставления строки (без ИИ)."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="calc_catalog_search",
        summary="Каталог для сопоставления строки расчёта",
        tags=TAGS,
        parameters=[
            OpenApiParameter("q", str, description="Слова названия, артикула, кода производителя, ГОСТ"),
            OpenApiParameter("asked", str, required=False, description="Слова клиента: у карточки — расхождения чисел"),
        ],
        responses={200: CalcCatalogSerializer, 403: ERRORS[403]},
    )
    def get(self, request):
        try:
            rows = calc.catalog_search(
                request.user, request.query_params.get("q", "")[:200], asked=request.query_params.get("asked", "")[:500]
            )
        except CalcError as exc:
            return _fail(exc)
        return Response({"results": rows})

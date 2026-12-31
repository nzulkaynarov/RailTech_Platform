from django.db.models import Q
from django.http import Http404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiResponse, extend_schema, inline_serializer
from parties.test_companies import ListScopeMixin
from rest_framework import mixins
from rest_framework import serializers as drf_serializers
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core.cache import fail_closed
from core.file_streaming import stream_file_field
from core.optimistic_locking import OptimisticLockingMixin
from core.permissions import (
    ADMIN_ONLY,
    READ_FINANCE,
    ROLE_NOT_PERMITTED,
    SELF_SERVICE,
    IsCompanyMemberOrPlatformAdmin,
    IsPlatformAdmin,
    RoleGatedViewMixin,
    require_action_right,
)
from crm import services as crm_services
from crm.constants import DEFAULT_INVOICE_DUE_DAYS, ActStatusCode, ContractStatusCode, InvoiceStatusCode
from crm.models import Act, ActivityLog, Contract, Fulfillment, Invoice, Payment
from crm.serializers import (
    ActSerializer,
    ContractSerializer,
    FulfillmentSerializer,
    InvoiceSerializer,
    PaymentSerializer,
)
from crm.serializers.projects import (
    ActOutboxWindowSerializer,
    ContractFlowSerializer,
    ContractSignerInSerializer,
    OutboxSendInOptionalSerializer,
    OutboxSendInSerializer,
    OutboxWindowSerializer,
)
from crm.views.billing_filters import ActFilter, ContractFilter, FulfillmentFilter, InvoiceFilter, PaymentFilter
from crm.views.billing_flow import ActFlowMixin, ContractFlowMixin
from crm.views.document_links import DocumentLinksMixin
from crm.views.request_body import invalid_body_response, is_object_body
from crm.views.signing_card import SigningCardMixin

DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

_PDF_DOC_TYPE = {
    "Contract": "contract",
    "Invoice": "invoice",
    "Act": "act",
    "Payment": "receipt",
    "Fulfillment": "delivery_note",
}


def _send_token(request) -> str | None:
    """`send_token` окна «Отправка» из тела запроса; тела нет или оно не объект — подтверждения нет."""
    body = request.data
    return (str(body.get("send_token") or "") or None) if hasattr(body, "get") else None


def _window_refusal(err: str) -> Response:
    """Отказ окна (`SEND_*`) — 409, остальные отказы действия — 400."""
    return Response({"detail": err}, status=409 if err.startswith("SEND_") else 400)


def _stream_or_render_pdf(obj):
    """Stream a document's PDF, or 202 + enqueue the off-thread render (ARCH-03).

    Creation schedules the render asynchronously (F1.6), so a download can race ahead
    of the Celery task — or arrive while the worker is down. WeasyPrint never runs
    inline in the request thread: the idempotent render task is (re-)enqueued and the
    caller polls with the Retry-After hint (lib/download.ts in the SPA).

    SIGN-1: a cached PDF that does not match the document's state — a draft without the «ПРОЕКТ» mark
    (rendered earlier) or the mark on an already issued document (issue not re-rendered yet) — is not served:
    the render is re-enqueued the same way."""
    if not obj.pdf_file or _pdf_is_stale(obj):
        from crm.views._pdf import pdf_generating_response

        return pdf_generating_response(_PDF_DOC_TYPE[type(obj).__name__], obj.id)
    return stream_file_field(obj.pdf_file)


#: SIGN-NEXT-1: who reads the contract as staff. The people of a signing route are among them: a visa gives `deal.read`
#: (the legal one `contract.approve_template` too), the signature `contract.sign`.
_SIGNING_VIEW_READERS = (
    "deal.read",
    "contract.manage",
    "contract.sign",
    "contract.approve_template",
    "finance.view",
    "finance.invoice",
    "finance.payment",
)


def _stream_signing_pdf(contract):
    """SIGN-NEXT-1: while a signing request of this edition is open, the contract is shown with its number and date.
    Otherwise (no request, rejected, outdated, already signed or issued) it is the usual file."""
    from django.core.cache import cache
    from django.http import HttpResponse

    from crm.services import contract_visas
    from crm.services.contracts import signing_pdf_key
    from crm.services.documents import contract_is_draft

    on_route = contract_visas.signing_state(contract) in ("visas", "on_signature")
    if not (on_route and contract_is_draft(contract) and contract.number):
        return _stream_or_render_pdf(contract)
    # The view lives in the cache only: without it the window would wait for ever, so refuse (503) instead.
    with fail_closed():
        content = cache.get(signing_pdf_key(contract))
    if content is None:
        from crm.views._pdf import pdf_generating_response

        return pdf_generating_response("contract_signing", contract.pk)
    return HttpResponse(content, content_type="application/pdf")


def _stream_contract_pdf(user, contract):
    """SIGN-NEXT-2: one file by contract status for every place an employee opens or downloads it (card, decision
    window, send window): draft — the «ПРОЕКТ» file, on visas or on signing — numbered with the status line, signed —
    the final file. A client's account always gets the stored file."""
    return _stream_signing_pdf(contract) if _sees_all_billing(user) else _stream_or_render_pdf(contract)


def _pdf_is_stale(obj) -> bool:
    from crm.services.documents import act_is_draft, contract_is_draft, invoice_is_draft, pdf_is_stale

    checks = {"Contract": contract_is_draft, "Invoice": invoice_is_draft, "Act": act_is_draft}
    is_draft = checks.get(type(obj).__name__)
    return is_draft is not None and pdf_is_stale(_PDF_DOC_TYPE[type(obj).__name__], obj.pk, obj.pdf_file, is_draft(obj))


def _sees_all_billing(user) -> bool:
    """Администратор и сотрудник компании-владельца (продавец любой сделки) видят все документы."""
    from accounts.services.permissions import sees_all_deals

    return sees_all_deals(user)


# Тавтология «все строки»: пустой `Q()` в `buyer_q | Q()` Django выбрасывает, а не трактует как «всё».
_ALL_ROWS = Q(pk__isnull=False)


def _seller_side_q(user):
    """Сторона продавца в видимости документов: сотрудник своей компании видит ВСЕ документы
    (продавец один — BUSINESS §3.3), остальным — None. Вынесено отдельно, чтобы черновик счёта
    оставался видимым только стороне продавца (I-3: покупатель не видит DRAFT-счёт)."""
    from accounts.services.permissions import is_seller

    return _ALL_ROWS if is_seller(user) else None


def act_visibility_q(user, request):
    """Полная Q видимости АКТОВ для не-админа: покупательская сторона ∪ сторона продавца."""
    user_company_ids = list(user.memberships.filter(is_active=True).values_list("company_id", flat=True))
    # Покупатель видит акт с отправки из окна «Отправка» (OUT-C) или уже принятый; выпущенный, но не отправленный — нет.
    buyer_q = Q(deal__company_id__in=user_company_ids) & (
        Q(sent_to_client_at__isnull=False) | Q(status__code=ActStatusCode.SIGNED)
    )
    seller_q = _seller_side_q(user)
    return buyer_q if seller_q is None else (buyer_q | seller_q)


def invoice_visibility_q(user, request):
    """Полная Q видимости СЧЕТОВ для не-админа: чья это сторона + запрет чужого черновика.

    Вынесено из `InvoiceViewSet.get_queryset` и переиспользуется сводкой документов сделки —
    одно определение видимости, а не копии (#463).
    """
    user_company_ids = list(user.memberships.filter(is_active=True).values_list("company_id", flat=True))
    buyer_q = Q(deal__company_id__in=user_company_ids)
    seller_side_q = _seller_side_q(user)
    visibility_q = buyer_q if seller_side_q is None else (buyer_q | seller_side_q)
    # I-3: a DRAFT invoice is the seller's private working copy — hidden from the buyer until
    # it is ISSUED (Odoo canon: a draft is not shown to the customer). CANCELLED/ISSUED/… stay
    # visible to both sides. A pure buyer has seller_side_q=None → never matches a DRAFT.
    draft_gate = ~Q(status__code=InvoiceStatusCode.DRAFT)
    if seller_side_q is not None:
        draft_gate = draft_gate | seller_side_q
    return visibility_q & draft_gate


def _billing_visibility_q(user, request, *, deal_path):
    """Tenant-scope Q for a non-admin billing queryset.

    A billing document (contract / invoice / act / payment / fulfillment) is visible to:
      • a member of the BUYER company that owns the deal (deal_path → company), UNION
      • own-company staff — the seller of every deal (BUSINESS §3.3).

    `deal_path` — ORM prefix from the model to its Deal FK ("deal", or "invoice__deal" for Payment).
    """
    user_company_ids = list(user.memberships.filter(is_active=True).values_list("company_id", flat=True))
    buyer_q = Q(**{f"{deal_path}__company_id__in": user_company_ids})
    seller_q = _seller_side_q(user)
    if seller_q is None:
        return buyer_q
    return buyer_q | seller_q


class CommercialSigningMixin(SigningCardMixin):
    """Отправка документа на подпись уполномоченному в EDS и последний итог (SIGN-4, FX-10)."""

    signing_kind = ""

    @extend_schema(
        summary="Отправить на подпись уполномоченному в EDS; подписанта называет отправитель (OBL-1b)",
        description=(
            "`signer_crm_user_id` — кто подписывает, из списка уполномоченных (`GET …/paper-signers/`). Держатель один — "
            "берётся сам; держателей несколько и подписант не назван — 409 `SIGNER_CHOICE_REQUIRED` со списком "
            "`signers`; подписать вправе только человек без учётной записи — 409 `SIGNING_OFF_SYSTEM`; названный вне "
            "списка — 409 `SIGNER_NOT_AUTHORIZED`; подписать некому из-за замещения — 409 `SIGNER_ABSENT`: в `detail` — "
            "причина словами, в `block` — кто замещён, кем, по какой день, причина (`cause`) и кто может исправить."
        ),
        request=ContractSignerInSerializer,
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="request-signing")
    def request_signing(self, request, pk=None):
        from crm.services.signing_choice import choose_signer
        from crm.services.signing_outbound import SigningRequestError, request_commercial_signing

        document = self.get_object()
        body = ContractSignerInSerializer(data=request.data if isinstance(request.data, dict) else {})
        # Названный подписант не «теряется»: мусор в теле — 400, а не «подписант не назван» (OBL-1b)
        if not body.is_valid() or (
            body.validated_data.get("signer_crm_user_id") is not None
            and body.validated_data.get("signer_person_id") is not None
        ):
            return Response({"code": "VALIDATION_FAILED", "detail": "VALIDATION_FAILED"}, status=400)
        named = body.validated_data.get("signer_crm_user_id")
        try:
            if body.validated_data.get("signer_person_id") is not None:
                # человек без учётной записи кликом не подписывает: путь — «подписано вне системы + скан»
                raise SigningRequestError(
                    "SIGNING_OFF_SYSTEM",
                    "Подписать кликом можно только человеку с учётной записью. Внесите подписанный оригинал со сканом.",
                )
            signer = choose_signer(self.signing_kind, document, named)
            created = request_commercial_signing(
                kind=self.signing_kind, doc=document, user=request.user, requested_signer=signer
            )
        except SigningRequestError as exc:
            return Response({"code": exc.code, "detail": exc.message, **exc.extra}, status=exc.status)
        return Response(_signing_status(created), status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"], url_path="signing-status")
    def signing_status(self, request, pk=None):
        from integration.models import CommercialSigningRequest

        document = self.get_object()
        last = CommercialSigningRequest.objects.filter(kind=self.signing_kind, object_id=document.pk).first()
        return Response(_signing_status(last))


def _signing_status(row) -> dict:
    if row is None:
        return {"status": "none", "comment": "", "signer_name": "", "created_at": None, "decided_at": None}
    return {
        "status": row.status,
        "comment": row.comment,
        "signer_name": row.signer_name,
        "created_at": row.created_at,
        "decided_at": row.decided_at,
    }


class ContractViewSet(
    ListScopeMixin,
    RoleGatedViewMixin,
    OptimisticLockingMixin,
    ContractFlowMixin,
    CommercialSigningMixin,
    DocumentLinksMixin,
    viewsets.ModelViewSet,
):
    """Contracts -- generated from approved quotes, double-signed."""

    # OBL-1: список уполномоченных — чтение, но не для всех сотрудников: его видит тот, кто вправе внести оригинал
    required_read_permissions = {"paper_signers": "contract.sign", "signing_pdf": _SIGNING_VIEW_READERS}
    required_permissions = {
        "create": "contract.manage",
        "update": "contract.manage",
        "partial_update": "contract.manage",
        "destroy": "contract.manage",
        "generate_from_quote": "contract.manage",
        "select_wording": "contract.manage",
        "upload_signed": "contract.manage",
        # D2-5: статусы договора вместо подписи кликом (`crm/services/contract_flow.py`).
        "send_to_client": "contract.manage",
        "client_agreed": "contract.manage",
        "reject": "contract.manage",
        "withdraw": "contract.manage",
        "revise": "contract.manage",
        "mark_issued": "contract.sign",
        "attach_scan": "contract.sign",
        "mark_signed": "contract.sign",
        # OBL-1: оригинал, подписанный на бумаге, и подписанты из реестра полномочий
        "record_original": "contract.sign",
        # ДП-1: ответственных и директора определяет сервис (автор КП, «Право», подпись), а не одно право роли
        "remark_vote": SELF_SERVICE,
        "remark_decide": SELF_SERVICE,
        # КЛИЕНТ-ЗАМЕЧАНИЯ: замечания и отказ от продления клиента без Кабинета записывает тот, кто ведёт договор
        "record_remark": "contract.manage",
        "record_client_decline": "contract.manage",
        "record_client_restore": "contract.manage",
        "cancel": ADMIN_ONLY,
        "force_cancel": ADMIN_ONLY,
        "sign_manager": "contract.sign",
        # ДОК-10: наша подпись до отправки, отступление от шаблона и решение «Право»
        "sign_ours": "contract.sign",
        "request_deviation": "contract.manage",
        "decide_deviation": "contract.approve_template",
        # ДС-1: срок договора — отказ от продления, продление соглашением, новая редакция шаблона
        "decline_renewal": "contract.manage",
        "restore_renewal": "contract.manage",
        "renew": "contract.manage",
        "send_new_edition": "contract.manage",
        "request_signing": "contract.manage",
        "signing_status": "contract.manage",
        # ДК-3б: ссылки клиента на договор — тот, кто его отправляет
        "revoke_client_links": "contract.manage",
    }
    signing_kind = "contract"
    document_link_kind = "contract"

    serializer_class = ContractSerializer
    permission_classes = [IsAuthenticated, IsCompanyMemberOrPlatformAdmin]
    # Без FilterSet DjangoFilterBackend молча возвращает список ЦЕЛИКОМ — см. billing_filters.
    filterset_class = ContractFilter
    # Operator sub-capability for the admin contract overrides (ADR-0004 G1).

    def signing_receives(self, document):
        from portal.services import auto_messages

        from crm.services.projects import our_signature_sends_mark

        if not our_signature_sends_mark(document):
            return None
        return auto_messages.describe_contract_mark("contract_your_signature", document)

    test_company_path = "deal__company"

    @extend_schema(
        description="A contract is formed from an accepted quote (`generate-from-quote`): this operation is refused.",
        responses={
            201: ContractSerializer,
            409: OpenApiResponse(description="CONTRACT_FROM_QUOTE_ONLY (code in `detail`)"),
        },
    )
    def create(self, request, *args, **kwargs):
        # CONTRACT-TERMS-2: a contract comes from an accepted quote only (`generate-from-quote`)
        return Response({"detail": "CONTRACT_FROM_QUOTE_ONLY"}, status=409)

    @extend_schema(
        description="A contract is not removed, it is cancelled by its action: this operation is refused.",
        responses={
            204: None,
            409: OpenApiResponse(description="CONTRACT_NOT_DELETABLE (code in `detail`)"),
        },
    )
    def destroy(self, request, *args, **kwargs):
        self.get_object()  # another company's contract stays «not found»
        return Response({"detail": "CONTRACT_NOT_DELETABLE"}, status=409)

    def perform_update(self, serializer):
        # CONTRACT-TERMS-2: nothing is saved here; a request that would change something is refused with its code
        from crm.services.contract_general_write import ContractWriteRefused, general_update_refusal

        refusal = general_update_refusal(serializer.instance, serializer.validated_data)
        if refusal:
            raise ContractWriteRefused(refusal)

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Contract.objects.none()
        user = self.request.user
        qs = Contract.objects.select_related(
            "deal__company", "quote", "currency", "client_signer", "manager_signer", "status"
        ).order_by("-created_at")
        # Administrator and own-company staff (the seller of every deal) see every billing
        # record; a buyer account sees its own company's deals (until M2-ERP-01).
        if _sees_all_billing(user):
            return qs
        return qs.filter(_billing_visibility_q(user, self.request, deal_path="deal")).distinct()

    # Private PDFs are streamed through these authenticated endpoints (get_object
    # enforces tenant scope) — NOT via the raw /media URL, which is 404 for private files
    # (RustFS is not exposed to the browser). See core/file_streaming.py.
    @action(detail=True, methods=["get"], url_path="download-pdf")
    def download_pdf(self, request, pk=None):
        return _stream_contract_pdf(request.user, self.get_object())

    @extend_schema(
        summary="PDF of the contract as it will be signed, for the visa and signature window (202 while it is built)",
        responses={(200, "application/pdf"): OpenApiTypes.BINARY, 202: OpenApiResponse(description="Generating")},
        tags=["CRM"],
    )
    @action(detail=True, methods=["get"], url_path="signing-pdf")
    def signing_pdf(self, request, pk=None):
        if not _sees_all_billing(request.user):  # never a client's account
            raise PermissionDenied(ROLE_NOT_PERMITTED)
        return _stream_contract_pdf(request.user, self.get_object())

    @action(detail=True, methods=["get"], url_path="download-signed")
    def download_signed(self, request, pk=None):
        return stream_file_field(self.get_object().signed_file)

    @extend_schema(
        summary="DOCX of our edition of the contract for the counterparty's edits (ДП-1)",
        tags=["CRM"],
        responses={(200, DOCX_TYPE): OpenApiTypes.BINARY},
    )
    @action(detail=True, methods=["get"], url_path="download-docx")
    def download_docx(self, request, pk=None):
        from django.http import HttpResponse

        from crm.services import contract_compare

        contract = self.get_object()
        response = HttpResponse(contract_compare.contract_docx(contract), content_type=DOCX_TYPE)
        response["Content-Disposition"] = f'attachment; filename="{contract.number}.docx"'
        return response

    @extend_schema(
        summary="The counterparty's edition attached to its remarks (ДП-1)",
        tags=["CRM"],
        responses={(200, "application/octet-stream"): OpenApiTypes.BINARY},
    )
    @action(detail=True, methods=["get"], url_path="download-remark")
    def download_remark(self, request, pk=None):
        remark = self.get_object().remarks.exclude(file="").order_by("-created_at", "-id").first()
        if remark is None:
            raise Http404("No file")
        return stream_file_field(
            remark.file, content_type="application/octet-stream", filename=remark.file_name or None
        )

    @extend_schema(
        summary="Generate contract from a quote",
        tags=["CRM"],
        responses={
            201: ContractFlowSerializer,  # создание; прежняя выгрузка называла 200 (исключение в openapi-breaking-exceptions.yaml)
            400: OpenApiResponse(
                description="QUOTE_ID_REQUIRED / CONTRACT_NEEDS_APPROVAL / MEMBER_REQUIRED_FOR_ACTION (код в `detail`)"
            ),
            403: OpenApiResponse(description="ROLE_NOT_PERMITTED: нет права `contract.manage`"),
            409: OpenApiResponse(description="CONTRACT_TERMS_BY_DECISION: непустое `notes` (код в `detail`)"),
        },
        request=inline_serializer(
            "GenContract",
            fields={
                "quote_id": drf_serializers.IntegerField(),
                "notes": drf_serializers.CharField(
                    required=False,
                    default="",
                    help_text=(
                        "Не принимается: непустое значение — 409 `CONTRACT_TERMS_BY_DECISION`. Условия договора "
                        "добавляют запросом `request-deviation` после формирования."
                    ),
                ),
                "send_to_client": drf_serializers.BooleanField(
                    required=False,
                    default=True,
                    help_text=(
                        "false (Платформа, D2-5): проект остаётся в DRAFT, клиенту не виден; на согласование его "
                        "отправляет `send-to-client`. По умолчанию — прежнее поведение (сразу PENDING_CLIENT)."
                    ),
                ),
            },
        ),
    )
    @action(
        detail=False,
        methods=["post"],
        url_path="generate-from-quote",
        permission_classes=[IsAuthenticated],
    )
    def generate_from_quote(self, request):
        quote_id = request.data.get("quote_id")
        if not quote_id:
            return Response({"detail": "QUOTE_ID_REQUIRED"}, status=400)
        if str(request.data.get("notes") or "").strip():
            return Response({"detail": "CONTRACT_TERMS_BY_DECISION"}, status=409)
        try:
            quote_id = int(quote_id)
            raw_template = request.data.get("template_id") or None
            template_id = int(raw_template) if raw_template is not None else None
        except (TypeError, ValueError):
            return Response({"detail": "BAD_ID"}, status=400)
        contract, err = crm_services.generate_contract_from_quote(
            quote_id,
            actor=request.user,
            send_to_client=str(request.data.get("send_to_client", "true")).lower() not in ("false", "0"),
            template_id=template_id,
        )
        if err:
            return Response({"detail": err}, status=400)
        return Response(ContractFlowSerializer(contract).data, status=201)

    def _template_flow(self, fn, *args, **kwargs):
        contract, err = fn(*args, **kwargs)
        if err:
            from crm.views.billing_flow import _fail

            if str(err).startswith("SIGN") and str(err) != "SIGNATURE":
                return _fail(err)
            forbidden = err in {"MEMBER_REQUIRED_FOR_ACTION", "DEVIATION_DECISION_FORBIDDEN"}
            return Response({"detail": err}, status=403 if forbidden else 409)
        return Response(ContractFlowSerializer(contract).data)

    @extend_schema(
        summary="Sign a template contract by the company before sending (ДОК-10)",
        description=(
            "Подписант — из реестра полномочий EDS (OBL-1): `signer_crm_user_id` или `signer_person_id` (ровно один). "
            "Нажавший подписантом не записывается — он «кто отметил»."
        ),
        tags=["CRM"],
        request=ContractSignerInSerializer,
        responses={200: ContractFlowSerializer},
    )
    @action(detail=True, methods=["post"], url_path="sign-ours")
    def sign_ours(self, request, pk=None):
        from crm.services import contract_templates

        body = ContractSignerInSerializer(data=request.data if isinstance(request.data, dict) else {})
        data = body.validated_data if body.is_valid() else {}
        signer = {"crm_user_id": data.get("signer_crm_user_id"), "erp_person_id": data.get("signer_person_id")}
        return self._template_flow(contract_templates.sign_by_company, self.get_object().pk, request.user, signer)

    @extend_schema(
        summary="Request a deviation from the approved template (ДОК-10)",
        tags=["CRM"],
        request=inline_serializer("ContractDeviationRequest", fields={"text": drf_serializers.CharField()}),
        responses={200: ContractFlowSerializer},
    )
    @action(detail=True, methods=["post"], url_path="request-deviation")
    def request_deviation(self, request, pk=None):
        from crm.services import contract_templates

        return self._template_flow(
            contract_templates.request_deviation, self.get_object().pk, request.user, request.data.get("text", "")
        )

    @extend_schema(
        summary="Decide on a deviation request (holder of contract.approve_template, ДОК-10)",
        tags=["CRM"],
        request=inline_serializer("ContractDeviationDecision", fields={"approve": drf_serializers.BooleanField()}),
        responses={200: ContractFlowSerializer},
    )
    @action(detail=True, methods=["post"], url_path="decide-deviation")
    def decide_deviation(self, request, pk=None):
        from crm.services import contract_templates

        approve = request.data.get("approve")
        if not isinstance(approve, bool):
            return Response({"detail": "BAD_BOOLEAN"}, status=400)
        return self._template_flow(
            contract_templates.decide_deviation, self.get_object().pk, request.user, approve_it=approve
        )

    def _term_flow(self, result):
        contract, err = result
        if err:
            code = 403 if err == "MEMBER_REQUIRED_FOR_ACTION" else 404 if err == "CONTRACT_NOT_FOUND" else 409
            return Response({"detail": err}, status=code)
        return Response(ContractFlowSerializer(contract).data)

    @extend_schema(
        summary="Decline the automatic renewal of a signed contract (ДС-1)",
        tags=["CRM"],
        request=None,
        responses={200: ContractFlowSerializer},
    )
    @action(detail=True, methods=["post"], url_path="decline-renewal")
    def decline_renewal(self, request, pk=None):
        from crm.services import contract_term

        return self._term_flow(contract_term.decline_renewal(self.get_object().pk, "company", actor=request.user))

    @extend_schema(
        summary="Restore the renewal declined earlier by the company, until the last notice day (ДС-1)",
        tags=["CRM"],
        request=None,
        responses={200: ContractFlowSerializer},
    )
    @action(detail=True, methods=["post"], url_path="restore-renewal")
    def restore_renewal(self, request, pk=None):
        from crm.services import contract_term

        return self._term_flow(contract_term.restore_renewal(self.get_object().pk, "company", actor=request.user))

    @extend_schema(
        summary="Renew the contract by agreement of the parties (foreign counterparty, expired term; ДС-1)",
        tags=["CRM"],
        request=inline_serializer(
            "ContractRenewByAgreement", fields={"agreement_number": drf_serializers.CharField(required=False)}
        ),
        responses={200: ContractFlowSerializer},
    )
    @action(detail=True, methods=["post"], url_path="renew")
    def renew(self, request, pk=None):
        from crm.services import contract_term

        return self._term_flow(
            contract_term.renew_by_agreement(
                self.get_object().pk, request.user, agreement_number=str(request.data.get("agreement_number") or "")
            )
        )

    @extend_schema(
        summary="Send the new edition of the template to the counterparty for signature (ДС-1)",
        tags=["CRM"],
        request=None,
        responses={200: ContractFlowSerializer},
    )
    @action(detail=True, methods=["post"], url_path="send-new-edition")
    def send_new_edition(self, request, pk=None):
        from crm.services import contract_term

        return self._term_flow(contract_term.send_new_edition(self.get_object().pk, request.user))

    @extend_schema(
        summary="Select an approved wording variant for THIS contract (E4 playbook)",
        tags=["CRM"],
        request=inline_serializer(
            "SelectContractWording",
            fields={
                "field": drf_serializers.CharField(),
                "variant_id": drf_serializers.IntegerField(required=False, allow_null=True),
            },
        ),
    )
    @action(detail=True, methods=["post"], url_path="select-wording")
    def select_wording(self, request, pk=None):
        from crm.services.wording_variants import select_contract_wording

        contract = self.get_object()
        contract, err = select_contract_wording(
            contract,
            request.user,
            field=str(request.data.get("field", "")),
            variant_id=request.data.get("variant_id"),
        )
        if err:
            return Response({"detail": err}, status=400)
        return Response(ContractSerializer(contract).data)

    @extend_schema(summary="Sign contract by manager", tags=["CRM"])
    @action(detail=True, methods=["post"], url_path="sign-manager", permission_classes=[IsAuthenticated])
    def sign_manager(self, request, pk=None):
        contract, err = crm_services.sign_contract_by_manager(int(pk), request.user)
        if err:
            # D2-5: подпись кликом закрыта, подписывает скан (`attach-scan`): 409 с кодом, а не «неверный запрос».
            return Response({"detail": err}, status=409 if err == "CONTRACT_SIGN_VIA_SCAN" else 400)
        return Response(ContractSerializer(contract).data)

    @extend_schema(
        summary="Upload signed copy",
        description=(
            "Файл подписанного экземпляра к договору, который ещё не подписан. На «Подписан» и «Отменён» — 409 "
            "`CONTRACT_SCAN_LOCKED`: подписанный скан не заменяется. Тип проверяется как у скана (PDF, jpg, png, webp "
            "по сигнатуре, до 20 МБ), загрузка пишется в журнал. Статус не меняет: «Подписан» ставит `attach-scan`."
        ),
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="upload-signed", parser_classes=[MultiPartParser, FormParser])
    def upload_signed(self, request, pk=None):
        contract = self.get_object()
        file_obj = request.FILES.get("file")
        if not file_obj:
            return Response({"detail": "NO_FILE_PROVIDED"}, status=400)
        if contract.status_code in (ContractStatusCode.SIGNED, ContractStatusCode.CANCELLED):
            return Response({"detail": "CONTRACT_SCAN_LOCKED"}, status=409)

        from django.core.exceptions import ValidationError
        from django.db import transaction

        from core.validators import validate_scan_upload

        try:
            validate_scan_upload(file_obj)
        except ValidationError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        # Строка договора под блокировкой, статус перечитан внутри транзакции: параллельный `attach-scan` не даст
        # заменить скан только что подписанного договора (гонка проверки «не подписан» и записи файла).
        with transaction.atomic():
            contract = Contract.objects.select_for_update(of=("self",)).select_related("deal").get(pk=contract.pk)
            if contract.status_code in (ContractStatusCode.SIGNED, ContractStatusCode.CANCELLED):
                return Response({"detail": "CONTRACT_SCAN_LOCKED"}, status=409)
            contract.signed_file = file_obj
            contract.save(update_fields=["signed_file", "updated_at"])
            self._log_signed_file_uploaded(contract, request.user)
        return Response(ContractSerializer(contract).data)

    @staticmethod
    def _log_signed_file_uploaded(contract, user) -> None:
        ActivityLog.objects.create(
            action="Загружен файл подписанного экземпляра договора",
            detail=f"Договор {contract.number} / сделка #{contract.deal_id}",
            event_code="contract.signed_file_uploaded",
            event_params={"number": contract.number, "deal_id": contract.deal_id},
            user=user,
            level="INFO",
            entity_type="contract",
            entity_id=contract.id,
            deal=contract.deal,
            company_id=contract.deal.company_id,
        )

    @extend_schema(summary="Cancel contract", tags=["CRM"])
    @action(detail=True, methods=["post"], url_path="cancel", permission_classes=[IsAuthenticated, IsPlatformAdmin])
    def cancel(self, request, pk=None):
        if not is_object_body(request):
            return invalid_body_response()
        contract, err = crm_services.cancel_contract(int(pk), request.user, reason=request.data.get("reason", ""))
        if err:
            return Response({"detail": err}, status=404 if err == "CONTRACT_NOT_FOUND" else 400)
        return Response(ContractSerializer(contract).data)

    @extend_schema(
        summary="Force-cancel contract (Platform Admin escalation)",
        description=(
            "Bypass SIGNED guard and mark contract CANCELLED. Platform administrator only (is_superuser); "
            "a non-empty reason is mandatory. Audit-logged with [FORCE_ADMIN]."
        ),
        request=inline_serializer(
            "ForceCancelContractRequest",
            fields={
                "reason": drf_serializers.CharField(required=True),
            },
        ),
        responses={200: ContractSerializer, 400: OpenApiResponse(description="Validation error")},
        tags=["CRM"],
    )
    @action(
        detail=True, methods=["post"], url_path="force-cancel", permission_classes=[IsAuthenticated, IsPlatformAdmin]
    )
    def force_cancel(self, request, pk=None):
        if not is_object_body(request):
            return invalid_body_response()
        contract, err = crm_services.force_cancel_contract(
            int(pk),
            request.user,
            reason=request.data.get("reason", ""),
        )
        if err:
            return Response({"detail": err}, status=404 if err == "CONTRACT_NOT_FOUND" else 400)
        return Response(ContractSerializer(contract).data)


class InvoiceViewSet(
    ListScopeMixin,
    RoleGatedViewMixin,
    OptimisticLockingMixin,
    CommercialSigningMixin,
    DocumentLinksMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Счета. Сырые `create`/`destroy` НЕ подключены намеренно (Rule 8).

    Выставление счёта — только через сервисные экшены `create-manual` и
    `generate-from-contract`; отмена — через `cancel` (сервис `cancel_invoice`).
    Сырое удаление обходило бы отмену, а при наличии платежей падало бы в
    `ProtectedError` → 500 (`Payment.invoice` объявлен с `on_delete=PROTECT`).
    `update` оставлен: им правят черновик (due_date / notes), и он уже загейчен
    на DRAFT ниже — фронтенд использует именно его.
    """

    required_permissions = {
        "create": "finance.invoice",
        "update": "finance.invoice",
        "partial_update": "finance.invoice",
        "destroy": "finance.invoice",
        "create_manual": "finance.invoice",
        "generate_from_contract": "finance.invoice",
        "cancel": "finance.invoice",
        "issue": "finance.invoice",
        "send": "finance.invoice",
        "generate_act": "fulfillment.act",
        "record_payment": "finance.payment",
        "request_signing": "finance.invoice",
        "signing_status": "finance.view",
        # ДК-3б: ссылки клиента на счёт — тот, кто его выставляет
        "revoke_client_links": "finance.invoice",
    }
    # ACCESS-0: счета клиентов читает держатель финансовых прав (как «Счета и оплаты»); PDF счёта — область сделок
    required_read_permissions = dict.fromkeys(("list", "retrieve", "signing_status"), READ_FINANCE)
    signing_kind = "invoice"
    document_link_kind = "invoice"

    serializer_class = InvoiceSerializer
    permission_classes = [IsAuthenticated, IsCompanyMemberOrPlatformAdmin]
    filterset_class = InvoiceFilter

    test_company_path = "deal__company"

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Invoice.objects.none()
        user = self.request.user
        qs = (
            Invoice.objects.select_related("deal__company", "contract", "currency", "status")
            .prefetch_related(
                "items",
                "payments",
            )
            .order_by("-created_at")
        )
        # Administrator and own-company staff (the seller of every deal) see every billing
        # record; a buyer account sees its own company's deals (until M2-ERP-01).
        if _sees_all_billing(user):
            return qs
        # Invoice ownership resolves through the contract chain OR — for a G2 contract-less MANUAL
        # invoice — through its items' source КП. Buyer sees its deals' invoices; seller sees the
        # ones its company OWNS (hidden competition). Shared with the deal-documents hub.
        return qs.filter(invoice_visibility_q(user, self.request)).distinct()

    def update(self, request, *args, **kwargs):
        """DRAFT-only edit, restricted to due_date / notes (amounts mirror the contract, never
        hand-edited). Covers PATCH too (DRF routes partial_update → update). ISSUED+ are immutable
        → 400 INVOICE_NOT_EDITABLE. Honours the optimistic-lock If-Match token like the base mixin."""
        from crm.constants import InvoiceStatusCode

        invoice = self.get_object()
        if invoice.status_code != InvoiceStatusCode.DRAFT:
            return Response({"detail": "INVOICE_NOT_EDITABLE"}, status=400)
        if_match = request.headers.get("If-Match")
        if if_match and if_match != self._etag_for(invoice):
            return Response({"detail": "PRECONDITION_FAILED_STALE_WRITE"}, status=status.HTTP_412_PRECONDITION_FAILED)
        updated, err = crm_services.update_invoice_draft(
            invoice,
            request.user,
            due_date=request.data.get("due_date"),
            notes=request.data.get("notes"),
        )
        if err:
            return Response({"detail": err}, status=400)
        response = Response(InvoiceSerializer(updated, context=self.get_serializer_context()).data)
        response["ETag"] = self._etag_for(updated)
        return response

    @action(detail=True, methods=["get"], url_path="download-pdf")
    def download_pdf(self, request, pk=None):
        return _stream_or_render_pdf(self.get_object())

    @extend_schema(
        summary="Окно «Отправка» для счёта: кому, как, от кого, на каком языке (OUTBOX)",
        responses={200: OutboxWindowSerializer},
        tags=["CRM"],
    )
    @action(detail=True, methods=["get"], url_path="send-window", permission_classes=[IsAuthenticated])
    def send_window(self, request, pk=None):
        from crm.services import outbox
        from crm.services.invoice_lifecycle import _assert_seller_may_act_on_invoice

        target = self.get_object()
        require_action_right(request.user, "finance.invoice")
        if err := _assert_seller_may_act_on_invoice(target, request.user):
            return Response({"detail": err}, status=403)
        if target.status_code == InvoiceStatusCode.CANCELLED:  # отменили, пока карточка была открыта
            return Response({"detail": outbox.NOT_SENDABLE}, status=409)
        return Response(outbox.window("invoice", target))

    @extend_schema(
        summary="Отправить выставленный счёт контрагенту (только из подтверждённого окна «Отправка»)",
        request=OutboxSendInSerializer,
        responses={200: InvoiceSerializer},
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="send", permission_classes=[IsAuthenticated])
    def send(self, request, pk=None):
        body = OutboxSendInSerializer(data=request.data)
        token = body.validated_data["send_token"] if body.is_valid() else None
        invoice, err = crm_services.send_invoice(self.get_object(), request.user, token)
        if err:
            return Response({"detail": err}, status=409 if err.startswith("SEND_") else 400)
        return Response(InvoiceSerializer(invoice, context=self.get_serializer_context()).data)

    @extend_schema(
        summary="Issue a DRAFT invoice (DRAFT → ISSUED)",
        description=(
            "Выставление — состояние документа, контрагенту ничего не уходит. С `send_token` окна «Отправка» счёт сразу и "
            "отправляется (подтверждение проверяется до выставления)."
        ),
        request=OutboxSendInOptionalSerializer,
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="issue", permission_classes=[IsAuthenticated])
    def issue(self, request, pk=None):
        from crm.services.invoice_lifecycle import issue_invoice_from_window

        target = self.get_object()
        token = str(request.data.get("send_token") or "") or None
        invoice, err = issue_invoice_from_window(target, request.user, token)
        if err and err.startswith("SEND_"):
            return Response({"detail": err}, status=409)
        if err == "SELLER_BANK_DETAILS_REQUIRED":
            # Не общий отказ: клиент называет сотруднику, чего именно не хватает (ИНН, адрес, расчётный счёт).
            from crm.services.invoice_lifecycle import invoice_missing_requisites

            return Response({"detail": err, "missing": invoice_missing_requisites(target)}, status=400)
        if err:
            return Response({"detail": err}, status=400)
        return Response(InvoiceSerializer(invoice, context=self.get_serializer_context()).data)

    @extend_schema(
        summary="Cancel an invoice (→ CANCELLED; not allowed if paid)",
        description=(
            "Причина обязательна (DOC-CANCEL): без неё 400 `REASON_REQUIRED`; она попадает в журнал проекта и в карточку "
            "отменённого счёта. В схеме поле необязательное: контракт ERP уже выше 1.0, новое обязательное поле запроса "
            "ломало бы его (CONTRACTS §7.1) — проверка на сервере."
        ),
        request=inline_serializer("CancelInvoice", fields={"reason": drf_serializers.CharField(required=False)}),
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="cancel", permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        invoice, err = crm_services.cancel_invoice(
            self.get_object(), request.user, reason=str(request.data.get("reason") or "")
        )
        if err:
            return Response({"detail": err}, status=400)
        return Response(InvoiceSerializer(invoice, context=self.get_serializer_context()).data)

    @extend_schema(
        summary="Create a manual DRAFT invoice (no signed contract)",
        description=(
            "Raise a DRAFT invoice directly on a deal WITHOUT a signed contract (Odoo / МойСклад "
            "«invoice without contract»; СНГ «счёт = оферта»). Populate lines from an active КП on "
            "the deal (`source_quote` → same billable projection as the contract path) and/or a "
            "manual line list (a catalog card `product_id`, or a text that finds or creates a draft card, "
            "ADR-0027). Amounts follow the КП presentation currency (UZS), never a cost "
            "currency. The invoice is born DRAFT and rides the existing issue / cancel lifecycle."
        ),
        request=inline_serializer(
            "CreateManualInvoice",
            fields={
                "deal": drf_serializers.IntegerField(),
                "source_quote": drf_serializers.IntegerField(required=False),
                "due_days": drf_serializers.IntegerField(required=False, allow_null=True),
                "issue": drf_serializers.BooleanField(
                    required=False,
                    help_text="Create and issue in one transaction; refused issue leaves no draft and no number.",
                ),
                "lines": drf_serializers.ListField(
                    required=False,
                    child=inline_serializer(
                        "ManualInvoiceLine",
                        fields={
                            "description": drf_serializers.CharField(required=False),
                            "product_id": drf_serializers.IntegerField(required=False, allow_null=True),
                            "quantity": drf_serializers.FloatField(),
                            "unit_price_excl_vat": drf_serializers.DecimalField(max_digits=14, decimal_places=2),
                        },
                    ),
                ),
            },
        ),
        responses={201: InvoiceSerializer, 400: OpenApiResponse(description="Validation / authorization error")},
        tags=["CRM"],
    )
    @action(detail=False, methods=["post"], url_path="create-manual", permission_classes=[IsAuthenticated])
    def create_manual(self, request):
        deal_id = request.data.get("deal")
        if not deal_id:
            return Response({"detail": "DEAL_ID_REQUIRED"}, status=400)
        source_quote = request.data.get("source_quote")
        invoice, err = crm_services.create_manual_invoice(
            int(deal_id),
            actor=request.user,
            source_quote_id=int(source_quote) if source_quote else None,
            lines=request.data.get("lines"),
            due_days=int(request.data["due_days"]) if request.data.get("due_days") else None,
            issue=request.data.get("issue") is True,
        )
        if err == "SELLER_BANK_DETAILS_REQUIRED":
            from crm.services.invoice_lifecycle import own_company_missing_requisites

            return Response({"detail": err, "missing": own_company_missing_requisites()}, status=400)
        if err:
            forbidden = {"ADMIN_VIEWER_CANNOT_ACT", "MEMBER_REQUIRED_FOR_ACTION"}
            http_status = 404 if err == "NOT_FOUND" else (403 if err in forbidden else 400)
            return Response({"detail": err}, status=http_status)
        return Response(InvoiceSerializer(invoice, context=self.get_serializer_context()).data, status=201)

    @extend_schema(summary="Generate invoice from a signed contract", tags=["CRM"])
    @action(
        detail=False,
        methods=["post"],
        url_path="generate-from-contract",
        permission_classes=[IsAuthenticated],
    )
    def generate_from_contract(self, request):
        contract_id = request.data.get("contract_id")
        due_days = int(request.data.get("due_days", DEFAULT_INVOICE_DUE_DAYS))
        if not contract_id:
            return Response({"detail": "CONTRACT_ID_REQUIRED"}, status=400)
        invoice, err = crm_services.generate_invoice_from_contract(
            int(contract_id),
            actor=request.user,
            due_days=due_days,
        )
        if err:
            return Response({"detail": err}, status=(404 if err == "NOT_FOUND" else 400))
        return Response(InvoiceSerializer(invoice).data, status=201)

    @extend_schema(
        summary="Record a payment against this invoice",
        tags=["CRM"],
        description=(
            "Идемпотентность по `reference`: повтор с тем же референсом, суммой и датой возвращает существующий "
            "платёж (200); тот же референс с другой суммой или датой — 409 `PAYMENT_REFERENCE_CONFLICT`. Пока платёжка "
            "клиента ждёт подтверждения, платёж записывается только с `other_payment` (иначе 409 `PAYMENT_PROOF_PENDING`; "
            "саму платёжку подтверждает `finance/receivables/{id}/confirm-payment/`)."
        ),
        responses={
            200: OpenApiResponse(description="Повтор: существующий платёж с тем же референсом, суммой и датой"),
            201: PaymentSerializer,
            409: OpenApiResponse(description="PAYMENT_REFERENCE_CONFLICT / PAYMENT_PROOF_PENDING"),
        },
        request=inline_serializer(
            "RecordPayment",
            fields={
                "amount": drf_serializers.DecimalField(max_digits=14, decimal_places=2),
                "paid_at": drf_serializers.DateField(),
                "method": drf_serializers.CharField(required=False, default="BANK_TRANSFER"),
                "reference": drf_serializers.CharField(required=False, default=""),
                "other_payment": drf_serializers.BooleanField(required=False, default=False),
            },
        ),
    )
    @action(detail=True, methods=["post"], url_path="record-payment", permission_classes=[IsAuthenticated])
    def record_payment(self, request, pk=None):
        payment, err = crm_services.record_payment(
            int(pk),
            actor=request.user,
            amount=request.data.get("amount"),
            paid_at=request.data.get("paid_at"),
            method=request.data.get("method", "BANK_TRANSFER"),
            reference=request.data.get("reference", ""),
            proof_file=request.FILES.get("proof_file"),
            other_payment=drf_serializers.BooleanField().run_validation(request.data.get("other_payment", False)),
        )
        if err:
            if err in ("MEMBER_REQUIRED_FOR_ACTION", "ROLE_NOT_PERMITTED"):
                return Response({"detail": err}, status=403)
            if err in ("PAYMENT_REFERENCE_CONFLICT", "PAYMENT_PROOF_PENDING"):
                return Response({"detail": err}, status=409)
            return Response({"detail": err}, status=(404 if err == "NOT_FOUND" else 400))
        # Повтор с тем же референсом, суммой и датой — тот же платёж, 200 (не новая запись).
        return Response(
            PaymentSerializer(payment).data, status=200 if getattr(payment, "idempotent_replay", False) else 201
        )

    @extend_schema(
        summary="Окно «Отправка» перед «Выпустить акт» по этому счёту: кому уйдёт акт (OUTBOX)",
        responses={200: ActOutboxWindowSerializer},
        tags=["CRM"],
    )
    @action(detail=True, methods=["get"], url_path="act-send-window", permission_classes=[IsAuthenticated])
    def act_send_window(self, request, pk=None):
        from crm.services import act_sending
        from crm.services.act_flow import may_issue_acts
        from crm.services.invoice_lifecycle import _assert_seller_may_act_on_invoice

        target = self.get_object()
        require_action_right(request.user, "fulfillment.act")
        if not may_issue_acts(request.user):
            return Response({"detail": "MEMBER_REQUIRED_FOR_ACTION"}, status=403)
        if err := _assert_seller_may_act_on_invoice(target, request.user):
            return Response({"detail": err}, status=403)
        window, err = act_sending.window_before_issue(target.pk)
        if err:
            return Response({"detail": err}, status=409)
        return Response(window)

    @extend_schema(
        summary="Выпустить акт по счёту (OUTBOX: отправка — только с подписью окна)",
        description=(
            "С `send_token` окна «Отправка» акт выпускается и отправляется одним действием. Без него выпуск возможен, "
            "только когда отправлять некому (клиенту ничего не уходит), иначе 409 `SEND_CONFIRMATION_REQUIRED`."
        ),
        request=OutboxSendInOptionalSerializer,
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="generate-act", permission_classes=[IsAuthenticated])
    def generate_act(self, request, pk=None):
        from crm.services import act_sending

        act, err = act_sending.issue_act_from_window(int(pk), request.user, _send_token(request))
        if err:
            conflict = err == "ACT_NOT_DELIVERED" or err.startswith("SEND_")
            return Response({"detail": err}, status=404 if err == "NOT_FOUND" else 409 if conflict else 400)
        return Response(ActSerializer(act).data, status=201)


class PaymentViewSet(ListScopeMixin, RoleGatedViewMixin, viewsets.ReadOnlyModelViewSet):
    """Платежи — ТОЛЬКО чтение (Rule 8).

    Запись идёт исключительно через `invoices/{id}/record-payment/` → сервис
    `record_payment`, который проверяет права покупателя, статус счёта и
    положительность суммы, пересчитывает `amount_paid`/статус и пишет в аудит.
    Сырой `POST /crm/payments/` всё это обходил: любой аутентифицированный
    пользователь мог вписать в реестр строку (в т.ч. отрицательную) по ЧУЖОМУ
    счёту, а `amount_paid` счёта при этом не менялся — реестр расходился со счётом.
    """

    required_permissions: dict = {}
    # ACCESS-0: платежи по счетам читает держатель финансовых прав
    required_read_permissions = dict.fromkeys(("list", "retrieve", "download_receipt"), READ_FINANCE)
    serializer_class = PaymentSerializer
    permission_classes = [IsAuthenticated, IsCompanyMemberOrPlatformAdmin]
    filterset_class = PaymentFilter

    test_company_path = "invoice__deal__company"

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Payment.objects.none()
        user = self.request.user
        qs = Payment.objects.select_related("invoice__deal__company").order_by("-paid_at")
        # Administrator and own-company staff (the seller of every deal) see every billing
        # record; a buyer account sees its own company's deals (until M2-ERP-01).
        if _sees_all_billing(user):
            return qs
        return qs.filter(
            _billing_visibility_q(
                user,
                self.request,
                deal_path="invoice__deal",
            )
        ).distinct()

    @extend_schema(summary="Download the payment receipt PDF (D2a)", tags=["CRM"])
    @action(detail=True, methods=["get"], url_path="download-receipt")
    def download_receipt(self, request, pk=None):
        # Квитанция — печатный артефакт платежа (Odoo Payment Receipt). Ленивая догенерация
        # через 202 + Retry-After, как у остальных документов (ARCH-03).
        return _stream_or_render_pdf(self.get_object())


class ActViewSet(
    ListScopeMixin,
    RoleGatedViewMixin,
    ActFlowMixin,
    CommercialSigningMixin,
    DocumentLinksMixin,
    viewsets.ReadOnlyModelViewSet,
):
    """Акты — только чтение плюс сервисные экшены ниже (Rule 8).

    Выпуск — через `invoices/{id}/generate-act/` (там же проверяется роутинг
    продавца, аудит H4), подпись — через `acts/{id}/sign/`. Сырые create/update/
    destroy обходили обе проверки и позволяли проставить номер, статус и даты руками.
    """

    required_permissions = {
        "cancel": "fulfillment.act",
        "reissue": "fulfillment.act",
        "remind": "fulfillment.act",
        "send": "fulfillment.act",
        "attach_scan": "fulfillment.act",  # D2-5: скан подписанного акта
        "record_return": "fulfillment.act",
        "mark_accepted": "fulfillment.act",  # КЛИЕНТ-ЗА-2: клиент принял акт (заметка или скан)
        "request_signing": "fulfillment.act",
        "signing_status": "fulfillment.act",
        # ДК-3б: ссылки клиента на акт — тот, кто его выпускает
        "revoke_client_links": "fulfillment.act",
    }
    signing_kind = "act"
    document_link_kind = "act"

    serializer_class = ActSerializer
    permission_classes = [IsAuthenticated, IsCompanyMemberOrPlatformAdmin]
    filterset_class = ActFilter

    test_company_path = "deal__company"

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Act.objects.none()
        user = self.request.user
        qs = Act.objects.select_related("deal__company", "contract", "invoice", "status").order_by("-created_at")
        # Administrator and own-company staff (the seller of every deal) see every billing
        # record; a buyer account sees its own company's deals (until M2-ERP-01).
        if _sees_all_billing(user):
            return qs
        return qs.filter(act_visibility_q(user, self.request)).distinct()

    @action(detail=True, methods=["get"], url_path="download-pdf")
    def download_pdf(self, request, pk=None):
        return _stream_or_render_pdf(self.get_object())

    @action(detail=True, methods=["get"], url_path="download-signed")
    def download_signed(self, request, pk=None):
        return stream_file_field(self.get_object().signed_file)

    @extend_schema(
        summary="Окно «Отправка» для акта: кому, как, от кого, на каком языке (OUTBOX)",
        responses={200: ActOutboxWindowSerializer},
        tags=["CRM"],
    )
    @action(detail=True, methods=["get"], url_path="send-window", permission_classes=[IsAuthenticated])
    def send_window(self, request, pk=None):
        from crm.services import act_sending
        from crm.services.act_flow import may_issue_acts

        target = self.get_object()
        require_action_right(request.user, "fulfillment.act")
        if not may_issue_acts(request.user):
            return Response({"detail": "MEMBER_REQUIRED_FOR_ACTION"}, status=403)
        window, err = act_sending.window_for(target)
        if err:
            return Response({"detail": err}, status=409)
        return Response(window)

    @extend_schema(
        summary="Отправить выпущенный акт клиенту (только из подтверждённого окна «Отправка»)",
        request=OutboxSendInSerializer,
        responses={200: ActSerializer},
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="send", permission_classes=[IsAuthenticated])
    def send(self, request, pk=None):
        from crm.services import act_sending

        act, err = act_sending.send_act(self.get_object().id, request.user, _send_token(request))
        if err:
            return _window_refusal(err)
        return Response(ActSerializer(act, context=self.get_serializer_context()).data)

    @extend_schema(
        summary="Remind the customer that the act awaits acceptance (issuer side)",
        description=(
            "Исполнитель повторно приглашает заказчика ответить по выставленному акту. Уходит "
            "ТО ЖЕ письмо «акт ждёт подтверждения», а не новый его вид — число писем на отрезке "
            "не растёт (аналог Resend у DocuSign). Не чаще раза в сутки на документ: ограничение "
            "взято у PandaDoc, иначе кнопка становится инструментом спама. Как и отправка, только с подписью окна "
            "«Отправка» (`send_token`)."
        ),
        request=OutboxSendInOptionalSerializer,
        responses={
            200: ActSerializer,
            400: OpenApiResponse(description="ACT_REMINDER_TOO_SOON / ACT_ISSUER_SIDE_REQUIRED / ACT_NOT_SENT"),
        },
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="remind")
    def remind(self, request, pk=None):
        act, err = crm_services.remind_act_acceptance(self.get_object().id, request.user, _send_token(request))
        if err:
            return _window_refusal(err)
        return Response(ActSerializer(act, context=self.get_serializer_context()).data)

    @extend_schema(
        summary="Cancel (void) an act — issuer side only",
        description=(
            "Выпустившая сторона отзывает собственный акт. Причина обязательна и уходит "
            "заказчику вместе с уведомлением (так же устроены void у DocuSign и cancel у Adobe "
            "Acrobat Sign). Статус терминальный: согласованный обеими сторонами акт не "
            "отзывается — его судьбу решает новый акт."
        ),
        request=inline_serializer("CancelAct", fields={"reason": drf_serializers.CharField()}),
        responses={
            200: ActSerializer,
            400: OpenApiResponse(description="REASON_REQUIRED / ACT_CANCEL_NOT_ALLOWED / ACT_ISSUER_SIDE_REQUIRED"),
        },
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="cancel")
    def cancel(self, request, pk=None):
        act, err = crm_services.cancel_act(self.get_object().id, request.user, reason=request.data.get("reason", ""))
        if err:
            return Response({"detail": err}, status=400)
        return Response(ActSerializer(act, context=self.get_serializer_context()).data)

    @extend_schema(
        summary="Re-issue a rejected act — issuer side only",
        description=(
            "Заказчик вернул акт с причиной, исполнитель исправил и выпускает ЗАНОВО. Тот же "
            "документ и тот же номер — второй акт по счёту не создаётся (эталон Odoo: "
            "исправленный черновик подтверждают, а не плодят рядом второй). Редакция шаблона "
            "и формулировки замораживаются заново — это новая выдача. Клиенту уходит только с `send_token` окна "
            "«Отправка»; без него выпуск возможен, когда отправлять некому."
        ),
        request=OutboxSendInOptionalSerializer,
        responses={
            200: ActSerializer,
            400: OpenApiResponse(description="ACT_REISSUE_NOT_ALLOWED / ACT_ISSUER_SIDE_REQUIRED"),
        },
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="reissue")
    def reissue(self, request, pk=None):
        from crm.services import act_sending

        act, err = act_sending.reissue_act_from_window(self.get_object().id, request.user, _send_token(request))
        if err:
            return _window_refusal(err)
        return Response(ActSerializer(act, context=self.get_serializer_context()).data)


class FulfillmentViewSet(ListScopeMixin, RoleGatedViewMixin, viewsets.ReadOnlyModelViewSet):
    """Отгрузки — только чтение плюс экшен `update-status` (Rule 8).

    Сырой CRUD позволял, среди прочего, проставить или сбросить `contract` —
    привязку к владельцу, от которой зависит видимость записи для продавца.
    """

    required_permissions = {
        "update_status": "fulfillment.manage",
    }

    serializer_class = FulfillmentSerializer
    permission_classes = [IsAuthenticated, IsCompanyMemberOrPlatformAdmin]
    filterset_class = FulfillmentFilter

    test_company_path = "deal__company"

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Fulfillment.objects.none()
        user = self.request.user
        qs = Fulfillment.objects.select_related("deal__company").order_by("-updated_at")
        # Administrator and own-company staff (the seller of every deal) see every billing
        # record; a buyer account sees its own company's deals (until M2-ERP-01).
        if _sees_all_billing(user):
            return qs
        return qs.filter(_billing_visibility_q(user, self.request, deal_path="deal")).distinct()

    @extend_schema(
        summary="Update fulfillment status",
        responses={
            200: FulfillmentSerializer,
            400: OpenApiResponse(
                description="DEAL_ID_AND_STATUS_REQUIRED / DEAL_ID_INVALID / FULFILLMENT_INVALID_STATUS"
            ),
            404: OpenApiResponse(description="NOT_FOUND (сделки нет)"),
            409: OpenApiResponse(
                description="FULFILLMENT_NOT_READY (отгрузку ещё не создала задача после договора) / "
                "CONTRACT_NOT_SIGNED / INVOICE_NOT_ISSUED (товар ещё не может уйти со склада) / GOODS_NOT_SHIPPED "
                "(принять или оспорить можно только отгруженное)"
            ),
        },
        tags=["CRM"],
    )
    @action(detail=False, methods=["post"], url_path="update-status", permission_classes=[IsAuthenticated])
    def update_status(self, request):
        deal_id = request.data.get("deal_id")
        status_code = request.data.get("status")
        if not deal_id or not status_code:
            return Response({"detail": "DEAL_ID_AND_STATUS_REQUIRED"}, status=400)
        try:
            deal_pk = int(deal_id)
        except (TypeError, ValueError):
            return Response({"detail": "DEAL_ID_INVALID"}, status=400)
        extra = {k: request.data.get(k) for k in ("tracking_number", "carrier", "expected_delivery_date", "notes")}
        obj, err = crm_services.update_fulfillment_status(
            deal_pk,
            request.user,
            status_code,
            **extra,
        )
        if err:
            http_status = {
                "FULFILLMENT_NOT_READY": 409,
                "CONTRACT_NOT_SIGNED": 409,
                "INVOICE_NOT_ISSUED": 409,
                "GOODS_NOT_SHIPPED": 409,
                "NOT_FOUND": 404,
            }.get(err, 400)
            return Response({"detail": err}, status=http_status)
        return Response(FulfillmentSerializer(obj).data)

    @extend_schema(summary="Download the delivery note PDF (D2b)", tags=["CRM"])
    @action(detail=True, methods=["get"], url_path="download-note")
    def download_note(self, request, pk=None):
        # Накладная — печатный артефакт отгрузки (Odoo Delivery Slip).
        return _stream_or_render_pdf(self.get_object())

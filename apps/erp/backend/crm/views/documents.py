"""«Документы 2.0» ViewSets — template library + generated documents.

Thin wrappers (Rule 8): authorize → validate → ONE service call → return. All
tenant scoping is company-derived from the caller's active memberships (IDOR-safe);
platform-admin viewers are refused on every mutation via the services.
"""

from django.db.models import ProtectedError, Q
from documents.models.documents import BaseRole
from drf_spectacular.utils import (
    OpenApiParameter,
    OpenApiResponse,
    extend_schema,
    extend_schema_view,
    inline_serializer,
)
from parties.test_companies import ListScopeMixin
from rest_framework import mixins
from rest_framework import serializers as drf_serializers
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from core.file_streaming import stream_file_field
from core.permissions import RoleGatedViewMixin
from crm import services as crm_services
from crm.models import DocumentTemplate, GeneratedDocument
from crm.serializers import (
    DocumentTemplateCopySerializer,
    DocumentTemplateCreateSerializer,
    DocumentTemplateErrorSerializer,
    DocumentTemplateSerializer,
    DocumentTemplateWriteSerializer,
    GeneratedDocumentSerializer,
)

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _languages_of(data) -> dict | None:
    """Тексты uz/en из тела запроса (вид «КП»): присланные ключи, иначе None — язык не менялся."""
    found = {key: data[f"body_html_{key}"] for key in ("uz", "en") if f"body_html_{key}" in data}
    return found or None


_TERM_KEYS = (
    "base_role",
    "term_rule",
    "renewal_mode",
    "notice_days",
    "confidentiality_years",
    "trade_secret_indefinite",
    "renewal_notice",
)


class DocumentSendEmailThrottle(UserRateThrottle):
    """Per-user rate cap on document email dispatch — the platform must not become an open
    spam/phishing relay via arbitrary `to` (F2-3/MAJOR-2). Rate from settings `document_send_email`."""

    scope = "document_send_email"


class DocumentPreviewThrottle(UserRateThrottle):
    """Per-user rate cap on the template live-preview endpoint — it sanitises and renders up to
    100k of body HTML on every call with only IsAuthenticated (F3-1/III-5). Rate from settings
    `document_preview`."""

    scope = "document_preview"


def _user_company_ids(user):
    return list(user.memberships.filter(is_active=True).values_list("company_id", flat=True))


def _brand_preview_field():
    """Inline serializer for the flat letterhead slice (T1-a) — the header/footer branding the SPA
    wraps the sanitised body in. Shared by the preview response + the generated-document serializer."""
    return inline_serializer(
        "DocumentBrandPreview",
        fields={
            "seller_name": drf_serializers.CharField(),
            "inn": drf_serializers.CharField(allow_blank=True),
            "address": drf_serializers.CharField(allow_blank=True),
            "phone": drf_serializers.CharField(allow_blank=True),
            "email": drf_serializers.CharField(allow_blank=True),
            "logo_url": drf_serializers.CharField(allow_null=True),
            "footer_text": drf_serializers.CharField(allow_blank=True),
            "accent": drf_serializers.CharField(),
            "accent_contrast": drf_serializers.CharField(),
            "signatory_name": drf_serializers.CharField(allow_blank=True),
            "signatory_position": drf_serializers.CharField(allow_blank=True),
        },
    )


def _as_flag(value, *, default: bool | None) -> bool | None:
    """`is_active` из тела: не прислан или `null` — `default` (при правке `None` — «не менять»); строки `false`/`0`/`no` — ложь."""
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "no", "off")
    return bool(value)


# ДОК-13: образец, снятый с показа миграцией (на него ссылается выпущенный документ), в библиотеке не виден
_ACTIVE_SAMPLE_Q = Q(company__isnull=True, is_sample=True, is_active=True)


def _template_error(exc):
    """400 `{"detail": CODE}`; у `TEMPLATE_MISSING_REQUIRED_BLOCKS` — ещё `missing_blocks`
    (`[{code, label}]`): редактор называет недостающие блоки по именам (C2A-G-5)."""
    from crm.services.document_blocks import DOCUMENT_BLOCKS

    body = {"detail": exc.messages[0]}
    params = exc.params if isinstance(getattr(exc, "params", None), dict) else {}
    missing = params.get("missing_blocks")
    if missing:
        body["missing_blocks"] = [{"code": code, "label": DOCUMENT_BLOCKS.get(code, code)} for code in missing]
    return Response(body, status=400)


_TEMPLATE_REFUSAL = OpenApiResponse(
    response=DocumentTemplateErrorSerializer,
    description="TEMPLATE_NAME_REQUIRED / TEMPLATE_NAME_TOO_LONG / TEMPLATE_BODY_TOO_LARGE / TEMPLATE_KIND_INVALID / "
    "TEMPLATE_MISSING_REQUIRED_BLOCKS (with `missing_blocks`) / TEMPLATE_IN_USE (delete)",
)
_TEMPLATE_FORBIDDEN = OpenApiResponse(
    description="ROLE_NOT_PERMITTED / NO_COMPANY / SETTINGS_EDIT_REQUIRED / TEMPLATE_NOT_EDITABLE"
)


@extend_schema_view(
    create=extend_schema(
        summary="Create a company template",
        description="A new template is active unless `is_active=false` (a draft). An active legal template must carry its required blocks; a draft is saved freely.",
        request=DocumentTemplateCreateSerializer,
        responses={201: DocumentTemplateSerializer, 400: _TEMPLATE_REFUSAL, 403: _TEMPLATE_FORBIDDEN},
        tags=["CRM"],
    ),
    update=extend_schema(
        summary="Update a company template",
        request=DocumentTemplateWriteSerializer,
        responses={200: DocumentTemplateSerializer, 400: _TEMPLATE_REFUSAL, 403: _TEMPLATE_FORBIDDEN},
        tags=["CRM"],
    ),
    partial_update=extend_schema(
        summary="Partially update a company template",
        request=DocumentTemplateWriteSerializer,
        responses={200: DocumentTemplateSerializer, 400: _TEMPLATE_REFUSAL, 403: _TEMPLATE_FORBIDDEN},
        tags=["CRM"],
    ),
    destroy=extend_schema(
        summary="Delete a company template",
        description="A template that already produced documents cannot be deleted (400 TEMPLATE_IN_USE) — deactivate it.",
        responses={204: None, 400: _TEMPLATE_REFUSAL, 403: _TEMPLATE_FORBIDDEN},
        tags=["CRM"],
    ),
)
class DocumentTemplateViewSet(RoleGatedViewMixin, viewsets.ModelViewSet):
    """Company template library. Read = own templates + platform samples («скопировать
    к себе»); write is gated on the `settings.edit` CompanyRole permission and limited
    to the caller's own company (never samples, never another tenant)."""

    required_permissions = {
        "create": "settings.edit",
        "update": "settings.edit",
        "partial_update": "settings.edit",
        "destroy": "settings.edit",
        "copy": "settings.edit",
        "preview": "settings.edit",
        # ШАБЛ-1: загрузка текста из Word — право на настройки или на договоры; скачивание — любому читающему
        "word": ("settings.edit", "contract.manage"),
        # ДОК-10: редакции и утверждение шаблонов договоров; утверждает держатель зоны «Право».
        "create_contract": "contract.manage",
        "new_edition": "contract.manage",
        "submit": "contract.manage",
        "recall": "contract.manage",
        "approve": "contract.approve_template",
        "return_to_draft": "contract.approve_template",
    }

    serializer_class = DocumentTemplateSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if not getattr(self, "swagger_fake_view", False):
            context["owner_company_id"] = crm_services.resolve_owner_company_id(self.request.user)
        return context

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return DocumentTemplate.objects.none()
        owner_company_id = crm_services.resolve_owner_company_id(self.request.user)
        # Own templates + global samples (readable by all, copy-source only).
        return (
            DocumentTemplate.objects.filter(Q(company_id=owner_company_id) | _ACTIVE_SAMPLE_Q)
            .select_related("kind", "company")
            .order_by("-is_sample", "name")
        )

    def _owner_company(self):
        from accounts.models import Company
        from accounts.services.permissions import member_has_permission

        user = self.request.user
        company_id = crm_services.resolve_owner_company_id(user)
        if not company_id:
            raise PermissionDenied("NO_COMPANY")
        if not (getattr(user, "is_superuser", False) or member_has_permission(user, company_id, "settings.edit")):
            raise PermissionDenied("SETTINGS_EDIT_REQUIRED")
        return Company.objects.get(pk=company_id)

    def _assert_owned(self, instance):
        owner_company_id = crm_services.resolve_owner_company_id(self.request.user)
        if instance.company_id is None or instance.company_id != owner_company_id:
            raise PermissionDenied("TEMPLATE_NOT_EDITABLE")

    def create(self, request, *args, **kwargs):
        from django.core.exceptions import ValidationError as DjangoValidationError

        company = self._owner_company()
        try:
            template = crm_services.create_template(
                company,
                request.user,
                name=request.data.get("name", ""),
                kind_code=request.data.get("kind") or "",  # ДОК-13: «Произвольный» выведен — вид обязателен
                body_html=request.data.get("body_html", ""),
                is_active=_as_flag(request.data.get("is_active"), default=True),
                languages=_languages_of(request.data),
                params=request.data.get("params"),
            )
        except DjangoValidationError as exc:
            # Сервисные коды обязаны доехать как {"detail": CODE} — без перехвата Django
            # отдаёт HTML-страницу «Bad Request», которую SPA не может ни разобрать, ни перевести.
            return _template_error(exc)
        return Response(self.get_serializer(template).data, status=201)

    def update(self, request, *args, **kwargs):
        from django.core.exceptions import ValidationError as DjangoValidationError

        instance = self.get_object()
        self._owner_company()  # gate on settings.edit
        self._assert_owned(instance)
        try:
            template = crm_services.update_template(
                instance,
                name=request.data.get("name"),
                kind_code=request.data.get("kind"),
                body_html=request.data.get("body_html"),
                is_active=_as_flag(request.data.get("is_active"), default=None),
                term={k: request.data[k] for k in _TERM_KEYS if k in request.data},
                languages=_languages_of(request.data),
                params=request.data.get("params"),
            )
        except DjangoValidationError as exc:
            return _template_error(exc)
        return Response(self.get_serializer(template).data)

    def partial_update(self, request, *args, **kwargs):
        return self.update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        self._owner_company()
        self._assert_owned(instance)
        from crm.services.contract_templates import is_locked

        if is_locked(instance):  # утверждённый шаблон договора — след для договоров; не удаляется
            return Response({"detail": "TEMPLATE_LOCKED"}, status=400)
        try:
            instance.delete()
        except ProtectedError:
            # GeneratedDocument.template is on_delete=PROTECT — a template that already produced
            # documents can't be hard-deleted (would 500). The UI offers soft-deactivation
            # (is_active=False) instead (III-1).
            return Response({"detail": "TEMPLATE_IN_USE"}, status=400)
        return Response(status=204)

    # ── ДОК-10: шаблоны договоров ──────────────────────────────────────────────────────────────────────────────────────

    def _contract_action(self, request, fn, *args, status=200):
        template, err = fn(*args)
        if err:
            return Response({"detail": err}, status=403 if err.endswith("FORBIDDEN") else 400)
        return Response(self.get_serializer(template).data, status=status)

    @extend_schema(
        summary="Contract templates of the company with approval status (ДОК-10)",
        tags=["CRM"],
        responses={200: DocumentTemplateSerializer(many=True)},
    )
    @action(detail=False, methods=["get"], url_path="contracts")
    def contracts(self, request):
        from crm.services import contract_templates as svc

        company_id = crm_services.resolve_owner_company_id(request.user)
        rows = svc.contract_templates_of(company_id).order_by("counterparty_kind", "subject", "name", "-edition")
        return Response(self.get_serializer(rows, many=True).data)

    @extend_schema(
        summary="Approved contract templates offered in a deal (ДОК-10)",
        tags=["CRM"],
        parameters=[OpenApiParameter("deal_id", int, required=True)],
        responses={200: DocumentTemplateSerializer(many=True)},
    )
    @action(detail=False, methods=["get"], url_path="offered")
    def offered(self, request):
        """Только утверждённые шаблоны вида контрагента сделки; `default` — шаблон по умолчанию из настроек."""
        from accounts.services.permissions import is_seller, sees_all_deals
        from crm.models import Deal
        from crm.services import contract_templates as svc

        try:
            deal_id = int(request.query_params.get("deal_id") or 0)
        except ValueError:
            return Response({"detail": "BAD_ID"}, status=400)
        deals = Deal.objects.select_related("company").filter(pk=deal_id)
        if not (sees_all_deals(request.user) or is_seller(request.user)):
            deals = deals.filter(
                company_id__in=request.user.memberships.filter(is_active=True).values_list("company_id", flat=True)
            )
        deal = deals.first()
        if deal is None:
            return Response({"detail": "DEAL_NOT_FOUND"}, status=404)
        company_id = crm_services.resolve_owner_company_id(request.user)
        from accounts.models import Company

        seller = Company.objects.get(pk=company_id)
        kind = svc.counterparty_kind_of(deal.company)
        chosen, _ = svc.pick_template(seller, deal.company)
        rows = svc.offered_templates(seller, kind).order_by("subject", "name")
        data = self.get_serializer(rows, many=True).data
        return Response({"counterparty_kind": kind, "default_id": chosen.id if chosen else None, "items": data})

    @extend_schema(
        summary="New contract template from the standard text, draft edition 1 (ДОК-10)",
        tags=["CRM"],
        request=inline_serializer(
            "ContractTemplateCreate",
            fields={
                "name": drf_serializers.CharField(),
                "counterparty_kind": drf_serializers.ChoiceField(choices=["client", "partner"]),
                "subject": drf_serializers.ChoiceField(choices=["supply", "services"]),
                "base_role": drf_serializers.ChoiceField(choices=BaseRole.choices, required=False),
            },
        ),
        responses={201: DocumentTemplateSerializer, 400: _TEMPLATE_REFUSAL},
    )
    @action(detail=False, methods=["post"], url_path="create-contract")
    def create_contract(self, request):
        from django.core.exceptions import ValidationError as DjangoValidationError

        from accounts.models import Company
        from crm.services import contract_templates as svc

        company_id = crm_services.resolve_owner_company_id(request.user)
        if not company_id:
            return Response({"detail": "NO_COMPANY"}, status=400)
        try:
            template, err = svc.create_from_standard(
                Company.objects.get(pk=company_id),
                request.user,
                name=request.data.get("name", ""),
                counterparty_kind=request.data.get("counterparty_kind", ""),
                subject=request.data.get("subject", ""),
                base_role=request.data.get("base_role", "") or "",
            )
        except DjangoValidationError as exc:
            return _template_error(exc)
        if err:
            return Response({"detail": err}, status=400)
        return Response(self.get_serializer(template).data, status=201)

    @extend_schema(
        summary="New edition of an approved contract template (draft copy)",
        tags=["CRM"],
        request=None,
        responses={201: DocumentTemplateSerializer, 400: _TEMPLATE_REFUSAL},
    )
    @action(detail=True, methods=["post"], url_path="new-edition")
    def new_edition(self, request, pk=None):
        from crm.services import contract_templates as svc

        self._assert_owned(self.get_object())
        return self._contract_action(request, svc.new_edition, self.get_object(), request.user, status=201)

    @extend_schema(
        summary="Send a draft contract template to approval",
        tags=["CRM"],
        request=None,
        responses={200: DocumentTemplateSerializer, 400: _TEMPLATE_REFUSAL},
    )
    @action(detail=True, methods=["post"], url_path="submit")
    def submit(self, request, pk=None):
        from crm.services import contract_templates as svc

        self._assert_owned(self.get_object())
        response = self._contract_action(request, svc.submit_for_approval, self.get_object(), request.user)
        if response.status_code == 200:
            # Предупреждение, не запрет: подстановки, которых система не знает, остаются в договоре как есть
            response.data["unknown_placeholders"] = svc.unknown_placeholders(self.get_object())
        return response

    @extend_schema(
        summary="Take a contract template back from approval (whoever may send it)",
        tags=["CRM"],
        request=None,
        responses={200: DocumentTemplateSerializer, 400: _TEMPLATE_REFUSAL},
    )
    @action(detail=True, methods=["post"], url_path="recall")
    def recall(self, request, pk=None):
        from crm.services import contract_templates as svc

        self._assert_owned(self.get_object())
        return self._contract_action(request, svc.recall_from_approval, self.get_object(), request.user)

    @extend_schema(
        summary="Approve a contract template (holder of contract.approve_template)",
        tags=["CRM"],
        request=None,
        responses={200: DocumentTemplateSerializer, 400: _TEMPLATE_REFUSAL},
    )
    @action(detail=True, methods=["post"], url_path="approve")
    def approve(self, request, pk=None):
        from crm.services import contract_templates as svc

        self._assert_owned(self.get_object())
        return self._contract_action(request, svc.approve, self.get_object(), request.user)

    @extend_schema(
        summary="Return a contract template on approval back to draft",
        tags=["CRM"],
        request=None,
        responses={200: DocumentTemplateSerializer, 400: _TEMPLATE_REFUSAL},
    )
    @action(detail=True, methods=["post"], url_path="return-to-draft")
    def return_to_draft(self, request, pk=None):
        from crm.services import contract_templates as svc

        self._assert_owned(self.get_object())
        return self._contract_action(request, svc.return_to_draft, self.get_object(), request.user)

    @extend_schema(
        summary="Copy a platform sample into the caller's company",
        request=DocumentTemplateCopySerializer,
        responses={201: DocumentTemplateSerializer, 400: _TEMPLATE_REFUSAL, 403: _TEMPLATE_FORBIDDEN},
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="copy")
    def copy(self, request, pk=None):
        from django.core.exceptions import ValidationError as DjangoValidationError

        source = self.get_object()
        company = self._owner_company()
        # Название из окна «Скопировать к себе» (C2A-G-4); без него — «<образец> (копия)». Пустое/слишком
        # длинное проверяет тот же сервис, что и создание.
        raw_name = request.data.get("name")
        if raw_name is None:
            name = f"{source.name} (копия)"
        else:
            name = raw_name if isinstance(raw_name, str) else ""
        try:
            template = crm_services.create_template(
                company,
                request.user,
                name=name,
                kind_code=source.kind.code,
                body_html=source.body_html,
            )
        except DjangoValidationError as exc:
            return _template_error(exc)
        return Response(self.get_serializer(template).data, status=201)

    @extend_schema(
        summary="Live-preview a template body against sample data (no DB write)",
        deprecated=True,
        extensions={"x-sunset": "2027-06-01"},
        tags=["CRM"],
        request=inline_serializer(
            "DocumentTemplatePreviewRequest",
            fields={
                "body_html": drf_serializers.CharField(required=False, allow_blank=True),
                "kind": drf_serializers.CharField(
                    required=False,
                    help_text="Код вида шаблона (CONTRACT, INVOICE, ACT — каркас вида и образцы блоков; иначе общий каркас).",
                ),
            },
        ),
        responses={
            200: inline_serializer(
                "DocumentTemplatePreview",
                fields={
                    "rendered_html": drf_serializers.CharField(),
                    "placeholders_used": drf_serializers.ListField(child=drf_serializers.CharField()),
                    "warnings": drf_serializers.ListField(child=drf_serializers.CharField()),
                    # Letterhead slice (name/ИНН/лого/подвал/accent) so the SPA renders the FULL
                    # branded document, not the bare body (T1-a).
                    "brand": _brand_preview_field(),
                    # Full branded document HTML rendered by the REAL PDF template — the 1:1 iframe
                    # preview that replaces the hand-written React letterhead.
                    "document_html": drf_serializers.CharField(),
                },
            ),
            400: OpenApiResponse(
                description="NO_COMPANY / TEMPLATE_BODY_TOO_LARGE / TEMPLATE_KIND_INVALID (error code)"
            ),
        },
    )
    @action(detail=False, methods=["post"], url_path="preview", throttle_classes=[DocumentPreviewThrottle])
    def preview(self, request):
        """Deprecated (ДОК-14): the sample is a PDF of the real generator, see `document_samples.py`. Kept until the
        sunset date of the contract, then removed together with `document_preview.py` and `documents/preview.py`."""
        from django.core.exceptions import ValidationError as DjangoValidationError

        from accounts.models import Company

        company_id = crm_services.resolve_owner_company_id(request.user)
        if not company_id:
            return Response({"detail": "NO_COMPANY"}, status=400)
        kind_code = request.data.get("kind") or None
        if kind_code is not None and not isinstance(kind_code, str):
            return Response({"detail": "TEMPLATE_KIND_INVALID"}, status=400)  # список или объект — не 500
        try:
            result = crm_services.preview_template(
                Company.objects.get(pk=company_id),
                request.user,
                body_html=request.data.get("body_html", ""),
                kind_code=kind_code,
            )
        except DjangoValidationError as exc:
            return Response({"detail": exc.messages[0]}, status=400)
        return Response(result)

    @extend_schema(
        summary="Placeholder catalogue for the template editor (grouped)",
        tags=["CRM"],
        responses={
            200: inline_serializer(
                "DocumentPlaceholderCatalog",
                fields={
                    "groups": drf_serializers.ListField(
                        child=inline_serializer(
                            "DocumentPlaceholderGroup",
                            fields={
                                "key": drf_serializers.CharField(),
                                "label": drf_serializers.CharField(),
                                "label_key": drf_serializers.CharField(help_text="i18n-ключ подписи группы для SPA"),
                                "items": drf_serializers.ListField(
                                    child=inline_serializer(
                                        "DocumentPlaceholder",
                                        fields={
                                            "code": drf_serializers.CharField(),
                                            "label": drf_serializers.CharField(),
                                            "label_key": drf_serializers.CharField(
                                                help_text="i18n-ключ подписи для SPA"
                                            ),
                                        },
                                    )
                                ),
                            },
                        )
                    ),
                    # E2: обязательные блоки по видам юр-документов — редактор подсказывает
                    # и называет недостающее при TEMPLATE_MISSING_REQUIRED_BLOCKS.
                    "required_blocks": drf_serializers.DictField(
                        child=drf_serializers.ListField(child=drf_serializers.CharField())
                    ),
                },
            )
        },
    )
    @action(detail=False, methods=["get"], url_path="placeholders")
    def placeholders(self, request):
        """Advertised `{{code}}` placeholders in two groups (dynamic data vs company requisites
        already printed in the letterhead шапка) — the editor helper (T1-c). Plus the E2
        required-block sets per legal kind (one catalogue — the editor and the integrity
        check can't drift)."""
        from crm.services.document_blocks import REQUIRED_TEMPLATE_BLOCKS
        from crm.services.document_placeholders import placeholder_groups_with_keys

        return Response(
            {
                "groups": placeholder_groups_with_keys(),
                "required_blocks": {kind: list(codes) for kind, codes in REQUIRED_TEMPLATE_BLOCKS.items()},
            }
        )

    # ── ШАБЛ-1: Word ───────────────────────────────────────────────────────────────────────────────────────────────────

    @extend_schema(
        summary="Template text as Word (GET) / check or accept an uploaded Word file (POST)",
        description="GET `?language=ru|uz|en`: DOCX шаблона «как читают люди» (подстановки — подписанными полями), имя "
        "«<Название>, ред. <N> — проект.docx»; доступно всегда, и для утверждённого шаблона. POST (multipart `file`, "
        "`?language=`, `?mode=check|apply`): `check` ничего не пишет и отвечает, что изменилось; `apply` (с `base` из "
        "проверки) сохраняет текст этого языка и пишет в журнал. Закреплённый шаблон договора не меняется "
        "(400 TEMPLATE_LOCKED), только новая редакция.",
        tags=["CRM"],
        responses={
            (200, DOCX_MIME): OpenApiResponse(description="DOCX"),
            400: _TEMPLATE_REFUSAL,
            409: OpenApiResponse(description="WORD_BASE_CHANGED"),
        },
    )
    @action(
        detail=True, methods=["get", "post"], url_path="word", parser_classes=[MultiPartParser, FormParser, JSONParser]
    )
    def word(self, request, pk=None):
        from django.core.exceptions import ValidationError as DjangoValidationError

        from crm.services import template_word as word_service
        from crm.services.documents.brand import document_brand_context

        language = request.query_params.get("language") or "ru"
        if language not in word_service.LANGUAGES:
            return Response({"detail": "WORD_LANGUAGE_INVALID"}, status=400)
        template = self.get_object()
        if request.method == "GET":
            from urllib.parse import quote

            from django.http import HttpResponse

            from accounts.models import Company

            company_id = crm_services.resolve_owner_company_id(request.user)
            brand = document_brand_context(Company.objects.filter(pk=company_id).first()) if company_id else {}
            data = word_service.template_docx(template, language, brand=brand)
            name = word_service.download_name(template, language)
            response = HttpResponse(data, content_type=DOCX_MIME)
            response["Content-Disposition"] = (
                f"attachment; filename=\"template-{template.pk}.docx\"; filename*=UTF-8''{quote(name)}"
            )
            response["X-Content-Type-Options"] = "nosniff"
            return response
        self._owner_company_for_word(template)
        self._assert_owned(template)
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "WORD_FILE_REQUIRED"}, status=400)
        content = upload.read(word_service.MAX_WORD_BYTES + 1)
        mode = request.query_params.get("mode") or "check"
        try:
            if mode == "apply":
                updated = word_service.apply(
                    template,
                    request.user,
                    language,
                    content,
                    upload.name,
                    request.query_params.get("base") or "",
                    sha=request.query_params.get("file_sha") or "",
                )
                return Response(self.get_serializer(updated).data)
            return Response(word_service.check(template, language, content, upload.name))
        except word_service.WordError as exc:
            return Response(
                {"detail": exc.code}, status=409 if exc.code in ("WORD_BASE_CHANGED", "WORD_FILE_CHANGED") else 400
            )
        except DjangoValidationError as exc:
            return _template_error(exc)

    def _owner_company_for_word(self, template):
        """Загрузка: контрактный шаблон — право на договоры, остальные — на настройки (гейт вьюхи пускает любое из двух)."""
        from accounts.services.permissions import member_has_permission

        user = self.request.user
        company_id = crm_services.resolve_owner_company_id(user)
        need = "contract.manage" if template.kind.code == "CONTRACT" else "settings.edit"
        if not (getattr(user, "is_superuser", False) or (company_id and member_has_permission(user, company_id, need))):
            raise PermissionDenied("ROLE_NOT_PERMITTED")


class GeneratedDocumentViewSet(
    ListScopeMixin,
    RoleGatedViewMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Rendered documents registry. List/retrieve are company-scoped; generation and
    status transitions run in services (permission + IDOR + viewer gates).

    Сырого `POST generated-documents/` нет (снят в M1-ERP-05 по тесту матрицы ролей): документ
    рождается только через `generate/` — сервис с проверкой права и IDOR; голый ModelViewSet
    позволял записать строку в обход сервиса (и падал 500 без компании)."""

    required_permissions = {
        "partial_update": "deal.manage",
        "generate": "deal.manage",
        "cancel": "deal.manage",
        "issue": "deal.manage",
        "revoke_public_link": "deal.manage",
        "send_email": "deal.manage",
    }

    serializer_class = GeneratedDocumentSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "post", "patch", "head", "options"]
    # No pagination: the SPA registry does client-side filter/sort/paging + computes stat tiles over
    # the full set (mirrors DocumentTemplateViewSet). Default paging would silently cap at 20 rows and
    # understate the counts (A4/M3).
    pagination_class = None

    def get_serializer_context(self):
        context = super().get_serializer_context()
        # The 1:1 preview HTML is rendered per document — only worth it on the single-object detail
        # endpoint, never for every row of the (unpaginated) list.
        context["include_document_html"] = self.action == "retrieve"
        return context

    test_company_path = "deal__company"

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return GeneratedDocument.objects.none()
        user = self.request.user
        qs = GeneratedDocument.objects.select_related(
            "status", "template", "deal", "contact", "created_by", "company"
        ).order_by("-created_at")
        if not getattr(user, "is_superuser", False):
            # Own-company documents (all statuses) + ISSUED documents on deals the user reaches as a
            # PARTY — «полученные письма» read-only (II-2). A counterparty never sees another
            # company's DRAFT/CANCELLED.
            qs = qs.filter(
                Q(company_id__in=_user_company_ids(user)) | crm_services.party_visible_document_q(user)
            ).distinct()
        # Deal-scoped registry (карточка сделки → её документы; реестр «Прочие» filter), II-4.
        deal_id = self.request.query_params.get("deal")
        if deal_id:
            qs = qs.filter(deal_id=deal_id)
        return qs

    def _readable_template(self, template_id):
        owner_company_id = crm_services.resolve_owner_company_id(self.request.user)
        return (
            DocumentTemplate.objects.filter(Q(company_id=owner_company_id) | _ACTIVE_SAMPLE_Q)
            .filter(pk=template_id)
            .first()
        )

    @extend_schema(
        summary="Generate a document from a template",
        tags=["CRM"],
        request=inline_serializer(
            "GenerateDocument",
            fields={
                "template_id": drf_serializers.IntegerField(),
                "deal_id": drf_serializers.IntegerField(required=False),
                "contact_id": drf_serializers.IntegerField(required=False),
                "title": drf_serializers.CharField(required=False),
            },
        ),
        responses={201: GeneratedDocumentSerializer, 400: OpenApiResponse(description="Validation error")},
    )
    @action(detail=False, methods=["post"], url_path="generate")
    def generate(self, request):
        from accounts.models import Company, Contact
        from crm.models import Deal

        template_id = request.data.get("template_id")
        if not template_id:
            return Response({"detail": "TEMPLATE_ID_REQUIRED"}, status=400)
        template = self._readable_template(template_id)
        if template is None:
            return Response({"detail": "TEMPLATE_NOT_FOUND"}, status=400)
        owner_company_id = crm_services.resolve_owner_company_id(request.user)
        if not owner_company_id:
            return Response({"detail": "NO_COMPANY"}, status=400)

        deal = Deal.objects.filter(pk=request.data.get("deal_id")).first() if request.data.get("deal_id") else None
        contact = (
            Contact.objects.filter(pk=request.data.get("contact_id")).first()
            if request.data.get("contact_id")
            else None
        )
        if request.data.get("deal_id") and deal is None:
            return Response({"detail": "DEAL_NOT_FOUND"}, status=400)
        if request.data.get("contact_id") and contact is None:
            return Response({"detail": "CONTACT_NOT_FOUND"}, status=400)

        document, err = crm_services.generate_document(
            Company.objects.get(pk=owner_company_id),
            request.user,
            template=template,
            deal=deal,
            contact=contact,
            title=request.data.get("title"),
        )
        if err:
            return Response({"detail": err}, status=400)
        return Response(self.get_serializer(document).data, status=201)

    def partial_update(self, request, *args, **kwargs):
        """Edit a DRAFT document's placeholder values (re-render + PDF invalidation)."""
        from crm.services.generated_documents import _user_owns_document

        instance = self.get_object()
        # Defence-in-depth (F2-3/MINOR-4): the widened registry queryset now surfaces counterparties'
        # ISSUED documents — only the OWNER may edit (issue/cancel already gate the same way).
        if not _user_owns_document(request.user, instance):
            return Response({"detail": "DOCUMENT_NOT_FOUND"}, status=400)
        document, err = crm_services.update_document_values(instance, request.data.get("values", {}))
        if err:
            return Response({"detail": err}, status=400)
        return Response(self.get_serializer(document).data)

    @extend_schema(summary="Issue a draft document (freeze + render PDF)", tags=["CRM"])
    @action(detail=True, methods=["post"], url_path="issue")
    def issue(self, request, pk=None):
        document, err = crm_services.issue_document(self.get_object(), request.user)
        if err:
            return Response({"detail": err}, status=400)
        return Response(self.get_serializer(document).data)

    @extend_schema(summary="Cancel a document", tags=["CRM"])
    @action(detail=True, methods=["post"], url_path="cancel")
    def cancel(self, request, pk=None):
        document, err = crm_services.cancel_document(self.get_object(), request.user)
        if err:
            return Response({"detail": err}, status=400)
        return Response(self.get_serializer(document).data)

    @extend_schema(
        summary="Revoke the public no-login link of an issued document",
        description="Owner pulls the shared public link (post-issue). Idempotent; further public "
        "opens return 410 DOCUMENT_LINK_REVOKED. Mirrors the КП revoke-public-link.",
        tags=["CRM"],
    )
    @action(detail=True, methods=["post"], url_path="revoke-public-link")
    def revoke_public_link(self, request, pk=None):
        document, err = crm_services.revoke_document_public_link(self.get_object(), request.user)
        if err:
            return Response({"detail": err}, status=400)
        return Response(self.get_serializer(document).data)

    @extend_schema(
        summary="Email an issued document to its recipient (public link in body)",
        tags=["CRM"],
        request=inline_serializer(
            "SendDocumentEmail",
            fields={"to": drf_serializers.EmailField(required=False, allow_blank=True)},
        ),
        responses={
            202: inline_serializer(
                "SendDocumentEmailResult",
                fields={"detail": drf_serializers.CharField(), "to": drf_serializers.CharField()},
            ),
            400: OpenApiResponse(description="Not issued / no recipient / not owned"),
        },
    )
    @action(detail=True, methods=["post"], url_path="send-email", throttle_classes=[DocumentSendEmailThrottle])
    def send_email(self, request, pk=None):
        to_raw = (request.data.get("to") or "").strip()
        if to_raw:
            # Validate the override as a real email — the value is passed verbatim to the mailer,
            # so an unvalidated `to` would let the owner aim the branded email anywhere (F2-3/MAJOR-2).
            try:
                drf_serializers.EmailField().run_validation(to_raw)
            except drf_serializers.ValidationError:
                return Response({"detail": "INVALID_EMAIL"}, status=400)
        recipient, err = crm_services.send_document_email(self.get_object(), request.user, to=to_raw or None)
        if err:
            return Response({"detail": err}, status=400)
        return Response({"detail": "EMAIL_QUEUED", "to": recipient}, status=202)

    @extend_schema(summary="Download the document PDF (202 + enqueue if not ready)", tags=["CRM"])
    @action(detail=True, methods=["get"], url_path="download-pdf")
    def download_pdf(self, request, pk=None):
        document = self.get_object()
        # A cancelled document is not a deliverable — never (re-)render or serve its PDF (A4/m7).
        if document.status_code == "CANCELLED":
            return Response({"detail": "DOCUMENT_CANCELLED"}, status=409)
        from crm.services.documents import generated_is_draft, pdf_is_stale

        if not document.pdf_file or pdf_is_stale(
            "generated", document.pk, document.pdf_file, generated_is_draft(document)
        ):  # SIGN-1
            from crm.views._pdf import pdf_generating_response

            return pdf_generating_response("generated", document.id)
        return stream_file_field(document.pdf_file)

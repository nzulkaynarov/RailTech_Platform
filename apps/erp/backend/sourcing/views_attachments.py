from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import IsAuthenticated

from core.permissions import READ_DEALS, RoleGatedViewMixin


@extend_schema_view(
    list=extend_schema(
        summary="List sourcing requests",
        description=("Returns deals in SOURCING stage. " "B2B filtered: users see only their company's deals."),
        tags=["Sourcing"],
    ),
    retrieve=extend_schema(
        summary="Get sourcing request details",
        description="Returns details of a specific sourcing request (deal in SOURCING stage).",
        tags=["Sourcing"],
    ),
)
class AttachmentViewSet(RoleGatedViewMixin, viewsets.ModelViewSet):
    """
    Uploads/lists/deletes private attachments tied to exactly one parent
    (deal, quote, company, or product).

    - list: filter by deal/quote/company/product query params.
    - create: requires ONE of deal/quote/company/product, plus `file`.
    - destroy: only uploader or platform admin.

    Access to the attached entity is checked via the deal's company membership
    (or the product's manufacturer, or the company directly).
    """

    # ACCESS-0: вложения заявок, КП и компаний — область заявок и сделок.
    read_area = READ_DEALS

    required_permissions = {
        "create": "deal.manage",
        "update": "deal.manage",
        "partial_update": "deal.manage",
        "destroy": "deal.manage",
    }

    from .models import Attachment as _AttachmentModel
    from .serializers import AttachmentSerializer

    serializer_class = AttachmentSerializer
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser]

    @action(detail=True, methods=["get"], url_path="download")
    def download(self, request, pk=None):
        # Stream the file through this authenticated endpoint (get_object enforces
        # tenant scope) — the raw .url 404s on prod (local storage, no MinIO).
        from core.file_streaming import stream_file_field

        return stream_file_field(self.get_object().file, content_type="application/octet-stream")

    def get_queryset(self):
        from crm.models import Deal

        from .models import Attachment

        if getattr(self, "swagger_fake_view", False):
            return Attachment.objects.none()
        user = self.request.user
        qs = Attachment.objects.select_related(
            "deal__company",
            "quote__deal__company",
            "company",
            "product__owner_company",
        ).order_by("-uploaded_at")

        # Вложения карточки вне области сотрудника с ограничением каталога (ACCESS-CATALOG-SCOPE) не видны
        from django.db.models import Q as _Q

        from catalog.models import Product
        from catalog.scope import is_own_only, scope_products

        if is_own_only(user):
            qs = qs.filter(_Q(product__isnull=True) | _Q(product__in=scope_products(Product.objects.all(), user)))

        params = self.request.query_params
        if params.get("deal"):
            qs = qs.filter(deal_id=params["deal"])
        if params.get("quote"):
            qs = qs.filter(quote_id=params["quote"])
        if params.get("company"):
            qs = qs.filter(company_id=params["company"])
        if params.get("product"):
            qs = qs.filter(product_id=params["product"])

        # Administrator and own-company staff (the seller of every deal) reach every attachment —
        # including the buyer's заявка source-of-truth file (review 2026-06-25 #5).
        from accounts.services.permissions import sees_all_deals

        if sees_all_deals(user):
            return qs

        user_company_ids = user.memberships.filter(is_active=True).values("company_id")

        # Subquery: avoid loading all deal IDs into memory
        from django.db.models import Q

        accessible_deals = Deal.objects.filter(
            Q(company_id__in=user_company_ids) | Q(manager_id=user.id) | Q(client_id=user.id),
        ).values("id")

        return qs.filter(
            Q(deal_id__in=accessible_deals)
            | Q(quote__deal_id__in=accessible_deals)
            | Q(company_id__in=user_company_ids)
            | Q(product__owner_company_id__in=user_company_ids),
        )

    def _assert_parent_access(self, validated):
        """Before create, verify user can attach to the chosen parent."""
        from rest_framework.exceptions import PermissionDenied

        user = self.request.user
        if user.is_superuser:
            return

        product_to_attach = validated.get("product")
        if product_to_attach is not None:
            from catalog.models import Product
            from catalog.scope import scope_products

            if not scope_products(Product.objects.filter(pk=product_to_attach.pk), user).exists():
                raise PermissionDenied("NO_ACCESS_TO_PRODUCT")

        user_company_ids = set(user.memberships.filter(is_active=True).values_list("company_id", flat=True))

        deal = validated.get("deal")
        quote = validated.get("quote")
        company = validated.get("company")
        product = validated.get("product")

        target_deal = deal or (quote.deal if quote else None)
        if target_deal:
            from accounts.services.permissions import is_seller

            if (
                is_seller(user)  # own-company staff — the seller of every deal
                or target_deal.company_id in user_company_ids
                or target_deal.manager_id == user.id
                or target_deal.client_id == user.id
            ):
                return
            raise PermissionDenied("NO_ACCESS_TO_DEAL")
        if company:
            if company.id in user_company_ids:
                return
            raise PermissionDenied("NO_ACCESS_TO_COMPANY")
        if product:
            # Ownership moved from the deprecated `manufacturer` FK (always NULL now)
            # to `owner_company` — checking the old field denied every legitimate
            # owner (same class of bug as H1). Legacy fallback kept for pre-split rows.
            owner_id = product.owner_company_id or product.manufacturer_id
            if owner_id and owner_id in user_company_ids:
                return
            raise PermissionDenied("NO_ACCESS_TO_PRODUCT")
        raise PermissionDenied("NO_PARENT_PROVIDED")

    def perform_create(self, serializer):
        self._assert_parent_access(serializer.validated_data)
        file_obj = self.request.FILES.get("file")
        if not file_obj:
            from rest_framework.exceptions import ValidationError

            raise ValidationError({"file": "NO_FILE_PROVIDED"})
        # SEC-08: attachments are stored and later streamed for download — enforce the same
        # extension/content-type/size + magic-byte guard as other document uploads instead of
        # accepting arbitrary bytes (a .pdf-named executable was previously stored unchecked).
        from django.core.exceptions import ValidationError as DjangoValidationError
        from rest_framework.exceptions import ValidationError as DRFValidationError

        from core.validators import validate_document_upload

        try:
            validate_document_upload(file_obj)
        except DjangoValidationError as exc:
            raise DRFValidationError({"file": str(exc)})
        serializer.save(
            uploaded_by=self.request.user,
            original_filename=file_obj.name,
        )

    def perform_destroy(self, instance):
        user = self.request.user
        if not (user.is_superuser or instance.uploaded_by_id == user.id):
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied("ONLY_UPLOADER_OR_ADMIN_CAN_DELETE")
        if instance.file:
            instance.file.delete(save=False)
        instance.delete()

"""Позиции номенклатуры и поставщики (D2-3): `/api/v1/catalog/items/` и `/api/v1/catalog/suppliers/`."""

from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from parties.models import Company
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from catalog.desk import images, items, proposals, suppliers
from catalog.desk.serializers import (
    DeskImage,
    DeskImageIn,
    DeskImageUpload,
    DeskItemDetail,
    DeskItemIn,
    DeskItemRow,
    DeskMergeIn,
    DeskOffer,
    DeskOfferConfirmIn,
    DeskOfferConfirmOut,
    DeskOfferCreateIn,
    DeskOfferHistoryRow,
    DeskOfferIn,
    DeskReturnIn,
    DeskSupplierDetail,
    DeskSupplierIn,
    DeskSupplierRow,
)
from catalog.desk.views_base import FORBIDDEN, NOT_FOUND, PAGE, PAGE_SIZE, REFUSED, SEARCH, DeskViewSet, refuse
from catalog.item_ref import main_photos
from catalog.models import Product, ProductFieldProposal, SupplierOffer
from catalog.scope import scope_products

_KIND = OpenApiParameter("kind", str, enum=list(items.ALL_KINDS), description="Тип позиции.")
_CATEGORY = OpenApiParameter("category", int, description="Id категории.")
_ORDERING = OpenApiParameter(
    "ordering",
    str,
    description=(
        "Порядок общего списка (без `review`): `name`, `sku`, `created_at`, `updated_at`; `-` в начале — по убыванию. "
        "Другое поле игнорируется (порядок по названию)."
    ),
)
_REVIEW = OpenApiParameter(
    "review",
    str,
    enum=["waiting", "requests"],
    description=(
        "`waiting` — очередь проверки партнёров (PART-3): карточки на проверке и с открытыми предложениями партнёров, старые "
        "сверху; в строке — `review` (срок) и `completeness`. `requests` — «Новые из заявок» (ADR-0027): черновики из "
        "строк расчёта и КП, самые спрашиваемые сверху; в строке — `demand`, `asked_in`, `asked_total`, `duplicate`, "
        "`completeness`."
    ),
)
_PROPOSALS = OpenApiParameter(
    "proposals", str, enum=["pending"], description="Только позиции с изменениями от поставщиков на одобрении."
)


class ItemDeskViewSet(DeskViewSet):
    """Позиции: поиск и фильтр (чтение — любой сотрудник), создание и правка — `catalog.manage`."""

    # миниатюра — картинка строки позиции на экранах КП, проектов и платежей: читает любой сотрудник
    open_read_actions = frozenset({"thumbnail"})
    required_permissions = {
        "create": "catalog.manage",
        "partial_update": "catalog.manage",
        "publish": "catalog.publish",
        "unpublish": "catalog.publish",
        "return_to_partner": "catalog.publish",
        "merge": "catalog.manage",
        "add_image": "catalog.manage",
        "image": "catalog.manage",
    }
    lookup_value_regex = r"\d+"
    queryset = Product.objects.none()
    serializer_class = DeskItemDetail

    def _product(self, pk, user=None) -> Product:
        """Карточка по id; вне области сотрудника («свои карточки и назначенные поставщики») её нет — 404."""
        user = user or getattr(getattr(self, "request", None), "user", None)
        product = (
            scope_products(Product.objects.exclude(status__code="ARCHIVED"), user)
            .select_related(
                "domain_type",
                "uom",
                "category",
                "status",
                "brand",
                "brand__country",
                "source_supplier",
                "country_of_origin",
            )
            .filter(pk=pk)
            .first()
        )
        if product is None:
            raise NotFound()
        return product

    @extend_schema(
        operation_id="catalog_items_list",
        summary="Catalog items for the nomenclature screen",
        description=(
            "Позиции номенклатуры с типом, единицей, НДС и числом предложений. Цены поставщиков здесь нет вовсе — они в "
            "карточке и только с правом на `supplier_prices`."
        ),
        parameters=[SEARCH, _KIND, _CATEGORY, _PROPOSALS, _REVIEW, _ORDERING, PAGE, PAGE_SIZE],
        responses={200: DeskItemRow},
        tags=["Catalog"],
    )
    def list(self, request):
        queryset = items.list_queryset(request.query_params, request.user)
        vat_default = items.company_vat_default()
        review = request.query_params.get("review")

        def build(rows):
            extra = (
                items.queue_rows(rows)
                if review == "waiting"
                else items.request_rows(rows) if review == "requests" else {}
            )
            photos = main_photos(p.pk for p in rows)
            return [{**items.item_row(p, vat_default, photos), **extra.get(p.pk, {})} for p in rows]

        return self.page_of(queryset, build)

    @extend_schema(
        operation_id="catalog_items_retrieve",
        summary="Catalog item card with supplier offers",
        description="Предложения поставщиков: цена закупки (`price`) — `null` без права на цены поставщиков.",
        responses={200: DeskItemDetail, 404: NOT_FOUND},
        tags=["Catalog"],
    )
    def retrieve(self, request, pk=None):
        return Response(items.item_detail(self._product(pk), request.user))

    @extend_schema(
        operation_id="catalog_items_create",
        summary="Create a catalog item",
        description="Needs `catalog.manage`. Новая позиция — черновик; тип задаёт домен и политику исполнения.",
        request=DeskItemIn,
        responses={201: DeskItemDetail, 400: REFUSED, 403: FORBIDDEN},
        tags=["Catalog"],
    )
    def create(self, request):
        body = DeskItemIn(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                product = items.create_item(dict(body.validated_data), request.user)
        except items.ItemError as error:
            return refuse(error)
        return Response(items.item_detail(self._product(product.pk), request.user), status=status.HTTP_201_CREATED)

    @extend_schema(
        operation_id="catalog_items_update",
        summary="Edit a catalog item",
        description="Needs `catalog.manage`. НДС: пусто — ставка компании по умолчанию.",
        request=DeskItemIn,
        responses={200: DeskItemDetail, 400: REFUSED, 403: FORBIDDEN, 404: NOT_FOUND},
        tags=["Catalog"],
    )
    def partial_update(self, request, pk=None):
        product = self._product(pk)
        body = DeskItemIn(data=request.data, partial=True)
        body.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                items.update_item(product, dict(body.validated_data), request.user)
        except items.ItemError as error:
            return refuse(error)
        return Response(items.item_detail(self._product(product.pk), request.user))

    @extend_schema(
        operation_id="catalog_items_images_create",
        summary="Upload a product photo",
        description=(
            "Needs `catalog.manage`. JPEG, PNG или WebP до 5 МБ, до 10 фото на товар; первое фото становится главным. "
            "Коды: FILE_TOO_LARGE, FILE_TYPE_NOT_ALLOWED, FILE_CONTENT_MISMATCH, IMAGE_LIMIT_REACHED, NO_FILE_PROVIDED."
        ),
        request={"multipart/form-data": DeskImageUpload},
        responses={201: DeskImage, 400: REFUSED, 403: FORBIDDEN, 404: NOT_FOUND},
        tags=["Catalog"],
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="images",
        url_name="images",
        parser_classes=[MultiPartParser, FormParser],
    )
    def add_image(self, request, pk=None):
        product = self._product(pk)
        file = request.FILES.get("image")
        if file is None:
            return Response({"detail": "NO_FILE_PROVIDED"}, status=status.HTTP_400_BAD_REQUEST)
        make_main = str(request.data.get("is_main", "")).strip().lower() in ("1", "true", "yes", "on")
        try:
            with transaction.atomic():
                created = images.add_image(product, file, alt=request.data.get("alt_text", ""), make_main=make_main)
        except items.ItemError as error:
            return refuse(error)
        return Response(images.image_row(created), status=status.HTTP_201_CREATED)

    @extend_schema(
        methods=["PATCH"],
        operation_id="catalog_items_images_update",
        summary="Edit a product photo",
        description=(
            "Needs `catalog.manage`. `is_main: true` — главное фото; `sort_order` — новая позиция с нуля (остальные "
            "сдвигаются); `alt_text`. Главное можно только назначить другому, снять нельзя (IMAGE_MAIN_REQUIRED)."
        ),
        request=DeskImageIn,
        responses={200: DeskImage, 400: REFUSED, 403: FORBIDDEN, 404: NOT_FOUND},
        tags=["Catalog"],
    )
    @extend_schema(
        methods=["DELETE"],
        operation_id="catalog_items_images_destroy",
        summary="Delete a product photo",
        description="Needs `catalog.manage`. Файл удаляется; если было главное, главным становится следующее по порядку.",
        responses={204: None, 403: FORBIDDEN, 404: NOT_FOUND},
        tags=["Catalog"],
    )
    @action(
        detail=True,
        methods=["patch", "delete"],
        url_path=r"images/(?P<image_id>[0-9]+)",
        url_name="image",
        parser_classes=[JSONParser],
    )
    def image(self, request, pk=None, image_id=None):
        product = self._product(pk)
        try:
            with transaction.atomic():
                if request.method == "DELETE":
                    images.delete_image(product, image_id)
                    return Response(status=status.HTTP_204_NO_CONTENT)
                body = DeskImageIn(data=request.data, partial=True)
                body.is_valid(raise_exception=True)
                changed = images.update_image(product, image_id, dict(body.validated_data))
        except items.ItemError as error:
            if error.code == "IMAGE_NOT_FOUND":
                raise NotFound() from None
            return refuse(error)
        return Response(images.image_row(changed))

    @extend_schema(
        operation_id="catalog_items_thumbnail",
        summary="Product thumbnail for any document row",
        description=(
            "Квадратная миниатюра главного фото 96×96 в WebP (план ЕД-4): строка расчёта, КП, заказа и склада показывает "
            "позицию картинкой. Читает любой сотрудник; фото нет — 404, клиент показывает значок типа."
        ),
        responses={(200, "image/webp"): OpenApiTypes.BINARY, 404: NOT_FOUND},
        tags=["Catalog"],
    )
    @action(detail=True, methods=["get"], url_path="thumbnail", url_name="thumbnail")
    def thumbnail(self, request, pk=None):
        image = images.main_image(self._product(pk))
        if image is None:
            raise NotFound()
        try:
            data = images.thumbnail(image)
        except (OSError, ValueError) as error:  # файла нет в хранилище или он не картинка
            images.logger.warning("catalog thumbnail failed for image %s: %s", image.pk, error)
            raise NotFound() from None
        return HttpResponse(data, content_type="image/webp", headers={"Cache-Control": "private, max-age=300"})

    def _set_published(self, request, pk, publish: bool):
        product = self._product(pk)
        try:
            items.set_published(product, publish, request.user)
        except items.ItemError as error:
            return refuse(error)
        return Response(items.item_detail(self._product(product.pk), request.user))

    @extend_schema(
        operation_id="catalog_items_publish",
        summary="Publish a catalog item",
        description=(
            "Needs `catalog.publish`. Порог полноты (`catalog/publishing.py`): не хватает полей — 409 "
            "`PRODUCT_INCOMPLETE`, список — в `publish.missing` карточки. Публикация карточки партнёра «на проверке» — решение "
            "очереди проверки: карточку уже вернули или опубликовали параллельно — 409 `PRODUCT_NOT_ON_REVIEW`."
        ),
        request=None,
        responses={200: DeskItemDetail, 403: FORBIDDEN, 404: NOT_FOUND, 409: REFUSED},
        tags=["Catalog"],
    )
    @action(detail=True, methods=["post"], url_path="publish")
    def publish(self, request, pk=None):
        return self._set_published(request, pk, True)

    @extend_schema(
        operation_id="catalog_items_unpublish",
        summary="Unpublish a catalog item",
        description="Needs `catalog.publish`. Опубликованная карточка снова становится черновиком.",
        request=None,
        responses={200: DeskItemDetail, 400: REFUSED, 403: FORBIDDEN, 404: NOT_FOUND},
        tags=["Catalog"],
    )
    @action(detail=True, methods=["post"], url_path="unpublish")
    def unpublish(self, request, pk=None):
        return self._set_published(request, pk, False)

    @extend_schema(
        operation_id="catalog_items_return",
        summary="Return a partner card with reasons",
        description=(
            "Needs `catalog.publish`. Карточка партнёра «на проверке» → «возвращена»: общий комментарий и замечания по полям "
            "(`issues`: поле из перечня карточки и текст). Нужна хотя бы одна причина — 400 `REVIEW_REASON_REQUIRED`; поле не из "
            "перечня, пустой или длиннее 500 знаков текст замечания — 400 `REVIEW_ISSUES_INVALID`, комментарий длиннее 2000 знаков — 400 `REVIEW_REASON_TOO_LONG`. Карточка не на проверке (уже решена) — 409 "
            "`PRODUCT_NOT_ON_REVIEW`. Проверка закрывается решением «возвращена», партнёру уходит письмо."
        ),
        request=DeskReturnIn,
        responses={200: DeskItemDetail, 400: REFUSED, 403: FORBIDDEN, 404: NOT_FOUND, 409: REFUSED},
        tags=["Catalog"],
    )
    @action(detail=True, methods=["post"], url_path="return", url_name="return")
    def return_to_partner(self, request, pk=None):
        product = self._product(pk)
        # Тело проверяет `clean_return` и отвечает кодом `REVIEW_*`, а не ошибками полей сериализатора (контракт: 400 `detail`)
        data = request.data if isinstance(request.data, dict) else {}
        try:
            items.return_item(product.pk, {"reason": data.get("reason"), "issues": data.get("issues")}, request.user)
        except items.ItemError as error:
            return refuse(error)
        return Response(items.item_detail(self._product(product.pk), request.user))

    @extend_schema(
        operation_id="catalog_items_merge",
        summary="Merge this card into another one",
        description=(
            "Needs `catalog.manage` (ADR-0027). Эта карточка — дубль: строки КП, заказов поставщику и предложения переезжают "
            "в `into`, пустые поля `into` дозаполняются, спрос суммируется, дубль уходит в архив. Ответ — карточка `into`. "
            "Та же карточка — 400 `MERGE_SAME_PRODUCT`; чужая компания — 403 `MERGE_CROSS_COMPANY_FORBIDDEN`."
        ),
        request=DeskMergeIn,
        responses={200: DeskItemDetail, 400: REFUSED, 403: FORBIDDEN, 404: NOT_FOUND},
        tags=["Catalog"],
    )
    @action(detail=True, methods=["post"], url_path="merge")
    def merge(self, request, pk=None):
        from catalog.merging import merge_products

        duplicate = self._product(pk)
        body = DeskMergeIn(data=request.data)
        body.is_valid(raise_exception=True)
        survivor = self._product(body.validated_data["into"])
        merged, error = merge_products(survivor, duplicate, request.user)
        if error:
            code = status.HTTP_403_FORBIDDEN if error in ("PRODUCT_NOT_YOURS", "MERGE_CROSS_COMPANY_FORBIDDEN") else 400
            return Response({"detail": error}, status=code)
        return Response(items.item_detail(self._product(merged.pk), request.user))


class ProposalDeskViewSet(DeskViewSet):
    """Изменения карточки от поставщиков (CAT-1): принять или отклонить — `catalog.manage`; ответ — карточка позиции."""

    required_permissions = {"accept": "catalog.manage", "reject": "catalog.manage"}
    lookup_value_regex = r"\d+"
    queryset = ProductFieldProposal.objects.none()
    serializer_class = DeskItemDetail

    def _decide(self, request, pk, accept: bool):
        proposal = (
            ProductFieldProposal.objects.select_related("product", "supplier")
            .filter(pk=pk, product__in=scope_products(Product.objects.all(), request.user))
            .first()
            if str(pk).isdigit()
            else None
        )
        if proposal is None:
            raise NotFound()
        try:
            with transaction.atomic():
                proposals.decide(proposal, accept, request.user)
        except items.ItemError as error:
            return refuse(error)
        return Response(items.item_detail(ItemDeskViewSet()._product(proposal.product_id, request.user), request.user))

    @extend_schema(
        operation_id="catalog_field_proposals_accept",
        summary="Accept a supplier change to a catalog item",
        description="Needs `catalog.manage`. Значение из прайса записывается в карточку; уже решённое — 409.",
        request=None,
        responses={200: DeskItemDetail, 403: FORBIDDEN, 404: NOT_FOUND, 409: REFUSED},
        tags=["Catalog"],
    )
    @action(detail=True, methods=["post"], url_path="accept")
    def accept(self, request, pk=None):
        return self._decide(request, pk, True)

    @extend_schema(
        operation_id="catalog_field_proposals_reject",
        summary="Reject a supplier change to a catalog item",
        description="Needs `catalog.manage`. Карточка не меняется; это значение поставщика больше не предлагается.",
        request=None,
        responses={200: DeskItemDetail, 403: FORBIDDEN, 404: NOT_FOUND, 409: REFUSED},
        tags=["Catalog"],
    )
    @action(detail=True, methods=["post"], url_path="reject")
    def reject(self, request, pk=None):
        return self._decide(request, pk, False)


class SupplierDeskViewSet(DeskViewSet):
    """Поставщики с предложениями; правка условий предложения — `supply.manage`, цены — ещё и право на цены поставщиков."""

    required_permissions = {
        "create": "supply.manage",
        "partial_update": "supply.manage",
        "create_offer": "supply.manage",
        "partial_update_offer": "supply.manage",
        "confirm_offers": "supply.manage",
    }
    lookup_value_regex = r"\d+"
    queryset = Company.objects.none()
    serializer_class = DeskSupplierDetail

    def _supplier(self, pk) -> Company:
        company = suppliers.supplier_queryset({}).filter(pk=pk).first() if str(pk).isdigit() else None
        if company is None:
            raise NotFound()
        return company

    @extend_schema(
        operation_id="catalog_suppliers_list",
        summary="Suppliers with offers summary",
        description="Поставщики: число предложений, истёкшие и истекающие сроки цен. Цен нет.",
        parameters=[SEARCH, PAGE, PAGE_SIZE],
        responses={200: DeskSupplierRow},
        tags=["Catalog"],
    )
    def list(self, request):
        return self.page_of(
            suppliers.supplier_queryset(request.query_params, scoped=True),
            lambda rows: [suppliers.supplier_row(c) for c in rows],
        )

    @extend_schema(
        operation_id="catalog_suppliers_retrieve",
        summary="Supplier card with offers",
        description="Предложения поставщика: квота, сроки поставки и действия цены; `price` — `null` без права на цены поставщиков.",
        responses={200: DeskSupplierDetail, 404: NOT_FOUND},
        tags=["Catalog"],
    )
    def retrieve(self, request, pk=None):
        return Response(suppliers.supplier_detail(self._supplier(pk), request.user))

    @extend_schema(
        operation_id="catalog_suppliers_create",
        summary="Add a supplier",
        description=(
            "Needs `supply.manage`. Простая карточка компании: название, страна, ИНН или рег. номер нерезидента (хотя "
            "бы одно — 400 `SUPPLIER_ID_REQUIRED`), контакт, валюта цен. Такой ИНН или пара (страна, рег. номер) уже "
            "есть — 409 `SUPPLIER_EXISTS`."
        ),
        request=DeskSupplierIn,
        responses={201: DeskSupplierDetail, 400: REFUSED, 403: FORBIDDEN, 409: REFUSED},
        tags=["Catalog"],
    )
    def create(self, request):
        body = DeskSupplierIn(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                company = suppliers.save_supplier(Company(), dict(body.validated_data), request.user)
        except items.ItemError as error:
            return refuse(error)
        return Response(
            suppliers.supplier_detail(self._supplier(company.pk), request.user), status=status.HTTP_201_CREATED
        )

    @extend_schema(
        operation_id="catalog_suppliers_update",
        summary="Edit a supplier",
        description="Needs `supply.manage`. Те же поля, что при создании; приходят только изменённые.",
        request=DeskSupplierIn,
        responses={200: DeskSupplierDetail, 400: REFUSED, 403: FORBIDDEN, 404: NOT_FOUND, 409: REFUSED},
        tags=["Catalog"],
    )
    def partial_update(self, request, pk=None):
        company = self._supplier(pk)
        body = DeskSupplierIn(data=request.data, partial=True)
        body.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                suppliers.save_supplier(company, dict(body.validated_data), request.user)
        except items.ItemError as error:
            return refuse(error)
        return Response(suppliers.supplier_detail(self._supplier(company.pk), request.user))

    @extend_schema(
        operation_id="catalog_suppliers_offer_create",
        summary="Add a supplier price",
        description=(
            "Needs `supply.manage` и право на цены поставщиков (403 `SUPPLIER_PRICES_REQUIRED`). Одна цена на пару "
            "«поставщик — товар»: вторая — 409 `OFFER_EXISTS`."
        ),
        request=DeskOfferCreateIn,
        responses={201: DeskOffer, 400: REFUSED, 403: FORBIDDEN, 404: NOT_FOUND, 409: REFUSED},
        tags=["Catalog"],
    )
    @action(detail=True, methods=["post"], url_path="offers", url_name="offers")
    def create_offer(self, request, pk=None):
        company = self._supplier(pk)
        body = DeskOfferCreateIn(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                offer = suppliers.create_offer(company, dict(body.validated_data), request.user)
        except items.ItemError as error:
            return refuse(error)
        from catalog.desk.access import can_view_supplier_prices

        offer.refresh_from_db()
        return Response(
            items.offer_row(offer, show_price=can_view_supplier_prices(request.user)), status=status.HTTP_201_CREATED
        )

    @extend_schema(
        operation_id="catalog_suppliers_offers_confirm",
        summary="Confirm supplier prices on the partner's behalf",
        description=(
            "Needs `supply.manage` и право на цены поставщиков (403 `SUPPLIER_PRICES_REQUIRED`). Без `offer_ids` — все цены "
            "поставщика; цена с истёкшим сроком пропускается (`expired`). Канал, от кого и когда — в истории цены."
        ),
        request=DeskOfferConfirmIn,
        responses={200: DeskOfferConfirmOut, 400: REFUSED, 403: FORBIDDEN, 404: NOT_FOUND},
        tags=["Catalog"],
    )
    @action(detail=True, methods=["post"], url_path="offers/confirm", url_name="offers-confirm")
    def confirm_offers(self, request, pk=None):
        company = self._supplier(pk)
        body = DeskOfferConfirmIn(data=request.data)
        body.is_valid(raise_exception=True)
        data = body.validated_data
        if data["occurred_on"] > timezone.localdate() or not data["from_name"].strip():
            return refuse(items.ItemError("VALIDATION_ERROR", "occurred_on"))
        source = {
            "channel": data["channel"],
            "from": data["from_name"].strip(),
            "date": data["occurred_on"].isoformat(),
        }
        try:
            with transaction.atomic():
                result = suppliers.confirm_offers_on_behalf(company, data.get("offer_ids"), request.user, source)
        except items.ItemError as error:
            return refuse(error)
        return Response(result)

    @extend_schema(
        operation_id="catalog_suppliers_offer_history",
        summary="Supplier price history",
        description="Снимки цены, срока действия, базиса и источника; новые сверху. `price` — только с правом на цены.",
        responses={200: DeskOfferHistoryRow(many=True), 404: NOT_FOUND},
        tags=["Catalog"],
    )
    @action(detail=True, methods=["get"], url_path=r"offers/(?P<offer_id>[0-9]+)/history", url_name="offer-history")
    def offer_history(self, request, pk=None, offer_id=None):
        offer = SupplierOffer.objects.filter(
            pk=offer_id, supplier_id=pk, product__in=scope_products(Product.objects.all(), request.user)
        ).first()
        if offer is None:
            raise NotFound()
        return Response(suppliers.offer_history(offer, request.user))

    @extend_schema(
        operation_id="catalog_suppliers_offer_update",
        summary="Edit a supplier offer",
        description=(
            "Needs `supply.manage`. Квота, минимальный заказ, сроки поставки, окно действия цены, признак «действует». "
            "Цена (`price`) — только с правом на цены поставщиков: иначе 403 `SUPPLIER_PRICES_REQUIRED`."
        ),
        request=DeskOfferIn,
        responses={200: DeskOffer, 400: REFUSED, 403: FORBIDDEN, 404: NOT_FOUND},
        tags=["Catalog"],
    )
    @action(detail=True, methods=["patch"], url_path=r"offers/(?P<offer_id>[0-9]+)", url_name="offer")
    def partial_update_offer(self, request, pk=None, offer_id=None):
        offer = (
            SupplierOffer.objects.select_related("supplier", "product", "currency", "stock_status", "delivery_basis")
            .filter(pk=offer_id, supplier_id=pk, product__in=scope_products(Product.objects.all(), request.user))
            .first()
        )
        if offer is None:
            raise NotFound()
        body = DeskOfferIn(data=request.data, partial=True)
        body.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                suppliers.update_offer(offer, dict(body.validated_data), request.user)
        except items.ItemError as error:
            return refuse(error)
        offer.refresh_from_db()
        from catalog.desk.access import can_view_supplier_prices

        return Response(items.offer_row(offer, show_price=can_view_supplier_prices(request.user)))

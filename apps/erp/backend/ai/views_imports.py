"""API окна проверки импорта (ADR-0034 §3, §6; ИМП-2А): чтение и правка черновика разбора, применение, отмена,
происхождение карточки. Ничего не решает сам: проверки, сопоставление и применение — `ai.services.review`.

Доступ: автор импорта (его строки он сам загрузил) или сотрудник с правом снабжения или расчёта; чужие импорты
дополнительно сужает реестр EDS на стороне Платформы (письма и заявки — только тем, кому реестр их показывает). Цены
закупки в чужом прайсе и применение (создание цен) — только тому, кому цены закупки открыты
(`SUPPLIER_PRICES_REQUIRED`, как у загрузки прайса). Платформа (BFF) ходит сюда от имени сотрудника.
"""

import uuid

from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.services.permissions import staff_has_permission, staff_permissions
from catalog.desk.access import can_view_supplier_prices
from core.permissions import SELF_SERVICE, RoleGatedViewMixin
from crm.serializers.projects import RefusalPersonSerializer
from crm.services.zone_access import assigners, holders_of, people

from .models import ImportDraft, ImportTask
from .serializers_imports import (
    ImportAcceptedSerializer,
    ImportAppliedSerializer,
    ImportCompareSerializer,
    ImportErrorSerializer,
    ImportReviewSerializer,
    ProductProvenanceSerializer,
    ReviewRowSerializer,
)
from .services import import_jobs, review
from .services.review import ReviewError

TAGS = ["Imports"]
ERRORS = {
    403: ImportErrorSerializer,
    404: ImportErrorSerializer,
    409: ImportErrorSerializer,
    422: ImportErrorSerializer,
}
READERS = ("supply.manage", "quote.build")


def _fail(exc: ReviewError) -> Response:
    return Response({"detail": exc.code, **exc.details}, status=exc.status)


def _refuse(code: str, http_status=status.HTTP_403_FORBIDDEN) -> Response:
    return Response({"detail": code}, status=http_status)


#: Право на работу с импортом ЭТОГО типа — то же, что у ручной работы с такими данными. Автору импорта его не хватает:
#: тип можно сменить, а запись идёт от имени сотрудника, поэтому проверка идёт по типу черновика в базе при каждом
#: действии и по целевому типу при его смене (`_type_denied`).
TYPE_PERMISSIONS = {
    review.PRICE_LIST_TYPE: ("supply.manage",),
    review.REQUEST_TYPE: ("quote.build",),
    review.DICTIONARY_TYPE: ("settings.edit",),
}


def _holds(user, permissions: tuple[str, ...]) -> bool:
    return staff_has_permission(user, permissions)


def _granted(user) -> frozenset:
    """Права сотрудника одним чтением — чтобы спросить про все типы сразу."""
    return staff_permissions(user)


def _type_denied(user, type_code: str | None) -> Response | None:
    """Смена типа (в том числе «ввести строки вручную»): нужно право на ЦЕЛЕВОЙ тип, иначе тип чужого права не открыть."""
    needed = TYPE_PERMISSIONS.get(type_code or "")
    if needed is not None and not _holds(user, needed):
        return _refuse("ROLE_NOT_PERMITTED")
    return None


def _for_user(user, data):
    """Окно проверки предлагает только те типы, которые ERP этому сотруднику разрешит (`_type_denied`); тип не назван и
    назвать его нельзя — кто может."""
    kind = data.get("type") if isinstance(data, dict) else None
    if not isinstance(kind, dict):
        return data
    granted = _granted(user)
    allowed = [code for code in kind["options"] if granted & set(TYPE_PERMISSIONS.get(code, ()))]
    who_can: list[dict] = []
    if kind["code"] is None and not {review.PRICE_LIST_TYPE, review.REQUEST_TYPE} & set(allowed):
        needed = (*TYPE_PERMISSIONS[review.PRICE_LIST_TYPE], *TYPE_PERMISSIONS[review.REQUEST_TYPE])
        found = {held.pk: held for perm in needed for held in holders_of(perm)}
        who_can = people(list(found.values())) if found else people(assigners(), assign=True)
    kind["options"] = [code for code in kind["options"] if code in allowed or code == kind["code"]]
    kind["who_can"] = who_can
    return data


def _gate(user, draft: ImportDraft, *, applying: bool = False, writes: bool = False) -> Response | None:
    """`writes` — действие меняет данные: запись и применение, отмена применённого."""
    author = review.is_author(user, draft)
    if not (author or user.is_superuser or staff_has_permission(user, READERS)):
        return _refuse("ROLE_NOT_PERMITTED")
    current = review.effective_type(draft)
    if current in (review.DICTIONARY_TYPE, review.REQUEST_TYPE):
        # справочник и заявку ведёт тот же круг, что и вручную; автору импорта права на тип недостаточно
        return _type_denied(user, current)
    is_price_list = current == review.PRICE_LIST_TYPE
    if is_price_list and writes and not _holds(user, TYPE_PERMISSIONS[review.PRICE_LIST_TYPE]):
        # запись и отмена применённого прайса меняют цены и карточки: право снабжения, а не только авторство
        return _refuse("ROLE_NOT_PERMITTED")
    if is_price_list and (applying or not author) and not can_view_supplier_prices(user):
        return _refuse("SUPPLIER_PRICES_REQUIRED")
    return None


def _reviewers(draft: ImportDraft) -> list[dict]:
    """WAY-OUT-3: who can review THIS import — the circle of its type, as in `_gate`; nobody holds the right — who can
    give it (`assign`). Names and positions only."""
    current = review.effective_type(draft)
    found = {user.pk: user for perm in TYPE_PERMISSIONS.get(current, READERS) for user in holders_of(perm)}
    users = list(found.values())
    if current == review.PRICE_LIST_TYPE:
        users = [user for user in users if can_view_supplier_prices(user)]
    return people(users) if users else people(assigners(), assign=True)


ImportTypeIn = inline_serializer("ImportTypeIn", {"type_code": serializers.CharField()})


class _ImportView(RoleGatedViewMixin, APIView):
    permission_classes = [IsAuthenticated]
    #: Право проверяет `_gate` по самому импорту (автор или снабжение/расчёт): автору право снабжения не нужно.
    required_permissions = {method: SELF_SERVICE for method in ("POST", "PUT", "PATCH", "DELETE")}

    def handle(self, request, import_id, action, *, status_code=status.HTTP_200_OK, applying=False, writes=False):
        """Загрузить черновик, проверить доступ, выполнить `action(draft)` → ответ; `ReviewError` → `{"detail": код}`."""
        try:
            draft = review.load(import_id)
            # отмена применённого — тоже запись: по состоянию черновика в базе, не по тому, что прислал клиент
            writes = writes or (request.method != "GET" and draft.state == ImportDraft.STATE_APPLIED)
            denied = _gate(request.user, draft, applying=applying, writes=writes)
            if denied is not None:
                return denied
            # Идёт запись прайса: правка ждала бы блокировку черновика минутами — отказ сразу (окно в это время не правят).
            if request.method != "GET" and not applying and import_jobs.apply_in_progress(import_id):
                raise ReviewError("import_applying", 409)
            result = action(draft)
            return Response(_for_user(request.user, result), status=status_code)
        except ReviewError as exc:
            return _fail(exc)


class ImportAccessView(_ImportView):
    """Откроет ли этому сотруднику окно проверки: то же правило `_gate`, что у самого окна (STAND22-FIX N2).
    Платформа спрашивает его, чтобы не показывать кнопку, которую ERP откажет; своих правил у неё нет."""

    @extend_schema(
        operation_id="ai_import_access",
        responses={
            200: inline_serializer(
                "ImportAccess",
                {
                    "can_review": serializers.BooleanField(),
                    "who_can": RefusalPersonSerializer(
                        many=True, help_text="Кто может разобрать этот импорт; пусто, когда может сам спросивший"
                    ),
                },
            ),
            **ERRORS,
        },
        summary="Может ли сотрудник открыть окно проверки этого импорта",
        tags=TAGS,
    )
    def get(self, request, import_id: uuid.UUID):
        try:
            draft = review.load(import_id)
        except ReviewError as exc:
            return _fail(exc)
        allowed = _gate(request.user, draft) is None
        return Response({"can_review": allowed, "who_can": [] if allowed else _reviewers(draft)})


def _page(request) -> tuple[int, int]:
    """`offset` и `limit` строк окна; неверное значение — значение по умолчанию, а не отказ."""

    def number(name: str, default: int, top: int) -> int:
        raw = request.query_params.get(name, "")
        return min(int(raw), top) if raw.isdigit() else default

    return number("offset", 0, review.MAX_ROWS), max(1, number("limit", review.PAGE_DEFAULT, review.MAX_ROWS))


class ImportReviewView(_ImportView):
    @extend_schema(
        operation_id="ai_import_review",
        parameters=[
            OpenApiParameter(
                "offset", int, description="С какой строки (по порядку) отдавать страницу; по умолчанию 0"
            ),
            OpenApiParameter("limit", int, description="Сколько строк отдавать (до 5000); по умолчанию 100"),
        ],
        responses={200: ImportReviewSerializer, **ERRORS},
        summary="Окно проверки импорта: шапка, строки, отметки",
        tags=TAGS,
    )
    def get(self, request, import_id: uuid.UUID):
        offset, limit = _page(request)

        def run(draft):
            data = review.read(draft, offset=offset, limit=limit, user=request.user)
            counts = data["counts"]
            if draft.state == ImportDraft.STATE_REVIEW and data["type"]["code"] == review.PRICE_LIST_TYPE:
                if counts["matched"] < counts["rows"]:
                    import_jobs.ensure_matches(import_id)  # подбор считается фоном; окно перечитает, когда он готов
            return data

        return self.handle(request, import_id, run)


class ImportRowsView(_ImportView):
    @extend_schema(
        operation_id="ai_import_row_add",
        responses={201: ReviewRowSerializer, **ERRORS},
        summary="Добавить строку",
        tags=TAGS,
        request=inline_serializer("ImportRowIn", {"values": serializers.DictField()}),
    )
    def post(self, request, import_id: uuid.UUID):
        return self.handle(
            request,
            import_id,
            lambda draft: review.add_row(import_id, request.data.get("values"), request.user),
            status_code=status.HTTP_201_CREATED,
        )


class ImportRowView(_ImportView):
    @extend_schema(
        operation_id="ai_import_row_edit",
        responses={200: ReviewRowSerializer, **ERRORS},
        summary="Править значения строки на месте",
        tags=TAGS,
        request=inline_serializer("ImportRowEdit", {"values": serializers.DictField()}),
    )
    def patch(self, request, import_id: uuid.UUID, row_id: uuid.UUID):
        return self.handle(
            request,
            import_id,
            lambda draft: review.edit_row(import_id, row_id, request.data.get("values"), request.user),
        )

    @extend_schema(
        operation_id="ai_import_row_delete", summary="Удалить строку", tags=TAGS, responses={204: None, **ERRORS}
    )
    def delete(self, request, import_id: uuid.UUID, row_id: uuid.UUID):
        def run(draft):
            review.delete_row(import_id, row_id)

        response = self.handle(request, import_id, run)
        return Response(status=status.HTTP_204_NO_CONTENT) if response.status_code == 200 else response


class ImportRowCompareView(_ImportView):
    @extend_schema(
        operation_id="ai_import_row_compare",
        responses={200: ImportCompareSerializer, **ERRORS},
        summary="Сравнить строку с карточкой каталога",
        tags=TAGS,
    )
    def get(self, request, import_id: uuid.UUID, row_id: uuid.UUID):
        def run(draft):
            row = draft.rows.filter(pk=row_id).first()
            if row is None:
                raise ReviewError("row_not_found", 404)
            product = request.query_params.get("product_id", "")
            if not product.isdigit():
                raise ReviewError("product_not_found", 404)
            return review.compare(draft, row, int(product), request.user)

        return self.handle(request, import_id, run)


class ImportAcceptView(_ImportView):
    @extend_schema(
        operation_id="ai_import_accept",
        responses={200: ImportAcceptedSerializer, **ERRORS},
        summary="Принять предложения модели: перечисленные строки или все",
        tags=TAGS,
        request=inline_serializer(
            "ImportAcceptIn", {"row_ids": serializers.ListField(child=serializers.UUIDField(), required=False)}
        ),
    )
    def post(self, request, import_id: uuid.UUID):
        raw = request.data.get("row_ids")
        try:
            ids = None if raw is None else [uuid.UUID(str(item)) for item in raw]
        except (TypeError, ValueError):
            return _fail(ReviewError("values_invalid", 422))
        return self.handle(request, import_id, lambda draft: {"accepted": review.accept(import_id, ids)})


class ImportTypeView(_ImportView):
    @extend_schema(
        operation_id="ai_import_type",
        responses={200: ImportReviewSerializer, **ERRORS},
        summary="Подтвердить тип документа",
        tags=TAGS,
        request=ImportTypeIn,
    )
    def put(self, request, import_id: uuid.UUID):
        target = str(request.data.get("type_code") or "")
        denied = _type_denied(request.user, target)
        if denied is not None:
            return denied
        return self.handle(request, import_id, lambda draft: review.confirm_type(import_id, target, request.user))


class ImportManualView(_ImportView):
    @extend_schema(
        operation_id="ai_import_manual",
        responses={200: ImportReviewSerializer, **ERRORS},
        summary="Ввести строки вручную: «Не прочитан» становится «Ждёт проверки» с пустой таблицей",
        tags=TAGS,
        request=ImportTypeIn,
    )
    def post(self, request, import_id: uuid.UUID):
        target = str(request.data.get("type_code") or "")
        denied = _type_denied(request.user, target)
        if denied is not None:
            return denied
        return self.handle(request, import_id, lambda draft: review.start_manual(import_id, target, request.user))


def _supplier_options(user, supplier_company_id):
    return import_jobs.supplier_options(user, supplier_company_id)


def _date(value):
    from django.utils.dateparse import parse_date

    if value in (None, ""):
        return None
    try:
        parsed = parse_date(str(value))
    except ValueError:
        parsed = None
    if parsed is None:
        raise ReviewError("VALID_DATE_INVALID", 422)
    return parsed


def _int(value):
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ReviewError("values_invalid", 422) from None


class ImportHeaderView(_ImportView):
    @extend_schema(
        operation_id="ai_import_header",
        responses={200: ImportReviewSerializer, **ERRORS},
        summary="Шапка: у прайса поставщик и срок цен, у заявки компания и человек",
        tags=TAGS,
        request=inline_serializer(
            "ImportHeaderIn",
            {
                "supplier_company_id": serializers.IntegerField(required=False, allow_null=True),
                "valid_from": serializers.DateField(required=False, allow_null=True),
                "valid_until": serializers.DateField(required=False, allow_null=True),
                "company_id": serializers.IntegerField(required=False, allow_null=True),
                "contact_id": serializers.IntegerField(required=False, allow_null=True),
                "needed_by": serializers.DateField(required=False, allow_null=True),
                "dictionary_kind": serializers.CharField(
                    required=False, help_text="Справочник: вид, куда пишет импорт"
                ),
            },
        ),
    )
    def put(self, request, import_id: uuid.UUID):
        def run(draft):
            if review.effective_type(draft) == review.DICTIONARY_TYPE:
                return review.set_dictionary_header(
                    import_id, str(request.data.get("dictionary_kind") or ""), request.user
                )
            if review.effective_type(draft) == review.REQUEST_TYPE:
                changes: dict = {}
                if "company_id" in request.data:
                    changes["company_id"] = _int(request.data.get("company_id"))
                    changes["contact_id"] = _int(request.data.get("contact_id"))
                if "needed_by" in request.data:
                    changes["needed_by"] = _date(request.data.get("needed_by"))
                return review.set_request_header(import_id, changes, request.user)
            supplier_id = request.data.get("supplier_company_id")
            if supplier_id not in (None, ""):
                _options, error = _supplier_options(request.user, supplier_id)
                if error is not None:
                    raise ReviewError(error.data["detail"], error.status_code)
            return review.set_header(
                import_id,
                int(supplier_id) if supplier_id not in (None, "") else None,
                _date(request.data.get("valid_from")),
                _date(request.data.get("valid_until")),
                request.user,
            )

        return self.handle(request, import_id, run)


class ImportApplyView(_ImportView):
    @extend_schema(
        operation_id="ai_import_apply",
        request=None,
        responses={200: ImportAppliedSerializer, **ERRORS},
        summary="Создать карточки и цены из проверенных строк",
        tags=TAGS,
    )
    def post(self, request, import_id: uuid.UUID):
        def run(draft):
            if draft.state == ImportDraft.STATE_APPLIED:
                return {"state": draft.state, "result": draft.result}

            def resolve_supplier(header: dict) -> dict:
                # поставщик нужен только прайсу; без него — причина, а не «нет прав» прежнего пути продавца
                if not header.get("supplier_company_id"):
                    raise ReviewError("SUPPLIER_REQUIRED", 422)
                options, error = _supplier_options(request.user, header.get("supplier_company_id"))
                if error is not None:
                    raise ReviewError(error.data["detail"], error.status_code)
                if not options.get("supplier_company_id"):
                    raise ReviewError("SUPPLIER_REQUIRED", 422)
                return options

            result = review.apply(import_id, request.user, resolve_supplier=resolve_supplier)
            return {"state": ImportDraft.STATE_APPLIED, "result": result}

        return self.handle(request, import_id, run, applying=True, writes=True)


class ImportJobView(_ImportView):
    @extend_schema(
        operation_id="ai_import_job",
        request=inline_serializer("ImportJobIn", {"kind": serializers.ChoiceField(choices=list(import_jobs.KINDS))}),
        responses={
            202: inline_serializer(
                "ImportJobStarted", {"task_id": serializers.CharField(), "joined": serializers.BooleanField()}
            ),
            **ERRORS,
        },
        summary="Запустить проверку или применение прайса фоном: отвечает сразу, итог — sourcing/import-status",
        tags=TAGS,
    )
    def post(self, request, import_id: uuid.UUID):
        kind = request.data.get("kind")
        if kind not in import_jobs.KINDS:
            return _refuse("job_kind_invalid", status.HTTP_422_UNPROCESSABLE_ENTITY)

        def run(draft):
            if review.effective_type(draft) not in (review.PRICE_LIST_TYPE, review.DICTIONARY_TYPE):
                raise ReviewError("check_not_supported" if kind == "check" else "apply_not_supported", 422)
            if kind == "check":
                review._need_open(draft)
            joined = kind == "apply" and import_jobs.apply_in_progress(import_id)  # запись уже идёт: присоединяемся
            task_id = import_jobs.enqueue(kind, import_id, request.user, review.effective_type(draft))
            return {"task_id": task_id, "joined": joined}

        return self.handle(
            request, import_id, run, status_code=status.HTTP_202_ACCEPTED, applying=True, writes=kind == "apply"
        )


class ImportJobStatusView(_ImportView):
    @extend_schema(
        operation_id="ai_import_job_status",
        responses={200: inline_serializer("ImportJobStatus", {"task_id": serializers.CharField()}), **ERRORS},
        summary="Состояние фоновой проверки или создания: видит тот, кому виден импорт",
        tags=TAGS,
    )
    def get(self, request, import_id: uuid.UUID, task_id: str):
        def run(draft):
            # работа принадлежит этому импорту (идентификатор несёт номер импорта) и поставлена кем-то из сотрудников
            if str(import_id) not in task_id or not ImportTask.objects.filter(celery_task_id=task_id).exists():
                raise ReviewError("job_not_found", 404)
            return import_jobs.status_of(task_id)

        return self.handle(request, import_id, run, applying=True)


class ImportCancelView(_ImportView):
    @extend_schema(
        operation_id="ai_import_cancel",
        request=None,
        responses={200: ImportReviewSerializer, **ERRORS},
        summary="Отменить импорт, пока созданное не использовано",
        tags=TAGS,
    )
    def post(self, request, import_id: uuid.UUID):
        return self.handle(
            request,
            import_id,
            lambda draft: review.cancel(
                import_id,
                request.user,
                may_cancel_applied=_holds(request.user, TYPE_PERMISSIONS[review.PRICE_LIST_TYPE]),
            ),
        )


class ProductProvenanceView(APIView):
    """Вкладка «Происхождение и история» карточки каталога (ADR-0034 §6): начало записи и журнал значений по полям.
    Ссылка на начало — вид и `import_id` (адрес и номер для показа собирает Платформа по реестру EDS)."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="catalog_product_provenance",
        responses={200: ProductProvenanceSerializer, **ERRORS},
        summary="Происхождение и история карточки",
        tags=["Catalog"],
    )
    def get(self, request, product_id: int):
        from catalog.models import Product

        user = request.user
        if not staff_has_permission(user, ("catalog.manage", "supply.manage", "quote.build")):
            return _refuse("ROLE_NOT_PERMITTED")
        from catalog.scope import scope_products

        product = scope_products(Product.objects.filter(pk=product_id), user).first()
        if product is None:
            return _refuse("PRODUCT_NOT_FOUND", status.HTTP_404_NOT_FOUND)
        from .services import provenance_view

        return Response(provenance_view.of_product(product, with_prices=can_view_supplier_prices(user)))

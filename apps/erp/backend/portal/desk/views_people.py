"""`/api/v1/parties/people/` — люди контрагентов для «Органайзер · Люди» Платформы (FR-11, пункт 0.11 плана 2026-11-12).

Контакты клиентов своей компании (книга продавца `accounts.services.clients.seller_clients`: тип CLIENT, связь с
клиентом CRM или сделка) и партнёров (поставщики и изготовители из списка поставщиков, компании с отношением «партнёр»).
Только чтение, любой сотрудник бэк-офиса; своя компания не входит. Компания и клиент, и поставщик — вид `client`.
Список — имя, компания, должность (их видят все, NAVIGATION «Люди»); телефон и почта — по одному человеку
(`retrieve`): Платформа открывает их по нажатию и пишет показ в журнал. Единственное исключение — почта людей одной
компании для поля выбора (`organizations/{id}/people/`, Q-ED6-1): она отдаётся списком, телефона в нём нет.
"""

from django.db import transaction
from django.db.models import Case, IntegerField, Q, When
from django.http import HttpResponse
from drf_spectacular.utils import OpenApiParameter, extend_schema
from integration.models import CrmClientMapping
from parties import pictures, test_companies
from parties.models import Company, Contact, active_company_q, supplier_role_q
from parties.models.contacts import active_contact_q
from parties.models.relationships import RelationshipRole, RelationshipStatus
from parties.people import contact_names
from portal.desk import company_roles, contact_edit
from portal.desk import service_counterparty as counterparty
from portal.desk.company_roles import PENDING_APPLICATION
from portal.desk.serializers import (
    DeskBankChange,
    DeskCounterparty,
    DeskCounterpartyLogos,
    DeskCounterpartyRequisitesIn,
    DeskCounterpartyRoleIn,
    DeskCounterpartyRoleStates,
    DeskDoNotWorkIn,
    DeskNotClientPlan,
    DeskNotClientResult,
    DeskOrganizationIn,
    DeskOrganizationPage,
    DeskOrganizationPeople,
    DeskPartnerBankAccountIn,
    DeskPartnerHint,
    DeskPeoplePage,
    DeskPersonContacts,
    DeskPersonEdited,
    DeskPersonPatchIn,
    DeskPersonPhoto,
    DeskPersonRight,
    DeskPersonRightIn,
    DeskPictureIn,
    DeskPrimaryReleased,
)
from portal.services.access import companies_in_cabinet, companies_last_login
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from accounts.services.clients import seller_clients
from catalog.desk import suppliers
from catalog.desk.items import ItemError
from catalog.desk.views_base import FORBIDDEN, NOT_FOUND, REFUSED, DeskViewSet, refuse
from core.permissions import READ_PEOPLE, SELF_SERVICE
from core.tenant import own_company_id

KINDS = ("client", "partner")


def counterparty_ids(user) -> tuple[set, set]:
    """Клиенты своей компании и партнёры (КОНТР-1б): компания держит обе роли — она в обоих наборах, а не «клиент побеждает».

    Партнёр — поставщик или изготовитель, компания с отношением «партнёр», с заявкой кандидата в партнёры на рассмотрении,
    либо организация-адресат."""
    client_ids = set(seller_clients(user).values_list("pk", flat=True))
    partner_ids = set(suppliers.supplier_queryset({}).values_list("pk", flat=True)) | set(
        Company.objects.filter(
            Q(relationships__role=RelationshipRole.PARTNER)
            | Q(types__code="ORGANIZATION")
            | Q(partner_applications__status__in=PENDING_APPLICATION)
        ).values_list("pk", flat=True)
    )
    return client_ids, partner_ids


def people_queryset(user, kind: str | None, q: str, params=None):
    client_ids, partner_ids = counterparty_ids(user)
    wanted = {"client": client_ids, "partner": partner_ids}.get(kind or "", client_ids | partner_ids)
    queryset = Contact.objects.select_related("company").filter(active_contact_q(), company_id__in=wanted)
    if q:
        queryset = queryset.filter(Q(name__icontains=q) | Q(company__name__icontains=q) | Q(position__icontains=q))
    if params is not None:  # список «Люди»: без людей тестовых компаний (ТЕСТ-1); открытие по номеру не сужается
        queryset = test_companies.scope(queryset, params, "company")
    return queryset.order_by("name", "pk"), (client_ids, partner_ids)


def row_roles(company_id: int, states: list, client_ids: set, partner_ids: set, supplier_ids: set) -> list[str]:
    """Роли компании человека для подписи «Клиент · Партнёр» (КОНТ-1): факты — из `company_roles` (клиент по книге, отношение
    и заявка партнёра) плюс поставщик. Организация-адресат («Организация» в типах) партнёром не делает компанию, которая
    клиент: она только клиент; без других ролей прежнее правило (адресат — «партнёр») остаётся."""
    held = {s["role"] for s in states}
    roles = []
    if "client" in held or company_id in client_ids:
        roles.append("client")
    if "partner" in held or company_id in supplier_ids or (company_id not in client_ids and company_id in partner_ids):
        roles.append("partner")
    return roles


def partner_company_ids(user) -> set[int]:
    """Компании вкладки «Контрагенты → Партнёры» (ClientsPage `relationOf` + `rowsOf`): поставщики каталога, которые не клиенты
    (по компании или ИНН), и клиенты с ролью «партнёр» в `role-states`. Организация-адресат без других ролей («Роль не
    указана») и кандидат с заявкой, не клиент и не поставщик, — не партнёры. Одно определение на поле «Передан партнёру» и
    проверку партнёра на сервере (PARTNER-PICK)."""
    client_ids = set(seller_clients(user).values_list("pk", flat=True))
    client_inns = {inn for inn in Company.objects.filter(pk__in=client_ids).values_list("inn", flat=True) if inn}
    supplier_rows = suppliers.supplier_queryset({}).values_list("pk", "inn")
    suppliers_only = {pk for pk, inn in supplier_rows if pk not in client_ids and not (inn and inn in client_inns)}
    states = company_roles.role_states_for(client_ids)
    partner_clients = {pk for pk in client_ids if any(s["role"] == "partner" for s in states.get(pk, []))}
    return suppliers_only | partner_clients


def person_row(contact: Contact, client_ids: set, partner_ids: set, states=None, supplier_ids=None) -> dict:
    roles = (
        row_roles(contact.company_id, states, client_ids, partner_ids, supplier_ids or set())
        if states is not None
        else [role for role, ids in (("client", client_ids), ("partner", partner_ids)) if contact.company_id in ids]
    )
    return {
        "id": contact.pk,
        "name": contact.name,
        "position": contact.position or None,
        "has_email": bool(contact.email),
        "has_phone": bool(contact.phone),
        "is_primary": contact.is_primary,
        "company": {"id": contact.company_id, "name": contact.company.name},
        "kind": "client" if contact.company_id in client_ids else "partner",
        "roles": roles,
        "photo_version": pictures.version(contact.photo),
    }


#: Кто правит логотип и фото контакта: те же, кто правит реквизиты контрагента (новых прав нет)
PICTURE_EDITORS = ("deal.manage", "supply.manage")
PICTURE_RESPONSES = {200: {"type": "string", "format": "binary"}, 404: NOT_FOUND}


def picture_response(field, request) -> HttpResponse:
    """Картинка по запросу: 404, пока её нет или файла нет в хранилище; кэш браузера держит адрес с `?v=` (версия)."""
    if not field:
        raise NotFound()
    try:
        data = pictures.render(field, request.query_params.get("size", "row"))
    except (OSError, ValueError):
        pictures.logger.warning("picture %s is unreadable", field.name)
        raise NotFound() from None
    return HttpResponse(data, content_type="image/webp", headers={"Cache-Control": "private, max-age=300"})


def picture_upload(request):
    """Файл из формы или отказ 400 `FILE_REQUIRED`."""
    body = DeskPictureIn(data=request.data)
    body.is_valid(raise_exception=True)
    return body.validated_data["file"]


class PeopleDeskViewSet(DeskViewSet):
    # ACCESS-0: фото в чатах читает любой сотрудник, карточки людей — по области заявок и сделок.
    open_read_actions = frozenset({"photo"})
    required_read_permissions = {"list": READ_PEOPLE, "retrieve": READ_PEOPLE}

    lookup_value_regex = r"\d+"
    queryset = Contact.objects.none()
    serializer_class = DeskPeoplePage
    required_permissions = {
        "photo": PICTURE_EDITORS,
        "cabinet_right": PICTURE_EDITORS,
        "partial_update": PICTURE_EDITORS,
        "release_primary": PICTURE_EDITORS,
    }

    @extend_schema(
        operation_id="parties_people_list",
        summary="List counterparty people",
        description=(
            "Контакты клиентов своей компании и партнёров (поставщики, изготовители, отношение «партнёр») для списка "
            "«Люди» Платформы. Компания и клиент, и поставщик — `client`. Своя компания не входит."
        ),
        parameters=[
            OpenApiParameter("kind", str, required=False, enum=list(KINDS), description="client | partner"),
            OpenApiParameter("q", str, required=False, description="Поиск по имени, компании, должности"),
            OpenApiParameter("page", int, required=False),
            OpenApiParameter("page_size", int, required=False),
        ],
        responses={200: DeskPeoplePage},
        tags=["Parties"],
    )
    def list(self, request):
        kind = request.query_params.get("kind")
        if kind not in KINDS:
            kind = None
        q = (request.query_params.get("q") or "").strip()[:100]
        queryset, (client_ids, partner_ids) = people_queryset(request.user, kind, q, request.query_params)
        supplier_ids = set(suppliers.supplier_queryset({}).values_list("pk", flat=True))

        def build(rows):
            states = company_roles.role_states_for({row.company_id for row in rows})
            return [person_row(row, client_ids, partner_ids, states[row.company_id], supplier_ids) for row in rows]

        return self.page_of(queryset, build)

    @extend_schema(
        operation_id="parties_people_contacts",
        summary="Phone and e-mail of a counterparty person",
        description="Телефон и почта одного человека из списка «Люди» — в тех же границах, что и список.",
        responses={200: DeskPersonContacts, 404: NOT_FOUND},
        tags=["Parties"],
    )
    def retrieve(self, request, pk=None):
        queryset, _ = people_queryset(request.user, None, "")
        contact = queryset.filter(pk=pk).first()
        if contact is None:
            raise NotFound()
        return Response(
            {"id": contact.pk, "name": contact.name, "phone": contact.phone or None, "email": contact.email or None}
        )

    @extend_schema(
        operation_id="parties_people_update",
        summary="Edit e-mail, phone and position of a client contact",
        description=(
            "КОНТ-1. Правка контакта клиентской компании: приходят только изменённые поля; `is_primary: true` делает контакт "
            "«главным» (у компании он один: прежний главный снимается). Право `deal.manage` или "
            "`supply.manage`; запись в журнал. Адрес уже у другого контакта компании — 409 `CONTACT_EXISTS`, у контакта "
            "другой компании в кабинете — 409 `CONTACT_EMAIL_AMBIGUOUS`, неверный формат — 400 `INVALID_EMAIL`. Контакт "
            "пришёл из CRM — 409 `CONTACT_OWNED_BY_CRM` с `crm_client_id` и `crm_contact_id`: правит CRM. Не клиентский "
            "контакт — 404. "
            "Прежний главный контакт пришёл из CRM — 409 `PRIMARY_HELD_BY_CRM` с `crm_client_id` и `crm_contact_ids` "
            "(контакты CRM с отметкой), запись не сделана: BFF снимает им отметку в CRM и повторяет запрос с "
            "`crm_demoted` — теми же номерами, точно (лишний или недостающий номер — снова 409)."
        ),
        request=DeskPersonPatchIn,
        responses={200: DeskPersonEdited, 400: REFUSED, 403: FORBIDDEN, 404: NOT_FOUND, 409: REFUSED},
        tags=["Parties"],
    )
    def partial_update(self, request, pk=None):
        queryset, _ = people_queryset(request.user, "client", "")
        contact = queryset.filter(pk=pk).first()
        if contact is None:
            raise NotFound()
        body = DeskPersonPatchIn(data=request.data, partial=True)
        body.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                contact_edit.update_details(contact, dict(body.validated_data), actor=request.user)
        except contact_edit.ContactEditError as error:
            return Response({**error.extra, "detail": error.code}, status=error.status)
        return Response(
            {
                "id": contact.pk,
                "position": contact.position or None,
                "is_primary": contact.is_primary,
                "has_email": bool(contact.email),
                "has_phone": bool(contact.phone),
            }
        )

    @extend_schema(
        operation_id="parties_people_release_primary",
        summary="Release the primary mark of the ERP-owned contacts before CRM marks a contact",
        description=(
            "Узкий вызов BFF перед явной отметкой «главный» у контакта, которым владеет CRM: под блокировкой компании "
            "снимает отметку у контактов ERP (не сопоставленных с CRM), чтобы потом отметка ставилась в CRM. Порядок "
            "отказобезопасный: упал шаг CRM — главного нет нигде, а не двое. Право `deal.manage` или `supply.manage`; "
            "запись в журнал. Контакт вне списка клиентов — 404."
        ),
        request=None,
        responses={200: DeskPrimaryReleased, 403: FORBIDDEN, 404: NOT_FOUND},
        tags=["Parties"],
    )
    @action(detail=True, methods=["post"], url_path="release-primary", url_name="release-primary")
    def release_primary(self, request, pk=None):
        queryset, _ = people_queryset(request.user, "client", "")
        contact = queryset.filter(pk=pk).select_related("company").first()
        if contact is None:
            raise NotFound()
        released = contact_edit.release_erp_primaries(contact, actor=request.user)
        return Response({"released": released})

    @extend_schema(
        operation_id="parties_people_cabinet_right",
        summary="Set the right to confirm of a client contact",
        description=(
            "КЛИЕНТ-1. «Может подтверждать» контакта клиента: без права контакт в Кабинете только смотрит КП и договор. "
            "Право `deal.manage` или `supply.manage`; изменение пишется в журнал. Контакт вне списка «Люди» — 404."
        ),
        request=DeskPersonRightIn,
        responses={200: DeskPersonRight, 400: REFUSED, 403: FORBIDDEN, 404: NOT_FOUND},
        tags=["Parties"],
    )
    @action(detail=True, methods=["patch"], url_path="cabinet-right", url_name="cabinet-right")
    def cabinet_right(self, request, pk=None):
        queryset, _ = people_queryset(request.user, None, "")
        contact = queryset.filter(pk=pk).select_related("company").first()
        if contact is None:
            raise NotFound()
        body = DeskPersonRightIn(data=request.data)
        body.is_valid(raise_exception=True)
        company_roles.set_contact_right(contact, body.validated_data["can_act"], actor=request.user)
        return Response({"id": contact.pk, "can_act": contact.can_act})

    @extend_schema(
        methods=["GET"],
        operation_id="parties_people_photo_get",
        summary="Photo of a counterparty person",
        description="Фото контакта: WebP 96 px (`size=full` — 256 px). Читает любой сотрудник в границах списка «Люди»; фото нет — 404.",
        parameters=[
            OpenApiParameter("size", str, required=False, enum=sorted(pictures.SIZES), description="row | full")
        ],
        responses=PICTURE_RESPONSES,
        tags=["Parties"],
    )
    @extend_schema(
        methods=["PUT"],
        operation_id="parties_people_photo_put",
        summary="Upload or replace the photo of a counterparty person",
        description=(
            "СУЩ-3. Квадратное фото (клиент уже обрезал по кругу), JPEG, PNG или WebP до 2 МБ; сервер перекодирует в WebP "
            "256×256. Право `deal.manage` или `supply.manage`. Не тот тип — 400 `FILE_TYPE_NOT_ALLOWED`, подпись не совпала — "
            "400 `FILE_CONTENT_MISMATCH`, больше 2 МБ — 400 `FILE_TOO_LARGE`. Ответ — `photo_version`."
        ),
        request={"multipart/form-data": DeskPictureIn},
        responses={200: DeskPersonPhoto, 400: REFUSED, 403: FORBIDDEN, 404: NOT_FOUND},
        tags=["Parties"],
    )
    @extend_schema(
        methods=["DELETE"],
        operation_id="parties_people_photo_delete",
        summary="Remove the photo of a counterparty person",
        description="Убирает фото и файл; повтор безопасен. Тот же доступ. Ответ — `photo_version: null`.",
        responses={200: DeskPersonPhoto, 403: FORBIDDEN, 404: NOT_FOUND},
        tags=["Parties"],
    )
    @action(detail=True, methods=["get", "put", "delete"], url_path="photo", parser_classes=[MultiPartParser])
    def photo(self, request, pk=None):
        queryset, _ = people_queryset(request.user, None, "")
        contact = queryset.filter(pk=pk).first()
        if contact is None:
            raise NotFound()
        if request.method == "GET":
            return picture_response(contact.photo, request)
        if request.method == "DELETE":
            pictures.remove(contact, "photo")
        else:
            try:
                pictures.replace(contact, "photo", picture_upload(request))
            except ItemError as error:
                return refuse(error)
        return Response({"id": contact.pk, "photo_version": pictures.version(contact.photo)})


def organization_row(
    company: Company, client_ids: set, names: dict, roles: dict, crm_ids: dict, hints: dict | None = None
) -> dict:
    return {
        "id": company.pk,
        "name": company.name,
        "inn": company.inn or None,
        "email": company.email or None,
        "contact_person": names.get(company.pk) or None,
        "kind": "client" if company.pk in client_ids else "partner",
        "roles": roles[company.pk],
        "country": company.country.name if company.country_id else None,
        "crm_client_id": crm_ids.get(company.pk),
        "logo_version": pictures.version(company.logo),
        "partner_hint": (hints or {}).get(company.pk),
    }


def _organization_rows(rows, client_ids: set) -> list:
    rows = list(rows)
    names = contact_names(rows)
    roles = counterparty.roles_for(rows, client_ids)
    crm_ids = dict(
        CrmClientMapping.objects.filter(company__in=rows).order_by("-pk").values_list("company_id", "crm_client_id")
    )
    hints = counterparty.partner_hints_for([r.pk for r in rows])
    return [organization_row(r, client_ids, names, roles, crm_ids, hints) for r in rows]


#: Роль-подсказка поля выбора: строки с этой ролью идут выше, остальные не скрываются
ROLE_FILTERS = ("client", "supplier", "manufacturer", "partner", "organization")
PICKER_LIMIT = 20
#: Роли, из которых выбирают адресата заказа партнёру: такой заказ принимает только `Company.objects.order_suppliers()`
#: (не архив, не своя компания), поэтому поле их не предлагает вовсе, а не показывает и потом отказывает
ORDER_PICKER_ROLES = ("supplier", "manufacturer")


def _role_match(role: str, client_ids: set):
    """Условие «у компании есть роль» — те же отметки, что `service_counterparty.roles_of`."""
    if role == "client":
        return Q(pk__in=client_ids)
    if role == "supplier":
        return supplier_role_q()
    if role == "manufacturer":
        return Q(types__code="MANUFACTURER")
    if role == "partner":
        return Q(
            relationships__role=RelationshipRole.PARTNER,
            relationships__status__in=(RelationshipStatus.INVITED, RelationshipStatus.ACTIVE),
        )
    return Q(types__code="ORGANIZATION")


def _only_role(queryset, role: str, user, client_ids: set):
    """Только компании с ролью `role`: партнёр — как в «Контрагенты → Партнёры» (`partner_company_ids`)."""
    if role == "partner":
        return queryset.filter(pk__in=partner_company_ids(user))
    return queryset.filter(pk__in=Company.objects.filter(_role_match(role, client_ids)).values("pk"))


def _picker_order(queryset, q: str, role: str | None, client_ids: set):
    """Порядок поля выбора: точный ИНН, затем компании с нужной ролью, затем название."""
    keys = []
    if q:
        exact = Q(inn=q) | Q(stated_inn=q)
        queryset = queryset.annotate(inn_exact=Case(When(exact, then=0), default=1, output_field=IntegerField()))
        keys.append("inn_exact")
    if role:
        wanted = Company.objects.filter(_role_match(role, client_ids)).values("pk")
        queryset = queryset.annotate(
            role_rank=Case(When(pk__in=wanted, then=0), default=1, output_field=IntegerField())
        )
        keys.append("role_rank")
    return queryset.order_by(*keys, "name", "pk")


class OrganizationsDeskViewSet(DeskViewSet):
    """`/api/v1/parties/organizations/` — адресат письма из контрагентов (пункт «Ш» плана 2026-11-12).

    Организации в тех же границах, что и «Люди»: клиенты своей компании и партнёры, своя компания не входит. Название,
    ИНН, общая почта и контактное лицо организации — реквизиты для письма, не личные контакты человека, поэтому
    отдаются списком; почта людей одной компании — тоже списком, для поля выбора (Q-ED6-1), телефон людей — только
    по одному, с записью в журнал.
    """

    open_read_actions = frozenset({"logo", "logos"})

    queryset = Company.objects.none()
    serializer_class = DeskOrganizationPage

    @extend_schema(
        operation_id="parties_organizations_list",
        summary="Search counterparty organizations",
        description=(
            "Клиенты своей компании и партнёры для поля «Организация» письма: поиск по названию и ИНН, "
            "в ответе ИНН, общая почта и контактное лицо."
        ),
        parameters=[
            OpenApiParameter("q", str, required=False, description="Поиск по названию и ИНН; точный ИНН — первым"),
            OpenApiParameter(
                "role",
                str,
                required=False,
                enum=list(ROLE_FILTERS),
                description=(
                    "Роль-подсказка: компании с ней идут выше, остальные не скрываются; для supplier и manufacturer "
                    "архивные и своя компания не предлагаются — заказ партнёру их отклоняет"
                ),
            ),
            OpenApiParameter(
                "limit",
                int,
                required=False,
                description="Поле выбора: первые N строк (до 20) одним списком, без страниц",
            ),
            OpenApiParameter(
                "test",
                str,
                required=False,
                enum=["only", "all"],
                description="ТЕСТ-1: без параметра тестовые компании не входят; `only` — только они; `all` — все вместе",
            ),
            OpenApiParameter(
                "only_role",
                bool,
                required=False,
                description=(
                    "Со `role`: в списке только компании с этой ролью; `partner` — как «Контрагенты → Партнёры» "
                    "(колонка «Тип»), а не отношение «партнёр с кабинетом»"
                ),
            ),
            OpenApiParameter("id", int, required=False, description="Одна компания по номеру (в тех же границах)"),
            OpenApiParameter("page", int, required=False),
            OpenApiParameter("page_size", int, required=False),
        ],
        responses={200: DeskOrganizationPage},
        tags=["Parties"],
    )
    def list(self, request):
        client_ids, partner_ids = counterparty_ids(request.user)
        queryset = test_companies.scope(
            Company.objects.filter(pk__in=client_ids | partner_ids), request.query_params, ""
        )
        q = (request.query_params.get("q") or "").strip()[:100]
        if q:
            queryset = queryset.filter(Q(name__icontains=q) | Q(inn__icontains=q) | Q(stated_inn__icontains=q))
        role = request.query_params.get("role")
        role = role if role in ROLE_FILTERS else None
        if role in ORDER_PICKER_ROLES:
            queryset = queryset.filter(active_company_q()).exclude(pk=own_company_id() or 0)
        if role and request.query_params.get("only_role") in ("1", "true"):
            queryset = _only_role(queryset, role, request.user, client_ids)
        wanted_id = request.query_params.get("id")
        if wanted_id and wanted_id.isdigit():
            queryset = queryset.filter(pk=int(wanted_id))
        queryset = _picker_order(queryset.select_related("country"), q, role, client_ids)
        limit = request.query_params.get("limit")
        if limit and limit.isdigit() and int(limit) > 0:
            rows = _organization_rows(queryset[: min(int(limit), PICKER_LIMIT)], client_ids)
            return Response({"count": len(rows), "next": None, "previous": None, "results": rows})
        return self.page_of(queryset, lambda rows: _organization_rows(rows, client_ids))

    # --- карточка контрагента: одна компания во всех ролях (ADR-0028, СУЩ-2.5) ---------------------

    lookup_value_regex = r"\d+"
    # «Организацию» заводит любой сотрудник бэк-офиса — прямо из письма (ADR-0028 п. 5)
    required_permissions = {
        "roles": ("deal.manage", "supply.manage"),
        "create": SELF_SERVICE,
        # СУЩ-2.7: реквизиты контрагента правит менеджер или снабжение — их ведёт ERP
        "partial_update": ("deal.manage", "supply.manage"),
        # ЕД-5: логотип правит тот же, кто правит реквизиты
        "logo": PICTURE_EDITORS,
        # Х-8: «Не работать» ставит и снимает тот же, кто правит реквизиты контрагента
        "do_not_work": ("deal.manage", "supply.manage"),
        # ТЕСТ-1: «Тестовая» — тот же, кто правит реквизиты контрагента
        "test_mark": ("deal.manage", "supply.manage"),
        # КОНТР-1б: «Не клиент» — тот же, кто правит реквизиты и ведёт заявки
        "not_client": ("deal.manage", "supply.manage"),
        # ПАРТНЁР-ЗАМЕЧАНИЯ: счёт партнёра со слов вносит снабжение, клиента — менеджер сделок (КЛИЕНТ-ЗАМЕЧАНИЯ);
        # подтверждает бухгалтер (`finance.payment`); какое из прав нужно — по `party` в самом действии
        "bank_account_on_behalf": ("deal.manage", "supply.manage"),
    }

    def _company(self, request, pk) -> tuple[Company, set]:
        client_ids, partner_ids = counterparty_ids(request.user)
        # КОНТР-1б: компания без ролей остаётся строкой CRM, пока есть сопоставление; после «Не клиент» сопоставления
        # нет (NOT-CLIENT-TAIL), но карточка и план остаются открыты — по метке снятия роли клиента
        linked = set(CrmClientMapping.objects.values_list("company_id", flat=True))
        company = Company.objects.filter(
            Q(pk__in=client_ids | partner_ids | linked) | Q(client_role_removed_at__isnull=False), pk=pk
        ).first()
        if company is None:
            raise NotFound()
        return company, client_ids

    @extend_schema(
        operation_id="parties_organizations_create",
        summary="Create an addressee organization",
        description=(
            "Организация-адресат из письма (ADR-0028 п. 5, СУЩ-2.6): название, ИНН или рег. номер, страна, адрес; роль "
            "«Организация», без сделок. Такая компания уже есть (ИНН, пара «страна — рег. номер», без ИНН — название) — "
            "409 `COMPANY_EXISTS` с `existing_id` (поиск среди всех компаний) и `existing` — строкой выбора этой компании, "
            "даже если она без роли и в списке её нет. Роль — "
            "«организация» по умолчанию; «поставщик» и «изготовитель» — право `supply.manage`, иначе 403 "
            "`ROLE_PERMISSION_REQUIRED`. Ответ — карточка контрагента."
        ),
        request=DeskOrganizationIn,
        responses={201: DeskCounterparty, 400: REFUSED, 409: REFUSED},
        tags=["Parties"],
    )
    def create(self, request):
        body = DeskOrganizationIn(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            company = counterparty.create_organization(body.validated_data, actor=request.user)
        except ItemError as error:
            response = refuse(error)
            twin_id = error.extra.get("existing_id")
            if error.code == "COMPANY_EXISTS" and twin_id:
                # the twin may sit outside the picker boundary (no role): its card is unreadable for the caller,
                # so the picker row travels in the refusal itself
                client_ids, _ = counterparty_ids(request.user)
                twin = Company.objects.select_related("country").filter(pk=twin_id).first()
                if twin is not None:
                    response.data["existing"] = _organization_rows([twin], client_ids)[0]
            return response
        client_ids, _ = counterparty_ids(request.user)
        return Response(counterparty.card(company, client_ids, request.user), status=status.HTTP_201_CREATED)

    @extend_schema(
        operation_id="parties_organizations_retrieve",
        summary="Counterparty card",
        description=(
            "Одна компания во всех ролях: роли-отметки, люди (без телефонов и почты), действующие банковские счета "
            "(номер полностью — держателю `finance.view` или `finance.payment`), бренды, которые она выпускает, и "
            "клиент CRM, если компания с ним связана. Те же границы, что у списка."
        ),
        responses={200: DeskCounterparty, 404: NOT_FOUND},
        tags=["Parties"],
    )
    def retrieve(self, request, pk=None):
        company, client_ids = self._company(request, pk)
        return Response(counterparty.card(company, client_ids, request.user))

    @extend_schema(
        operation_id="parties_organizations_partial_update",
        summary="Edit counterparty requisites",
        description=(
            "Название, ИНН, рег. номер, страна и юридический адрес контрагента (ADR-0028 п. 6, СУЩ-2.7): их ведёт ERP, "
            "CRM получает снимок `company.updated`. Право `deal.manage` или `supply.manage`. Пустое название — 400 "
            "`COMPANY_NAME_REQUIRED`; ИНН или пара «страна — рег. номер» другой компании — 409 `COMPANY_EXISTS`."
        ),
        request=DeskCounterpartyRequisitesIn,
        responses={200: DeskCounterparty, 400: REFUSED, 403: FORBIDDEN, 404: NOT_FOUND, 409: REFUSED},
        tags=["Parties"],
    )
    def partial_update(self, request, pk=None):
        company, client_ids = self._company(request, pk)
        body = DeskCounterpartyRequisitesIn(data=request.data, partial=True)
        body.is_valid(raise_exception=True)
        try:
            counterparty.update_requisites(company, body.validated_data, actor=request.user)
        except ItemError as error:
            return refuse(error)
        return Response(counterparty.card(company, client_ids, request.user))

    @extend_schema(
        methods=["GET"],
        operation_id="parties_organizations_logo_get",
        summary="Counterparty logo",
        description="Логотип: WebP 96 px (`size=full` — 256 px). Читает любой сотрудник в границах списка контрагентов; логотипа нет — 404.",
        parameters=[
            OpenApiParameter("size", str, required=False, enum=sorted(pictures.SIZES), description="row | full")
        ],
        responses=PICTURE_RESPONSES,
        tags=["Parties"],
    )
    @extend_schema(
        methods=["PUT"],
        operation_id="parties_organizations_logo_put",
        summary="Upload or replace the counterparty logo",
        description=(
            "ЕД-5. Квадрат, обрезанный клиентом; JPEG, PNG или WebP до 2 МБ, сервер перекодирует в WebP 256×256. Право "
            "`deal.manage` или `supply.manage`. Отказы файла — 400 `FILE_TYPE_NOT_ALLOWED`, `FILE_CONTENT_MISMATCH`, "
            "`FILE_TOO_LARGE`. Ответ — карточка контрагента с новой `logo_version`."
        ),
        request={"multipart/form-data": DeskPictureIn},
        responses={200: DeskCounterparty, 400: REFUSED, 403: FORBIDDEN, 404: NOT_FOUND},
        tags=["Parties"],
    )
    @extend_schema(
        methods=["DELETE"],
        operation_id="parties_organizations_logo_delete",
        summary="Remove the counterparty logo",
        description="Убирает логотип и файл; повтор безопасен. Тот же доступ. Ответ — карточка контрагента.",
        responses={200: DeskCounterparty, 403: FORBIDDEN, 404: NOT_FOUND},
        tags=["Parties"],
    )
    @action(detail=True, methods=["get", "put", "delete"], url_path="logo", parser_classes=[MultiPartParser])
    def logo(self, request, pk=None):
        if request.method == "GET":
            # своя компания не контрагент, но её логотип показывают «Компания» и бланки: читать его можно
            from core.tenant import own_company

            own = own_company()
            if own is not None and str(own.pk) == str(pk):
                return picture_response(own.logo, request)
        company, client_ids = self._company(request, pk)
        if request.method == "GET":
            return picture_response(company.logo, request)
        if request.method == "DELETE":
            pictures.remove(company, "logo")
        else:
            try:
                pictures.replace(company, "logo", picture_upload(request))
            except ItemError as error:
                return refuse(error)
        return Response(counterparty.card(company, client_ids, request.user))

    @extend_schema(
        operation_id="parties_organizations_logos",
        summary="Logo versions of several counterparties",
        description=(
            "Версии логотипов компаний `ids` (до 100, через запятую) в границах списка контрагентов: строки реестров, где "
            "компания приходит из CRM, получают адрес `…/logo/?v=` одним запросом. Чужие и неизвестные id в ответ не входят."
        ),
        parameters=[OpenApiParameter("ids", str, required=True, description="id компаний через запятую, до 100")],
        responses={200: DeskCounterpartyLogos},
        tags=["Parties"],
    )
    @action(detail=False, methods=["get"], url_path="logos")
    def logos(self, request):
        wanted = [int(x) for x in (request.query_params.get("ids") or "").split(",") if x.strip().isdigit()][:100]
        client_ids, partner_ids = counterparty_ids(request.user)
        rows = Company.objects.filter(pk__in=set(wanted) & (client_ids | partner_ids)).only("id", "logo")
        return Response({"results": {str(c.pk): pictures.version(c.logo) for c in rows}})

    @extend_schema(
        operation_id="parties_organizations_partner_hint",
        summary="Partner hint for an email, INN or name",
        description=(
            "PARTNER-GUARD: человек или компания уже на пути партнёра? Ищет компании по почте (общей или человека), ИНН и "
            "названию и открытые заявки партнёра по почте, ИНН и названию — в том числе заявки без компании (сайт, письмо, "
            "лид). Ничего не нашлось — `partner_hint: null`."
        ),
        parameters=[
            OpenApiParameter("email", str, required=False, description="Точная почта"),
            OpenApiParameter("inn", str, required=False, description="ИНН"),
            OpenApiParameter("name", str, required=False, description="Название компании без учёта регистра"),
        ],
        responses={200: DeskPartnerHint},
        tags=["Parties"],
    )
    @action(detail=False, methods=["get"], url_path="partner-hint", url_name="partner-hint")
    def partner_hint(self, request):
        params = request.query_params
        hint = counterparty.partner_hint_by_identity(
            email=(params.get("email") or "").strip()[:255],
            inn=(params.get("inn") or "").strip()[:32],
            name=(params.get("name") or "").strip()[:255],
        )
        return Response({"partner_hint": hint})

    @extend_schema(
        operation_id="parties_organizations_role_states",
        summary="Role states of several counterparties",
        description=(
            "КОНТР-1б. Роли с состояниями компаний `ids` (до 100, через запятую) — для списка «Контрагенты», где компания "
            "приходит из CRM: тип в списке берётся из ролей компании, а не из того, откуда она пришла. Компании без ролей "
            "возвращаются с пустым списком; чужие и неизвестные id в ответ не входят. Те же границы, что у списка контрагентов "
            "и связанных с CRM компаний."
        ),
        parameters=[OpenApiParameter("ids", str, required=True, description="id компаний через запятую, до 100")],
        responses={200: DeskCounterpartyRoleStates},
        tags=["Parties"],
    )
    @action(detail=False, methods=["get"], url_path="role-states", url_name="role-states")
    def role_states(self, request):
        wanted = [int(x) for x in (request.query_params.get("ids") or "").split(",") if x.strip().isdigit()][:100]
        client_ids, partner_ids = counterparty_ids(request.user)
        linked = set(CrmClientMapping.objects.filter(company_id__in=wanted).values_list("company_id", flat=True))
        linked |= set(
            Company.objects.filter(pk__in=wanted, client_role_removed_at__isnull=False).values_list("pk", flat=True)
        )
        allowed = sorted(set(wanted) & (client_ids | partner_ids | linked))
        states = company_roles.role_states_for(allowed)
        in_cabinet = companies_in_cabinet(allowed)
        last_login = companies_last_login(allowed)
        return Response(
            {
                "results": {
                    str(pk): [s for s in rows if not (s["role"] == "client" and pk not in client_ids)]
                    for pk, rows in states.items()
                },
                "in_cabinet": {str(pk): pk in in_cabinet for pk in allowed},
                "last_login_at": {str(pk): last_login[pk].isoformat() for pk in allowed if pk in last_login},
            }
        )

    @extend_schema(
        operation_id="parties_organizations_people",
        summary="People of a counterparty for a picker",
        description=(
            "Люди компании для поля выбора человека: имя, должность и почта (телефон — только по одному через "
            "`parties/people`). Те же границы, что у списка; главный контакт первым."
        ),
        responses={200: DeskOrganizationPeople, 404: NOT_FOUND},
        tags=["Parties"],
    )
    @action(detail=True, methods=["get"], url_path="people")
    def people(self, request, pk=None):
        company, _ = self._company(request, pk)
        contacts = company.contacts.filter(active_contact_q()).order_by("-is_primary", "name", "pk")
        return Response(
            {
                "results": [
                    {
                        "id": c.pk,
                        "name": c.name,
                        "position": c.position or None,
                        "email": c.email or None,
                        "is_primary": c.is_primary,
                        "photo_version": pictures.version(c.photo),
                    }
                    for c in contacts
                ]
            }
        )

    @extend_schema(
        operation_id="parties_organizations_by_crm_client",
        summary="Counterparty card by the CRM client id",
        description="Карточка компании, связанной с клиентом CRM; клиент ещё не передан в ERP — 404.",
        responses={200: DeskCounterparty, 404: NOT_FOUND},
        tags=["Parties"],
    )
    def by_crm_client(self, request, crm_client_id=None):
        # Свой адрес `parties/crm-clients/{id}/organization/` (core/urls.py): под `organizations/` он был бы
        # неотличим от `organizations/{id}/roles/`.
        from integration.models import CrmClientMapping

        company_id = (
            CrmClientMapping.objects.filter(crm_client_id=crm_client_id).values_list("company_id", flat=True).first()
        )
        company, client_ids = self._company(request, company_id)
        return Response(counterparty.card(company, client_ids, request.user))

    @extend_schema(
        operation_id="parties_organizations_roles",
        summary="Mark or unmark a counterparty role",
        description=(
            "Роль «поставщик» или «изготовитель» — отметкой, новая карточка не нужна (право `supply.manage`). Снять "
            "роль с предложениями или брендами нельзя — 409 `ROLE_IN_USE`; «клиент» и «партнёр с кабинетом» "
            "отметкой не меняются — 400 `ROLE_NOT_EDITABLE`."
        ),
        request=DeskCounterpartyRoleIn,
        responses={200: DeskCounterparty, 400: REFUSED, 403: FORBIDDEN, 404: NOT_FOUND, 409: REFUSED},
        tags=["Parties"],
    )
    @action(detail=True, methods=["post"])
    def roles(self, request, pk=None):
        company, client_ids = self._company(request, pk)
        body = DeskCounterpartyRoleIn(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            counterparty.set_role(company, body.validated_data["role"], body.validated_data["on"], actor=request.user)
        except ItemError as error:
            return refuse(error)
        # роль меняет книгу клиентов («+ Клиент»), снятая — выводит из списка: границы считаются заново
        client_ids, _partner_ids = counterparty_ids(request.user)
        return Response(counterparty.card(company, client_ids, request.user))

    @extend_schema(
        methods=["POST"],
        operation_id="parties_organizations_do_not_work_set",
        summary="Mark a counterparty «do not work»",
        description=(
            "Х-8. Отметить «Не работать»: причина обязательна (400 `REASON_REQUIRED`), дата окончания по желанию (в прошлом — "
            "400 `UNTIL_PAST`); повторная отметка заменяет прежнюю. Право `deal.manage` или `supply.manage`. Новые КП, договор, "
            "заказ поставщику и заявка у такой компании отказываются 409 `COMPANY_DO_NOT_WORK` с причиной и тем, кто "
            "отметил; приглашения её контактов в кабинет не уходят; документы в работе не отменяются, кабинет читает как "
            "прежде. Действие пишется в журнал, CRM получает отметку в снимке `company.updated`. Ответ — карточка контрагента."
        ),
        request=DeskDoNotWorkIn,
        responses={200: DeskCounterparty, 400: REFUSED, 403: FORBIDDEN, 404: NOT_FOUND},
        tags=["Parties"],
    )
    @extend_schema(
        methods=["DELETE"],
        operation_id="parties_organizations_do_not_work_clear",
        summary="Remove the «do not work» mark",
        description="Х-8. Снять отметку «Не работать»; отметки нет — ничего не меняется (повтор безопасен). Тот же доступ.",
        request=None,
        responses={200: DeskCounterparty, 403: FORBIDDEN, 404: NOT_FOUND},
        tags=["Parties"],
    )
    @action(detail=True, methods=["post", "delete"], url_path="do-not-work", url_name="do-not-work")
    def do_not_work(self, request, pk=None):
        company, client_ids = self._company(request, pk)
        if request.method == "DELETE":
            counterparty.clear_do_not_work(company, actor=request.user)
        else:
            body = DeskDoNotWorkIn(data=request.data)
            body.is_valid(raise_exception=True)
            try:
                counterparty.set_do_not_work(company, body.validated_data, actor=request.user)
            except ItemError as error:
                return refuse(error)
        company.refresh_from_db()
        return Response(counterparty.card(company, client_ids, request.user))

    @extend_schema(
        methods=["POST"],
        operation_id="parties_organizations_test_set",
        summary="Mark a counterparty as test",
        description=(
            "ТЕСТ-1. Отметить компанию «Тестовая»: она уходит из рабочих списков, счётчиков, панелей и отчётов, видна по "
            "фильтру `?test=only`; ничего не удаляется, письма, уведомления и вход в кабинет работают как прежде. Право "
            "`deal.manage` или `supply.manage`; повтор безопасен; действие пишется в журнал. Ответ — карточка контрагента."
        ),
        request=None,
        responses={200: DeskCounterparty, 403: FORBIDDEN, 404: NOT_FOUND},
        tags=["Parties"],
    )
    @extend_schema(
        methods=["DELETE"],
        operation_id="parties_organizations_test_clear",
        summary="Remove the test mark",
        description="ТЕСТ-1. Снять отметку «Тестовая»: компания возвращается в рабочие списки. Тот же доступ.",
        request=None,
        responses={200: DeskCounterparty, 403: FORBIDDEN, 404: NOT_FOUND},
        tags=["Parties"],
    )
    @action(detail=True, methods=["post", "delete"], url_path="test", url_name="test")
    def test_mark(self, request, pk=None):
        company, client_ids = self._company(request, pk)
        counterparty.set_test(company, request.method == "POST", actor=request.user)
        company.refresh_from_db()
        return Response(counterparty.card(company, client_ids, request.user))

    @extend_schema(
        methods=["GET"],
        operation_id="parties_organizations_not_client_plan",
        summary="Preview «Not a client»",
        description=(
            "КОНТР-1б. Что сделает «Не клиент» и что в компании настоящее: открытые заявки, которые закроются «заведена по "
            "ошибке», заявки с отправленным КП (остаются), история (КП, договоры, счета, проекты), контакты. Ничего не "
            "меняет. Право `deal.manage` или `supply.manage`."
        ),
        responses={200: DeskNotClientPlan, 403: FORBIDDEN, 404: NOT_FOUND},
        tags=["Parties"],
    )
    @extend_schema(
        methods=["POST"],
        operation_id="parties_organizations_not_client",
        summary="Remove the client role put on a company by mistake",
        description=(
            "КОНТР-1б. «Не клиент»: открытые заявки без отправленного клиенту КП закрываются причиной «Оформлена по "
            "ошибке» (остаются в журнале, из открытых списков и очереди уходят), снимается тип клиента, компания выходит "
            "из «Клиентов»; контакты остаются, их кабинет следует оставшимся ролям (идёт заявка на подключение партнёром — "
            "они видят «заявка рассматривается»). Настоящая история не блокирует — сотрудник решает сам. Повтор безопасен; "
            "кто и когда — в журнале. Право `deal.manage` или `supply.manage`."
        ),
        request=None,
        responses={200: DeskNotClientResult, 403: FORBIDDEN, 404: NOT_FOUND},
        tags=["Parties"],
    )
    @action(detail=True, methods=["get", "post"], url_path="not-client", url_name="not-client")
    def not_client(self, request, pk=None):
        company, _client_ids = self._company(request, pk)
        if request.method == "GET":
            return Response(company_roles.client_role_plan(company))
        result = company_roles.remove_client_role(company, actor=request.user)
        company.refresh_from_db()
        # границы пересчитываются заново: компания могла выйти из «Клиентов»
        client_ids, _partner_ids = counterparty_ids(request.user)
        return Response({"result": result, "card": counterparty.card(company, client_ids, request.user)})

    @extend_schema(
        operation_id="parties_organizations_bank_account_on_behalf",
        summary="Record a partner's new bank account from his words",
        description=(
            "ПАРТНЁР-ЗАМЕЧАНИЯ, КЛИЕНТ-ЗАМЕЧАНИЯ: партнёр или клиент без Кабинета сообщил новые банковские реквизиты письмом, звонком или на бумаге — "
            "снабжение вносит счёт с каналом, лицом у партнёра и датой. Счёт не действует: он встаёт в очередь «Смена "
            "реквизитов» (`finance/bank-changes`), где держатель `finance.payment` подтверждает его вторым фактором или "
            "отклоняет с причиной. Один активный запрос на компанию (409 `BANK_CHANGE_ALREADY_PENDING`); компания в архиве — "
            "409 `COMPANY_ARCHIVED`; ошибки счёта — 400 `{поле: причина}` как у счетов компании (ADR-0029); канал, лицо "
            "или дата не заданы — 422 `VALIDATION_ERROR`. Право `supply.manage` (партнёр) или `deal.manage` (клиент, `party=client`; "
            "компания должна быть в «Клиентах»), иначе 403 `FORBIDDEN`."
        ),
        request=DeskPartnerBankAccountIn,
        responses={201: DeskBankChange, 400: REFUSED, 403: FORBIDDEN, 404: NOT_FOUND, 409: REFUSED, 422: REFUSED},
        tags=["Parties"],
    )
    @action(detail=True, methods=["post"], url_path="bank-account-on-behalf", url_name="bank-account-on-behalf")
    def bank_account_on_behalf(self, request, pk=None):
        from portal.desk import on_behalf, service_bank_changes
        from portal.desk.service import AccessError
        from portal.exceptions import PortalConflict
        from portal.services import bank_details_change

        from accounts.services.bank_accounts import PORTAL_FIELDS, validate_account
        from accounts.services.permissions import staff_has_permission

        company, client_ids = self._company(request, pk)
        body = DeskPartnerBankAccountIn(data=request.data)
        body.is_valid(raise_exception=True)
        data = dict(body.validated_data)
        party = data.pop("party", "partner")
        # КЛИЕНТ-ЗАМЕЧАНИЯ: счёт клиента вносит держатель `deal.manage` и только компании из «Клиентов»; партнёра — `supply.manage`
        if party == "client" and not (
            company.pk in client_ids
            and (request.user.is_superuser or staff_has_permission(request.user, "deal.manage"))
        ):
            return Response({"detail": "FORBIDDEN"}, status=status.HTTP_403_FORBIDDEN)
        if party == "partner" and not (
            request.user.is_superuser or staff_has_permission(request.user, "supply.manage")
        ):
            return Response({"detail": "FORBIDDEN"}, status=status.HTTP_403_FORBIDDEN)
        try:
            source, person, occurred_on, comment = on_behalf.clean(
                data["source"], data["person"], data["occurred_on"], data.get("comment", "")
            )
        except AccessError as error:
            return Response({"detail": error.code}, status=error.status)
        account, errors = validate_account({k: data[k] for k in PORTAL_FIELDS if k in data})
        if errors:
            return Response({name: [reason] for name, reason in errors.items()}, status=status.HTTP_400_BAD_REQUEST)
        try:
            item = bank_details_change.submit_on_behalf(
                company,
                request.user,
                account,
                source=source,
                person=person,
                occurred_on=occurred_on,
                comment=comment,
                party=party,
            )
        except PortalConflict as error:
            return Response({"detail": error.detail}, status=status.HTTP_409_CONFLICT)
        return Response(service_bank_changes.row(item, full=False), status=status.HTTP_201_CREATED)

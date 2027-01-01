"""Portal API Views (Cabinet → ERP, M2-ERP-01).

Реализация всех эндпоинтов по packages/contracts/openapi/erp-portal.yaml и CONTRACTS §4.
Все ответы отфильтрованы по компании текущей сессии (`request.portal_company`).
Попытка доступа к объекту другой компании возвращает 404 {"detail": "NOT_FOUND"}.
Действия мутации требуют CanAct (can_act=True), иначе 403 {"detail": "FORBIDDEN"}.
"""

import datetime
import logging
import re

from django.conf import settings
from django.db import transaction
from django.http import Http404, HttpResponse
from django.utils import timezone, translation
from integration.services.requisites import REQUISITES_MANAGED_BY_CRM, changed_crm_owned_fields
from parties.models import (
    CompanyRelationship,
    Contact,
    PartnerApplication,
    PartnerApplicationSource,
    PartnerApplicationStatus,
    PartnerContractApproval,
    RelationshipRole,
    RelationshipStatus,
    active_contact_q,
)
from portal import projections
from portal.authentication import PortalAuthentication
from portal.client_ip import client_ip as _client_ip
from portal.exceptions import PortalBadRequest, PortalConflict, PortalValidationError, portal_exception_handler
from portal.models import (
    PortalDocumentVerification,
    PortalSecurityEvent,
    PortalSession,
    PortalUpload,
    record_portal_security_event,
)
from portal.permissions import ANY_MODULE, CanAct, HasPortalModule, IsPortalAuthenticated
from portal.projections import (
    annotate_request_sources,
    client_acts_q,
    client_contracts_q,
    client_invoices_q,
    client_quotes_listed_q,
)
from portal.serializers import (
    AcceptanceCodeSentSerializer,
    ActAcceptSerializer,
    ActSerializer,
    CatalogCategorySerializer,
    CatalogItemSerializer,
    CatalogPageSerializer,
    ClientRequestCreateSerializer,
    ClientRequestSerializer,
    CodeDeliverySerializer,
    CompanySerializer,
    CompanyUpdateSerializer,
    ContractSerializer,
    DeliveryLineSerializer,
    DocumentVerificationSerializer,
    InvoiceSerializer,
    LoginCodeSerializer,
    MagicLinkRequestSerializer,
    MagicLinkTokenSerializer,
    MeSerializer,
    PartnerApplicationClientCreateSerializer,
    PartnerApplicationPublicCreateSerializer,
    PartnerApplicationSerializer,
    PaymentProofCreateSerializer,
    PaymentProofSerializer,
    PortalDocumentSerializer,
    PortalSecurityEventSerializer,
    PortalSessionItemSerializer,
    PortalUploadResponseSerializer,
    QuoteAcceptSerializer,
    QuoteCommentCreateSerializer,
    QuoteCommentSerializer,
    QuoteListItemSerializer,
    QuoteSerializer,
    ReasonSerializer,
    TeamInviteSerializer,
    TeamMemberSerializer,
    TeamMemberUpdateSerializer,
    TelegramAuthSerializer,
)
from portal.services import bank_details_change, catalog_documents
from portal.services import documents as portal_documents
from portal.services import legal, new_device, notices
from portal.services.acceptance import (
    MESSENGER_DELIVERY,
    ContactChannelRequired,
    messenger_delivery,
    request_acceptance_code,
)
from portal.services.access import company_access
from portal.services.act_scan import annotate_scan_documents, attach_scan_document, load_scan
from portal.services.client_feedback import add_quote_comment, submit_payment_proof
from portal.services.invitation import invite_team_member
from portal.services.login_code import exchange_login_code
from portal.services.magic_link import exchange_magic_link, request_magic_link
from portal.services.messages import unread_count
from portal.services.requests import create_client_request
from portal.services.team import deactivate_member, update_member_rights
from portal.services.telegram_auth import authenticate_telegram_user
from portal.services.who_can import who_can_act
from portal.throttles import (
    PortalAcceptRateThrottle,
    PortalBrandRateThrottle,
    PortalLoginRateThrottle,
    PortalPartnerAppRateThrottle,
    PortalSessionRateThrottle,
    PortalVerifyRateThrottle,
)
from rest_framework import exceptions, status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView
from sales.models import DeliveryLine
from sales.models.acceptance import QuoteAcceptanceCode
from sales.services.client_record import portal_decision
from sales.services.delivery_lines import (
    STATE_REFUSALS,
    accept_delivery_line,
    dispute_delivery_line,
    shipments_by_item,
    sync_company_delivery_lines,
)

from catalog.item_ref import main_photos
from catalog.published import project, project_many, published_products
from core.i18n import supported_languages
from core.models import Country
from crm.constants import ActStatusCode, QuoteStatusCode
from crm.models import Act, Contract, Deal, Invoice, Quote
from crm.services.billing import reject_act, sign_act
from crm.services.contracts import sign_contract_by_client
from crm.services.public_page import verify_code_and_accept
from crm.services.quotes.access import _EXPIRED_STATUS_CODE
from crm.services.quotes.lifecycle_accept import perform_quote_rejection

logger = logging.getLogger(__name__)


def _portal_cookie_attrs() -> dict:
    """Атрибуты cookie сессии: `PORTAL_COOKIE_SAMESITE=None` (Telegram Mini App) требует `Secure` и в DEBUG."""
    samesite = getattr(settings, "PORTAL_COOKIE_SAMESITE", "Lax")
    return {"samesite": samesite, "secure": samesite == "None" or not settings.DEBUG}


def _set_portal_cookie(response: Response, token: str) -> Response:
    cookie_name = getattr(settings, "PORTAL_SESSION_COOKIE_NAME", "portal_session")
    max_age = getattr(settings, "PORTAL_SESSION_MAX_AGE_DAYS", 14) * 86400
    response.set_cookie(
        key=cookie_name,
        value=token,
        max_age=max_age,
        httponly=True,
        path="/api/portal",
        **_portal_cookie_attrs(),
    )
    return response


def _delete_portal_cookie(response: Response) -> Response:
    # Cookie с SameSite=None браузер принимает к удалению только с теми же `SameSite=None; Secure`.
    cookie_name = getattr(settings, "PORTAL_SESSION_COOKIE_NAME", "portal_session")
    # `delete_cookie` не принимает `secure`, поэтому — тот же set_cookie с нулевым сроком.
    response.set_cookie(
        key=cookie_name,
        value="",
        max_age=0,
        expires="Thu, 01 Jan 1970 00:00:00 GMT",
        httponly=True,
        path="/api/portal",
        **_portal_cookie_attrs(),
    )
    return response


def _parse_reason(data) -> str:
    """Причина из тела `Reason`: пустая — 422 `REASON_REQUIRED`, длиннее лимита контракта — 422 `VALIDATION_ERROR`."""
    serializer = ReasonSerializer(data=data)
    if not serializer.is_valid():
        too_long = any(error.code == "max_length" for error in serializer.errors.get("reason", []))
        raise PortalValidationError("VALIDATION_ERROR" if too_long else "REASON_REQUIRED")
    return serializer.validated_data["reason"].strip()


def _me_data(
    session,
    auth_method: str | None = None,
    access: tuple[list[str], list[str]] | None = None,
    legal_pending: bool | None = None,
) -> dict:
    """Тело `Me`: контакт, компания, права, роли и модули кабинета (общее для входа и `GET /me`)."""
    roles, modules = company_access(session.company_id) if access is None else access
    data = {
        "contact": TeamMemberSerializer(session.contact).data,
        "company": CompanySerializer(session.company).data,
        "can_act": session.contact.can_act,
        "is_admin": session.contact.is_admin,
        "auth_method": auth_method or session.auth_method,
        "notifications_unread": notices.unread_count(session.contact, session.company, modules),
        "roles": roles,
        "modules": modules,
        # Непрочитанные ответы менеджера в чате кабинета (CHAT-1): бейдж «Сообщения»; без модуля — 0.
        "unread": unread_count(session.company_id, session.contact_id) if "messages" in modules else 0,
        # ДВ-5: есть действующая оферта или политика без акцепта контакта — кабинет закрыт до принятия
        "legal_pending": legal.needs_acceptance(session.contact_id) if legal_pending is None else legal_pending,
    }
    if not session.guest:
        # WAY-2: коллеги, у которых есть право действовать (чтобы кнопка без права называла, к кому обратиться).
        # Гостю по ссылке на документ ключа нет совсем: «нет данных» — не то же, что «права нет ни у кого».
        data["who_can"] = who_can_act(session.company, exclude_contact_id=session.contact_id)
    return data


class BasePortalView(APIView):
    """Базовый класс для портальных эндпоинтов с аутентификацией."""

    authentication_classes = [PortalAuthentication]
    #: Модуль, которому открыт эндпоинт (ADR-0022): каждая вьюха называет свой (`required_module`), без него — закрыта;
    #: сессия без модуля — 403 `MODULE_REQUIRED`. Порядок важен: модуль проверяется раньше права действовать, чтобы
    #: сессия без модуля не узнавала про `FORBIDDEN`.
    permission_classes = [IsPortalAuthenticated, HasPortalModule, CanAct]
    # Лимит по сессии вместо общего анонимного 20/мин по IP (FIX-15, P-14).
    throttle_classes = [PortalSessionRateThrottle]

    def get_exception_handler(self):
        return portal_exception_handler

    def permission_denied(self, request, message=None, code=None):
        if not getattr(request, "portal_session", None):
            raise exceptions.NotAuthenticated("UNAUTHORIZED")
        super().permission_denied(request, message=message, code=code)


# ── 1. Auth & Session ────────────────────────────────────────────────────────


class TelegramAuthView(APIView):
    """POST /auth/telegram — Вход из Telegram Mini App."""

    authentication_classes = []
    permission_classes = []
    throttle_classes = [PortalLoginRateThrottle]

    def get_exception_handler(self):
        return portal_exception_handler

    def post(self, request):
        serializer = TelegramAuthSerializer(data=request.data)
        if not serializer.is_valid():
            raise PortalValidationError("INVALID_INIT_DATA")

        init_data = serializer.validated_data["init_data"]
        ip = _client_ip(request)
        ua = request.META.get("HTTP_USER_AGENT", "")

        session, token = authenticate_telegram_user(
            init_data,
            ip_address=ip,
            user_agent=ua,
        )

        record_portal_security_event(
            session.company,
            PortalSecurityEvent.EventType.LOGIN,
            actor_contact=session.contact,
            ip_address=ip,
            user_agent=ua,
            details="Вход через Telegram Mini App",
        )

        res = Response(MeSerializer(_me_data(session, "telegram")).data, status=status.HTTP_200_OK)
        return _set_portal_cookie(res, token)


class MagicLinkRequestView(APIView):
    """POST /auth/magic-link — Запрос ссылки для входа по email."""

    authentication_classes = []
    permission_classes = []
    throttle_classes = [PortalLoginRateThrottle]

    def get_exception_handler(self):
        return portal_exception_handler

    def post(self, request):
        serializer = MagicLinkRequestSerializer(data=request.data)
        if not serializer.is_valid():
            raise PortalValidationError("VALIDATION_ERROR")

        email = serializer.validated_data["email"]
        request_magic_link(email)
        # Один ответ для любого адреса (решение владельца 2026-11-08, FX-3).
        return Response({"status": "ok", "sent": True, "email": email}, status=status.HTTP_200_OK)


def _exchange_magic_token(request, token: str) -> Response:
    """Обмен токена ссылки входа на сессию (`POST /auth/magic`)."""
    session, session_token = exchange_magic_link(
        token,
        ip_address=_client_ip(request),
        user_agent=request.META.get("HTTP_USER_AGENT", ""),
    )
    return _session_response(request, session, session_token)


def _session_response(request, session, session_token: str, *, track_device: bool = True) -> Response:
    """Ответ входа по письму (ссылка или код): `Me`, cookie сессии и метка устройства (ДВ-6: вход с нового устройства —
    событие и уведомление администраторам компании)."""
    record_portal_security_event(
        session.company,
        PortalSecurityEvent.EventType.LOGIN,
        actor_contact=session.contact,
        ip_address=session.ip_address,
        user_agent=session.user_agent,
        details="Вход по электронной почте",
    )
    mark, fresh = new_device.device_mark(request)
    if track_device:
        new_device.check(session, mark)
    res = Response(MeSerializer(_me_data(session, "magic_link")).data, status=status.HTTP_200_OK)
    if fresh:
        res.set_cookie(
            key=new_device.cookie_name(),
            value=mark,
            max_age=new_device.DEVICE_COOKIE_MAX_AGE,
            httponly=True,
            path="/api/portal",
            **_portal_cookie_attrs(),
        )
    return _set_portal_cookie(res, session_token)


class MagicLinkTokenExchangeView(APIView):
    """POST /auth/magic {token} — обмен токена из фрагмента ссылки входа (`/auth/magic#token=…`) на сессию.

    Токен приходит в теле: ни путь, ни query не несут секрета, значит журналы серверов и прокси его не видят.
    Архивная компания — 403 `FORBIDDEN`, просроченный, использованный или неизвестный токен — 410.
    """

    authentication_classes = []
    permission_classes = []
    throttle_classes = [PortalLoginRateThrottle]

    def get_exception_handler(self):
        return portal_exception_handler

    def post(self, request):
        serializer = MagicLinkTokenSerializer(data=request.data)
        if not serializer.is_valid():
            raise PortalValidationError("VALIDATION_ERROR")
        return _exchange_magic_token(request, serializer.validated_data["token"])


class LoginCodeExchangeView(APIView):
    """POST /auth/code {email, code} — вход по 6-значному коду из письма входа или приглашения (B-MAIL-1).

    Неверный, устаревший код и неизвестный адрес — 422 `LOGIN_CODE_INVALID`; 5 неверных подряд — 429 `LOGIN_CODE_LOCKED`.
    """

    authentication_classes = []
    permission_classes = []
    throttle_classes = [PortalLoginRateThrottle]

    def get_exception_handler(self):
        return portal_exception_handler

    def post(self, request):
        serializer = LoginCodeSerializer(data=request.data)
        if not serializer.is_valid():
            raise PortalValidationError("VALIDATION_ERROR")
        session, session_token = exchange_login_code(
            serializer.validated_data["email"],
            serializer.validated_data["code"],
            ip_address=_client_ip(request),
            user_agent=request.META.get("HTTP_USER_AGENT", ""),
        )
        return _session_response(request, session, session_token)


class LogoutView(APIView):
    """POST /auth/logout — Завершение сессии портала."""

    authentication_classes = [PortalAuthentication]
    permission_classes = []
    throttle_classes = [PortalSessionRateThrottle]
    guest_session_allowed = True  # гость документа тоже может выйти

    def get_exception_handler(self):
        return portal_exception_handler

    def post(self, request):
        session = getattr(request, "portal_session", None)
        if session:
            record_portal_security_event(
                session.company,
                PortalSecurityEvent.EventType.LOGOUT,
                actor_contact=session.contact,
                ip_address=session.ip_address,
                user_agent=session.user_agent,
                details="Выход из системы",
            )
            session.delete()
        res = Response(status=status.HTTP_204_NO_CONTENT)
        return _delete_portal_cookie(res)


class PortalSessionsView(APIView):
    """GET /auth/sessions — Список активных сессий текущего контакта (J2)."""

    authentication_classes = [PortalAuthentication]
    permission_classes = [IsPortalAuthenticated]
    throttle_classes = [PortalSessionRateThrottle]

    def get_exception_handler(self):
        return portal_exception_handler

    def get(self, request):
        sessions = PortalSession.objects.filter(
            contact=request.portal_contact,
            expires_at__gt=timezone.now(),
        ).order_by("-last_used_at", "-created_at")
        serializer = PortalSessionItemSerializer(
            sessions,
            many=True,
            context={"current_session": request.portal_session},
        )
        return Response(serializer.data, status=status.HTTP_200_OK)


class PortalSessionsRevokeOthersView(APIView):
    """POST /auth/sessions/revoke-others — Завершить все остальные сессии текущего контакта (J2)."""

    authentication_classes = [PortalAuthentication]
    permission_classes = [IsPortalAuthenticated]
    throttle_classes = [PortalSessionRateThrottle]

    def get_exception_handler(self):
        return portal_exception_handler

    def post(self, request):
        revoked_count, _ = (
            PortalSession.objects.filter(
                contact=request.portal_contact,
                expires_at__gt=timezone.now(),
            )
            .exclude(pk=request.portal_session.pk)
            .delete()
        )
        record_portal_security_event(
            request.portal_company,
            PortalSecurityEvent.EventType.REVOKE_SESSIONS,
            actor_contact=request.portal_contact,
            ip_address=_client_ip(request),
            user_agent=request.META.get("HTTP_USER_AGENT", ""),
            details=f"Отозвано сессий: {revoked_count}",
        )
        return Response({"revoked_count": revoked_count}, status=status.HTTP_200_OK)


class DocumentVerificationView(APIView):
    """GET /verify/{code} — Публичная проверка официального документа по коду (ADR-0024 §6, SIGN-VERIFY-1)."""

    authentication_classes = []
    permission_classes = []
    throttle_classes = [PortalVerifyRateThrottle]

    def get_exception_handler(self):
        return portal_exception_handler

    def get(self, request, code: str):
        cleaned_code = code.strip()
        verification = PortalDocumentVerification.objects.filter(code=cleaned_code).first()
        if not verification:
            raise exceptions.NotFound(detail="NOT_FOUND")
        return Response(DocumentVerificationSerializer(verification).data, status=status.HTTP_200_OK)


class PublicPartnerApplicationView(APIView):
    """POST /auth/partner-application — Публичная подача заявки «Стать партнёром» (ADR-0022, DECISIONS 2026-11-05)."""

    authentication_classes = []
    permission_classes = []
    throttle_classes = [PortalPartnerAppRateThrottle]

    def get_exception_handler(self):
        return portal_exception_handler

    def post(self, request):
        serializer = PartnerApplicationPublicCreateSerializer(data=request.data)
        if not serializer.is_valid():
            if "consent" in serializer.errors:
                raise PortalBadRequest("CONSENT_REQUIRED")
            if "website" in serializer.errors:
                raise PortalBadRequest("HONEYPOT_DETECTED")
            raise PortalValidationError("VALIDATION_ERROR")
        data = serializer.validated_data
        country_code = data["country"]
        country = Country.objects.filter(code=country_code).first() if country_code else None
        inn = (data.get("inn") or "").strip()
        reg_num = (data.get("registration_number") or "").strip()
        if country_code != "UZ" and not reg_num and inn:
            reg_num = inn
            inn = ""

        app = PartnerApplication.objects.create(
            source=PartnerApplicationSource.PUBLIC,
            country=country,
            company_name=data["company_name"].strip(),
            inn=inn,
            registration_number=reg_num,
            kind=data.get("kind") or "supplier",
            categories_description=data["categories_description"].strip(),
            contact_name=data["contact_name"].strip(),
            email=data["email"].strip().lower(),
            phone=(data.get("phone") or "").strip(),
            language=data.get("language") or "ru",
            consent=True,
            status=PartnerApplicationStatus.SUBMITTED,
        )
        return Response({"id": app.id, "status": app.status}, status=status.HTTP_201_CREATED)


class CountriesView(APIView):
    """GET /countries — Справочник стран с метаданными телефонных кодов и налоговых номеров (COUNTRY-MASK-1)."""

    authentication_classes = []
    permission_classes = []

    def get_exception_handler(self):
        return portal_exception_handler

    def get(self, request):
        from portal.services.countries import list_portal_countries

        return Response(list_portal_countries(), status=status.HTTP_200_OK)


# Сколько браузер и прокси держат название и логотип оператора без повторного запроса.
OPERATOR_MAX_AGE = 300


class OperatorView(APIView):
    """GET /operator — название оператора платформы для кабинета до входа (задача «Н3a2»): название бланка своей компании
    (карточка компании в ERP), хранится в `SystemSetting.platform_name`. Ещё — адрес логотипа своей компании
    (ДВ-3): `/operator/logo` с версией; файл закрыт в хранилище."""

    authentication_classes = []
    permission_classes = []
    throttle_classes = [PortalBrandRateThrottle]

    def get_exception_handler(self):
        return portal_exception_handler

    def get(self, request):
        from core.models.settings import SystemSetting

        setting = SystemSetting.load()
        # Пока название бланка не задано, `platform_name` — значение окружения: не показываем его клиенту.
        name = setting.platform_name.strip() if setting.company_profile_changed_at else ""
        bot = setting.telegram_bot_username.strip()
        return Response(
            {"name": name or None, "bot_username": bot or None, "logo_url": _operator_logo_url()},
            status=status.HTTP_200_OK,
            # Марку показывает каждая страница кабинета: браузер спрашивает её раз в несколько минут.
            headers={"Cache-Control": f"public, max-age={OPERATOR_MAX_AGE}"},
        )


def _operator_logo_url():
    """Логотип своей компании — относительный адрес публичного media (allowlist `core/urls.py`) или None."""
    from parties.pictures import version

    from core.tenant import own_company

    company = own_company()
    ver = version(getattr(company, "logo", None))
    return f"/api/portal/v1/operator/logo?v={ver}" if ver else None


class OperatorLogoView(APIView):
    """GET /operator/logo — логотип своей компании до входа (ДВ-3): намеренно публичный, как название оператора.
    Файл закрыт в хранилище, отдаёт его только ERP; чужих компаний здесь нет."""

    authentication_classes = []
    permission_classes = []
    throttle_classes = [PortalBrandRateThrottle]

    def get_exception_handler(self):
        return portal_exception_handler

    def get(self, request):
        from parties import pictures

        from core.tenant import own_company

        logo = getattr(own_company(), "logo", None)
        if not logo:
            raise Http404
        try:
            data = pictures.render(logo, request.query_params.get("size", "row"))
        except (OSError, ValueError):
            raise Http404 from None
        # Адрес с версией текущего файла не меняет содержимого (его отдаёт `GET /operator`).
        current = request.query_params.get("v") == pictures.version(logo)
        caching = "public, max-age=31536000, immutable" if current else f"public, max-age={OPERATOR_MAX_AGE}"
        return HttpResponse(data, content_type="image/webp", headers={"Cache-Control": caching})


# ── 2. Me ───────────────────────────────────────────────────────────────────


class MeView(BasePortalView):
    """GET /me — Текущий профиль сессии (контакт, компания, права, роли и модули кабинета)."""

    required_module = ANY_MODULE  # профиль нужен любой сессии: по ролям и модулям Cabinet строит меню
    legal_exempt = True  # ДВ-5: профиль отвечает и без акцепта — по `legal_pending` Cabinet показывает экран принятия

    def get(self, request):
        return Response(
            MeSerializer(
                _me_data(
                    request.portal_session,
                    access=(request.portal_roles, request.portal_modules),
                    legal_pending=request.portal_legal_pending,
                )
            ).data
        )


# ── 3. Requests ─────────────────────────────────────────────────────────────


def _requests_queryset(company):
    """Запросы компании (сделки) с тем, что нужно сериализатору, без N+1."""
    return (
        Deal.objects.filter(company=company)
        .select_related("stage", "portal_summary", "manager", "assigned_to")
        .prefetch_related("quotes__status", "invoices__status", "acts__status", "portal_lines", "portal_uploads")
    )


class RequestListView(BasePortalView):
    """GET/POST /requests — Запросы клиента (J6: фильтры q и status)."""

    required_module = "catalog_requests"

    def get(self, request):
        q = (request.query_params.get("q") or "").strip().lower()
        status_filter = request.query_params.get("status")
        if status_filter is not None and status_filter not in ("new", "quoted", "in_progress", "closed"):
            raise PortalValidationError("VALIDATION_ERROR")

        deals = list(_requests_queryset(request.portal_company).order_by("-created_at"))
        annotate_request_sources(deals)

        if status_filter:
            deals = [d for d in deals if projections.request_status(d) == status_filter]

        if q:
            deals = [
                d
                for d in deals
                if q in projections.request_number(d).lower()
                or q in (d.portal_summary.text if getattr(d, "portal_summary", None) else (d.title or "")).lower()
                or (d.pk and str(d.pk) == q)
                or any(q in line.text.lower() for line in d.portal_lines.all())
            ]

        return Response(ClientRequestSerializer(deals, many=True).data)

    def post(self, request):
        serializer = ClientRequestCreateSerializer(data=request.data)
        if not serializer.is_valid():
            raise PortalValidationError("VALIDATION_ERROR")
        data = serializer.validated_data
        deal = create_client_request(
            request.portal_company,
            request.portal_contact,
            summary=data["summary"],
            lines=data["lines"],
            attachments=data["attachments"],
        )
        created = _requests_queryset(request.portal_company).get(pk=deal.pk)
        return Response(ClientRequestSerializer(created).data, status=status.HTTP_201_CREATED)


class RequestReorderView(BasePortalView):
    """POST /requests/{id}/reorder — Повтор запроса клиента (J6.2)."""

    required_module = "catalog_requests"

    def post(self, request, pk):
        deal = _requests_queryset(request.portal_company).filter(pk=pk).first()
        if not deal:
            raise Http404

        lines_data = [
            {
                "text": line.text,
                "quantity": str(line.quantity) if line.quantity is not None else None,
                "unit": line.unit or "",
            }
            for line in deal.portal_lines.all()
        ]
        old_summary = deal.portal_summary.text if getattr(deal, "portal_summary", None) else (deal.title or "")
        reorder_summary = f"Повтор запроса {projections.request_number(deal)}: {old_summary}".strip(": ")

        new_deal = create_client_request(
            request.portal_company,
            request.portal_contact,
            summary=reorder_summary[:5000],
            lines=lines_data,
            attachments=[],
        )
        created = _requests_queryset(request.portal_company).get(pk=new_deal.pk)
        return Response(ClientRequestSerializer(created).data, status=status.HTTP_201_CREATED)


class RequestDetailView(BasePortalView):
    """GET /requests/{id} — Детали запроса клиента (Q-16)."""

    required_module = "catalog_requests"

    def get(self, request, pk):
        deal = _requests_queryset(request.portal_company).filter(pk=pk).first()
        if not deal:
            raise Http404
        return Response(ClientRequestSerializer(deal).data)


# ── 4. Quotes ───────────────────────────────────────────────────────────────


def _client_quotes(company):
    """КП компании, которые видит клиент: отправленные и решённые (`CLIENT_QUOTE_STATUSES`) и отозванные нами (только чтение,
    `client_quotes_listed_q`) — с публичной ссылкой.

    Всё, что до отправки (черновик, проверка ВЭД, согласование, «готово к отправке»), — 404 (FIX-22, P-3): у такого КП
    нет `public_url`, а контракт требует его для каждого КП. Ссылка рождается вместе со статусом `SENT`
    (`QuoteLifecycleService.send_to_client`); запись без неё — аномалия данных, клиенту её не показываем.
    """
    return Quote.objects.filter(client_quotes_listed_q(), deal__company=company).select_related(
        "status", "quote_currency", "deal", "deal__stage"
    )


def _quote_or_404(request, pk):
    quote = _client_quotes(request.portal_company).filter(pk=pk).first()
    if not quote:
        raise Http404
    return quote


def _assert_quote_awaits_decision(quote) -> None:
    """Решать можно только КП в ожидании ответа: уже принятое или отклонённое — 409 `QUOTE_FINALIZED`, срок вышел — 409 `QUOTE_EXPIRED`."""
    if quote.status.code == _EXPIRED_STATUS_CODE:
        raise PortalConflict("QUOTE_EXPIRED")  # статус поставила ночная задача `crm.expire_stale_quotes`
    if quote.status.code != QuoteStatusCode.SENT:
        raise PortalConflict("QUOTE_FINALIZED")
    if quote.valid_until and quote.valid_until < timezone.localdate():
        raise PortalConflict("QUOTE_EXPIRED")


def _quote_response(request, pk) -> Response:
    return Response(QuoteSerializer(_quote_or_404(request, pk)).data)


class QuoteListView(BasePortalView):
    """GET /quotes — Список КП для клиента."""

    required_module = "quotes"

    def get(self, request):
        quotes = _client_quotes(request.portal_company).order_by("-created_at")
        return Response(QuoteListItemSerializer(projections.prefetch_replacements(quotes), many=True).data)


class QuoteDetailView(BasePortalView):
    """GET /quotes/{id} — Детали КП с позициями."""

    required_module = "quotes"

    def get(self, request, pk):
        quote = _quote_or_404(request, pk)

        # Отмечаем первый просмотр
        if quote.first_viewed_at is None:
            quote.first_viewed_at = timezone.now()
            quote.save(update_fields=["first_viewed_at"])

        return Response(QuoteSerializer(quote).data)


class QuoteRequestCodeView(BasePortalView):
    """POST /quotes/{id}/request-code — Код акцепта контакту сессии (Telegram или e-mail)."""

    required_module = "quotes"

    # Общий потолок `portal_accept` на запрос кода и на акцепт (контракт): перебор и рассылка бьют в одно ведро.
    throttle_classes = [PortalSessionRateThrottle, PortalAcceptRateThrottle]

    def post(self, request, pk):
        quote = _quote_or_404(request, pk)
        _assert_quote_awaits_decision(quote)
        try:
            sent = request_acceptance_code(quote, request.portal_contact, request_ip=_client_ip(request))
        except ContactChannelRequired:
            raise PortalValidationError("CONTACT_CHANNEL_REQUIRED")
        return Response(AcceptanceCodeSentSerializer(sent).data, status=status.HTTP_202_ACCEPTED)


class QuoteCodeDeliveryView(BasePortalView):
    """GET /quotes/{id}/code-delivery/{delivery} — итог письма с кодом акцепта (0.10, FR-12).

    Только письмо с кодом этой сессии: шаблон кода акцепта и адрес контакта сессии; чужое — 404.
    """

    required_module = "quotes"
    throttle_classes = [PortalSessionRateThrottle]

    def get(self, request, pk, delivery):
        from core.models import EmailLog

        quote = _quote_or_404(request, pk)
        if str(delivery) == MESSENGER_DELIVERY:
            try:
                found = messenger_delivery(quote, request.portal_contact)
            except QuoteAcceptanceCode.DoesNotExist:
                raise Http404 from None
            return Response(CodeDeliverySerializer(found).data)
        email = (request.portal_contact.email or "").strip().lower()
        log = EmailLog.objects.filter(pk=delivery, template="quote_acceptance_code").first()
        if log is None or not email or email not in [str(a).lower() for a in (log.to_emails or [])]:
            raise Http404
        state = {EmailLog.STATUS_SENT: "sent", EmailLog.STATUS_FAILED: "failed"}.get(log.status, "queued")
        reason = (log.error or "").split(":", 1)[0].strip() if state == "failed" else ""
        return Response(CodeDeliverySerializer({"state": state, "reason": reason or None}).data)


class QuoteAcceptView(BasePortalView):
    """POST /quotes/{id}/accept — Акцепт КП по коду из `request-code`."""

    required_module = "quotes"

    # Жёсткий потолок попыток кода поверх общего лимита сессии (FIX-15).
    throttle_classes = [PortalSessionRateThrottle, PortalAcceptRateThrottle]

    def post(self, request, pk):
        serializer = QuoteAcceptSerializer(data=request.data)
        if not serializer.is_valid():
            raise PortalValidationError("VALIDATION_ERROR")
        code = serializer.validated_data["code"].strip()

        quote = _quote_or_404(request, pk)
        _assert_quote_awaits_decision(quote)

        # Код акцепта — одноразовый, с TTL и лимитом попыток; погашение и акцепт — одна транзакция
        # (crm.services.public_page, общий путь с публичной страницей КП). Мастер-кода нет (FIX-02).
        accepted, error = verify_code_and_accept(
            quote, code, request_ip=_client_ip(request), contact=request.portal_contact
        )
        if error == "QUOTE_EXPIRED":
            raise PortalConflict("QUOTE_EXPIRED")
        if error == "QUOTE_ALREADY_DECIDED":
            raise PortalConflict("QUOTE_FINALIZED")  # успели решить из другой вкладки
        if error:
            raise PortalConflict("QUOTE_CODE_INVALID")
        return _quote_response(request, pk)


class QuoteRejectView(BasePortalView):
    """POST /quotes/{id}/reject — Отклонение КП с причиной."""

    required_module = "quotes"

    def post(self, request, pk):
        reason = _parse_reason(request.data)
        quote = _quote_or_404(request, pk)
        _assert_quote_awaits_decision(quote)

        try:
            perform_quote_rejection(
                quote.id,
                rejected_by_user=None,
                reason=reason,
                contact_email=request.portal_contact.email,
                request_ip=_client_ip(request),
                portal_contact=request.portal_contact,
            )
        except ValueError:
            # Жизненный цикл отказал: решили из другой вкладки между проверкой и вызовом либо сделку не удалось вернуть.
            quote.refresh_from_db()
            code = quote.status.code
            raise PortalConflict(
                "QUOTE_EXPIRED"
                if code == _EXPIRED_STATUS_CODE
                else "QUOTE_FINALIZED" if code != QuoteStatusCode.SENT else "CONFLICT"
            )
        return _quote_response(request, pk)


class QuoteCommentView(BasePortalView):
    """POST /quotes/{id}/comments — Комментарий клиента к КП, пока оно ждёт решения (B-CABFIX-1)."""

    required_module = "quotes"

    def post(self, request, pk):
        serializer = QuoteCommentCreateSerializer(data=request.data)
        if not serializer.is_valid():
            raise PortalValidationError("VALIDATION_ERROR")
        text = serializer.validated_data["text"].strip()
        if not text:
            raise PortalValidationError("TEXT_REQUIRED")
        quote = _quote_or_404(request, pk)
        _assert_quote_awaits_decision(quote)
        comment = add_quote_comment(quote, request.portal_contact, text)
        return Response(QuoteCommentSerializer(comment).data, status=status.HTTP_201_CREATED)


# ── 5. Contracts ────────────────────────────────────────────────────────────


def _client_contracts(company):
    """Договоры компании, которые видит клиент: на подписи и подписанные. Черновик и отменённый — 404 (FIX-22)."""
    return Contract.objects.filter(client_contracts_q(), deal__company=company).select_related(
        "status", "deal__assigned_to", "deal__manager"
    )


class ContractListView(BasePortalView):
    """GET /contracts — Договоры клиента."""

    required_module = "contracts"

    def get(self, request):
        contracts = _client_contracts(request.portal_company).order_by("-created_at")
        return Response(
            ContractSerializer(contracts, many=True, context={"can_act": request.portal_contact.can_act}).data
        )


class ContractSignView(BasePortalView):
    """POST /contracts/{id}/sign — Подписание договора клиентом (`sign_contract_by_client`)."""

    required_module = "contracts"

    def post(self, request, pk):
        contract = _client_contracts(request.portal_company).filter(pk=pk).first()
        if not contract:
            raise Http404

        if contract.remarks.filter(resolution="").exists():
            raise PortalConflict("REMARK_OPEN")  # ДП-1: сначала ответ компании на замечания
        # Подпись и переход статуса — только сервис ERP: двусторонняя подпись, аудит, закрытие сделки (P-5).
        _, error = sign_contract_by_client(contract.pk, portal_contact=request.portal_contact)
        if error == "CONTRACT_CLIENT_SIGN_NOT_ALLOWED":
            raise PortalConflict("CONTRACT_FINALIZED")
        if error:
            raise exceptions.PermissionDenied("FORBIDDEN")
        return Response(ContractSerializer(_client_contracts(request.portal_company).get(pk=pk)).data)


class ContractRemarksView(BasePortalView):
    """POST /contracts/{id}/remarks — «Есть замечания»: комментарий и, при желании, своя редакция DOCX/XLSX (ДП-1)."""

    required_module = "contracts"

    def post(self, request, pk):
        from crm.services import contract_remarks

        contract = _client_contracts(request.portal_company).filter(pk=pk).first()
        if not contract:
            raise Http404
        data = request.data if isinstance(request.data, dict) else {}
        comment, upload_id = data.get("comment"), data.get("upload_id")
        if not isinstance(comment, str) or (upload_id is not None and not isinstance(upload_id, str)):
            raise PortalValidationError("VALIDATION_ERROR")
        _, error = contract_remarks.submit_remark(
            contract.pk, contact=request.portal_contact, comment=comment, upload_id=upload_id
        )
        if error in ("CONTRACT_REMARK_NOT_ALLOWED", "REMARK_OPEN"):
            raise PortalConflict(error)
        if error in ("COMMENT_REQUIRED", "UPLOAD_NOT_FOUND", "FILE_INVALID"):
            raise PortalValidationError(error if error != "FILE_INVALID" else "VALIDATION_ERROR")
        if error:
            raise exceptions.PermissionDenied("FORBIDDEN")
        return Response(
            ContractSerializer(
                _client_contracts(request.portal_company).get(pk=pk),
                context={"can_act": request.portal_contact.can_act},
            ).data,
            status=status.HTTP_201_CREATED,
        )


class ContractDocxView(BasePortalView):
    """GET /contracts/{id}/docx — наша редакция в DOCX для правок, пока договор у клиента на согласовании (ДП-1)."""

    required_module = "contracts"

    def get(self, request, pk):
        from crm.constants import ContractStatusCode
        from crm.services import contract_compare

        contract = _client_contracts(request.portal_company).filter(pk=pk).first()
        if not contract or contract.status_code != ContractStatusCode.PENDING_CLIENT:
            raise Http404
        response = HttpResponse(
            contract_compare.contract_docx(contract),
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        response["Content-Disposition"] = f'attachment; filename="{contract.number}.docx"'
        return response


class ContractRestoreRenewalView(BasePortalView):
    """POST /contracts/{id}/restore-renewal — клиент снимает свой отказ от продления до последнего дня отказа (ДС-1)."""

    required_module = "contracts"

    def post(self, request, pk):
        from crm.services import contract_term

        contract = _client_contracts(request.portal_company).filter(pk=pk).first()
        if not contract:
            raise Http404
        _, error = contract_term.restore_renewal(contract.pk, "client", contact=request.portal_contact)
        if error == "TERM_NOTICE_PASSED":
            raise PortalConflict(error)
        if error:  # отказа нет или его сделала другая сторона
            raise PortalConflict("TERM_NOT_DECLINED")
        return Response(
            ContractSerializer(
                _client_contracts(request.portal_company).get(pk=pk),
                context={"can_act": request.portal_contact.can_act},
            ).data
        )


class ContractDeclineRenewalView(BasePortalView):
    """POST /contracts/{id}/decline-renewal — отказ клиента от продления (ДС-1, `contract_term.decline_renewal`)."""

    required_module = "contracts"

    def post(self, request, pk):
        from crm.services import contract_term

        contract = _client_contracts(request.portal_company).filter(pk=pk).first()
        if not contract:
            raise Http404
        _, error = contract_term.decline_renewal(contract.pk, "client", contact=request.portal_contact, actor=None)
        if error in ("TERM_NOTICE_PASSED", "TERM_ALREADY_DECLINED"):
            raise PortalConflict(error)
        if error:  # договор не подписан или продлевается не сам: отказывать не от чего
            raise PortalConflict("TERM_NOT_AVAILABLE")
        return Response(
            ContractSerializer(
                _client_contracts(request.portal_company).get(pk=pk),
                context={"can_act": request.portal_contact.can_act},
            ).data
        )


# ── 6. Invoices ─────────────────────────────────────────────────────────────


def _client_invoices(company):
    return Invoice.objects.filter(client_invoices_q(), deal__company=company).select_related(
        "status", "deal", "currency", "contract__quote"
    )


class InvoiceListView(BasePortalView):
    """GET /invoices — Счета клиента (выставленные и со сроком оплаты: контракт требует `due_date`)."""

    required_module = "invoices"

    def get(self, request):
        invoices = _client_invoices(request.portal_company).prefetch_related("confirmations").order_by("-created_at")
        return Response(InvoiceSerializer(invoices, many=True).data)


class InvoiceProofView(BasePortalView):
    """POST /invoices/{id}/proofs — «Я оплатил»: платёжное поручение из `/uploads` к счёту (B-CABFIX-1).

    Платёжка ложится в ту же `PaymentConfirmation`, что у менеджера (источник — кабинет), и ждёт подтверждения оплаты
    в «Счетах и оплатах». Чужой или невидимый клиенту счёт — 404, оплаченный или отменённый — 409 `INVOICE_NOT_OPEN`.
    """

    required_module = "invoices"

    def post(self, request, pk):
        serializer = PaymentProofCreateSerializer(data=request.data)
        if not serializer.is_valid():
            raise PortalValidationError("VALIDATION_ERROR")
        data = serializer.validated_data
        invoice = _client_invoices(request.portal_company).filter(pk=pk).first()
        if invoice is None:
            raise Http404
        proof = submit_payment_proof(
            invoice,
            request.portal_contact,
            upload_id=data["upload_id"],
            paid_on=data.get("paid_on"),
            amount=data.get("amount"),
            comment=data.get("comment") or "",
        )
        currency = invoice.currency.code if invoice.currency_id else None
        return Response(
            PaymentProofSerializer(proof, context={"currency": currency}).data, status=status.HTTP_201_CREATED
        )


# ── 7. Acts ─────────────────────────────────────────────────────────────────


def _client_acts(company):
    """Акты компании, которые видит клиент (`client_acts_q`): черновик без причины и аннулированный — 404 (FIX-22)."""
    return Act.objects.filter(deal__company=company).filter(client_acts_q()).select_related("status", "deal", "invoice")


def _act_response(request, pk) -> Response:
    act = _client_acts(request.portal_company).get(pk=pk)
    return Response(ActSerializer(act).data)


class ActListView(BasePortalView):
    """GET /acts — Акты выполненных работ."""

    required_module = "acts"

    def get(self, request):
        acts = list(_client_acts(request.portal_company).order_by("-created_at"))
        annotate_scan_documents(acts)
        return Response(ActSerializer(acts, many=True).data)


def _act_or_404(request, pk):
    act = _client_acts(request.portal_company).filter(pk=pk).first()
    if not act:
        raise Http404
    return act


def _raise_act_error(error: str) -> None:
    if error == "ACT_SIGN_NOT_ALLOWED":
        raise PortalConflict("ACT_FINALIZED")
    raise exceptions.PermissionDenied("FORBIDDEN")


class ActAcceptView(BasePortalView):
    """POST /acts/{id}/accept — Приёмка акта заказчиком (`sign_act`), со сканом из `/uploads` или без."""

    required_module = "acts"

    def post(self, request, pk):
        serializer = ActAcceptSerializer(data=request.data or {})
        if not serializer.is_valid():
            raise PortalValidationError("VALIDATION_ERROR")
        upload_id = serializer.validated_data.get("upload_id")

        act = _act_or_404(request, pk)
        if act.status.code != ActStatusCode.ISSUED:
            raise PortalConflict("ACT_FINALIZED")  # принят, возвращён или ждёт перевыпуска

        upload, scan = load_scan(request.portal_company, upload_id, act.deal) if upload_id else (None, None)
        with transaction.atomic():
            signed, error = sign_act(act.pk, None, scan, portal_contact=request.portal_contact)
            if error:
                _raise_act_error(error)
            if upload is not None:
                attach_scan_document(signed, upload)
        return _act_response(request, pk)


class ActReturnView(BasePortalView):
    """POST /acts/{id}/return — Возврат акта с замечанием (`reject_act`): ERP хранит возвращённый акт черновиком с причиной."""

    required_module = "acts"

    def post(self, request, pk):
        reason = _parse_reason(request.data)
        act = _act_or_404(request, pk)
        if act.status.code != ActStatusCode.ISSUED:
            raise PortalConflict("ACT_FINALIZED")

        _, error = reject_act(act.pk, None, reason, portal_contact=request.portal_contact)
        if error:
            _raise_act_error(error)
        return _act_response(request, pk)


# ── 8. Deliveries ───────────────────────────────────────────────────────────


def _client_delivery_lines(company):
    return DeliveryLine.objects.filter(deal__company=company).select_related("deal", "quote_item__product__domain_type")


class DeliveryListView(BasePortalView):
    """GET /deliveries — Строки поставки по сделкам клиента (проекция клиента: без поставщика и цен)."""

    required_module = "deliveries"

    def get(self, request):
        sync_company_delivery_lines(request.portal_company)
        lines = list(_client_delivery_lines(request.portal_company).order_by("-deal_id", "line_no"))
        photos = main_photos(line.quote_item.product_id for line in lines if line.quote_item_id)
        context = {"item_photos": photos, "shipments": shipments_by_item([line.quote_item_id for line in lines])}
        return Response(DeliveryLineSerializer(lines, many=True, context=context).data)


def _delivery_line_or_404(request, pk):
    # Ход склада мог измениться после последнего чтения списка — строка должна быть актуальной до решения клиента.
    sync_company_delivery_lines(request.portal_company)
    line = _client_delivery_lines(request.portal_company).filter(pk=pk).first()
    if not line:
        raise Http404
    return line


def _delivery_response(request, pk) -> Response:
    line = _client_delivery_lines(request.portal_company).get(pk=pk)
    context = {"shipments": shipments_by_item([line.quote_item_id])}
    return Response(DeliveryLineSerializer(line, context=context).data)


def _raise_delivery_error(error: str, line, contact) -> None:
    if error in STATE_REFUSALS:  # клиенту Кабинета — один код, причина и кто решил — в `delivery_decision`
        line.refresh_from_db()
        refusal = PortalConflict("DELIVERY_LINE_NOT_ACCEPTABLE")
        refusal.delivery_decision = portal_decision(line, contact)
        raise refusal
    if error == "REASON_REQUIRED":
        raise PortalValidationError("REASON_REQUIRED")
    raise exceptions.PermissionDenied("FORBIDDEN")


class DeliveryAcceptView(BasePortalView):
    """POST /deliveries/{id}/accept — Клиент принимает строку: `delivered` → `accepted`."""

    required_module = "deliveries"

    def post(self, request, pk):
        line = _delivery_line_or_404(request, pk)
        _, error = accept_delivery_line(line.pk, request.portal_contact)
        if error:
            _raise_delivery_error(error, line, request.portal_contact)
        return _delivery_response(request, pk)


class DeliveryDisputeView(BasePortalView):
    """POST /deliveries/{id}/dispute — Замечание по строке: `delivered` → `disputed`, менеджеру сделки — задача."""

    required_module = "deliveries"

    def post(self, request, pk):
        reason = _parse_reason(request.data)
        line = _delivery_line_or_404(request, pk)
        _, error = dispute_delivery_line(line.pk, request.portal_contact, reason)
        if error:
            _raise_delivery_error(error, line, request.portal_contact)
        return _delivery_response(request, pk)


# ── 9. Documents & Files ────────────────────────────────────────────────────


def _contact_language(request) -> str:
    """Язык подписей документов — язык контакта, а не заголовок запроса: Cabinet говорит на языке клиента."""
    language = (getattr(request.portal_contact, "language", "") or "").lower()
    return language if language in supported_languages() else settings.LANGUAGE_CODE


class DocumentListView(BasePortalView):
    """GET /documents — Выпущенные документы компании клиента (FIX-23, J6); `kind`, `deal_id`, `q`, `date_from`, `date_to` — фильтры."""

    required_module = "documents"

    def get(self, request):
        kind = request.query_params.get("kind")
        if kind is not None and kind not in portal_documents.DOCUMENT_KINDS:
            raise PortalValidationError("VALIDATION_ERROR")
        deal_id = request.query_params.get("deal_id")
        if deal_id is not None:
            try:
                deal_id = int(deal_id)
            except ValueError:
                raise PortalValidationError("VALIDATION_ERROR") from None

        q = (request.query_params.get("q") or "").strip()
        date_from_str = request.query_params.get("date_from")
        date_from = None
        if date_from_str:
            try:
                date_from = datetime.date.fromisoformat(date_from_str)
            except ValueError:
                raise PortalValidationError("VALIDATION_ERROR") from None

        date_to_str = request.query_params.get("date_to")
        date_to = None
        if date_to_str:
            try:
                date_to = datetime.date.fromisoformat(date_to_str)
            except ValueError:
                raise PortalValidationError("VALIDATION_ERROR") from None

        with translation.override(_contact_language(request)):
            documents = portal_documents.client_documents(
                request.portal_company,
                kind=kind,
                deal_id=deal_id,
                q=q,
                date_from=date_from,
                date_to=date_to,
            )
        return Response(PortalDocumentSerializer(documents, many=True).data)


class DocumentFileView(BasePortalView):
    """GET /documents/{id}/file — PDF выпущенного документа: поток (и запись аудита) либо 202 + `Retry-After`."""

    required_module = "documents"

    def get(self, request, pk):
        document = portal_documents.find_client_document(request.portal_company, pk)
        if document is None:
            raise Http404

        response = portal_documents.ready_file_response(document)
        if response is None and not portal_documents.renders_on_demand(document):
            raise Http404  # скан акта без файла: рисовать нечего, 202 был бы обещанием, которое не исполнится
        if response is None:
            # PDF ещё не отрисован (или потерян в хранилище): рендер идёт в очередь, клиент приходит позже.
            portal_documents.enqueue_render(document)
            return Response(
                {"detail": "DOCUMENT_PENDING"},
                status=status.HTTP_202_ACCEPTED,
                headers={"Retry-After": str(portal_documents.RETRY_AFTER_SECONDS)},
            )

        portal_documents.record_issue(
            document, contact=request.portal_contact, session=request.portal_session, ip=_client_ip(request)
        )
        return response


# ── 10. Uploads ─────────────────────────────────────────────────────────────


class UploadView(BasePortalView):
    """POST /uploads — Загрузка файлов клиентом (Q-14, multipart, <= 10MB)."""

    required_module = "catalog_requests"

    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        file_obj = request.FILES.get("file")
        if not file_obj:
            raise PortalBadRequest("FILE_REQUIRED")

        # Лимит размера — по контракту 10 МБ, настройка `PORTAL_UPLOAD_MAX_BYTES`.
        if file_obj.size > settings.PORTAL_UPLOAD_MAX_BYTES:
            raise PortalValidationError("FILE_TOO_LARGE")

        upload = PortalUpload.objects.create(
            company=request.portal_company,
            uploaded_by=request.portal_contact,
            name=file_obj.name,
            file=file_obj,
            size_bytes=file_obj.size,
            content_type=getattr(file_obj, "content_type", "application/octet-stream"),
        )
        return Response(
            PortalUploadResponseSerializer(
                {
                    "upload_id": str(upload.upload_id),
                    "name": upload.name,
                    "mime_type": upload.content_type,
                    "size_bytes": upload.size_bytes,
                }
            ).data,
            status=status.HTTP_201_CREATED,
        )


# ── 11. Catalog (Published Layer) ───────────────────────────────────────────


class CatalogCategoriesView(BasePortalView):
    """GET /catalog/categories — Справочник категорий с количеством (Q-15)."""

    required_module = "catalog_requests"

    def get(self, request):
        from django.db.models import Count, Q

        from catalog.models import Category

        categories = (
            Category.objects.filter(is_active=True)
            .annotate(count=Count("products", filter=Q(products__status__code="PUBLISHED")))
            .filter(count__gt=0)
            .order_by("sort_order", "name")
        )
        items = [{"id": c.id, "name": c.name, "count": c.count} for c in categories]
        return Response(CatalogCategorySerializer(items, many=True).data)


class CatalogListView(BasePortalView):
    """GET /catalog — Опубликованный каталог товаров и услуг."""

    required_module = "catalog_requests"

    def get(self, request):
        qs = published_products()

        q = request.query_params.get("q", "").strip()
        if q:
            qs = qs.filter(name__icontains=q)

        category_id = request.query_params.get("category_id")
        if category_id:
            try:
                qs = qs.filter(category_id=int(category_id))
            except ValueError:
                pass

        total = qs.count()

        try:
            page = max(1, int(request.query_params.get("page", 1)))
            page_size = min(100, max(1, int(request.query_params.get("page_size", 20))))
        except ValueError:
            page = 1
            page_size = 20

        start = (page - 1) * page_size
        products_page = qs[start : start + page_size]

        resp_data = {
            "items": project_many(products_page, mode="client", request=request),
            "page": page,
            "page_size": page_size,
            "total": total,
        }
        return Response(CatalogPageSerializer(resp_data).data)


class CatalogDetailView(BasePortalView):
    """GET /catalog/{id} — Карточка товара/услуги в опубликованном слое."""

    required_module = "catalog_requests"

    def get(self, request, pk):
        product = published_products().filter(pk=pk).first()
        if not product:
            raise Http404

        item_data = project(product, mode="client", request=request, with_documents=True)
        return Response(CatalogItemSerializer(item_data).data)


class CatalogDocumentFileView(BasePortalView):
    """GET /catalog/{id}/documents/{doc_id}/file — файл документа карточки: поток и запись аудита (CAT-CARD-2)."""

    required_module = "catalog_requests"

    def get(self, request, pk, doc_id):
        document = catalog_documents.find_client_document(pk, doc_id)
        if document is None:
            raise Http404
        response = catalog_documents.file_response(document)
        if response is None:
            raise Http404  # файл потерян в хранилище: клиенту — то же 404, причины не различаются
        catalog_documents.record_issue(
            document, contact=request.portal_contact, session=request.portal_session, ip=_client_ip(request)
        )
        return response


# ── 12. Company & Team ──────────────────────────────────────────────────────


_COMPANY_SAVE_FIELDS = {
    "name": ("name",),
    "country_code": ("country",),
    "registration_number": ("registration_number",),
    "inn": ("inn",),
    "legal_address": ("legal_address",),
    "language": ("language",),
}


def _company_fields_to_save(data) -> list[str]:
    return [field for key, fields in _COMPANY_SAVE_FIELDS.items() if key in data for field in fields]


_BANK_ERROR_CODES = {
    "bank_country": "BANK_COUNTRY_INVALID",
    "currency": "BANK_CURRENCY_INVALID",
    "account": "BANK_ACCOUNT_INVALID",
    "mfo": "BANK_CODE_INVALID",
    "swift": "BANK_SWIFT_INVALID",
    "holder_name_latin": "BANK_HOLDER_LATIN_INVALID",
    "intermediary_swift": "BANK_INTERMEDIARY_INVALID",
}


def _bank_error_code(errors: dict) -> str:
    """Первая ошибка счёта — код контракта (ADR-0029): кабинет подсвечивает поле, причину — в тексте поля."""
    for field, code in _BANK_ERROR_CODES.items():
        if field in errors:
            return code
    return "VALIDATION_ERROR"


def _bank_change_data(contact, company):
    """Последний запрос на смену реквизитов: новый счёт — только администратору (FX-4)."""
    last = company.bank_change_requests.order_by("-pk").first()
    if last is None:
        return None
    return {
        "id": last.pk,
        "status": last.status,
        "requested_by_name": last.requested_by_name,
        "new_bank_details": last.new_bank_details if getattr(contact, "is_admin", False) else None,
        "new_bank_account": (last.new_account or None) if getattr(contact, "is_admin", False) else None,
        "created_at": last.created_at,
        "decided_at": last.decided_at,
        "reject_reason": last.reject_reason or None,
    }


class BankDirectoryView(BasePortalView):
    """GET /company/bank-directory/{mfo} — банк Узбекистана по МФО из справочника ЦБ (ADR-0029): подсказка формы смены
    реквизитов. `bank: null` — МФО в справочнике нет, клиент вписывает банк сам; ERP при сохранении берёт название
    известного МФО из справочника в любом случае."""

    required_module = "company"

    def get(self, request, mfo):
        from core.models import Bank

        bank = Bank.objects.filter(code=mfo, is_active=True).first() if re.fullmatch(r"\d{5}", mfo) else None
        if bank is None:
            return Response({"bank": None})
        language = _contact_language(request)
        name = getattr(bank, f"name_{language}", "") if language != "ru" else ""
        return Response({"bank": {"mfo": bank.code, "name": name or bank.name, "swift": bank.swift}})


class CompanyView(BasePortalView):
    """GET/PUT /company — Профиль компании клиента."""

    required_module = "company"

    def get(self, request):
        return Response(self._company_data(request, request.portal_company))

    @staticmethod
    def _company_data(request, company) -> dict:
        return {
            **CompanySerializer(company).data,
            "bank_change_request": _bank_change_data(request.portal_contact, company),
        }

    def put(self, request):
        if not request.portal_contact.can_act:
            raise PortalConflict("FORBIDDEN")

        serializer = CompanyUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            raise PortalValidationError("VALIDATION_ERROR")

        data = serializer.validated_data
        company = request.portal_company

        # Название и ИНН клиента ведёт CRM (B3): правка из Cabinet отвергается, значение вернулось бы со следующим снимком.
        if changed_crm_owned_fields(company, data):
            raise PortalValidationError(REQUISITES_MANAGED_BY_CRM)

        if "name" in data and data["name"].strip():
            company.name = data["name"].strip()
        if "country_code" in data:
            code = data["country_code"].strip().upper()
            if code:
                country = Country.objects.filter(code=code).first()
                if country:
                    company.country = country
        if "registration_number" in data:
            company.registration_number = data["registration_number"].strip()
        if "inn" in data:
            inn = data["inn"].strip()
            is_uz = not company.country or company.country.code == "UZ"
            if is_uz and inn and len(inn) != 9:
                raise PortalValidationError("INN_INVALID")
            company.inn = inn or None
        if "legal_address" in data:
            company.legal_address = data["legal_address"].strip()
        new_bank = None
        if "bank_account" in data:
            from accounts.services.bank_accounts import same_as_default, validate_account

            new_bank, errors = validate_account(data["bank_account"])
            if errors:
                raise PortalValidationError(_bank_error_code(errors))
        change_bank = new_bank is not None and not same_as_default(company, new_bank)
        if change_bank and not getattr(request.portal_contact, "is_admin", False):
            # Смена банковских реквизитов — только администратор компании (J2-bank, OWASP / ISO 27001)
            raise PortalConflict("ADMIN_REQUIRED")
        if "language" in data:
            company.language = data["language"]

        # Только переданные поля: иначе сессия, прочитавшая компанию раньше решения сотрудника, вернула бы старые реквизиты.
        with transaction.atomic():
            if change_bank:
                bank_details_change.submit(
                    company,
                    request.portal_contact,
                    new_bank,
                    ip=_client_ip(request),
                    user_agent=request.META.get("HTTP_USER_AGENT", ""),
                )
            if update_fields := _company_fields_to_save(data):
                company.save(update_fields=[*update_fields, "updated_at"])
        return Response(self._company_data(request, company))


class CompanyLogoView(BasePortalView):
    """GET/PUT/DELETE /company/logo — логотип своей компании (ЕД-5): читает любой участник, меняет администратор компании."""

    required_module = "company"
    parser_classes = [MultiPartParser, FormParser]

    def get(self, request):
        from parties import pictures

        logo = request.portal_company.logo
        if not logo:
            raise Http404
        try:
            data = pictures.render(logo, request.query_params.get("size", "row"))
        except (OSError, ValueError):
            raise Http404 from None
        return HttpResponse(data, content_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})

    def put(self, request):
        from parties import pictures

        from catalog.desk.items import ItemError

        self._admin_only(request)
        file_obj = request.FILES.get("file")
        if not file_obj:
            raise PortalBadRequest("FILE_REQUIRED")
        try:
            pictures.replace(request.portal_company, "logo", file_obj)
        except ItemError as error:
            raise PortalValidationError(error.code) from None
        return Response(CompanyView._company_data(request, request.portal_company))

    def delete(self, request):
        from parties import pictures

        self._admin_only(request)
        pictures.remove(request.portal_company, "logo")
        return Response(CompanyView._company_data(request, request.portal_company))

    @staticmethod
    def _admin_only(request):
        if not getattr(request.portal_contact, "is_admin", False):
            raise PortalConflict("ADMIN_REQUIRED")


def _require_security_keeper(request) -> None:
    """Журнал безопасности компании и завершение сеанса — администратору и основному контакту."""
    contact = request.portal_contact
    if not (contact.is_admin or contact.is_primary):
        raise exceptions.PermissionDenied("ADMIN_REQUIRED")


class CompanySecurityLogView(BasePortalView):
    """GET /company/security-log — Журнал событий безопасности (J2-audit) компании кабинета: администратору — весь,
    основному контакту без этих прав — только входы с новых устройств (о них он получает уведомления)."""

    required_module = ANY_MODULE

    def get(self, request):
        _require_security_keeper(request)

        events = PortalSecurityEvent.objects.filter(company=request.portal_company)
        if not request.portal_contact.is_admin:
            events = events.filter(event_type=PortalSecurityEvent.EventType.LOGIN_NEW_DEVICE)
        events = events.order_by("-created_at")[:100]

        return Response({"items": PortalSecurityEventSerializer(events, many=True).data})


class CompanySecurityEventEndSessionView(BasePortalView):
    """POST /company/security-log/{id}/end-session — «Это не мы»: администратор или основной контакт любой компании
    кабинета завершает сеанс входа с нового устройства (ДВ-6). Уже завершён или истёк — 409 `SESSION_ALREADY_ENDED`."""

    required_module = ANY_MODULE
    # Защита своего входа, а не действие за компанию: право действовать (`CanAct`) не требуется.
    permission_classes = [IsPortalAuthenticated, HasPortalModule]

    def post(self, request, pk):
        _require_security_keeper(request)
        event = PortalSecurityEvent.objects.filter(
            pk=pk,
            company=request.portal_company,
            event_type=PortalSecurityEvent.EventType.LOGIN_NEW_DEVICE,
        ).first()
        if event is None:
            raise exceptions.NotFound("NOT_FOUND")
        target = event.actor_contact
        if not new_device.end_session(event):
            raise PortalConflict("SESSION_ALREADY_ENDED")
        record_portal_security_event(
            request.portal_company,
            PortalSecurityEvent.EventType.REVOKE_SESSIONS,
            actor_contact=request.portal_contact,
            target_contact=target,
            ip_address=_client_ip(request),
            user_agent=request.META.get("HTTP_USER_AGENT", ""),
            details="Вход с нового устройства завершён администратором или основным контактом",
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class CompanyPartnerApplicationView(BasePortalView):
    """GET/POST /company/partner-application — Заявка компании сессии на роль партнёра.

    GET открыт любой сессии (FX-1): кандидат с отношением без модулей работает со своей заявкой, модуля `company` у него
    нет. Заявка ищется только по компании сессии. Подача новой (POST) — модуль `company` и `can_act`.
    """

    @property
    def required_module(self):
        return ANY_MODULE if self.request.method == "GET" else "company"

    def get(self, request):
        already_partner = "partner" in getattr(request, "portal_roles", []) or (
            CompanyRelationship.objects.filter(
                company=request.portal_company, role=RelationshipRole.PARTNER, status=RelationshipStatus.ACTIVE
            ).exists()
        )
        app = PartnerApplication.objects.filter(company=request.portal_company).order_by("-created_at").first()
        return Response(
            {
                "already_partner": bool(already_partner),
                "has_application": app is not None
                and app.status
                in (
                    PartnerApplicationStatus.SUBMITTED,
                    PartnerApplicationStatus.CONTRACT_SENT,
                    PartnerApplicationStatus.CANDIDATE_AGREED,
                ),
                "application": PartnerApplicationSerializer(app).data if app else None,
            }
        )

    def post(self, request):
        if not getattr(request.portal_contact, "can_act", False):
            raise exceptions.PermissionDenied(detail="FORBIDDEN")
        already_partner = "partner" in getattr(request, "portal_roles", []) or (
            CompanyRelationship.objects.filter(
                company=request.portal_company, role=RelationshipRole.PARTNER, status=RelationshipStatus.ACTIVE
            ).exists()
        )
        if already_partner:
            raise PortalConflict("ALREADY_PARTNER")

        existing = PartnerApplication.objects.filter(
            company=request.portal_company,
            status__in=[
                PartnerApplicationStatus.SUBMITTED,
                PartnerApplicationStatus.CONTRACT_SENT,
                PartnerApplicationStatus.CANDIDATE_AGREED,
            ],
        ).first()
        if existing:
            raise PortalConflict("APPLICATION_EXISTS")

        serializer = PartnerApplicationClientCreateSerializer(data=request.data)
        if not serializer.is_valid():
            raise PortalValidationError("VALIDATION_ERROR")
        data = serializer.validated_data
        contact = request.portal_contact
        company = request.portal_company
        app = PartnerApplication.objects.create(
            source=PartnerApplicationSource.CLIENT_CABINET,
            company=company,
            applicant_contact=contact,
            company_name=company.name,
            country=company.country,
            inn=company.inn or "",
            registration_number=company.registration_number or "",
            kind=data.get("kind") or "supplier",
            categories_description=data["categories_description"].strip(),
            contact_name=contact.name if contact else "",
            email=contact.email if contact else "",
            phone=contact.phone if contact else "",
            language=contact.language if contact else "ru",
            consent=True,
            status=PartnerApplicationStatus.SUBMITTED,
        )
        return Response(PartnerApplicationSerializer(app).data, status=status.HTTP_201_CREATED)


class CompanyPartnerContractPdfView(BasePortalView):
    """GET /company/partner-application/contract-pdf — договор заявки компании сессии (ПД-1: файл из статуса «отправлен»).

    Кандидат видит только то, что ему отправили: до отправки файла для него нет (404)."""

    required_module = ANY_MODULE  # см. CompanyPartnerApplicationView

    def get(self, request):
        from portal.desk import service_partner_contract as contract_step
        from portal.desk.service import AccessError

        app = PartnerApplication.objects.filter(company=request.portal_company).order_by("-created_at").first()
        if not app or app.status not in (
            PartnerApplicationStatus.CONTRACT_SENT,
            PartnerApplicationStatus.CANDIDATE_AGREED,
            PartnerApplicationStatus.APPROVED,
        ):
            raise exceptions.NotFound("NOT_FOUND")
        doc = request.query_params.get("doc")
        try:
            # ОСН-1: документ пакета открывается по `doc`; без него — основной договор, как раньше
            field = contract_step.package_document(app, doc).file if doc else contract_step.current_document(app)
            data, content_type, name = contract_step.read_file(field)
        except AccessError:
            raise exceptions.NotFound("NOT_FOUND") from None
        response = HttpResponse(data, content_type=content_type)
        ext = name.rsplit(".", 1)[-1] if "." in name else "pdf"
        response["Content-Disposition"] = f'inline; filename="Partner_Contract_{app.contract_number or app.pk}.{ext}"'
        return response


class CompanyPartnerApplicationAgreeView(BasePortalView):
    """POST /company/partner-application/agree — согласование договора кандидатом компании сессии."""

    required_module = ANY_MODULE  # см. CompanyPartnerApplicationView

    def post(self, request):
        if not getattr(request.portal_contact, "can_act", False):
            raise exceptions.PermissionDenied(detail="FORBIDDEN")

        with transaction.atomic():
            # Блокировка против отклонения или повторной отправки договора сотрудником в этот же момент (FX-1).
            app = (
                PartnerApplication.objects.select_for_update()
                .filter(company=request.portal_company, status=PartnerApplicationStatus.CONTRACT_SENT)
                .order_by("-created_at")
                .first()
            )
            if not app:
                raise PortalBadRequest("NOT_IN_CONTRACT_SENT_STATUS")
            # Редакция кандидата ещё на согласовании у нас: принять договор рано, сначала ответ от нас (ПК-1)
            if app.contract_approval == PartnerContractApproval.REQUESTED:
                raise PortalBadRequest("NOT_IN_CONTRACT_SENT_STATUS")

            notes = (request.data.get("notes") or "").strip()
            app.status = PartnerApplicationStatus.CANDIDATE_AGREED
            app.candidate_agreed_at = timezone.now()
            app.candidate_returned_at = None
            if notes:
                app.candidate_notes = notes
            app.save()

        return Response(PartnerApplicationSerializer(app).data, status=status.HTTP_200_OK)


class CompanyPartnerContractReturnView(BasePortalView):
    """POST /company/partner-application/return — «Есть замечания» (ПД-1, ПК-1): комментарий и, по желанию, своя редакция.

    JSON `{notes}` или multipart `notes` + `file` (DOCX): файл — вложение и точка правды. В пакете документов (ОСН-1)
    `document` — id документа, к которому относится замечание или файл."""

    required_module = ANY_MODULE  # см. CompanyPartnerApplicationView
    parser_classes = [JSONParser, MultiPartParser]

    def post(self, request):
        from portal.desk import service_partner_contract as contract_step
        from portal.desk.service import AccessError

        if not getattr(request.portal_contact, "can_act", False):
            raise exceptions.PermissionDenied(detail="FORBIDDEN")
        with transaction.atomic():
            app = (
                PartnerApplication.objects.select_for_update()
                .filter(company=request.portal_company, status=PartnerApplicationStatus.CONTRACT_SENT)
                .order_by("-created_at")
                .first()
            )
            if not app:
                raise PortalBadRequest("NOT_IN_CONTRACT_SENT_STATUS")
            try:
                contract_step.candidate_return(
                    app, request.data.get("notes") or "", request.FILES.get("file"), request.data.get("document")
                )
            except AccessError as error:
                raise PortalBadRequest(error.code) from None
        return Response(PartnerApplicationSerializer(app).data, status=status.HTTP_200_OK)


class CompanyPartnerSignedScanView(BasePortalView):
    """POST /company/partner-application/signed-scan — скан подписанного договора после согласия кандидата (ПД-1)."""

    required_module = ANY_MODULE  # см. CompanyPartnerApplicationView
    parser_classes = [MultiPartParser]

    def post(self, request):
        from portal.desk import service_partner_contract as contract_step
        from portal.desk.service import AccessError

        if not getattr(request.portal_contact, "can_act", False):
            raise exceptions.PermissionDenied(detail="FORBIDDEN")
        upload = request.FILES.get("file")
        if upload is None:
            raise PortalValidationError("VALIDATION_ERROR")
        with transaction.atomic():
            app = (
                PartnerApplication.objects.select_for_update()
                .filter(company=request.portal_company, status=PartnerApplicationStatus.CANDIDATE_AGREED)
                .order_by("-created_at")
                .first()
            )
            if not app:
                raise PortalBadRequest("SCAN_NOT_EXPECTED")
            try:
                contract_step.candidate_upload_scan(app, upload)
            except AccessError as error:
                raise PortalBadRequest(error.code) from None
        return Response(PartnerApplicationSerializer(app).data, status=status.HTTP_200_OK)


class TeamListView(BasePortalView):
    """GET /team — Список участников команды клиента."""

    refusal_names = False  # в отказах /team/* нет `who_can`: список держателей права там вводит в заблуждение

    required_module = "team"

    def get(self, request):
        contacts = Contact.objects.filter(active_contact_q(), company=request.portal_company).order_by(
            "-is_primary", "name"
        )
        return Response(TeamMemberSerializer(contacts, many=True).data)


class TeamInviteView(BasePortalView):
    """POST /team/invite — Приглашение коллеги в кабинет (доставляется письмом; `telegram` — 422 `INVALID_CHANNEL`)."""

    refusal_names = False  # в отказах /team/* нет `who_can`: список держателей права там вводит в заблуждение

    required_module = "team"

    def post(self, request):
        serializer = TeamInviteSerializer(data=request.data)
        if not serializer.is_valid():
            raise PortalValidationError("VALIDATION_ERROR")
        contact = invite_team_member(request.portal_company, request.portal_contact, serializer.validated_data)
        record_portal_security_event(
            request.portal_company,
            PortalSecurityEvent.EventType.MEMBER_INVITED,
            actor_contact=request.portal_contact,
            target_contact=contact,
            target_name=contact.name,
            ip_address=_client_ip(request),
            user_agent=request.META.get("HTTP_USER_AGENT", ""),
            details=f"Приглашён коллега: {contact.name} ({contact.email}), is_admin={contact.is_admin}",
        )
        return Response(TeamMemberSerializer(contact).data, status=status.HTTP_201_CREATED)


class TeamMemberDetailView(BasePortalView):
    """PATCH /team/{id} — Обновление прав коллеги (J2, только администратор компании)."""

    refusal_names = False  # в отказах /team/* нет `who_can`: список держателей права там вводит в заблуждение

    required_module = "team"

    def patch(self, request, pk: int):
        if not getattr(request.portal_contact, "is_admin", False):
            raise exceptions.PermissionDenied("ADMIN_REQUIRED")

        serializer = TeamMemberUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            raise PortalValidationError("VALIDATION_ERROR")

        target, changed = update_member_rights(request.portal_company, pk, serializer.validated_data)

        if changed:
            record_portal_security_event(
                request.portal_company,
                PortalSecurityEvent.EventType.ROLE_CHANGE,
                actor_contact=request.portal_contact,
                target_contact=target,
                target_name=target.name,
                ip_address=_client_ip(request),
                user_agent=request.META.get("HTTP_USER_AGENT", ""),
                details=f"Обновлены права: can_act={target.can_act}, is_admin={target.is_admin}",
            )

        return Response(TeamMemberSerializer(target).data, status=status.HTTP_200_OK)


class TeamMemberDeactivateView(BasePortalView):
    """POST /team/{id}/deactivate — Отключение коллеги и завершение всех его сессий (J2, только администратор)."""

    refusal_names = False  # в отказах /team/* нет `who_can`: список держателей права там вводит в заблуждение

    required_module = "team"

    def post(self, request, pk: int):
        if not getattr(request.portal_contact, "is_admin", False):
            raise exceptions.PermissionDenied("ADMIN_REQUIRED")

        target = deactivate_member(request.portal_company, request.portal_contact, pk)

        record_portal_security_event(
            request.portal_company,
            PortalSecurityEvent.EventType.MEMBER_DEACTIVATED,
            actor_contact=request.portal_contact,
            target_contact=target,
            target_name=target.name,
            ip_address=_client_ip(request),
            user_agent=request.META.get("HTTP_USER_AGENT", ""),
            details=f"Сотрудник {target.name} отключен",
        )

        return Response({"ok": True, "deactivated_contact_id": target.pk}, status=status.HTTP_200_OK)

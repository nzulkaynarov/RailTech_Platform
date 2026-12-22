"""Главная кабинета (CAB-HOME-1): `GET /api/portal/v1/home` по `erp-portal.yaml`."""

from portal.permissions import ANY_MODULE
from portal.serializers_home import HomeSerializer
from portal.services.home import build_home
from portal.views import BasePortalView
from rest_framework.response import Response


class HomeView(BasePortalView):
    """GET /home — что нужно от компании, что в работе, кто ответственный. Разделы — по модулям сессии."""

    required_module = ANY_MODULE  # у каждой сессии есть главная; что показать, решают её модули внутри

    def get(self, request):
        data = build_home(request.portal_company, request.portal_contact, list(request.portal_modules))
        return Response(HomeSerializer(data).data)

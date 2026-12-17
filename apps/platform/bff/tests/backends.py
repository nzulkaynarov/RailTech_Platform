"""CRM и ERP на respx: состояние входа, ротация refresh-токенов, выход (контракты CRM и ERP)."""

import asyncio
import base64
import json
from typing import Any

import httpx
import respx

from tests.consts import CRM_URL, ERP_URL
from tests.fakes import Clock
from tests.roles import Role, refs

ERP_COOKIE = "refresh_token"
PASSWORD = "correct-horse"


def make_jwt(exp: float, jti: int) -> str:
    def seg(obj: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()

    return f"{seg({'alg': 'none'})}.{seg({'exp': int(exp), 'jti': jti})}.sig"


_RANK = {"read": 1, "full": 2}


def personal_of_refs(held: list[dict[str, Any]]) -> dict[str, Any]:
    """Личная строка, как её собирает CRM из выданных наборов (объединение матриц и полей)."""
    access: dict[str, str] = {}
    for role in held:
        for key, level in role["access"].items():
            if _RANK[level] > _RANK.get(access.get(key, ""), 0):
                access[key] = level
    fields = sorted({f for role in held for f in role["restricted_fields"]})
    return {"access": access, "restricted_fields": fields, "version": 1}


class Profile(dict[str, Any]):
    """`/me` CRM; `personal_access`, заданный тестом явно, `set_roles` не пересчитывает."""

    pinned = False

    def __setitem__(self, key: str, value: Any) -> None:
        if key == "personal_access":
            self.pinned = True
        super().__setitem__(key, value)


def profile(
    roles: list[Role], *, access: tuple[str, ...] = ("crm", "erp"), user_id: int = 7
) -> Profile:
    held = refs(roles)
    result = Profile(
        {
            "id": user_id,
            "email": "ivan.test@example.org",
            "full_name": "Иван Тестов",
            "roles": ["viewer"],
            "is_active": True,
            "must_change_password": False,
            "platform_access": list(access),
            "platform_role_ids": [r["id"] for r in held],
            "platform_role_refs": held,
            # Пометка владельца CRM ставит держателю набора «Администратор» (ADR-0033 п. 5)
            "is_platform_owner": any(r.get("code") == "ADMIN" for r in held),
            "position": "Менеджер по продажам",
            "language": "ru",
            "personal_access": personal_of_refs(held),
        }
    )
    result.pinned = False
    return result


class Backends:
    """Поведение CRM и ERP, которое тесты меняют на лету (поля и `*_status`)."""

    def __init__(self, router: respx.MockRouter, clock: Clock) -> None:
        self.router = router
        self.clock = clock
        self.router = router
        self.profile = profile(["MANAGER"])
        self.crm_access_ttl = 600
        self.crm_n = 0
        self.erp_n = 0
        self.crm_valid_access: set[str] = set()
        self.crm_valid_refresh: set[str] = set()
        self.erp_valid_refresh: set[str] = set()
        self.login_status = 200
        self.refresh_status = 200
        self.erp_refresh_status = 200
        self.exchange_status = 200
        self.sso_status = 200
        # None — успех: CRM отдаёт новую пару токенов этой сессии (прочие сессии она закрыла)
        self.change_password_response: tuple[int, dict[str, Any]] | None = None
        self.me_unauthorized_once = False
        # CRM «думает» (хеширование пароля): окно для второй вкладки
        self.change_password_delay = 0.0
        self.must_change = False
        # ERP: версии логотипов компаний для строк реестров (ЕД-3); по умолчанию ни у кого нет
        self.erp_logos = router.get(f"{ERP_URL}/api/v1/parties/organizations/logos/").mock(
            return_value=httpx.Response(200, json={"results": {}})
        )
        self.crm_login = router.post(f"{CRM_URL}/api/v1/auth/login").mock(side_effect=self._login)
        self.crm_me = router.get(f"{CRM_URL}/api/v1/me").mock(side_effect=self._me)
        self.crm_refresh = router.post(f"{CRM_URL}/api/v1/auth/refresh").mock(
            side_effect=self._refresh
        )
        self.crm_logout = router.post(f"{CRM_URL}/api/v1/auth/logout").mock(
            return_value=httpx.Response(204)
        )
        self.crm_patch_me = router.patch(f"{CRM_URL}/api/v1/me").mock(side_effect=self._patch_me)
        self.crm_sso = router.post(f"{CRM_URL}/api/v1/auth/sso/token").mock(
            side_effect=self._sso_token
        )
        self.crm_change_password = router.post(f"{CRM_URL}/api/v1/auth/change-password").mock(
            side_effect=self._change_password
        )
        self.erp_exchange = router.post(f"{ERP_URL}/api/v1/auth/sso/exchange/").mock(
            side_effect=self._exchange
        )
        self.erp_refresh = router.post(f"{ERP_URL}/api/v1/auth/token/refresh/").mock(
            side_effect=self._erp_refresh
        )
        self.erp_logout = router.post(f"{ERP_URL}/api/v1/auth/logout/").mock(
            return_value=httpx.Response(205)
        )
        self.erp_ping = router.get(f"{ERP_URL}/api/v1/notifications/").mock(
            return_value=httpx.Response(200, json={"results": []})
        )
        # Код сопряжения с CRM: по умолчанию ERP отказывает — CRM идёт по общему секрету.
        self.erp_pairing_code = router.post(f"{ERP_URL}/api/v1/integration/crm-pairing/code/").mock(
            return_value=httpx.Response(403, json={"detail": "FORBIDDEN"})
        )

        # WAY-OUT: «кто может» к отказу (шов ACCESS-HINT) по умолчанию не прочитался; тест,
        # которому нужен список, переопределяет этот же маршрут. Подсказка не считается
        # обращением к CRM у проверок «до CRM не дошло».
        self.crm_holders = router.get(f"{CRM_URL}/api/v1/team/holders").mock(
            return_value=httpx.Response(503)
        )

    def set_roles(self, roles: list[Role]) -> None:
        """Роли сотрудника в `/me` CRM (коды предустановок или `custom`)."""
        held = refs(roles)
        self.profile["platform_role_ids"] = [r["id"] for r in held]
        self.profile["platform_role_refs"] = held
        self.profile["is_platform_owner"] = any(r.get("code") == "ADMIN" for r in held)
        if not self.profile.pinned:  # строка собрана из наборов, как это делает CRM при выдаче
            dict.__setitem__(self.profile, "personal_access", personal_of_refs(held))

    # --- CRM ---
    def _crm_tokens(self) -> tuple[str, str]:
        self.crm_n += 1
        access, refresh = f"crm-access-{self.crm_n}", f"crm-refresh-{self.crm_n}"
        self.crm_valid_access.add(access)
        self.crm_valid_refresh.add(refresh)
        return access, refresh

    def _token_response(self) -> httpx.Response:
        access, refresh = self._crm_tokens()
        return httpx.Response(
            200,
            json={
                "access_token": access,
                "token_type": "bearer",
                "expires_in": self.crm_access_ttl,
                "must_change_password": self.must_change,
            },
            headers={
                "set-cookie": f"rt_refresh={refresh}; HttpOnly; Path=/api/v1/auth; SameSite=strict"
            },
        )

    def _login(self, request: httpx.Request) -> httpx.Response:
        if self.login_status != 200:
            return httpx.Response(
                self.login_status, json={"code": "auth_failed", "message": "x", "details": {}}
            )
        body = json.loads(request.content)
        if body["password"] != PASSWORD:
            return httpx.Response(
                401, json={"code": "auth_failed", "message": "invalid credentials", "details": {}}
            )
        return self._token_response()

    def _refresh(self, request: httpx.Request) -> httpx.Response:
        if self.refresh_status != 200:
            return httpx.Response(
                self.refresh_status, json={"code": "auth_failed", "message": "x", "details": {}}
            )
        cookie = request.headers.get("cookie", "")
        token = cookie.split("rt_refresh=")[-1].split(";")[0]
        if token not in self.crm_valid_refresh:
            return httpx.Response(
                401, json={"code": "auth_failed", "message": "reused", "details": {}}
            )
        self.crm_valid_refresh.discard(token)
        return self._token_response()

    def _bearer(self, request: httpx.Request) -> str:
        header: str = request.headers.get("authorization", "")
        return header.removeprefix("Bearer ")

    def _me(self, request: httpx.Request) -> httpx.Response:
        if self.me_unauthorized_once:
            self.me_unauthorized_once = False
            return httpx.Response(
                401, json={"code": "auth_failed", "message": "expired", "details": {}}
            )
        if self._bearer(request) not in self.crm_valid_access:
            return httpx.Response(
                401, json={"code": "auth_failed", "message": "bad token", "details": {}}
            )
        return httpx.Response(200, json={**self.profile, "must_change_password": self.must_change})

    def _patch_me(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if "language" in body:
            self.profile["language"] = body["language"]
        return httpx.Response(200, json=self.profile)

    def _sso_token(self, request: httpx.Request) -> httpx.Response:
        if self.sso_status != 200:
            return httpx.Response(
                self.sso_status, json={"code": "forbidden", "message": "x", "details": {}}
            )
        return httpx.Response(200, json={"token": "sso-token-1"})

    async def _change_password(self, request: httpx.Request) -> httpx.Response:
        if self.change_password_response is None:
            # CRM закрывает прежние токены сразу (до ответа), этой сессии выдаёт новую пару.
            self.crm_valid_access.clear()
            self.crm_valid_refresh.clear()
            if self.change_password_delay:
                await asyncio.sleep(self.change_password_delay)
            return self._token_response()
        status, body = self.change_password_response
        return httpx.Response(status, json=body) if body else httpx.Response(status)

    # --- ERP ---
    def _erp_session(self) -> tuple[str, str]:
        self.erp_n += 1
        refresh = f"erp-refresh-{self.erp_n}"
        self.erp_valid_refresh.add(refresh)
        return make_jwt(self.clock() + 300, self.erp_n), refresh

    def _exchange(self, request: httpx.Request) -> httpx.Response:
        if self.exchange_status != 200:
            return httpx.Response(self.exchange_status, json={"detail": "SSO_FAILED"})
        access, refresh = self._erp_session()
        return httpx.Response(
            200,
            json={"access_token": access, "expires_in": 300, "user": {"id": 1}},
            headers={
                "set-cookie": f"{ERP_COOKIE}={refresh}; HttpOnly; Path=/api/v1/auth/; SameSite=Lax"
            },
        )

    def _erp_refresh(self, request: httpx.Request) -> httpx.Response:
        if self.erp_refresh_status != 200:
            return httpx.Response(self.erp_refresh_status, json={"detail": "INVALID_REFRESH_TOKEN"})
        cookie = request.headers.get("cookie", "")
        token = cookie.split(f"{ERP_COOKIE}=")[-1].split(";")[0]
        if token not in self.erp_valid_refresh:
            return httpx.Response(401, json={"detail": "INVALID_REFRESH_TOKEN"})
        self.erp_valid_refresh.discard(token)
        access, refresh = self._erp_session()
        return httpx.Response(
            200,
            json={"access": access},
            headers={"set-cookie": f"{ERP_COOKIE}={refresh}; HttpOnly; Path=/api/v1/auth/"},
        )


def last_json(route: Any) -> Any:
    return json.loads(route.calls.last.request.content)

"""Вход, выход и вызовы бэкендов от имени сотрудника (docs/architecture/platform-bff.md §3).

Вход: CRM login (refresh-cookie CRM перехватывается) -> CRM `/me` -> при доступе к ERP: CRM
`sso/token` -> ERP `sso/exchange` (refresh-cookie ERP перехватывается) -> запись в Redis. Дальше
каждый вызов бэкенда идёт через `AuthService.call`: просроченный access обновляется refresh-токеном
под блокировкой сессии (одна попытка); провал обновления удаляет сессию и даёт 401
`SESSION_EXPIRED`.

EDS (W13-A2) входит лениво, при первом обращении: CRM `sso/token {"aud": "eds"}` -> EDS
`sso/exchange` -> токен доступа EDS на 15 минут в сессии (без refresh: истёк — новый обмен). Нет
прав EDS у сотрудника — 403 `FORBIDDEN` (`details.reason = eds_not_granted`, новый обмен через
минуту); сбой — 503 и пауза `ERP_RETRY_SECONDS`. Отказ EDS не закрывает сессию Платформы. Обмен
идёт под своей блокировкой сессии (`eds`), не под общей.
"""

import asyncio
import base64
import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

import httpx
import structlog
from redis.asyncio import Redis

from app.clients import CrmClient, EdsClient, ErpClient
from app.clients.base import Backend, BackendUnavailableError, cookie_value
from app.clients.crm_models import SsoTokenResponse
from app.config import Settings
from app.errors import (
    ACCOUNT_LOCKED_MESSAGE,
    PlatformError,
    backend_code,
    backend_reason,
    backend_unavailable,
    from_backend,
    session_expired,
    throttled,
)
from app.kept_documents import drop_kept_documents
from app.session import (
    BackendTokens,
    Language,
    SessionData,
    SessionPersonal,
    SessionRole,
    SessionStore,
    new_secret,
    now,
    redis_text,
)
from app.write_state import note_read_put_off, note_write, note_write_started, write_done

log = structlog.get_logger()

# Обновлять access за столько секунд до истечения.
ACCESS_SKEW_SECONDS = 30
# Профиль CRM (роли, доступ, блокировка) перечитывается не чаще раза в минуту.
PROFILE_TTL_SECONDS = 60
# Не переподключать ERP чаще, если он не ответил.
ERP_RETRY_SECONDS = 15
RATE_WINDOW_SECONDS = 60
# Дольше самой долгой `challenge` CRM (15 минут на настройку фактора).
CHALLENGE_BINDING_SECONDS = 20 * 60
# Статусы, после которых refresh-токен считается мёртвым (сотрудник отключён, токен отозван);
# остальные ответы (400, 404, 422, 429, 5xx) — сбой бэкенда, сессия остаётся.
_DEAD_TOKEN_STATUSES = frozenset({401, 403})


class ErpConnectError(Exception):
    """ERP не выдал сессию по SSO (не 200, нет refresh-cookie, неожиданный ответ)."""


class ErpThrottledError(ErpConnectError):
    """ERP отложил обмен по своему лимиту (429): в журнале это отдельно от сбоя."""


class EdsConnectError(Exception):
    """EDS не выдал токен доступа (сбой CRM или EDS, неожиданный ответ)."""


class EdsNotGrantedError(Exception):
    """У сотрудника нет прав EDS: CRM не выдаёт токен (`eds_access_denied`) или EDS его не знает
    или отключил."""


# Токен доступа EDS живёт 15 минут (eds.yaml `AccessToken.expires_in`).
EDS_TOKEN_SECONDS = 900
# EDS отказал в доступе (нет `permissions.eds`, сотрудник не заведён): новый обмен не раньше чем
# через минуту — каждый обмен пишет в EDS одноразовый `jti` и строку журнала `sso.exchange`.
EDS_DENIED_RETRY_SECONDS = 60
# Ожидание блокировки входа в EDS — дольше худшего обмена (CRM 5 с + EDS 3 с).
EDS_LOCK_WAIT_SECONDS = 12.0


def _eds_not_granted() -> PlatformError:
    return PlatformError(
        "FORBIDDEN",
        "Нет доступа к этому разделу. Его выдаёт тот, кто ведёт настройки.",
        status_code=403,
        source="eds",
        details={"reason": "eds_not_granted"},
    )


def jwt_expiry(token: str) -> float | None:
    """Поле `exp` JWT без проверки подписи: срок нужен только для планирования обновления."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return float(claims["exp"])
    except (IndexError, ValueError, KeyError, TypeError):
        return None


# Коды отказа входа, которые считаются неудачной попыткой (подбор пароля, перебор пользователей).
# Всё остальное — верные учётные данные или сбой бэкенда — лимит не расходует.
FAILED_LOGIN_CODES = frozenset({"INVALID_CREDENTIALS", "ACCOUNT_LOCKED", "SECOND_FACTOR_INVALID"})
# CRM answers these only after it has compared a password or a code, so the account is not locked.
COMPARED_CODES = FAILED_LOGIN_CODES - {"ACCOUNT_LOCKED"}


@dataclass(frozen=True)
class SecondFactorChallenge:
    """Пароль верен, нужен код второго фактора (ДВ-4): сессии ещё нет."""

    challenge: str
    # ДВ-4б: фактор обязателен, но не настроен — по `challenge` его настраивают (`enroll_*`)
    enrollment: bool = False


@dataclass(frozen=True)
class LoginAttempt:
    """Попытка входа, учтённая в лимите: ключи счётчиков IP и учётной записи."""

    ip_key: str
    email_key: str
    email_digest: str


class LoginLimiter:
    """Не больше N неудачных попыток входа в минуту: отдельно на IP и на e-mail (фикс. окно).

    Второй шаг (код приложения) считается отдельно для каждой учётной записи: при выдаче `challenge`
    BFF запоминает, чья она (`bind_challenge`), поэтому новый вход паролем счёт не начинает заново.
    `challenge`, которую BFF не выдавал, в CRM не передаётся.

    A person never sees a shorter wait than the real one: once CRM has answered «locked» for an
    account, the bound answers the lock with the time left instead of «wait a minute», for as long
    as the lock lasts.

    Попытка записывается в счётчик до обращения к CRM (параллельные запросы не обходят лимит), а
    потом возвращается, если вход не провалился из-за учётных данных: успешный вход (офис за одним
    NAT, много сотрудников с одного IP), нет ролей Платформы, сбой бэкенда. Успешный вход ещё и
    сбрасывает счётчик e-mail: опечатки сотрудника перед верным паролем не копятся.
    """

    def __init__(self, redis: Redis, per_minute: int) -> None:
        self.redis = redis
        self.per_minute = per_minute

    async def _hit(self, key: str) -> tuple[int, int]:
        await self.redis.set(key, 0, ex=RATE_WINDOW_SECONDS, nx=True)
        count = int(await self.redis.incr(key))
        ttl = int(await self.redis.ttl(key))
        if ttl < 0:
            # Ключ без срока заблокировал бы вход навсегда (сбой между записью и сроком).
            await self.redis.expire(key, RATE_WINDOW_SECONDS)
            ttl = RATE_WINDOW_SECONDS
        return count, ttl

    async def _release(self, key: str) -> None:
        if int(await self.redis.decr(key)) < 0:
            # Окно истекло между попыткой и возвратом: отрицательный счётчик без срока не оставляем.
            await self.redis.delete(key)

    async def check(self, ip: str, email: str) -> LoginAttempt:
        """Записать попытку; сверх лимита — 429 (в CRM она не уходит, счётчик не возвращается)."""
        digest = _digest(email.strip().lower())
        return await self._count(
            LoginAttempt(f"rl:login:ip:{ip}", f"rl:login:email:{digest}", digest)
        )

    async def bind_challenge(self, challenge: str, email_digest: str) -> None:
        """Чья это `challenge`: по ней второй шаг считается на учётную запись."""
        await self.redis.set(_challenge_key(challenge), email_digest, ex=CHALLENGE_BINDING_SECONDS)

    async def check_factor(
        self, ip: str, challenge: str, expired: str = "Время на ввод кода вышло. Войдите заново."
    ) -> LoginAttempt:
        """Как `check`, для второго шага: счётчик учётной записи, выдавшей `challenge`.

        Незнакомая `challenge` (в том числе та же в другом написании) — 401 `SECOND_FACTOR_EXPIRED`
        без обращения к CRM.
        """
        bound = await self.redis.get(_challenge_key(challenge))
        if not bound:
            raise PlatformError("SECOND_FACTOR_EXPIRED", expired, status_code=401)
        digest = redis_text(bound)
        return await self._count(
            LoginAttempt(f"rl:login:ip:{ip}", f"rl:login:factor:{digest}", digest)
        )

    async def _count(self, attempt: LoginAttempt) -> LoginAttempt:
        retry_after = 0
        for key in (attempt.ip_key, attempt.email_key):
            count, ttl = await self._hit(key)
            if count > self.per_minute:
                retry_after = max(retry_after, ttl)
        if retry_after:
            locked_for = int(await self.redis.ttl(_locked_key(attempt.email_digest)))
            if locked_for > 0:
                raise _locked(max(locked_for, retry_after))
            raise PlatformError(
                "TOO_MANY_REQUESTS",
                "Слишком много попыток входа. Повторите через минуту.",
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )
        return attempt

    async def answered(self, attempt: LoginAttempt, error: PlatformError) -> None:
        """Keep or forget what CRM has just said about the lock of this account."""
        if error.body.code == "ACCOUNT_LOCKED":
            seconds = (error.headers or {}).get("Retry-After")
            if seconds:
                await self.redis.set(_locked_key(attempt.email_digest), 1, ex=int(seconds))
        elif error.body.code in COMPARED_CODES:
            await self.redis.delete(_locked_key(attempt.email_digest))

    async def refund(self, attempt: LoginAttempt) -> None:
        """Вход не провалился из-за учётных данных: попытка в лимит не засчитывается."""
        await self._release(attempt.ip_key)
        await self._release(attempt.email_key)

    async def succeeded(self, attempt: LoginAttempt) -> None:
        """Успешный вход: IP-счётчик не расходуется, счётчик e-mail сбрасывается."""
        await self._release(attempt.ip_key)
        await self.redis.delete(attempt.email_key, _locked_key(attempt.email_digest))


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:32]


def _locked_key(email_digest: str) -> str:
    return f"rl:locked:{email_digest}"


def _locked(retry_after: int) -> PlatformError:
    return PlatformError(
        "ACCOUNT_LOCKED",
        ACCOUNT_LOCKED_MESSAGE,
        status_code=423,
        headers={"Retry-After": str(retry_after)},
    )


def _challenge_key(challenge: str) -> str:
    return f"rl:challenge:{_digest(challenge)}"


def _expect(resp: httpx.Response, source: Backend, *, ok: int = 200) -> httpx.Response:
    if resp.status_code != ok:
        raise from_backend(source, resp)
    return resp


class AuthService:
    def __init__(
        self,
        redis: Redis,
        crm: CrmClient,
        erp: ErpClient,
        settings: Settings,
        eds: EdsClient | None = None,
    ) -> None:
        self.redis = redis
        self.store = SessionStore(redis)
        self.crm = crm
        self.erp = erp
        self.eds = eds
        self.settings = settings

    # --- вход -------------------------------------------------------------------------------------

    async def login(
        self,
        email: str,
        password: str,
        client_ip: str | None = None,
        device_token: str | None = None,
    ) -> tuple[str, SessionData] | SecondFactorChallenge:
        try:
            resp = await self.crm.login(email, password, client_ip, device_token)
        except BackendUnavailableError as exc:
            raise backend_unavailable("crm", exc.reason) from exc
        if resp.status_code in (401, 403):
            raise PlatformError(
                "INVALID_CREDENTIALS",
                "Неверный e-mail или пароль.",
                status_code=401,
                source="crm",
                details={"backend_code": backend_code(resp)} if backend_code(resp) else None,
            )
        if resp.status_code == 202:
            body = resp.json()
            return SecondFactorChallenge(
                str(body["challenge"]), bool(body.get("enrollment_required"))
            )
        _expect(resp, "crm")
        return await self._session_from_crm(resp)

    async def login_without_factor(
        self, email: str, password: str, client_ip: str | None = None
    ) -> tuple[str, SessionData]:
        """Вход, где второго фактора быть не может (первый администратор только что создан)."""
        result = await self.login(email, password, client_ip)
        if isinstance(result, SecondFactorChallenge):
            raise PlatformError(
                "INVALID_CREDENTIALS", "Войдите заново.", status_code=401, source="crm"
            )
        return result

    async def second_factor(
        self, challenge: str, code: str, remember: bool, client_ip: str | None = None
    ) -> tuple[str, SessionData, str | None]:
        """Второй шаг входа (ДВ-4): сессия и, если «запомнить», метка устройства CRM."""
        try:
            resp = await self.crm.login_second_factor(challenge, code, remember, client_ip)
        except BackendUnavailableError as exc:
            raise backend_unavailable("crm", exc.reason) from exc
        if resp.status_code == 401:
            if backend_code(resp) == "second_factor_invalid":
                raise PlatformError(
                    "SECOND_FACTOR_INVALID", "Неверный код.", status_code=401, source="crm"
                )
            raise PlatformError(
                "SECOND_FACTOR_EXPIRED",
                "Время на ввод кода вышло. Войдите заново.",
                status_code=401,
                source="crm",
            )
        _expect(resp, "crm")
        device = resp.json().get("device_token")
        sid, data = await self._session_from_crm(resp)
        return sid, data, device if isinstance(device, str) and device else None

    async def enroll_setup(
        self, challenge: str, issuer: str, client_ip: str | None = None
    ) -> dict[str, Any]:
        """Секрет и адрес для QR при входе (ДВ-4б): фактор обязателен, но не настроен."""
        try:
            resp = await self.crm.enroll_setup(challenge, issuer, client_ip)
        except BackendUnavailableError as exc:
            raise backend_unavailable("crm", exc.reason) from exc
        self._enrollment_failed(resp)
        _expect(resp, "crm")
        body = resp.json()
        return {"secret": str(body["secret"]), "otpauth_uri": str(body["otpauth_uri"])}

    async def enroll(
        self, challenge: str, code: str, client_ip: str | None = None
    ) -> tuple[str, SessionData, list[str]]:
        """Код из приложения включает фактор и открывает сессию (ДВ-4б)."""
        try:
            resp = await self.crm.enroll(challenge, code, client_ip)
        except BackendUnavailableError as exc:
            raise backend_unavailable("crm", exc.reason) from exc
        self._enrollment_failed(resp)
        _expect(resp, "crm")
        codes = resp.json().get("backup_codes")
        sid, data = await self._session_from_crm(resp)
        return sid, data, [str(c) for c in codes] if isinstance(codes, list) else []

    @staticmethod
    def _enrollment_failed(resp: httpx.Response) -> None:
        if resp.status_code == 401:
            if backend_code(resp) == "second_factor_invalid":
                raise PlatformError(
                    "SECOND_FACTOR_INVALID", "Неверный код.", status_code=401, source="crm"
                )
            raise PlatformError(
                "SECOND_FACTOR_EXPIRED",
                "Время на настройку вышло. Войдите заново.",
                status_code=401,
                source="crm",
            )
        if resp.status_code == 422:
            raise PlatformError(
                "VALIDATION_FAILED",
                "Действие недоступно.",
                status_code=422,
                source="crm",
                details={"reason": backend_reason(resp) or "second_factor_setup_failed"},
            )

    async def _session_from_crm(self, resp: httpx.Response) -> tuple[str, SessionData]:
        tokens = CrmClient.tokens(resp)
        if tokens.refresh is None:
            raise backend_unavailable("crm", "no_refresh_cookie")
        crm_tokens = BackendTokens(
            access=tokens.access,
            access_exp=now() + tokens.expires_in,
            refresh=tokens.refresh,
        )
        try:
            return await self._open_session(crm_tokens, tokens.must_change_password)
        except BaseException:
            # Входа не вышло (нет ролей Платформы, сбой): CRM-сессию не оставляем висеть.
            await self.crm.logout(crm_tokens.refresh)
            raise

    async def _open_session(
        self, crm_tokens: BackendTokens, must_change_password: bool
    ) -> tuple[str, SessionData]:
        try:
            resp = await self.crm.me(crm_tokens.access)
        except BackendUnavailableError as exc:
            raise backend_unavailable("crm", exc.reason) from exc
        profile: dict[str, Any] = _expect(resp, "crm").json()
        roles = roles_of(profile)
        if not roles:
            raise PlatformError(
                "NO_PLATFORM_ROLE",
                "Вам не назначена роль Платформы. Обратитесь к администратору.",
                status_code=403,
            )
        access = list(profile.get("platform_access") or ["crm"])
        created = now()
        data = SessionData(
            csrf=new_secret(),
            created_at=created,
            expires_at=created + self.settings.session_ttl_hours * 3600,
            user_id=int(profile["id"]),
            email=str(profile["email"]),
            name=str(profile["full_name"]),
            position=profile.get("position") or None,
            avatar_version=_avatar_version(profile),
            onboarding_done=bool(profile.get("onboarding_done", True)),
            is_owner=bool(profile.get("is_platform_owner")),
            show_test=bool(profile.get("show_test")),
            whats_new_shown=_whats_new(profile, "whats_new_shown"),
            whats_new_read=_whats_new(profile, "whats_new_read"),
            language=_language(profile),
            roles=roles,
            personal=personal_of(profile),
            platform_access=access,
            must_change_password=must_change_password or bool(profile.get("must_change_password")),
            profile_checked_at=created,
            crm=crm_tokens,
            erp_state="not_applicable",
        )
        if "erp" in access:
            erp_tokens = await self._try_connect_erp(crm_tokens.access)
            data.erp = erp_tokens
            data.erp_state = "ok" if erp_tokens else "unavailable"
            if erp_tokens is None:
                data.erp_next_try = created + ERP_RETRY_SECONDS
        sid = await self.store.create(data)
        return sid, data

    async def _try_connect_erp(self, crm_access: str) -> BackendTokens | None:
        """SSO CRM -> ERP. Сбой ERP не мешает работе с CRM: источник помечается недоступным."""
        try:
            return await self._connect_erp(crm_access)
        except ErpThrottledError as exc:
            log.warning("erp_connect_failed", error=str(exc), reason="sso_throttled")
            return None
        except (BackendUnavailableError, ErpConnectError) as exc:
            log.warning("erp_connect_failed", error=str(exc))
            return None

    async def _connect_erp(self, crm_access: str) -> BackendTokens:
        sso = await self.crm.sso_token(crm_access)
        if sso.status_code != 200:
            raise ErpConnectError(f"crm sso/token: HTTP {sso.status_code}")
        try:
            sso_token = SsoTokenResponse.model_validate(sso.json()).token
        except (ValueError, KeyError, TypeError) as exc:
            raise ErpConnectError("crm sso/token: unexpected body") from exc
        exchange = await self.erp.sso_exchange(sso_token)
        if exchange.status_code == 429:
            raise ErpThrottledError("erp sso/exchange: HTTP 429")
        if exchange.status_code != 200:
            raise ErpConnectError(f"erp sso/exchange: HTTP {exchange.status_code}")
        refresh = cookie_value(exchange, self.erp.refresh_cookie)
        try:
            body = exchange.json()
            access = str(body["access_token"])
            expires_in = float(body.get("expires_in") or 300)
        except (ValueError, KeyError, TypeError) as exc:
            raise ErpConnectError("erp sso/exchange: unexpected body") from exc
        if refresh is None:
            raise ErpConnectError("erp sso/exchange: no refresh cookie")
        return BackendTokens(
            access=access, access_exp=jwt_expiry(access) or now() + expires_in, refresh=refresh
        )

    # --- выход ------------------------------------------------------------------------------------

    async def logout(self, sid: str) -> None:
        """Удалить сессию и погасить токены CRM и ERP; идемпотентно, сбои бэкендов не мешают."""
        async with self.store.lock(sid):
            data = await self.store.get(sid)
            await self.store.delete(sid)
        if data is not None:
            await self.teardown(data)

    async def teardown(self, data: SessionData) -> None:
        jobs = [self.crm.logout(data.crm.refresh)]
        if data.erp is not None:
            jobs.append(self._erp_logout(data.erp))
        await asyncio.gather(*jobs)

    async def _erp_logout(self, tokens: BackendTokens) -> None:
        access, refresh = tokens.access, tokens.refresh
        if tokens.access_exp - now() <= ACCESS_SKEW_SECONDS:
            # Выход в ERP требует живой access: берём новый по refresh-токену.
            try:
                resp = await self.erp.refresh(refresh)
                if resp.status_code == 200:
                    access = str(resp.json()["access"])
                    refresh = cookie_value(resp, self.erp.refresh_cookie) or refresh
            except (BackendUnavailableError, ValueError, KeyError, TypeError):
                return
        await self.erp.logout(access, refresh)

    # --- токены и вызовы бэкендов -----------------------------------------------------------------

    async def _load(self, sid: str) -> SessionData:
        data = await self.store.get(sid)
        if data is None:
            raise session_expired()
        return data

    @staticmethod
    def _stale(tokens: BackendTokens, rejected: str | None) -> bool:
        if rejected is not None and tokens.access == rejected:
            return True
        return tokens.access_exp - now() <= ACCESS_SKEW_SECONDS

    async def _prepare(
        self, sid: str, backend: Backend, rejected: str | None = None, *, reading: bool = False
    ) -> SessionData:
        """Сессия с живым access нужного бэкенда: под блокировкой обновить его, если пора.

        `rejected` — access, который бэкенд только что отверг: если за время ожидания блокировки его
        уже обновил другой запрос, повторно не обновляем. `reading` — готовится чтение, а не запись.
        """
        if backend == "eds":
            return await self._prepare_eds(sid, rejected, reading=reading)
        async with self.store.lock(sid):
            data = await self._load(sid)
            if backend == "crm":
                if self._stale(data.crm, rejected):
                    await self._refresh(sid, data, "crm", reading=reading)
                return data
            if data.erp_state == "not_applicable":
                raise PlatformError(
                    "FORBIDDEN",
                    "Нет доступа к этому разделу. Его выдаёт тот, кто ведёт настройки.",
                    status_code=403,
                    source="erp",
                    details={"reason": "erp_not_granted"},
                )
            if data.erp is None:
                await self._reconnect_erp(sid, data, reading=reading)
            elif self._stale(data.erp, rejected):
                await self._refresh(sid, data, "erp", reading=reading)
            return data

    async def _reconnect_erp(self, sid: str, data: SessionData, *, reading: bool) -> None:
        if now() < data.erp_next_try:
            raise backend_unavailable("erp", "reconnect_cooldown")
        if self._stale(data.crm, None):
            await self._refresh(sid, data, "crm", reading=reading)
        tokens = await self._try_connect_erp(data.crm.access)
        if tokens is None:
            data.erp_next_try = now() + ERP_RETRY_SECONDS
            await self.store.save(sid, data)
            raise backend_unavailable("erp", "sso_failed")
        data.erp, data.erp_state = tokens, "ok"
        await self.store.save(sid, data)

    async def _prepare_eds(self, sid: str, rejected: str | None, *, reading: bool) -> SessionData:
        """Сессия с живым токеном доступа EDS. Обмен — под своей блокировкой `eds` (один на сессию
        при параллельном первом обращении), а не под общей: CRM и ERP той же сессии не ждут его."""
        data = await self._load(sid)
        if data.eds is not None and not self._stale(data.eds, rejected):
            return data
        async with self.store.lock(sid, scope="eds", wait_seconds=EDS_LOCK_WAIT_SECONDS):
            data = await self._load(sid)
            if data.eds is not None and not self._stale(data.eds, rejected):
                return data  # пока ждали блокировку, вошёл другой запрос
            if self.eds is None:
                raise backend_unavailable("eds", "not_configured")
            if now() < data.eds_next_try:
                if data.eds_denied:
                    raise _eds_not_granted()
                raise backend_unavailable("eds", "reconnect_cooldown")
            # живой access CRM (общая блокировка — коротко)
            crm = await self._prepare(sid, "crm", reading=reading)
            try:
                access = await self._exchange_eds(crm.crm.access)
            except EdsNotGrantedError as exc:
                await self._pause_eds(sid, denied=True, seconds=EDS_DENIED_RETRY_SECONDS)
                raise _eds_not_granted() from exc
            except (BackendUnavailableError, EdsConnectError) as exc:
                log.warning("eds_connect_failed", error=str(exc))
                await self._pause_eds(sid, denied=False, seconds=ERP_RETRY_SECONDS)
                raise backend_unavailable("eds", "sso_failed") from exc
            tokens = BackendTokens(
                access=access,
                access_exp=jwt_expiry(access) or now() + EDS_TOKEN_SECONDS,
                refresh="",
            )

            def apply(d: SessionData) -> None:
                d.eds, d.eds_next_try, d.eds_denied = tokens, 0.0, False

            updated = await self.store.update(sid, apply)
            if updated is None:
                raise session_expired()
            return updated

    async def _pause_eds(self, sid: str, *, denied: bool, seconds: float) -> None:
        """Не повторять вход в EDS `seconds` секунд: отказ (`denied`) — 403, сбой — 503."""
        until = now() + seconds

        def apply(d: SessionData) -> None:
            d.eds, d.eds_next_try, d.eds_denied = None, until, denied

        await self.store.update(sid, apply)

    async def _exchange_eds(self, crm_access: str) -> str:
        assert self.eds is not None  # noqa: S101 — проверено в _connect_eds
        sso = await self.crm.sso_token(crm_access, aud="eds")
        if sso.status_code == 403:
            raise EdsNotGrantedError("crm sso/token: eds_access_denied")
        if sso.status_code != 200:
            raise EdsConnectError(f"crm sso/token: HTTP {sso.status_code}")
        try:
            sso_token = SsoTokenResponse.model_validate(sso.json()).token
        except (ValueError, KeyError, TypeError) as exc:
            raise EdsConnectError("crm sso/token: unexpected body") from exc
        exchange = await self.eds.sso_exchange(sso_token)
        if exchange.status_code == 403:
            raise EdsNotGrantedError(f"eds sso/exchange: {backend_code(exchange)}")
        if exchange.status_code != 200:
            raise EdsConnectError(f"eds sso/exchange: HTTP {exchange.status_code}")
        try:
            return str(exchange.json()["access_token"])
        except (ValueError, KeyError, TypeError) as exc:
            raise EdsConnectError("eds sso/exchange: unexpected body") from exc

    async def _refresh(
        self, sid: str, data: SessionData, backend: Backend, *, reading: bool = False
    ) -> None:
        """Одна попытка обновить access refresh-токеном (под блокировкой сессии)."""
        tokens = data.crm if backend == "crm" else data.erp
        assert tokens is not None  # noqa: S101 — вызывается только при наличии токенов
        try:
            if backend == "crm":
                resp = await self.crm.refresh(tokens.refresh)
            else:
                resp = await self.erp.refresh(tokens.refresh)
        except BackendUnavailableError as exc:
            raise backend_unavailable(backend, exc.reason) from exc
        if resp.status_code in _DEAD_TOKEN_STATUSES:
            # Сотрудник отключён или токен отозван: сессия Платформы умирает вместе с ними.
            log.info("session_refresh_rejected", backend=backend, status=resp.status_code)
            await self.store.delete(sid)
            raise session_expired()
        if resp.status_code == 429:
            # never «wait and repeat» over an action that went through; a refresh made for a write
            # is that write not happening, so it keeps the wait
            if reading and write_done():
                note_read_put_off()
                raise backend_unavailable(backend, "refresh_put_off")
            raise throttled(backend, resp)
        if resp.status_code != 200:
            raise backend_unavailable(backend, f"HTTP {resp.status_code}")
        try:
            if backend == "crm":
                fresh = CrmClient.tokens(resp)
                access, lifetime = fresh.access, float(fresh.expires_in)
                rotated = fresh.refresh
            else:
                access = str(resp.json()["access"])
                lifetime = 300.0
                rotated = cookie_value(resp, self.erp.refresh_cookie)
        except (ValueError, KeyError, TypeError) as exc:
            raise backend_unavailable(backend, "bad_refresh_response") from exc
        tokens.access = access
        tokens.access_exp = (jwt_expiry(access) if backend == "erp" else None) or now() + lifetime
        tokens.refresh = rotated or tokens.refresh
        await self.store.save(sid, data)

    async def _send(
        self,
        backend: Backend,
        tokens: BackendTokens,
        method: str,
        path: str,
        json_body: Any,
        params: dict[str, Any] | None,
        probe: bool = False,
        content: bytes | None = None,
        content_type: str | None = None,
        stream: bool = False,
        extra_headers: dict[str, str] | None = None,
        wait_seconds: float | None = None,
    ) -> httpx.Response:
        client = {"crm": self.crm, "erp": self.erp, "eds": self.eds}[backend]
        if client is None:
            raise backend_unavailable(backend, "not_configured")
        merged = {
            **(extra_headers or {}),
            **({"Content-Type": content_type} if content_type else {}),
        }
        headers = merged or None
        try:
            return await client.send(
                method,
                path,
                access=tokens.access,
                json=json_body,
                params=params,
                headers=headers,
                content=content,
                probe=probe,
                stream=stream,
                wait_seconds=wait_seconds,
            )
        except BackendUnavailableError as exc:
            raise backend_unavailable(backend, exc.reason) from exc

    async def call(
        self,
        sid: str,
        backend: Backend,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        content: bytes | None = None,
        content_type: str | None = None,
        probe: bool = False,
        stream: bool = False,
        headers: dict[str, str] | None = None,
        wait_seconds: float | None = None,
        preparatory: bool = False,
    ) -> httpx.Response:
        """Вызов CRM или ERP с токеном сотрудника. 2xx и 4xx бэкенда возвращаются как есть
        (`probe` — ещё и 502, см. `BackendClient.send`). `wait_seconds` — своё время ожидания ответа
        вместо общего (долгие операции: ИИ-помощник EDS ждёт модель).

        Просроченный access обновляется заранее; если бэкенд всё же ответил 401 — одно обновление и
        повтор. Не помогло — сессия удаляется, 401 `SESSION_EXPIRED`. `stream` — ответ отдаётся
        открытым (тело не прочитано), закрывает его вызывающий; отвергнутый 401 закрывается здесь.
        `preparatory` — запись, которая не действие сотрудника (проверка, предпросмотр, подготовка,
        уборка): после неё «выполнено» не говорится.
        """
        reading = method == "GET"
        if not reading:
            note_write_started()
        data = await self._prepare(sid, backend, reading=reading)
        params = test_scope(method, params, data.show_test)
        tokens = _tokens(data, backend)
        assert tokens is not None  # noqa: S101 — _prepare гарантирует токены
        resp = await self._send(
            backend,
            tokens,
            method,
            path,
            json,
            params,
            probe,
            content,
            content_type,
            stream,
            headers,
            wait_seconds,
        )
        if resp.status_code != 401:
            await self._after_call(sid, method, resp, backend, stream, preparatory)
            return resp
        if stream:
            await resp.aclose()
        data = await self._prepare(sid, backend, rejected=tokens.access, reading=reading)
        tokens = _tokens(data, backend)
        assert tokens is not None  # noqa: S101
        resp = await self._send(
            backend,
            tokens,
            method,
            path,
            json,
            params,
            probe,
            content,
            content_type,
            stream,
            headers,
            wait_seconds,
        )
        if resp.status_code == 401:
            if stream:
                await resp.aclose()
            if backend == "eds":
                # Свежий токен EDS отвергнут: сбой EDS (секреты), а не конец сессии Платформы. Токен
                # сбрасывается, новый обмен — не раньше паузы.
                await self._pause_eds(sid, denied=False, seconds=ERP_RETRY_SECONDS)
                raise backend_unavailable("eds", "access_rejected")
            await self.store.delete(sid)
            raise session_expired()
        await self._after_call(sid, method, resp, backend, stream, preparatory)
        return resp

    async def _after_call(
        self,
        sid: str,
        method: str,
        resp: httpx.Response,
        backend: Backend,
        stream: bool,
        preparatory: bool,
    ) -> None:
        """A read the backend put off is an error with the wait (a write keeps its own 429: those
        are limits of the action itself). After a write of this request it is handed back as it is:
        the action is done. A write makes the kept project documents stale."""
        if method != "GET":
            note_write(resp.status_code, preparatory=preparatory)
            await drop_kept_documents(self.redis, sid)
        elif resp.status_code == 429:
            if write_done():
                note_read_put_off()
                return
            if stream:
                await resp.aread()  # the reason is in the body; reading it also closes the stream
            raise throttled(backend, resp)

    # --- профиль и пароль -------------------------------------------------------------------------

    async def sync_profile(self, sid: str, data: SessionData) -> SessionData:
        """Перечитать профиль CRM (роли, доступ, блокировка), если снимок старше минуты.

        CRM недоступен — работаем по снимку. Ролей Платформы больше нет — сессия закрывается.
        """
        if now() - data.profile_checked_at < PROFILE_TTL_SECONDS:
            return data
        try:
            resp = await self.call(sid, "crm", "GET", "/api/v1/me")
        except PlatformError as exc:
            if exc.status_code == 503:
                return data
            raise
        if resp.status_code != 200:
            log.warning("profile_sync_failed", status=resp.status_code)
            return data
        profile: dict[str, Any] = resp.json()
        if not roles_of(profile):
            await self.logout(sid)
            raise PlatformError(
                "NO_PLATFORM_ROLE",
                "Вам не назначена роль Платформы. Обратитесь к администратору.",
                status_code=403,
                clear_session=True,
            )

        def apply(d: SessionData) -> None:
            _apply_profile(d, profile)

        updated = await self.store.update(sid, apply)
        if updated is None:
            raise session_expired()
        return updated

    async def apply_profile(self, sid: str, profile: dict[str, Any]) -> SessionData:
        """Записать в сессию свежий профиль CRM (ответ `PATCH /me`, `PUT /me/avatar` и т. п.)."""
        updated = await self.store.update(sid, lambda d: _apply_profile(d, profile))
        if updated is None:
            raise session_expired()
        return updated

    async def set_language(self, sid: str, language: Language) -> None:
        """Язык хранит CRM (`PATCH /api/v1/me`); в сессии — копия до следующего чтения профиля."""
        resp = await self.call(sid, "crm", "PATCH", "/api/v1/me", json={"language": language})
        if resp.status_code != 200:
            raise from_backend("crm", resp)
        await self.store.update(sid, lambda d: setattr(d, "language", language))

    async def change_password(self, sid: str, current: str, new: str) -> None:
        """Смена своего пароля. Всё — под блокировкой сессии: CRM закрывает прежние токены и
        выдаёт новую пару, которую нужно записать в Redis до того, как параллельный запрос (вторая
        вкладка) возьмёт из сессии старый access и по отвергнутому refresh убьёт сессию. Сбой записи
        в Redis после ответа CRM оставляет пароль уже сменённым, а сессию — закрытой: сотрудник
        входит заново."""
        async with self.store.lock(sid):
            data = await self._load(sid)
            if self._stale(data.crm, None):
                await self._refresh(sid, data, "crm")
            resp = await self._send(
                "crm",
                data.crm,
                "POST",
                "/api/v1/auth/change-password",
                {"current_password": current, "new_password": new},
                None,
                False,
                None,
                None,
                False,
                None,
            )
            if resp.status_code == 401:
                await self.store.delete(sid)
                raise session_expired()
            if resp.status_code != 200:
                if resp.status_code == 422 and backend_reason(resp) == "wrong_password":
                    raise PlatformError(
                        "WRONG_PASSWORD",
                        "Текущий пароль указан неверно.",
                        status_code=422,
                        source="crm",
                        details={"fields": ["current_password"]},
                    )
                err = from_backend("crm", resp)
                if resp.status_code == 422:
                    err.body.details = {**(err.body.details or {}), "fields": _failed_fields(resp)}
                raise err
            # CRM закрыла прежние токены и выдала этой сессии новую пару: заменяем её в Redis.
            tokens = CrmClient.tokens(resp)
            if tokens.refresh is None:
                raise backend_unavailable("crm", "no_refresh_cookie")
            data.crm = BackendTokens(
                access=tokens.access, access_exp=now() + tokens.expires_in, refresh=tokens.refresh
            )
            _clear_must_change(data)
            await self.store.save(sid, data)


def _tokens(data: SessionData, backend: Backend) -> BackendTokens | None:
    return {"crm": data.crm, "erp": data.erp, "eds": data.eds}[backend]


def _clear_must_change(data: SessionData) -> None:
    data.must_change_password = False


def _failed_fields(resp: httpx.Response) -> list[str]:
    try:
        field = resp.json()["details"]["field"]
    except (ValueError, KeyError, TypeError):
        return []
    return [field] if isinstance(field, str) else []


def _language(profile: dict[str, Any]) -> Language:
    """Язык интерфейса из профиля CRM (`users.language`, CRM-01b); нет или неизвестен — `ru`."""
    value = profile.get("language")
    return value if value in ("ru", "uz", "en") else "ru"


def _avatar_version(profile: dict[str, Any]) -> int | None:
    value = profile.get("avatar_version")
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def personal_of(profile: dict[str, Any]) -> SessionPersonal:
    """Личная строка из `/me` CRM (`personal_access`) — единственный источник прав (ADR-0033 п. 2).
    Нет поля, `null` или строка не читается — пустая строка: закрыто, как в CRM (человек без строки
    прав не имеет; строку создаёт и выдача наборов, и перенос). Права по наборам остаются только у
    сессии, созданной до выкладки (нет атрибута `personal`), и до первого обновления профиля."""
    raw = profile.get("personal_access")
    if raw is None:
        return SessionPersonal()
    try:
        return SessionPersonal.model_validate(raw)
    except ValueError:
        log.warning("personal_access_unreadable")
        return SessionPersonal()


def roles_of(profile: dict[str, Any]) -> list[SessionRole]:
    """Роли Платформы из `/me` CRM (`platform_role_refs` с матрицами, R-2). Битая запись не роняет
    вход: такая роль пропускается (права всё равно решает CRM)."""
    roles: list[SessionRole] = []
    for raw in profile.get("platform_role_refs") or []:
        if not isinstance(raw, dict):
            continue
        try:
            roles.append(SessionRole.model_validate(raw))
        except ValueError:
            log.warning("platform_role_unreadable")
    return roles


_WHATS_NEW = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _whats_new(profile: dict[str, Any], key: str) -> str | None:
    """Отметка «Что нового» из профиля CRM (W-REL): дата записи или None (нет поля, не дата)."""
    value = profile.get(key)
    return value if isinstance(value, str) and _WHATS_NEW.match(value) else None


def test_scope(
    method: str, params: dict[str, Any] | None, show_test: bool
) -> dict[str, Any] | None:
    """ТЕСТ-2: тестовые компании в чтении бэкендов решает профиль сотрудника, а не строка запроса.

    Включено «Показывать тестовые» — запросу без `test` добавляется `test=all` (чтению, а также
    отметке «прочитано» в уведомлениях: она видит те же строки); выключено —
    `test=all` из запроса отбрасывается (`test=only` остаётся: вкладка «Тестовые» у контрагентов,
    её параметр ставят только маршруты, которые его объявляют)."""
    current = (params or {}).get("test")
    if show_test and not current:
        return {**(params or {}), "test": "all"}
    if not show_test and current == "all":
        return {key: value for key, value in (params or {}).items() if key != "test"}
    return params


def _apply_profile(data: SessionData, profile: dict[str, Any]) -> None:
    roles = roles_of(profile)
    access = list(profile.get("platform_access") or ["crm"])
    data.name = str(profile.get("full_name") or data.name)
    data.position = profile.get("position") or None
    data.avatar_version = _avatar_version(profile)
    data.onboarding_done = bool(profile.get("onboarding_done", True))
    data.is_owner = bool(profile.get("is_platform_owner"))
    data.show_test = bool(profile.get("show_test"))
    data.whats_new_shown = _whats_new(profile, "whats_new_shown")
    data.whats_new_read = _whats_new(profile, "whats_new_read")
    data.language = _language(profile)
    data.roles = roles
    data.personal = personal_of(profile)
    data.platform_access = access
    data.must_change_password = bool(profile.get("must_change_password"))
    data.profile_checked_at = now()
    if "erp" not in access:
        data.erp, data.erp_state = None, "not_applicable"
    elif data.erp_state == "not_applicable":
        data.erp_state, data.erp_next_try = "unavailable", 0.0

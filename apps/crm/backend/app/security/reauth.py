"""Повторный ввод пароля (re-auth) и счётчики неудач входа (SPEC §11, ADR-0005).

Без счётчика re-auth — обход lockout: укравший сессию перебирает пароль через «Сменить пароль»
или «Токен бота». Здесь одно правило для входа и для re-auth: тот же порог и длительность
блокировки (`Settings.login_*`), общая отметка `locked_until`.

Wrong passwords (`failed_logins`) and wrong second factor codes (`failed_codes`) are counted
apart, each up to the same threshold, and a proof clears only failures of its own kind
(SEC-CRM-3). `failed_logins` is cleared where a session is issued, by an administrator, or by a
password change or reset that really happened (SEC-CRM-2). `failed_codes` is cleared by a right
code, by an administrator's factor reset, and by the lock it fires.

Функции меняют счётчики объекта `User`; вызывающий коммитит транзакцию и только потом
бросает возвращённую ошибку (иначе счётчик откатится вместе с ошибкой).
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

import structlog

from app.domain.errors import AccountLockedError, DomainError, Reason, ValidationFailedError
from app.models.auth import User
from app.security.passwords import verify_password

logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class LockoutPolicy:
    max_failures: int = 10
    lockout_minutes: int = 15


def is_locked(user: User, now: datetime) -> bool:
    return user.locked_until is not None and user.locked_until > now


def locked_error(user: User) -> AccountLockedError:
    until = user.locked_until.isoformat() if user.locked_until is not None else None
    return AccountLockedError("account locked", until=until)


def register_failure(user: User, now: datetime, policy: LockoutPolicy) -> bool:
    """Учесть неверный пароль; True — порог достигнут и аккаунт заблокирован."""
    user.failed_logins += 1
    if user.failed_logins < policy.max_failures:
        return False
    user.failed_logins = 0
    _lock(user, now, policy)
    return True


def register_code_failure(user: User, now: datetime, policy: LockoutPolicy) -> bool:
    """Count a wrong second factor code; True: the threshold is reached, the account is locked."""
    user.failed_codes += 1
    if user.failed_codes < policy.max_failures:
        return False
    user.failed_codes = 0
    _lock(user, now, policy)
    return True


def _lock(user: User, now: datetime, policy: LockoutPolicy) -> None:
    user.locked_until = now + timedelta(minutes=policy.lockout_minutes)
    logger.warning("account_locked", user_id=user.id)


def check(
    user: User, password: str, now: datetime, policy: LockoutPolicy, *, field: str = "password"
) -> DomainError | None:
    """Проверить пароль для re-auth. `None` — верно (счётчик не меняется), иначе ошибка к броску.

    Заблокированный аккаунт — 423 до проверки пароля (верный пароль не снимает блокировку).
    """
    if is_locked(user, now):
        return locked_error(user)
    if verify_password(user.password_hash, password):
        return None
    if register_failure(user, now, policy):
        return locked_error(user)
    return ValidationFailedError("password is wrong", reason=Reason.WRONG_PASSWORD, field=field)

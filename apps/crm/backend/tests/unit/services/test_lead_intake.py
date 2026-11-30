"""Антиспам формы «Запрос» в сервисе (M3-CRM-05): до БД — honeypot, токен, окно по IP."""

from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest

from app.domain.errors import RateLimitedError, ValidationFailedError
from app.domain.web_form import SlidingWindowLimiter, issue_form_token
from app.schemas.lead_intake import WebLeadIn
from app.schemas.settings import AppSettings
from app.services.lead_intake import LeadIntakeService

KEY = b"unit-form-key"
NOW = datetime(2026, 10, 13, 12, 0, tzinfo=UTC)


class _Settings:
    def __init__(self, cfg: AppSettings | None = None) -> None:
        self.cfg = cfg or AppSettings()

    async def get(self) -> AppSettings:
        return self.cfg


class _NoDb:
    """Сессии не должны понадобиться: до них доходит только прошедший проверки запрос."""

    def __call__(self) -> Any:
        raise AssertionError("database must not be touched")


def service(limiter: SlidingWindowLimiter | None = None, **cfg: Any) -> LeadIntakeService:
    settings = AppSettings(web_form=cfg) if cfg else AppSettings()
    return LeadIntakeService(cast(Any, _NoDb()), cast(Any, _Settings(settings)), KEY, limiter)


def body(**patch: Any) -> WebLeadIn:
    base: dict[str, Any] = {
        "name": "Алишер",
        "phone": "+998901234567",
        "text": "Нужна интеграция",
        "form_token": issue_form_token(KEY, NOW - timedelta(seconds=30)),
        "consent": True,
    }
    base.update(patch)
    return WebLeadIn(**base)


async def test_honeypot_is_silently_dropped() -> None:
    assert await service().create_web(body(website="http://spam"), "1.1.1.1", NOW) is None


@pytest.mark.parametrize(
    ("token", "reason"),
    [
        ("garbage", "form_token_invalid"),
        (issue_form_token(b"other", NOW - timedelta(seconds=30)), "form_token_invalid"),
        (issue_form_token(KEY, NOW), "form_too_fast"),
        (issue_form_token(KEY, NOW - timedelta(hours=2)), "form_token_expired"),
    ],
)
async def test_bad_tokens_are_422_with_reason(token: str, reason: str) -> None:
    with pytest.raises(ValidationFailedError) as info:
        await service().create_web(body(form_token=token), "1.1.1.1", NOW)
    assert info.value.details == {"reason": reason, "field": "form_token"}


async def test_rate_limit_per_ip_from_settings() -> None:
    limiter = SlidingWindowLimiter(limit=100, window_s=3600)
    svc = service(limiter, rate_limit_per_hour=2)
    # Два валидных запроса «съедают» окно и доходят до БД (здесь она запрещена — AssertionError).
    for _ in range(2):
        with pytest.raises(AssertionError, match="database"):
            await svc.create_web(body(), "9.9.9.9", NOW)
    with pytest.raises(RateLimitedError):
        await svc.create_web(body(), "9.9.9.9", NOW + timedelta(seconds=1))
    # Другой адрес — своё окно.
    with pytest.raises(AssertionError, match="database"):
        await svc.create_web(body(), "8.8.8.8", NOW + timedelta(seconds=1))


@pytest.mark.parametrize(
    ("patch", "reason"),
    [
        ({"phone": "abc"}, "invalid_phone"),
        ({"phone": "+998 90 118 90 0"}, "invalid_phone"),
        ({"phone": None, "email": None}, "contact_required"),
        ({"phone": None, "email": "not-an-email"}, "invalid_email"),
    ],
)
async def test_invalid_contact_does_not_spend_rate_limit(
    patch: dict[str, Any], reason: str
) -> None:
    """Опечатка в номере не съедает окно по IP: после трёх ошибок валидный запрос проходит."""
    limiter = SlidingWindowLimiter(limit=100, window_s=3600)
    svc = service(limiter, rate_limit_per_hour=1)
    for _ in range(3):
        with pytest.raises(ValidationFailedError) as info:
            await svc.create_web(body(**patch), "6.6.6.6", NOW)
        assert info.value.details["reason"] == reason
    with pytest.raises(AssertionError, match="database"):
        await svc.create_web(body(), "6.6.6.6", NOW)


async def test_bad_token_wins_over_bad_phone() -> None:
    """Order of checks is token → contact → rate: a bad token is reported even with a bad phone."""
    with pytest.raises(ValidationFailedError) as info:
        await service().create_web(body(form_token="garbage", phone="abc"), "1.1.1.1", NOW)
    assert info.value.details == {"reason": "form_token_invalid", "field": "form_token"}


async def test_form_token_response_uses_settings() -> None:
    token = await service(token_ttl_minutes=15, min_fill_seconds=5).form_token(NOW)
    assert token.expires_at == NOW + timedelta(minutes=15)
    assert token.min_fill_seconds == 5
    assert token.token == issue_form_token(KEY, NOW)


async def test_invalid_phone_is_a_field_error() -> None:
    with pytest.raises(ValidationFailedError) as info:
        await service().create_web(body(phone="abc"), "1.1.1.1", NOW)
    assert info.value.details == {"reason": "invalid_phone", "field": "phone"}


@pytest.mark.parametrize("patch", [{"consent": False}, {}])
async def test_consent_is_required_before_antispam(patch: dict[str, Any]) -> None:
    """Q-12: без `consent: true` — 422 `consent_required`; окно по IP при этом не расходуется."""
    limiter = SlidingWindowLimiter(limit=100, window_s=3600)
    svc = service(limiter, rate_limit_per_hour=1)
    payload = body().model_dump() | patch
    if not patch:
        payload.pop("consent")
    with pytest.raises(ValidationFailedError) as info:
        await svc.create_web(WebLeadIn(**payload), "7.7.7.7", NOW)
    assert info.value.details == {"reason": "consent_required", "field": "consent"}
    # Галочка забыта — лимит адреса цел: валидный запрос доходит до БД.
    with pytest.raises(AssertionError, match="database"):
        await svc.create_web(body(), "7.7.7.7", NOW)


async def test_honeypot_wins_over_missing_consent() -> None:
    """Бот, заполнивший ловушку, получает «принято», а не подсказку про согласие."""
    assert await service().create_web(body(website="x", consent=False), "1.1.1.1", NOW) is None


@pytest.mark.parametrize(
    ("cfg", "patch"),
    [
        ({"require_email": True}, {"email": None}),
        ({"require_email": True}, {"email": None, "reply_to": "telegram"}),
        ({}, {"email": None, "reply_to": "email"}),
    ],
)
async def test_email_required_by_setting_or_by_the_email_choice(
    cfg: dict[str, Any], patch: dict[str, Any]
) -> None:
    with pytest.raises(ValidationFailedError) as info:
        await service(**cfg).create_web(body(**patch), "1.1.1.1", NOW)
    assert info.value.details == {"reason": "email_required", "field": "email"}


async def test_email_is_optional_while_the_setting_is_off() -> None:
    """Default `require_email=False`: a phone-only request still reaches the database."""
    with pytest.raises(AssertionError, match="database"):
        await service().create_web(body(email=None), "1.1.1.1", NOW)

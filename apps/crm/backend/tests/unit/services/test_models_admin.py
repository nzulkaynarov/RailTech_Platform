"""Смена модели роли из CRM (ADR-0020): параметры, ключ только в LiteLLM, замена deployment.

LiteLLM — подставной HTTP (respx), реальные провайдеры не вызываются.
"""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from pydantic import AnyHttpUrl, SecretStr
from structlog.testing import capture_logs

from app.domain.errors import (
    ConflictError,
    NotFoundError,
    UpstreamUnavailableError,
    ValidationFailedError,
)
from app.integrations.litellm_admin import LiteLLMAdmin, env_keys, load_defaults
from app.schemas.settings import AppSettings
from app.security.principal import Principal
from app.services import models_admin
from app.services.models_admin import ModelChange, ModelsAdminService, build_params, validate

SEED = Path(__file__).resolve().parents[4] / "infra" / "litellm.models.yaml"
BASE = "http://litellm.invalid:4000"
ADMIN = Principal(user_id=1, full_name="Админ", roles=("admin",))
DEFAULTS = load_defaults(SEED)
FAKE_KEY = "sk-ant-fake-crm-key-4321"


def test_seed_file_defines_all_roles_with_env_keys() -> None:
    assert set(DEFAULTS) == {
        "dialog-model",
        "qualifier-model",
        "judge-model",
        "fallback-model",
        "embed-model",
    }
    assert env_keys(DEFAULTS) == {
        "anthropic": "os.environ/ANTHROPIC_API_KEY",
        "gemini": "os.environ/GEMINI_API_KEY",
    }


@pytest.mark.parametrize(
    ("change", "field"),
    [
        (ModelChange("mistral", "x"), "provider"),
        (ModelChange("anthropic", "bad model id"), "model"),
        (ModelChange("anthropic", ""), "model"),
        (ModelChange("anthropic", "anthropic/"), "model"),
        (ModelChange("anthropic", "../etc/passwd"), "model"),
        (ModelChange("anthropic", "claude-x;drop"), "model"),
        (ModelChange("anthropic", "openai/gpt-x"), "model"),  # префикс другого провайдера
        (ModelChange("openai", "anthropic/claude-x"), "model"),
        (ModelChange("anthropic", "anthropic/openai/gpt-x"), "model"),
        (ModelChange("anthropic", "claude-x", api_base="ftp://x"), "api_base"),
        (ModelChange("anthropic", "claude-x", api_key="short"), "api_key"),
    ],
)
def test_validate_rejects(change: ModelChange, field: str) -> None:
    with pytest.raises(ValidationFailedError) as exc:
        validate(change)
    assert exc.value.details["field"] == field


@pytest.mark.parametrize(
    ("provider", "typed", "expected"),
    [
        ("anthropic", "claude-haiku-5-5", "claude-haiku-5-5"),
        ("anthropic", "anthropic/claude-haiku-5-5", "claude-haiku-5-5"),  # то, что показывал экран
        ("anthropic", "  anthropic/claude-haiku-5-5  ", "claude-haiku-5-5"),
        ("anthropic", "Anthropic/claude-haiku-5-5", "claude-haiku-5-5"),
        ("gemini", "gemini/gemini-3.8-flash", "gemini-3.8-flash"),
        ("openai", "ft:gpt-x:org::id", "ft:gpt-x:org::id"),
        ("openai", "gemini", "gemini"),  # имя, совпавшее с провайдером, без «/» — просто имя
    ],
)
def test_validate_normalizes_model_in_one_place(provider: str, typed: str, expected: str) -> None:
    checked = validate(ModelChange(provider, typed, api_key=FAKE_KEY))
    assert checked.model == expected
    assert checked.provider == provider
    assert checked.api_key == FAKE_KEY


def test_validate_error_names_model_field_without_secrets() -> None:
    with pytest.raises(ValidationFailedError) as exc:
        validate(ModelChange("openai", "anthropic/claude-x", api_key=FAKE_KEY))
    assert exc.value.details == {"field": "model"}
    assert FAKE_KEY not in str(exc.value)


def test_build_params_same_model_keeps_flags_and_common_params() -> None:
    params, info = build_params(
        "dialog-model",
        ModelChange("anthropic", "claude-sonnet-5-5", api_key=FAKE_KEY),
        DEFAULTS,
    )
    assert params["model"] == "anthropic/claude-sonnet-5-5"
    assert params["api_key"] == FAKE_KEY
    assert params["timeout"] == 20
    assert params["reasoning_effort"] == "low"
    assert info["supports_adaptive_thinking"] is True


def test_build_params_other_provider_with_crm_key() -> None:
    params, info = build_params(
        "dialog-model",
        ModelChange("openai", "gpt-x", api_key=FAKE_KEY, api_base="https://example.invalid/v1"),
        DEFAULTS,
    )
    assert params["model"] == "openai/gpt-x"
    assert params["api_key"] == FAKE_KEY
    assert params["api_base"] == "https://example.invalid/v1"
    assert info == {}  # флаги claude не переносятся на чужую модель


def test_build_params_requires_a_key() -> None:
    with pytest.raises(ValidationFailedError) as exc:
        build_params("dialog-model", ModelChange("openai", "gpt-x"), DEFAULTS)
    assert exc.value.details["field"] == "api_key"


def _info(*items: tuple[str, str, str, bool], api_base: str | None = None) -> dict[str, Any]:
    address = {"api_base": api_base} if api_base else {}
    return {
        "data": [
            {
                "model_name": alias,
                "litellm_params": {"model": model, **address},
                "model_info": {"id": mid, "db_model": in_db},
            }
            for mid, alias, model, in_db in items
        ]
    }


class _Recorder:
    def __init__(self) -> None:
        self.invalidated = 0
        self.audits: list[dict[str, Any]] = []


class _Settings:
    """Настройки в памяти: `SettingsService.merge_map` без БД; запоминает записанное."""

    def __init__(self, broken: bool = False) -> None:
        self.current = AppSettings()
        self.writes: list[tuple[str, str, dict[str, Any]]] = []
        self.broken = broken

    async def get(self) -> AppSettings:
        return self.current

    async def merge_map(
        self, key: str, field: str, entries: dict[str, Any], user_id: int | None
    ) -> None:
        if self.broken:
            raise RuntimeError("db down")
        self.writes.append((key, field, entries))
        section = getattr(self.current, key)
        data = section.model_dump(mode="json")
        data[field] = {**data[field], **entries}
        self.current = self.current.model_copy(update={key: type(section).model_validate(data)})


def _service(
    rec: _Recorder, monkeypatch: pytest.MonkeyPatch, settings: _Settings | None = None
) -> ModelsAdminService:
    service = ModelsAdminService(
        sessions=None,  # type: ignore[arg-type]  # БД не нужна: re-auth и аудит подменены
        admin=LiteLLMAdmin(AnyHttpUrl(BASE), SecretStr("sk-master-test")),
        defaults=DEFAULTS,
        invalidate=lambda: setattr(rec, "invalidated", rec.invalidated + 1),
        new_id=lambda alias: f"rt-{alias}-new",
        settings_service=settings,  # type: ignore[arg-type]  # подставной: только get и update
    )

    async def no_reauth(_: int, __: str) -> None:
        return None

    async def record(*args: Any, **kwargs: Any) -> None:
        rec.audits.append({"args": args, "kwargs": kwargs})

    monkeypatch.setattr(service, "_reauth", no_reauth)
    monkeypatch.setattr(service, "_audit", record)
    return service


@respx.mock
async def test_change_creates_new_then_deletes_old(monkeypatch: pytest.MonkeyPatch) -> None:
    rec = _Recorder()
    service = _service(rec, monkeypatch)
    respx.get(f"{BASE}/model/info").mock(
        httpx.Response(
            200, json=_info(("rt-old", "dialog-model", "anthropic/claude-sonnet-5-5", True))
        )
    )
    new = respx.post(f"{BASE}/model/new").mock(httpx.Response(200, json={"model_id": "x"}))
    delete = respx.post(f"{BASE}/model/delete").mock(httpx.Response(200, json={}))

    out = await service.change(
        ADMIN, "dialog-model", ModelChange("openai", "gpt-x", api_key=FAKE_KEY), "pw"
    )

    sent = json.loads(new.calls.last.request.content)
    assert sent["model_name"] == "dialog-model"
    assert sent["model_info"]["id"] == "rt-dialog-model-new"
    assert sent["litellm_params"]["api_key"] == FAKE_KEY  # ключ уходит только в LiteLLM
    assert json.loads(delete.calls.last.request.content) == {"id": "rt-old"}
    assert new.calls.last.request.headers["authorization"] == "Bearer sk-master-test"
    assert rec.invalidated == 1
    assert out.quality_check_recommended is True
    assert out.reindex_required is False
    assert (out.provider, out.model, out.key_source) == ("openai", "gpt-x", "crm")


@respx.mock
async def test_change_accepts_model_with_provider_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    """Значение `anthropic/claude-…`, с экрана принимается и не удваивает префикс."""
    rec = _Recorder()
    service = _service(rec, monkeypatch)
    respx.get(f"{BASE}/model/info").mock(
        httpx.Response(
            200, json=_info(("rt-old", "dialog-model", "anthropic/claude-haiku-5-5", True))
        )
    )
    new = respx.post(f"{BASE}/model/new").mock(httpx.Response(200, json={"model_id": "x"}))
    respx.post(f"{BASE}/model/delete").mock(httpx.Response(200, json={}))

    out = await service.change(
        ADMIN,
        "dialog-model",
        ModelChange("anthropic", "anthropic/claude-haiku-5-5", api_key=FAKE_KEY),
        "pw",
    )

    assert json.loads(new.calls.last.request.content)["litellm_params"]["model"] == (
        "anthropic/claude-haiku-5-5"
    )
    assert (out.provider, out.model) == ("anthropic", "claude-haiku-5-5")


@respx.mock
async def test_embed_change_requires_reindex(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service(_Recorder(), monkeypatch)
    respx.get(f"{BASE}/model/info").mock(
        httpx.Response(200, json=_info(("rt-e", "embed-model", "gemini/gemini-embedding-2", True)))
    )
    respx.post(f"{BASE}/model/new").mock(httpx.Response(200, json={}))
    respx.post(f"{BASE}/model/delete").mock(httpx.Response(200, json={}))
    out = await service.change(
        ADMIN, "embed-model", ModelChange("openai", "text-embedding-x", api_key=FAKE_KEY), "pw"
    )
    assert out.reindex_required is True


@respx.mock
async def test_change_refuses_alias_still_in_config(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service(_Recorder(), monkeypatch)
    respx.get(f"{BASE}/model/info").mock(
        httpx.Response(
            200, json=_info(("cfg", "dialog-model", "anthropic/claude-sonnet-5-5", False))
        )
    )
    new = respx.post(f"{BASE}/model/new")
    with pytest.raises(ConflictError):
        await service.change(ADMIN, "dialog-model", ModelChange("anthropic", "claude-x"), "pw")
    assert not new.called


@respx.mock
async def test_litellm_error_hides_key(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service(_Recorder(), monkeypatch)
    respx.get(f"{BASE}/model/info").mock(httpx.Response(200, json=_info()))
    respx.post(f"{BASE}/model/new").mock(
        httpx.Response(400, json={"error": {"message": f"bad key {FAKE_KEY}"}})
    )
    with pytest.raises(UpstreamUnavailableError) as exc:
        await service.change(
            ADMIN, "dialog-model", ModelChange("openai", "gpt-x", api_key=FAKE_KEY), "pw"
        )
    assert FAKE_KEY not in str(exc.value.details)


async def test_unknown_alias_is_404(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service(_Recorder(), monkeypatch)
    with pytest.raises(NotFoundError):
        await service.change(ADMIN, "nope", ModelChange("anthropic", "claude-x"), "pw")


@respx.mock
async def test_reset_restores_default(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service(_Recorder(), monkeypatch)
    respx.get(f"{BASE}/model/info").mock(
        httpx.Response(200, json=_info(("rt-x", "qualifier-model", "openai/gpt-x", True)))
    )
    new = respx.post(f"{BASE}/model/new").mock(httpx.Response(200, json={}))
    respx.post(f"{BASE}/model/delete").mock(httpx.Response(200, json={}))
    out = await service.reset(ADMIN, "qualifier-model", "pw")
    sent = json.loads(new.calls.last.request.content)
    assert sent["litellm_params"] == DEFAULTS["qualifier-model"].litellm_params
    assert sent["model_info"]["supports_adaptive_thinking"] is True
    assert out.key_source == "env"


@respx.mock
async def test_seed_creates_only_missing_aliases(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service(_Recorder(), monkeypatch)
    respx.get(f"{BASE}/model/info").mock(
        httpx.Response(
            200,
            json=_info(
                ("a", "dialog-model", "openai/gpt-x", True),
                ("b", "qualifier-model", "anthropic/claude-haiku-5-5", True),
                ("c", "judge-model", "anthropic/claude-sonnet-5-5", False),
            ),
        )
    )
    new = respx.post(f"{BASE}/model/new").mock(httpx.Response(200, json={}))
    created = await service.seed()
    assert created == ["fallback-model", "embed-model"]
    names = [json.loads(c.request.content)["model_name"] for c in new.calls]
    assert names == ["fallback-model", "embed-model"]


def test_providers_match_schema() -> None:
    from typing import get_args

    from app.schemas.spend import ModelChangeIn

    assert get_args(ModelChangeIn.model_fields["provider"].annotation) == models_admin.PROVIDERS


@respx.mock
async def test_change_remembers_key_mask_but_never_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Маска ключа (источник, последние 4 символа) для экрана «Модели ИИ»; сам ключ не хранится."""
    settings = _Settings()
    service = _service(_Recorder(), monkeypatch, settings)
    respx.get(f"{BASE}/model/info").mock(
        httpx.Response(
            200, json=_info(("rt-old", "dialog-model", "anthropic/claude-sonnet-5-5", True))
        )
    )
    respx.post(f"{BASE}/model/new").mock(httpx.Response(200, json={}))
    respx.post(f"{BASE}/model/delete").mock(httpx.Response(200, json={}))

    await service.change(
        ADMIN, "dialog-model", ModelChange("openai", "gpt-x", api_key=FAKE_KEY), "pw"
    )

    mask = settings.current.integrations.model_keys["dialog-model"]
    assert (mask.source, mask.last4) == ("crm", FAKE_KEY[-4:])
    assert FAKE_KEY not in json.dumps(settings.writes, default=str)
    assert [(key, field) for key, field, _ in settings.writes] == [
        ("integrations", "model_keys")
    ] * 1
    assert FAKE_KEY not in settings.current.model_dump_json()


@respx.mock
async def test_reset_marks_key_as_from_server_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _Settings()
    service = _service(_Recorder(), monkeypatch, settings)
    respx.get(f"{BASE}/model/info").mock(
        httpx.Response(200, json=_info(("rt-x", "qualifier-model", "openai/gpt-x", True)))
    )
    respx.post(f"{BASE}/model/new").mock(httpx.Response(200, json={}))
    respx.post(f"{BASE}/model/delete").mock(httpx.Response(200, json={}))

    await service.reset(ADMIN, "qualifier-model", "pw")

    mask = settings.current.integrations.model_keys["qualifier-model"]
    assert (mask.source, mask.last4) == ("env", None)


@respx.mock
async def test_mask_write_failure_does_not_fail_a_done_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Модель уже сменена: сбой записи маски — предупреждение в журнале без ключа, не 500."""
    settings = _Settings(broken=True)
    service = _service(_Recorder(), monkeypatch, settings)
    respx.get(f"{BASE}/model/info").mock(
        httpx.Response(
            200, json=_info(("rt-old", "dialog-model", "anthropic/claude-sonnet-5-5", True))
        )
    )
    respx.post(f"{BASE}/model/new").mock(httpx.Response(200, json={}))
    respx.post(f"{BASE}/model/delete").mock(httpx.Response(200, json={}))

    with capture_logs() as logs:
        out = await service.change(
            ADMIN, "dialog-model", ModelChange("openai", "gpt-x", api_key=FAKE_KEY), "pw"
        )

    assert (out.provider, out.model, out.key_source) == ("openai", "gpt-x", "crm")
    warnings = [e for e in logs if e["event"] == "model_key_mask_not_saved"]
    assert len(warnings) == 1
    assert warnings[0]["log_level"] == "warning"
    assert FAKE_KEY not in str(logs)


# --- ключ провайдера для всех его ролей: одна операция (W15-H3) -----------------------------------


def _provider_service(
    rec: _Recorder, monkeypatch: pytest.MonkeyPatch, settings: _Settings | None = None
) -> tuple[ModelsAdminService, dict[str, int]]:
    service = _service(rec, monkeypatch, settings)
    counts = {"reauth": 0}

    async def reauth(_: int, __: str) -> None:
        counts["reauth"] += 1

    async def audit_provider(*args: Any, **kwargs: Any) -> None:
        rec.audits.append({"provider_key": args})

    monkeypatch.setattr(service, "_reauth", reauth)
    monkeypatch.setattr(service, "_audit_provider_key", audit_provider)
    service._retry_pause_s = 0.0
    return service, counts


ROLES = _info(
    ("rt-dialog", "dialog-model", "anthropic/claude-sonnet-5-5", True),
    ("rt-qual", "qualifier-model", "anthropic/claude-haiku-5-5", True),
    ("rt-fallback", "fallback-model", "gemini/gemini-3.8-flash", True),
)


@respx.mock
async def test_provider_key_applies_to_every_role_of_the_provider_with_one_password_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _Recorder()
    settings = _Settings()
    service, counts = _provider_service(rec, monkeypatch, settings)
    respx.get(f"{BASE}/model/info").mock(httpx.Response(200, json=ROLES))
    new = respx.post(f"{BASE}/model/new").mock(httpx.Response(200, json={}))
    delete = respx.post(f"{BASE}/model/delete").mock(httpx.Response(200, json={}))

    outcomes = await service.change_provider_key(ADMIN, "anthropic", FAKE_KEY, "pw")

    assert counts["reauth"] == 1  # один пароль на всю операцию
    assert sorted(o.alias for o in outcomes) == ["dialog-model", "qualifier-model"]
    created = [json.loads(c.request.content) for c in new.calls]
    assert {c["model_name"] for c in created} == {"dialog-model", "qualifier-model"}
    assert {c["litellm_params"]["api_key"] for c in created} == {FAKE_KEY}
    assert {c["litellm_params"]["model"] for c in created} == {
        "anthropic/claude-sonnet-5-5",
        "anthropic/claude-haiku-5-5",
    }  # модели ролей не меняются, меняется только ключ
    assert sorted(json.loads(c.request.content)["id"] for c in delete.calls) == [
        "rt-dialog",
        "rt-qual",
    ]
    assert rec.invalidated == 1
    assert len(rec.audits) == 1  # одна запись аудита на всю операцию
    # маски ключей — одной записью настроек на все роли; сам ключ нигде не сохраняется
    assert len(settings.writes) == 1
    masks = settings.writes[0][2]
    assert set(masks) == {"dialog-model", "qualifier-model"}
    assert {m["last4"] for m in masks.values()} == {FAKE_KEY[-4:]}
    assert FAKE_KEY not in json.dumps(settings.writes)


@respx.mock
async def test_provider_key_failure_midway_leaves_old_deployments_in_place(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Частичного применения нет: сбой на второй роли — созданное откатывается, старое цело."""
    service, _ = _provider_service(_Recorder(), monkeypatch)
    respx.get(f"{BASE}/model/info").mock(httpx.Response(200, json=ROLES))
    respx.post(f"{BASE}/model/new").mock(
        side_effect=[httpx.Response(200, json={}), httpx.Response(500, json={"error": "boom"})]
    )
    delete = respx.post(f"{BASE}/model/delete").mock(httpx.Response(200, json={}))

    with pytest.raises(UpstreamUnavailableError):
        await service.change_provider_key(ADMIN, "anthropic", FAKE_KEY, "pw")

    deleted = [json.loads(c.request.content)["id"] for c in delete.calls]
    assert deleted == ["rt-dialog-model-new"]  # откат созданной новой, прежние не тронуты


@respx.mock
async def test_provider_key_validation_and_unknown_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, counts = _provider_service(_Recorder(), monkeypatch)
    respx.get(f"{BASE}/model/info").mock(httpx.Response(200, json=ROLES))
    with pytest.raises(ValidationFailedError) as bad_key:
        await service.change_provider_key(ADMIN, "anthropic", "short", "pw")
    assert bad_key.value.details["field"] == "api_key"
    with pytest.raises(ValidationFailedError) as bad_provider:
        await service.change_provider_key(ADMIN, "mistral", FAKE_KEY, "pw")
    assert bad_provider.value.details["field"] == "provider"
    assert counts["reauth"] == 0  # проверка ввода раньше пароля, лишних блокировок нет
    with pytest.raises(NotFoundError):  # у провайдера нет ролей
        await service.change_provider_key(ADMIN, "openai", FAKE_KEY, "pw")


@respx.mock
async def test_provider_key_refuses_roles_defined_in_litellm_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _provider_service(_Recorder(), monkeypatch)
    respx.get(f"{BASE}/model/info").mock(
        httpx.Response(
            200, json=_info(("cfg", "dialog-model", "anthropic/claude-sonnet-5-5", False))
        )
    )
    new = respx.post(f"{BASE}/model/new").mock(httpx.Response(200, json={}))
    with pytest.raises(ConflictError):
        await service.change_provider_key(ADMIN, "anthropic", FAKE_KEY, "pw")
    assert new.call_count == 0


@respx.mock
async def test_provider_key_is_audited_before_the_old_deployments_go_and_delete_is_retried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _Recorder()
    service, _ = _provider_service(rec, monkeypatch)
    respx.get(f"{BASE}/model/info").mock(httpx.Response(200, json=ROLES))
    respx.post(f"{BASE}/model/new").mock(httpx.Response(200, json={}))
    order: list[str] = []

    def deleted(request: httpx.Request) -> httpx.Response:
        order.append(f"delete:{len(rec.audits)}")  # сколько записей аудита уже было
        return httpx.Response(500) if len(order) == 1 else httpx.Response(200, json={})

    respx.post(f"{BASE}/model/delete").mock(side_effect=deleted)

    await service.change_provider_key(ADMIN, "anthropic", FAKE_KEY, "pw")

    assert order[0] == "delete:1"  # аудит записан до первого удаления
    assert len(order) == 3  # первое удаление упало и повторено, вторая роль — одно


@respx.mock
async def test_provider_key_delete_failure_does_not_stop_the_other_roles_and_still_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ключ уже сменён: не удалившееся прежнее — хвост в журнале, остальные роли доделываются."""
    rec = _Recorder()
    service, _ = _provider_service(rec, monkeypatch)
    service._retry_pause_s = 0.0
    respx.get(f"{BASE}/model/info").mock(httpx.Response(200, json=ROLES))
    respx.post(f"{BASE}/model/new").mock(httpx.Response(200, json={}))

    def delete(request: httpx.Request) -> httpx.Response:
        return (
            httpx.Response(500)
            if json.loads(request.content)["id"] == "rt-dialog"
            else httpx.Response(200, json={})
        )

    deletes = respx.post(f"{BASE}/model/delete").mock(side_effect=delete)

    with capture_logs() as logs:
        out = await service.change_provider_key(ADMIN, "anthropic", FAKE_KEY, "pw")

    assert sorted(o.alias for o in out) == ["dialog-model", "qualifier-model"]
    ids = [json.loads(c.request.content)["id"] for c in deletes.calls]
    assert ids == ["rt-dialog", "rt-dialog", "rt-qual"]  # одна неудачная + повтор, вторая роль цела
    left = [e for e in logs if e["event"] == "provider_key_old_deployments_left"]
    assert [e["ids"] for e in left] == [["rt-dialog"]]
    assert FAKE_KEY not in str(logs)
    assert len(rec.audits) == 1


# --- смена модели без ввода ключа: ключ роли не меняется (AI-KEY-ONE-1) ---


@respx.mock
async def test_change_without_key_keeps_the_key_the_role_already_has(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ключ провайдера сменили в Платформе, потом сменили имя модели: роль не должна молча уйти
    на старый ключ из настроек сервера. Шлюз правит запись на месте, ключ не читается.
    """
    rec = _Recorder()
    settings = _Settings()
    service = _service(rec, monkeypatch, settings)
    await service._remember_key(ADMIN, "dialog-model", "crm", FAKE_KEY)
    respx.get(f"{BASE}/model/info").mock(
        httpx.Response(
            200, json=_info(("rt-crm", "dialog-model", "anthropic/claude-sonnet-5-5", True))
        )
    )
    new = respx.post(f"{BASE}/model/new").mock(httpx.Response(200, json={}))
    delete = respx.post(f"{BASE}/model/delete").mock(httpx.Response(200, json={}))
    patch = respx.patch(f"{BASE}/model/rt-crm/update").mock(httpx.Response(200, json={}))

    out = await service.change(
        ADMIN, "dialog-model", ModelChange("anthropic", "claude-haiku-5-5"), "pw"
    )

    assert (new.call_count, delete.call_count) == (0, 0)
    sent = json.loads(patch.calls.last.request.content)
    assert sent["litellm_params"] == {"model": "anthropic/claude-haiku-5-5"}  # ни ключа, ни env
    assert sent["model_info"]["id"] == "rt-crm"  # без id LiteLLM выдал бы записи новый
    assert sent["model_info"]["input_cost_per_token"] == 0.0000001  # цена новой модели
    assert (out.model, out.key_source) == ("claude-haiku-5-5", "crm")
    assert settings.current.integrations.model_keys["dialog-model"].last4 == FAKE_KEY[-4:]
    assert rec.invalidated == 1
    assert len(rec.audits) == 1


OWN_ADDRESS = "https://gateway.example.invalid/v1"


@respx.mock
async def test_change_without_key_keeps_the_address_and_records_what_is_in_force(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _Recorder()
    service = _service(rec, monkeypatch)
    respx.get(f"{BASE}/model/info").mock(
        httpx.Response(
            200,
            json=_info(("rt-1", "dialog-model", "openai/gpt-old", True), api_base=OWN_ADDRESS),
        )
    )
    patch = respx.patch(f"{BASE}/model/rt-1/update").mock(httpx.Response(200, json={}))

    out = await service.change(
        ADMIN, "dialog-model", ModelChange("openai", "gpt-new", api_base=OWN_ADDRESS), "pw"
    )

    sent = json.loads(patch.calls.last.request.content)
    assert sent["litellm_params"] == {"model": "openai/gpt-new"}  # ни ключа, ни адреса
    assert sent["model_info"] == {
        "id": "rt-1",
        "input_cost_per_token": None,
        "output_cost_per_token": None,
    }
    assert out.key_source == "env"  # из Платформы ключ роли не меняли
    assert rec.audits[0]["args"][3]["api_base"] == OWN_ADDRESS


# Правило: без ввода ключа меняется только имя модели — провайдер и адрес API остаются прежними.
@pytest.mark.parametrize(
    ("model", "current", "change"),
    [
        pytest.param(
            "anthropic/claude-sonnet-5-5",
            None,
            ModelChange("anthropic", "claude-haiku-5-5", api_base=OWN_ADDRESS),
            id="anthropic-address-set",
        ),
        pytest.param(
            "gemini/gemini-3.8-flash",
            None,
            ModelChange("gemini", "gemini-x", api_base=OWN_ADDRESS),
            id="gemini-address-set",
        ),
        pytest.param(
            "openai/gpt-old",
            OWN_ADDRESS,
            ModelChange("openai", "gpt-new", api_base="https://other.example.invalid/v1"),
            id="openai-address-changed",
        ),
        pytest.param(
            "openai/gpt-old",
            OWN_ADDRESS,
            ModelChange("openai", "gpt-new"),
            id="openai-address-cleared",
        ),
        pytest.param(
            "anthropic/claude-sonnet-5-5",
            None,
            ModelChange("gemini", "gemini-3.8-flash"),
            id="provider-changed-to-one-with-a-server-key",
        ),
        pytest.param(
            "anthropic/claude-sonnet-5-5",
            None,
            ModelChange("openai", "gpt-x"),
            id="provider-changed",
        ),
    ],
)
@respx.mock
async def test_change_of_provider_or_address_requires_the_key(
    monkeypatch: pytest.MonkeyPatch, model: str, current: str | None, change: ModelChange
) -> None:
    rec = _Recorder()
    service = _service(rec, monkeypatch)
    respx.get(f"{BASE}/model/info").mock(
        httpx.Response(200, json=_info(("rt-1", "dialog-model", model, True), api_base=current))
    )
    writes = [
        respx.post(url__startswith=BASE).mock(httpx.Response(200, json={})),
        respx.patch(url__startswith=BASE).mock(httpx.Response(200, json={})),
    ]

    with pytest.raises(ValidationFailedError) as exc:
        await service.change(ADMIN, "dialog-model", change, "pw")

    assert exc.value.details["field"] == "api_key"
    assert [route.call_count for route in writes] == [0, 0]  # в шлюз ничего не записано
    assert rec.audits == []


@respx.mock
async def test_change_without_key_of_a_role_unknown_to_the_gateway_requires_the_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service(_Recorder(), monkeypatch)
    respx.get(f"{BASE}/model/info").mock(httpx.Response(200, json=_info()))
    new = respx.post(f"{BASE}/model/new")
    with pytest.raises(ValidationFailedError):
        await service.change(ADMIN, "dialog-model", ModelChange("anthropic", "claude-x"), "pw")
    assert not new.called


@respx.mock
async def test_change_without_key_refuses_a_role_defined_in_litellm_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service(_Recorder(), monkeypatch)
    respx.get(f"{BASE}/model/info").mock(
        httpx.Response(
            200, json=_info(("cfg", "dialog-model", "anthropic/claude-sonnet-5-5", False))
        )
    )
    with pytest.raises(ConflictError):
        await service.change(
            ADMIN, "dialog-model", ModelChange("anthropic", "claude-haiku-5-5"), "pw"
        )

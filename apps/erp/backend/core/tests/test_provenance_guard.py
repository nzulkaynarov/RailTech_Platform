"""ИМП-1в: проверка CI — каждая модель ERP либо несёт общую часть происхождения, либо названа в перечне исключений
(`core/provenance_models.py`, пояснение — `docs/systems/erp/provenance.md`). Новая модель вне перечней роняет тест."""

from pathlib import Path

from django.apps import apps
from django.apps.registry import Apps
from django.conf import settings
from django.db import models

from core.models import ProvenanceMixin
from core.provenance_models import NOT_YET_COVERED, SERVICE_MODELS


def erp_models() -> list[type[models.Model]]:
    """Модели приложений самого ERP (сторонние пакеты и `rt_bus` лежат вне его каталога) без снимков истории."""
    base = Path(settings.BASE_DIR).resolve()
    found = []
    for config in apps.get_app_configs():
        if not Path(config.path).resolve().is_relative_to(base):
            continue
        found += [m for m in config.get_models() if not hasattr(m, "pgh_obj")]
    return found


def provenance_problems(candidates, *, not_yet_covered=NOT_YET_COVERED, service=SERVICE_MODELS) -> list[str]:
    problems = []
    labels = {model._meta.label for model in candidates}
    overlap = set(not_yet_covered) & set(service)
    problems += [f"{label}: в обоих перечнях" for label in sorted(overlap)]
    for model in candidates:
        label = model._meta.label
        covered = issubclass(model, ProvenanceMixin)
        if covered and (label in not_yet_covered or label in service):
            problems.append(f"{label}: общая часть есть, а модель всё ещё в перечне — убери её из перечня")
        elif not covered and label not in not_yet_covered and label not in service:
            problems.append(
                f"{label}: нет общей части происхождения и модели нет в перечнях — подключи `ProvenanceMixin` "
                "(бизнес-запись) или внеси в `core/provenance_models.py` (служебная таблица / исключение)"
            )
    problems += [
        f"{label}: в перечне, но такой модели нет" for label in sorted((set(not_yet_covered) | set(service)) - labels)
    ]
    return problems


def _dummy(name: str, *bases):
    registry = Apps()  # свой реестр: пробная модель не попадает в приложения ERP

    class Meta:
        app_label = "core"
        apps = registry

    return type(name, bases or (models.Model,), {"__module__": __name__, "Meta": Meta})


def test_every_erp_model_is_covered_or_listed():
    assert provenance_problems(erp_models()) == []


def test_guard_fails_on_a_business_model_without_the_common_part():
    dummy = _dummy("DummyBusinessCard")
    problems = provenance_problems([*erp_models(), dummy])
    assert any("core.DummyBusinessCard" in problem and "нет общей части" in problem for problem in problems)


def test_guard_accepts_a_new_model_with_the_common_part():
    dummy = _dummy("DummyCoveredCard", ProvenanceMixin)
    assert provenance_problems([*erp_models(), dummy]) == []


def test_guard_fails_when_a_covered_model_stays_in_the_exceptions():
    problems = provenance_problems(erp_models(), not_yet_covered=(*NOT_YET_COVERED, "catalog.Product"))
    assert any("catalog.Product" in problem for problem in problems)


def test_cards_and_prices_are_covered():
    from catalog.models import Product, SupplierOffer

    assert issubclass(Product, ProvenanceMixin) and issubclass(SupplierOffer, ProvenanceMixin)

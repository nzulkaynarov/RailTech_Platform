"""Мастер «Первый запуск» глазами сотрудника (SETUP-BANNER-1): что сделано и что ему доступно.

Право на шаг не переписывается: берётся у охранника той операции, которой шаг делается
(`guard_passes`), поэтому кнопка и ответ бэкенда не расходятся. Счёт «готово N из M» один на все
экраны и считается здесь; источник не ответил — `complete = false`, а не тихо меньшее число.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from app.api import admin_company, admin_integrations, admin_users, eds_signing
from app.clients import crm_setup
from app.deps import Authed, guard_passes, require
from app.eds_documents import EdsProxy
from app.errors import PlatformError
from app.rbac import allows
from app.refusal import RefusalPerson, holder_rows, who_can_of
from app.schemas_eds_signing import to_hint
from app.schemas_setup import (
    SetupStepState,
    SetupWizard,
    SetupWizardStep,
    SetupWizardStepKey,
)

# Тот же охранник, что у `/setup/company` и `/setup/cabinet`
_ADMIN = require("admin", "full")

# Чем делается шаг: охранник операции и разделы, которые он требует (для «кто может»)
_GUARDS: dict[SetupWizardStepKey, tuple[Any, tuple[str, ...]]] = {
    "erp": (admin_integrations.Admin, ("admin", "admin.system")),
    "bot": (admin_integrations.Admin, ("admin", "admin.system")),
    "mail": (admin_integrations.Admin, ("admin", "admin.system")),
    "models": (admin_integrations.Admin, ("admin", "admin.system")),
    "first_employee": (admin_users.Writer, ("admin",)),
    "company": (_ADMIN, ("admin",)),
    "cabinet": (_ADMIN, ("admin",)),
    "bank": (admin_company.Writer, ("company.settings",)),
    "signing": (eds_signing.Keeper, ("eds.signing.manage",)),
}
_CARDS: dict[SetupWizardStepKey, str] = {
    "erp": "erp",
    "bot": "telegram",
    "mail": "mail",
    "models": "models",
}


def _state(done: bool | None) -> SetupStepState:
    if done is None:
        return "unknown"
    return "done" if done else "todo"


async def _source[T](fetch: Callable[[], Awaitable[T]]) -> tuple[T | None, bool]:
    """Ответ источника и «получено настоящее состояние шага». Любое другое (403, 429, 5xx, тайм-аут)
    — нет: счёт по такому ответу меньше настоящего. Истёкшая сессия уходит наверх."""
    try:
        return await fetch(), True
    except PlatformError as exc:
        if exc.status_code == 401:
            raise
        return None, False


def _missing(authed: Authed, resources: tuple[str, ...]) -> str:
    return next(r for r in resources if not allows(authed.access, r, "full"))


async def _who_can(authed: Authed, missing: str) -> tuple[list[RefusalPerson] | None, bool]:
    """Кого назвать и есть ли неназванный (WHO-CAN-TRUE-1); не прочиталось — `(None, False)`."""
    try:
        found = await holder_rows(authed.call, missing, "full")
    except Exception:  # noqa: BLE001 — подсказка не должна ронять чек-лист
        return None, False
    if found is None:
        return None, False
    return [RefusalPerson(**p) for p in who_can_of(found.rows) or []], found.unnamed


async def build_wizard(authed: Authed, facts: crm_setup.ChecklistFacts) -> SetupWizard:
    can_sign = guard_passes(authed.access, _GUARDS["signing"][0])

    async def cabinet() -> str:
        return (await crm_setup.get_cabinet(authed.call)).url or ""

    async def signing() -> bool | None:
        if not can_sign:
            return None
        raw = await EdsProxy(authed.call).request("GET", f"{eds_signing.BASE}/setup-hint")
        try:
            return to_hint(raw).has_authorities
        except ValueError as exc:
            raise PlatformError(
                "BACKEND_UNAVAILABLE", "EDS ответил не той формой.", status_code=503
            ) from exc

    (overview, overview_ok), (url, cabinet_ok), (signed, signing_ok) = await asyncio.gather(
        admin_integrations.step_overview(authed), _source(cabinet), _source(signing)
    )
    works = {card.key for card in overview.cards if card.fact.state == "works"}
    company = facts.company
    states: dict[SetupWizardStepKey, SetupStepState] = {
        "admin": "done",
        **{step.key: step.state for step in facts.steps},
        "company": _state(None if company is None else not company.required),
        "bank": _state(
            None if company is None else not company.required and company.bank_details_ready
        ),
        "cabinet": _state(None if url is None else bool(url)),
    }
    order: list[SetupWizardStepKey] = [
        "admin",
        "erp",
        "company",
        "bank",
        "cabinet",
        "bot",
        "mail",
        "models",
        "first_employee",
    ]
    if can_sign:
        states["signing"] = _state(signed)
        order.append("signing")

    steps: list[SetupWizardStep] = []
    people: dict[str, tuple[list[RefusalPerson] | None, bool]] = {}
    for key in order:
        state = states[key]
        allowed = key == "admin" or guard_passes(authed.access, _GUARDS[key][0])
        can = allowed
        if key == "company" and company is not None and company.required:
            can = can and company.can_setup  # право создать компанию — у ERP
        if key == "bank" and (company is None or company.required):
            can = False  # сначала компания
        who, unnamed = None, False
        if not allowed:
            missing = _missing(authed, _GUARDS[key][1])
            if missing not in people:
                people[missing] = await _who_can(authed, missing)
            who, unnamed = people[missing]
        card = _CARDS.get(key)
        steps.append(
            SetupWizardStep(
                key=key,
                state=state,
                ready=state == "done" and (card is None or card in works),
                can=can,
                who_can=who,
                unnamed_holders=unnamed,
            )
        )

    # Не сопряжённая ERP — ответ («сначала подключите»), а не молчание
    complete = (
        overview_ok
        and cabinet_ok
        and signing_ok
        and facts.company_blocker != "erp_unavailable"
        and all(step.state != "unknown" for step in facts.steps)
    )
    return SetupWizard(
        steps=steps,
        done=sum(1 for s in steps if s.ready),
        total=len(steps),
        complete=complete,
    )

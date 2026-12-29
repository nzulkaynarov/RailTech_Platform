"""«Кто вправе подписать вид X на сумму Y на дату D» (ADR-0024 п. 2–3): подбор по реестру полномочий с учётом замещения.

Шаг подписи маршрута вызывает `resolve` (подписанта подбирают правила реестра, модель не участвует) и `check_signer`
(может ли подписать именно этот сотрудник). `evaluate` — то же без базы: чистая функция над строками реестра и проекцией
сотрудников, поэтому каждая ветка проверяется быстрым тестом.

Правила:

1. Полномочие подходит, если оно не отозвано, началось и не кончилось на дату D, вид документа в его списке, сумма не
   больше лимита в той же валюте (сумма в другой валюте не пересчитывается — курс решает не реестр, а человек: такое
   полномочие отклоняется как `currency_mismatch`). Документ без суммы лимит не проверяет. Владелец должен быть активен.
2. Замещение (период в проекции CRM) **переводит задачу**, но не права. Если держатель на дату D отсутствует, задача
   идёт его заместителю (цепочка заместителей, петля — отказ); подписать заместитель может, только если у него
   самого есть подходящее полномочие. Нет — отклонение `deputy_without_authority` с объяснением; держатель сам
   подписать не может. Такой стоп (`SigningBlock`) каждый отказ называет целиком: почему стоит, кто это исправит
   и как (SIGN-DEPUTY-2): причина стопа своя у каждого случая; само правило от этого не меняется.
3. Ответ — кандидаты по порядку (сначала сами держатели, устав выше приказа, приказ выше доверенности, затем по имени),
   отклонённые с причиной и пошаговое объяснение (по-русски) для экрана и помощника.
"""

import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import any_, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Document, Employee, SigningAuthority
from app.models.signing import BASIS_CHARTER, BASIS_ORDER, BASIS_POWER_OF_ATTORNEY
from app.schemas.common import PersonRef
from app.schemas.documents import DocumentKind
from app.schemas.signing import (
    OffSystemSigner,
    RejectedOffSystemSigner,
    RejectedSigner,
    RejectReason,
    ResolvedAuthority,
    ResolveStep,
    SignerCandidate,
    SignerCheck,
    SigningBlock,
    SigningBlockCause,
    SigningResolution,
)
from app.security.permissions import EdsPermission as P
from app.services import access, docflow_settings, persons, signing_reminders
from app.services.persons import PersonInfo

MAX_DEPUTY_CHAIN = 5
_RANK = {BASIS_CHARTER: 0, BASIS_ORDER: 1, BASIS_POWER_OF_ATTORNEY: 2}


@dataclass(frozen=True, slots=True)
class GrantTerms:
    """Условия полномочия — то, что проверяет подбор, независимо от того, чьё оно."""

    id: uuid.UUID
    kinds: tuple[str, ...]
    limit_amount: Decimal | None
    limit_currency: str | None
    basis: str
    basis_number: str | None
    basis_date: date | None
    valid_from: date
    valid_to: date | None
    revoked: bool = False


@dataclass(frozen=True, slots=True)
class Grant(GrantTerms):
    """Строка реестра сотрудника с учётной записью."""

    crm_user_id: int = field(kw_only=True)


@dataclass(frozen=True, slots=True)
class PersonGrant(GrantTerms):
    """Строка реестра человека без учётной записи (OBL-1): ключ — `erp_person_id` из проекции `people`."""

    erp_person_id: int = field(kw_only=True)


@dataclass(frozen=True, slots=True)
class Holder:
    """Сотрудник из проекции: активность, должность и замещение на период."""

    crm_user_id: int
    full_name: str
    position: str | None
    is_active: bool
    deputy_id: int | None = None
    deputy_from: date | None = None
    deputy_to: date | None = None

    def absent_on(self, day: date) -> bool:
        """Отсутствует на дату: назначен заместитель и день в периоде замещения (включительно)."""
        return (
            self.deputy_id is not None
            and self.deputy_from is not None
            and self.deputy_to is not None
            and self.deputy_from <= day <= self.deputy_to
        )


def money(amount: Decimal, currency: str) -> str:
    return f"{amount:,.2f}".replace(",", " ") + f" {currency}"


def basis_text(basis: str, number: str | None, issued: date | None, valid_to: date | None) -> str | None:
    """Основание для отметки на документе (ADR-0024 п. 5): устав — без отметки; формулу уточняет юрист (Q-SIGN-1)."""
    if basis == BASIS_CHARTER or number is None or issued is None:
        return None
    if basis == BASIS_ORDER:
        return f"Действует на основании приказа № {number} от {issued:%d.%m.%Y}"
    until = f" (до {valid_to:%d.%m.%Y})" if valid_to is not None else ""
    return f"Действует по доверенности № {number} от {issued:%d.%m.%Y}{until}"


def _problem(grant: GrantTerms, day: date, amount: Decimal | None, currency: str | None) -> RejectReason | None:
    if grant.revoked:
        return "revoked"
    if day < grant.valid_from:
        return "not_started"
    if grant.valid_to is not None and day > grant.valid_to:
        return "expired"
    if grant.limit_amount is None or amount is None:
        return None
    if grant.limit_currency != currency:
        return "currency_mismatch"
    return "limit_exceeded" if amount > grant.limit_amount else None


def _ref(grant: GrantTerms) -> ResolvedAuthority:
    return ResolvedAuthority(
        id=grant.id,
        basis=grant.basis,
        basis_number=grant.basis_number,
        basis_date=grant.basis_date,
        valid_to=grant.valid_to,
        limit_amount=None if grant.limit_amount is None else f"{grant.limit_amount:.2f}",
        limit_currency=grant.limit_currency,
    )


def _priority(grant: GrantTerms) -> tuple[int, int, date]:
    return (_RANK.get(grant.basis, 9), 0 if grant.limit_amount is None else 1, grant.valid_to or date.max)


def _problem_text(reason: RejectReason, grant: GrantTerms, name: str, kind: str, amount: Decimal | None) -> str:
    if reason == "holder_unlinked":
        return f"{name}: нет действующей связи с нашей организацией (в справочнике людей её нет или она в архиве)."
    if reason == "revoked":
        return f"{name}: полномочие на «{kind}» отозвано."
    if reason == "not_started":
        return f"{name}: полномочие на «{kind}» начнётся {grant.valid_from:%d.%m.%Y}."
    if reason == "expired" and grant.valid_to is not None:
        return f"{name}: полномочие на «{kind}» закончилось {grant.valid_to:%d.%m.%Y}."
    if grant.limit_amount is None or grant.limit_currency is None:  # недостижимо: остальные причины — про лимит
        return f"{name}: полномочие не подходит."
    limit = money(grant.limit_amount, grant.limit_currency)
    if reason == "currency_mismatch":
        return f"{name}: лимит {limit} задан в другой валюте, чем документ — подписать нельзя без решения руководителя."
    asked = "" if amount is None else f" {money(amount, grant.limit_currency)} превышает"
    return f"{name}: сумма{asked} лимит {limit}."


def evaluate(
    *,
    kind: str,
    amount: Decimal | None,
    currency: str | None,
    on_date: date,
    grants: Sequence[Grant],
    people: Mapping[int, Holder],
    kind_label: str | None = None,
) -> SigningResolution:
    """Подбор подписантов по строкам реестра и проекции сотрудников; без базы и без часов (дата — аргумент)."""
    label = kind_label or kind
    steps: list[ResolveStep] = []
    rejected: list[RejectedSigner] = []
    by_user: dict[int, list[Grant]] = {}
    for grant in grants:
        if kind in grant.kinds:
            by_user.setdefault(grant.crm_user_id, []).append(grant)

    def person(user_id: int) -> PersonRef:
        holder = people.get(user_id)
        return PersonRef(crm_user_id=user_id, full_name=holder.full_name if holder else f"Сотрудник #{user_id}")

    def name(user_id: int) -> str:
        return person(user_id).full_name

    eligible: dict[int, list[Grant]] = {}
    for user_id, user_grants in sorted(by_user.items(), key=lambda item: name(item[0])):
        holder = people.get(user_id)
        if holder is None or not holder.is_active:
            rejected.append(
                RejectedSigner(
                    signer=person(user_id),
                    authority_id=None,
                    reason="holder_inactive",
                    message=f"{name(user_id)}: сотрудник отключён, полномочие не действует.",
                )
            )
            continue
        problems = [(g, _problem(g, on_date, amount, currency)) for g in user_grants]
        good = sorted((g for g, p in problems if p is None), key=_priority)
        if good:
            eligible[user_id] = good
            continue
        for grant, reason in sorted(problems, key=lambda gp: _priority(gp[0])):
            if reason is not None:
                rejected.append(
                    RejectedSigner(
                        signer=person(user_id),
                        authority_id=grant.id,
                        reason=reason,
                        message=_problem_text(reason, grant, name(user_id), label, amount),
                    )
                )

    for refusal in rejected:
        steps.append(ResolveStep(code=refusal.reason, crm_user_id=refusal.signer.crm_user_id, text=refusal.message))

    covers: dict[int, set[int]] = {}  # кандидат -> за кого получил задачу по замещению (пусто — только за себя)
    for user_id in eligible:
        holder = people[user_id]
        if not holder.absent_on(on_date):
            covers.setdefault(user_id, set())
            continue
        target = _deputy_target(user_id, people, on_date)
        until = f" по {holder.deputy_to:%d.%m.%Y}" if holder.deputy_to else ""
        if target is None:
            text = f"{name(user_id)} отсутствует{until}, а цепочка заместителей замкнулась — подписать некому."
            rejected.append(
                RejectedSigner(signer=person(user_id), authority_id=None, reason="deputy_loop", message=text)
            )
            steps.append(ResolveStep(code="deputy_loop", crm_user_id=user_id, text=text))
            continue
        absent_text = f"{name(user_id)} отсутствует{until}: задача подписи переходит к {name(target)}."
        rejected.append(RejectedSigner(signer=person(user_id), authority_id=None, reason="absent", message=absent_text))
        steps.append(ResolveStep(code="absent", crm_user_id=user_id, text=absent_text))
        if target in eligible:
            covers.setdefault(target, set()).add(user_id)
            continue
        text = (
            f"{name(target)} замещает {name(user_id)}, но своего полномочия на «{label}»"
            f"{'' if amount is None else ' на эту сумму'} не имеет — замещение прав не даёт."
        )
        rejected.append(
            RejectedSigner(signer=person(target), authority_id=None, reason="deputy_without_authority", message=text)
        )
        fix = " Выдайте заместителю право подписи или снимите замещение."
        steps.append(ResolveStep(code="deputy_without_authority", crm_user_id=target, text=text + fix))

    candidates = _candidates(eligible, covers, people, person)
    for found in candidates:
        steps.append(_candidate_step(found, name(found.signer.crm_user_id)))
    if not candidates:
        steps.append(_none_step(label, amount, currency, on_date, had_grants=bool(by_user)))
    return SigningResolution(
        kind=kind,
        amount=None if amount is None else f"{amount:.2f}",
        currency=currency,
        on_date=on_date,
        resolved=bool(candidates),
        candidates=candidates,
        rejected=rejected,
        explanation=steps,
    )


@dataclass(frozen=True, slots=True)
class Stall:
    """A holder who may sign, is absent on the day and therefore cannot (SIGN-DEPUTY-2)."""

    signer_id: int
    deputy_id: int
    until: date
    cause: SigningBlockCause
    #: the deputy is replaced too, so only ending the signer's replacement helps
    deputy_away: bool = False


def _lacks(
    user_id: int,
    *,
    grants: Sequence[Grant],
    people: Mapping[int, Holder],
    amount: Decimal | None,
    currency: str | None,
    on_date: date,
) -> SigningBlockCause:
    """Why this person may not sign this document himself; asked only about one who is not eligible."""
    found = people.get(user_id)
    if found is not None and not found.is_active:
        return "deputy_disabled"
    problems = {_problem(g, on_date, amount, currency) for g in grants if g.crm_user_id == user_id}
    if "limit_exceeded" in problems:
        return "limit"
    return "currency" if "currency_mismatch" in problems else "no_authority"


def _deputy_cause(
    holder: Holder,
    *,
    grants: Sequence[Grant],
    people: Mapping[int, Holder],
    eligible: Collection[int],
    amount: Decimal | None,
    currency: str | None,
    on_date: date,
) -> tuple[int, SigningBlockCause, bool]:
    """What stops the one who got the task of the absent `holder`; `grants` are those of the kind. «End either
    replacement» is offered only when the deputy could sign this very document himself."""
    immediate = holder.deputy_id or holder.crm_user_id
    target = _deputy_target(holder.crm_user_id, people, on_date)
    if target in eligible:  # a new request goes to him, a step already assigned does not move
        return target or immediate, "assigned", False
    if immediate in eligible:
        return immediate, "deputy_absent", False
    who = immediate if target is None else target  # `None`: the replacements point back, mutual ones included
    cause = _lacks(who, grants=grants, people=people, amount=amount, currency=currency, on_date=on_date)
    return who, cause, target is None


def stalls(
    *,
    kind: str,
    amount: Decimal | None,
    currency: str | None,
    on_date: date,
    grants: Sequence[Grant],
    people: Mapping[int, Holder],
) -> list[Stall]:
    """Every absent holder of a suitable authority with the deputy who got the task; pure, like `evaluate`."""
    of_kind = [g for g in grants if kind in g.kinds]
    eligible = {
        g.crm_user_id
        for g in of_kind
        if _problem(g, on_date, amount, currency) is None
        and (found := people.get(g.crm_user_id)) is not None
        and found.is_active
    }
    result: list[Stall] = []
    for user_id in sorted(eligible, key=lambda i: (people[i].full_name, i)):
        holder = people[user_id]
        if not holder.absent_on(on_date) or holder.deputy_id is None or holder.deputy_to is None:
            continue
        deputy_id, cause, away = _deputy_cause(
            holder,
            grants=of_kind,
            people=people,
            eligible=eligible,
            amount=amount,
            currency=currency,
            on_date=on_date,
        )
        result.append(Stall(user_id, deputy_id, holder.deputy_to, cause, away))
    return result


def block_text(block: SigningBlock, *, own: bool = False) -> str:
    """Why the signature stands, who can fix it and what to do; `own`: said to the replaced signer himself."""
    signer, deputy = block.signer.full_name, block.deputy.full_name
    until = f"{block.until:%d.%m.%Y}"
    head = (
        f"Вы замещены по {until} и подписать не можете"
        if own
        else f"{signer} отсутствует по {until} и подписать не может"
    )
    whose = f"вашего заместителя {deputy}" if own else f"заместителя {deputy}"
    why = {
        "no_authority": f"а у {whose} нет права подписи",
        "limit": f"а лимит права подписи {whose} меньше суммы документа",
        "currency": f"а лимит права подписи {whose} задан в другой валюте, чем документ",
        "deputy_absent": f"а {'ваш ' if own else ''}заместитель {deputy} тоже отсутствует",
        "deputy_disabled": f"а учётная запись {whose} отключена",
        "assigned": f"а шаг подписи назначен лично: заместитель {deputy} его не подпишет",
    }[block.cause]
    who = ", ".join(p.full_name for p in block.grant_by)
    may = f", это может {who}" if who else ""
    end = (
        "Изменить или снять замещение можно в «Профиле»."
        if own
        else f"Снять или изменить замещение может {signer} в «Профиле»."
    )
    if block.deputy_away:  # nothing given to a deputy who is away would help
        fix = f"Снимите замещение. {end}"
    elif block.cause == "no_authority":
        fix = f"Выдайте заместителю право подписи («Настройки → Права подписи»){may}. Или снимите замещение. {end}"
    elif block.cause in ("limit", "currency"):
        fix = f"Поднимите лимит заместителя («Настройки → Права подписи»){may}. Или снимите замещение. {end}"
    elif block.cause == "deputy_absent":
        fix = f"Снимите одно из двух замещений. {end}"
    elif block.cause == "deputy_disabled":
        fix = f"Назначьте другого заместителя. {end}"
    else:
        refuse = "Или откажите в подписи" if own else f"Или {signer} откажет в подписи"
        fix = f"{end} {refuse}: документ отправят снова, и он придёт заместителю."
    return f"{head}, {why}. {fix}"


def short_why(block: SigningBlock) -> str:
    """The same cause in a few words, for one line of a list or a bell notice."""
    deputy = block.deputy.full_name
    return {
        "no_authority": f"у заместителя {deputy} нет права подписи",
        "limit": f"лимит заместителя {deputy} меньше суммы",
        "currency": f"лимит заместителя {deputy} в другой валюте",
        "deputy_absent": f"заместитель {deputy} тоже отсутствует",
        "deputy_disabled": f"учётная запись заместителя {deputy} отключена",
        "assigned": "шаг подписи назначен лично",
    }[block.cause]


def evaluate_off_system(
    *,
    kind: str,
    amount: Decimal | None,
    currency: str | None,
    on_date: date,
    grants: Sequence[PersonGrant],
    people: Mapping[int, PersonInfo],
    kind_label: str | None = None,
) -> tuple[list[OffSystemSigner], list[RejectedOffSystemSigner]]:
    """Полномочные без учётной записи (OBL-1): те же правила действия, лимита и валюты, что у сотрудников; замещения
    у них нет (нет учётной записи — нет и проекции замещения). Подписывают вне системы, поэтому отдельно от
    `candidates`: шаг «Подписать» им не выдаётся."""
    label = kind_label or kind
    by_person: dict[int, list[PersonGrant]] = {}
    for grant in grants:
        if kind in grant.kinds:
            by_person.setdefault(grant.erp_person_id, []).append(grant)

    def name(person_id: int) -> str:
        info = people.get(person_id)
        return info.name if info else f"Человек #{person_id}"

    found: list[OffSystemSigner] = []
    rejected: list[RejectedOffSystemSigner] = []
    for person_id, items in by_person.items():
        info = people.get(person_id)
        if info is None or not info.linked:
            first = sorted(items, key=_priority)[0]
            rejected.append(
                RejectedOffSystemSigner(
                    erp_person_id=person_id,
                    full_name=name(person_id),
                    authority_id=first.id,
                    reason="holder_unlinked",
                    message=_problem_text("holder_unlinked", first, name(person_id), label, amount),
                )
            )
            continue
        problems = [(g, _problem(g, on_date, amount, currency)) for g in items]
        good = sorted((g for g, p in problems if p is None), key=_priority)
        if good:
            main = good[0]
            found.append(
                OffSystemSigner(
                    erp_person_id=person_id,
                    full_name=name(person_id),
                    position=people[person_id].position if person_id in people else None,
                    authority=_ref(main),
                    authorities=[_ref(g) for g in good],
                    basis_text=basis_text(main.basis, main.basis_number, main.basis_date, main.valid_to),
                )
            )
            continue
        for grant, reason in sorted(problems, key=lambda gp: _priority(gp[0])):
            if reason is not None:
                rejected.append(
                    RejectedOffSystemSigner(
                        erp_person_id=person_id,
                        full_name=name(person_id),
                        authority_id=grant.id,
                        reason=reason,
                        message=_problem_text(reason, grant, name(person_id), label, amount),
                    )
                )
    found.sort(key=lambda c: (_RANK.get(c.authority.basis, 9), c.full_name, c.erp_person_id))
    rejected.sort(key=lambda r: (r.full_name, r.erp_person_id))
    return found, rejected


def _deputy_target(user_id: int, people: Mapping[int, Holder], day: date) -> int | None:
    """Кто фактически получает задачу отсутствующего: заместитель, его заместитель и так далее; петля — `None`."""
    seen = {user_id}
    current = user_id
    for _ in range(MAX_DEPUTY_CHAIN):
        holder = people.get(current)
        if holder is None or not holder.absent_on(day) or holder.deputy_id is None:
            return current if current != user_id else None
        if holder.deputy_id in seen:
            return None
        seen.add(holder.deputy_id)
        current = holder.deputy_id
    return None


def _candidates(
    eligible: Mapping[int, list[Grant]],
    covers: Mapping[int, set[int]],
    people: Mapping[int, Holder],
    person: Callable[[int], PersonRef],
) -> list[SignerCandidate]:
    items: list[SignerCandidate] = []
    for user_id, replaced in covers.items():
        grants = eligible[user_id]
        main = grants[0]
        items.append(
            SignerCandidate(
                signer=person(user_id),
                position=people[user_id].position,
                acting_for=sorted((person(c) for c in replaced), key=lambda p: (p.full_name, p.crm_user_id)),
                authority=_ref(main),
                authorities=[_ref(g) for g in grants],
                basis_text=basis_text(main.basis, main.basis_number, main.basis_date, main.valid_to),
            )
        )
    items.sort(
        key=lambda c: (not c.acting_for, _RANK.get(c.authority.basis, 9), c.signer.full_name, c.signer.crm_user_id)
    )
    return items


def _candidate_step(item: SignerCandidate, name: str) -> ResolveStep:
    if item.acting_for:
        who = ", ".join(p.full_name for p in item.acting_for)
        text = f"{name} вправе подписать по своему полномочию; задача пришла по замещению ({who})."
        return ResolveStep(code="candidate_deputy", crm_user_id=item.signer.crm_user_id, text=text)
    how = {BASIS_CHARTER: "по уставу", BASIS_ORDER: "по приказу"}.get(item.authority.basis, "по доверенности")
    return ResolveStep(code="candidate", crm_user_id=item.signer.crm_user_id, text=f"{name} вправе подписать {how}.")


def _none_step(label: str, amount: Decimal | None, currency: str | None, day: date, *, had_grants: bool) -> ResolveStep:
    if not had_grants:
        return ResolveStep(code="no_authority", crm_user_id=None, text=f"Полномочий на «{label}» никому не выдано.")
    what = f"«{label}»" + ("" if amount is None or currency is None else f" на {money(amount, currency)}")
    return ResolveStep(
        code="no_signer", crm_user_id=None, text=f"На {day:%d.%m.%Y} подписать {what} некому — см. причины выше."
    )


async def load_holders(session: AsyncSession, ids: set[int]) -> dict[int, Holder]:
    """Сотрудники проекции вместе с заместителями (одним запросом, чтобы пройти цепочку замещения)."""
    if not ids:
        return {}
    wanted = set(ids)
    loaded: dict[int, Holder] = {}
    for _ in range(MAX_DEPUTY_CHAIN + 1):
        rows = (
            await session.execute(select(Employee).where(Employee.crm_user_id.in_(wanted - loaded.keys())))
        ).scalars()
        fresh = {
            e.crm_user_id: Holder(
                crm_user_id=e.crm_user_id,
                full_name=e.full_name or f"Сотрудник #{e.crm_user_id}",
                position=e.position,
                is_active=e.is_active and not e.is_service,  # RESP-2: служебная запись не держит полномочия
                deputy_id=e.deputy_crm_user_id,
                deputy_from=e.deputy_from,
                deputy_to=e.deputy_to,
            )
            for e in rows
        }
        loaded.update(fresh)
        wanted = {h.deputy_id for h in fresh.values() if h.deputy_id is not None} - loaded.keys()
        if not wanted:
            break
    return loaded


def to_grant(row: SigningAuthority) -> Grant:
    assert row.crm_user_id is not None  # noqa: S101 — держатели без учётной записи читает `to_person_grant`
    return Grant(
        id=row.id,
        crm_user_id=row.crm_user_id,
        kinds=tuple(row.kinds),
        limit_amount=row.limit_amount,
        limit_currency=row.limit_currency,
        basis=row.basis,
        basis_number=row.basis_number,
        basis_date=row.basis_date,
        valid_from=row.valid_from,
        valid_to=row.valid_to,
        revoked=row.revoked_at is not None,
    )


def to_person_grant(row: SigningAuthority) -> PersonGrant:
    assert row.erp_person_id is not None  # noqa: S101
    return PersonGrant(
        id=row.id,
        erp_person_id=row.erp_person_id,
        kinds=tuple(row.kinds),
        limit_amount=row.limit_amount,
        limit_currency=row.limit_currency,
        basis=row.basis,
        basis_number=row.basis_number,
        basis_date=row.basis_date,
        valid_from=row.valid_from,
        valid_to=row.valid_to,
        revoked=row.revoked_at is not None,
    )


async def load_person_registry(session: AsyncSession, kind: str) -> tuple[list[PersonGrant], dict[int, PersonInfo]]:
    """Строки реестра людей без учётной записи на вид `kind` и их имена и должности из проекции `people`."""
    rows = (
        (
            await session.execute(
                select(SigningAuthority).where(
                    literal(kind) == any_(SigningAuthority.kinds), SigningAuthority.erp_person_id.is_not(None)
                )
            )
        )
        .scalars()
        .all()
    )
    grants = [to_person_grant(r) for r in rows]
    return grants, await persons.load(session, {g.erp_person_id for g in grants})


async def load_registry(session: AsyncSession, kind: str) -> tuple[list[Grant], dict[int, Holder]]:
    """Строки реестра на вид `kind` и их держатели из проекции (один раз — дальше `evaluate` без базы)."""
    rows = (
        (
            await session.execute(
                select(SigningAuthority).where(
                    literal(kind) == any_(SigningAuthority.kinds), SigningAuthority.crm_user_id.is_not(None)
                )
            )
        )
        .scalars()
        .all()
    )
    grants = [to_grant(r) for r in rows]
    return grants, await load_holders(session, {g.crm_user_id for g in grants})


async def resolve(
    session: AsyncSession,
    *,
    kind: str,
    amount: Decimal | None,
    currency: str | None,
    on_date: date,
    kind_label: str | None = None,
) -> SigningResolution:
    """Кто вправе подписать `kind` на `amount` `currency` на дату `on_date` (с учётом замещения), по базе."""
    grants, people = await load_registry(session, kind)
    result = evaluate(
        kind=kind,
        amount=amount,
        currency=currency,
        on_date=on_date,
        grants=grants,
        people=people,
        kind_label=kind_label,
    )
    person_grants, directory = await load_person_registry(session, kind)
    off, off_rejected = evaluate_off_system(
        kind=kind,
        amount=amount,
        currency=currency,
        on_date=on_date,
        grants=person_grants,
        people=directory,
        kind_label=kind_label,
    )
    steps = [
        ResolveStep(code="off_system_rejected", crm_user_id=None, erp_person_id=r.erp_person_id, text=r.message)
        for r in off_rejected
    ]
    steps += [_off_system_step(item) for item in off]
    return result.model_copy(
        update={"off_system": off, "off_system_rejected": off_rejected, "explanation": [*result.explanation, *steps]}
    )


def _off_system_step(item: OffSystemSigner) -> ResolveStep:
    how = {BASIS_CHARTER: "по уставу", BASIS_ORDER: "по приказу"}.get(item.authority.basis, "по доверенности")
    text = f"{item.full_name} вправе подписать {how}: учётной записи нет, подписывает вне системы (бумагой)."
    return ResolveStep(code="candidate_off_system", crm_user_id=None, erp_person_id=item.erp_person_id, text=text)


async def grant_managers(session: AsyncSession) -> list[PersonRef]:
    """Who can give a signing authority (`signing.manage`), by name."""
    ids = await signing_reminders.manage_holder_ids(session)
    people = await load_holders(session, set(ids))
    return [PersonRef(crm_user_id=i, full_name=people[i].full_name) for i in ids if i in people]


async def blocks(
    session: AsyncSession, *, kind: str, amount: Decimal | None, currency: str | None, on_date: date
) -> list[SigningBlock]:
    """`stalls` over the registry, with names and those who can grant an authority."""
    grants, people = await load_registry(session, kind)
    found = stalls(kind=kind, amount=amount, currency=currency, on_date=on_date, grants=grants, people=people)
    if not found:
        return []
    managers = await grant_managers(session)
    names = {**people, **await load_holders(session, {s.deputy_id for s in found})}

    def person(user_id: int) -> PersonRef:
        holder = names.get(user_id)
        return PersonRef(crm_user_id=user_id, full_name=holder.full_name if holder else f"Сотрудник #{user_id}")

    result = []
    for stall in found:
        block = SigningBlock(
            signer=person(stall.signer_id),
            deputy=person(stall.deputy_id),
            until=stall.until,
            cause=stall.cause,
            deputy_away=stall.deputy_away,
            grant_by=managers,
            message="",
        )
        result.append(block.model_copy(update={"message": block_text(block)}))
    return result


async def block_for(
    session: AsyncSession,
    crm_user_id: int,
    *,
    kind: str,
    amount: Decimal | None,
    currency: str | None,
    on_date: date,
) -> SigningBlock | None:
    """Why this very holder cannot sign because of his replacement; `None`: the replacement is not the reason."""
    found = await blocks(session, kind=kind, amount=amount, currency=currency, on_date=on_date)
    return next((b for b in found if b.signer.crm_user_id == crm_user_id), None)


async def standing_block(
    session: AsyncSession, *, kind: str, amount: Decimal | None, currency: str | None, on_date: date
) -> SigningBlock | None:
    """The block of a document nobody can sign: the first absent holder whose deputy cannot either."""
    found = await blocks(session, kind=kind, amount=amount, currency=currency, on_date=on_date)
    return next((b for b in found if b.cause != "assigned"), None)


@dataclass(frozen=True, slots=True)
class Gap:
    """What the chosen deputy will not be able to sign for the holder (a warning, never a ban)."""

    cause: SigningBlockCause
    #: the deputy has the authority for a part of the days only
    partial: bool = False
    deputy_away: bool = False


def _within(grant: Grant, start: date, end: date) -> bool:
    return not grant.revoked and grant.valid_from <= end and (grant.valid_to is None or grant.valid_to >= start)


def _covers(grants: Sequence[Grant], since: date, until: date) -> bool:
    """Whether these authorities together cover every day of the period."""
    day = since
    for g in sorted(grants, key=lambda g: g.valid_from):
        if g.valid_from > day:
            return False
        if g.valid_to is None or g.valid_to >= until:
            return True
        day = max(day, g.valid_to + timedelta(days=1))
    return False


def _lacking(theirs: Sequence[Grant], mine: Grant, since: date, until: date) -> Gap | None:
    """What the deputy's authorities of one kind miss to replace `mine` from `since` to `until`."""
    enough = [
        g
        for g in theirs
        if g.limit_amount is None
        or (
            mine.limit_amount is not None
            and g.limit_currency == mine.limit_currency
            and g.limit_amount >= mine.limit_amount
        )
    ]
    if _covers(enough, since, until):
        return None
    if _covers(theirs, since, until):
        small = any(g.limit_currency == (mine.limit_currency or g.limit_currency) for g in theirs if g not in enough)
        return Gap("limit" if small else "currency")
    return Gap("no_authority", partial=any(_within(g, since, until) for g in theirs))


def find_gap(
    holder_id: int,
    deputy_id: int,
    *,
    grants: Sequence[Grant],
    deputy: Holder | None,
    start: date,
    end: date,
) -> Gap | None:
    """Pure part of `replacement_gap`: the same causes as `stalls`, over the whole period of the replacement."""
    held = [g for g in grants if g.crm_user_id == holder_id and _within(g, start, end)]
    if not held:
        return None
    if deputy is not None and not deputy.is_active:
        return Gap("deputy_disabled")
    away = (
        deputy is not None
        and deputy.deputy_id is not None
        and deputy.deputy_from is not None
        and deputy.deputy_to is not None
        and deputy.deputy_from <= end
        and deputy.deputy_to >= start
    )
    theirs = [g for g in grants if g.crm_user_id == deputy_id and not g.revoked]
    for mine in held:
        since = max(start, mine.valid_from)
        until = end if mine.valid_to is None else min(end, mine.valid_to)
        for kind in mine.kinds:
            lacking = _lacking([g for g in theirs if kind in g.kinds], mine, since, until)
            if lacking is not None:
                return replace(lacking, deputy_away=away)
    return Gap("deputy_absent") if away else None


async def replacement_gap(session: AsyncSession, holder_id: int, deputy_id: int, start: date, end: date) -> Gap | None:
    """What the holder signs in the period and the chosen deputy cannot (a warning on saving a replacement)."""
    rows = (
        await session.execute(select(SigningAuthority).where(SigningAuthority.crm_user_id.in_((holder_id, deputy_id))))
    ).scalars()
    grants = [to_grant(row) for row in rows]
    people = await load_holders(session, {deputy_id})
    return find_gap(holder_id, deputy_id, grants=grants, deputy=people.get(deputy_id), start=start, end=end)


async def draft_openers(session: AsyncSession, ids: Collection[int], on_date: date | None = None) -> set[int]:
    """Кто из `ids` видит и вправе подписать переданный черновик ИСХ: активный держатель `letters.register` или
    держатель полномочия подписи на «исходящее письмо» (`access.signer_handed_draft`: черновик, переданный на подпись,
    доступен тому, кому его поручают, — раздел регистрации для этого не нужен)."""
    if not ids:
        return set()
    rows = await session.execute(
        select(Employee.crm_user_id).where(
            Employee.crm_user_id.in_(ids),
            Employee.is_active.is_(True),
            or_(
                literal(P.LETTERS_REGISTER.value) == any_(Employee.permissions_eds),
                access.holds_letter_authority(Employee.crm_user_id, on_date),
            ),
        )
    )
    return {int(uid) for uid in rows.scalars()}


def letter_pool(result: SigningResolution, openers: Collection[int] | None) -> list[SignerCandidate]:
    """Круг, из которого берётся подписант письма и по которому проверяется «автор ≠ подписант»: кандидаты реестра,
    кому переданный черновик доступен (`draft_openers`). Один круг на выбор подписанта и на проверку подписи (ГЛ-0)."""
    return [c for c in result.candidates if openers is None or c.signer.crm_user_id in openers]


def author_blocked(
    pool: Collection[SignerCandidate], author_crm_user_id: int | None, who: int, *, author_may_sign: bool
) -> bool:
    """Правило «автор ≠ подписант» (ADR-0024 п. 3) — настройка компании `author_may_sign_own_letter`: включено — автор
    подписывает сам; выключено — автору отказ, пока в круге есть кто-то ещё; он единственный — подписывает он."""
    if author_may_sign or author_crm_user_id is None or who != author_crm_user_id:
        return False
    return any(c.signer.crm_user_id != who for c in pool)


def pick_letter_signer(
    result: SigningResolution,
    author_crm_user_id: int | None,
    openers: Collection[int] | None = None,
    chosen: int | None = None,
    *,
    author_may_sign: bool = True,
) -> SignerCandidate | None:
    """Кому достаётся подпись письма: выбранный автором (ЕД-6) — он сам или, если он отсутствует, его заместитель;
    иначе первый кандидат, кто не автор (ADR-0024 п. 3), иначе первый, иначе никто. Выбранный, у кого права уже нет
    (отозвано, истекло), пропускается: письмо не повисает без подписанта. Кандидаты вне `openers` пропускаются: кому
    черновик недоступен, тому его и не поручают. При выключенной настройке автор не выбирается подписантом себе, пока в
    круге есть кто-то ещё (`author_blocked`): вычисленный подписант — всегда тот, кому проверка подписи не откажет."""
    pool = letter_pool(result, openers)
    if chosen is not None:
        for item in pool:
            if item.signer.crm_user_id == chosen and not author_blocked(
                pool, author_crm_user_id, chosen, author_may_sign=author_may_sign
            ):
                return item
        for item in pool:
            if any(p.crm_user_id == chosen for p in item.acting_for):
                return item
    for item in pool:
        if item.signer.crm_user_id != author_crm_user_id:
            return item
    return pool[0] if pool else None


async def letter_signer(session: AsyncSession, document: Document, today: date) -> SignerCandidate | None:
    """Вычисленный подписант документа `document` на дату `today` (без миграции: по реестру полномочий на лету)."""
    result = await resolve(
        session, kind=document.kind, amount=document.amount, currency=document.currency, on_date=today
    )
    openers = await draft_openers(session, {c.signer.crm_user_id for c in result.candidates}, today)
    return pick_letter_signer(
        result,
        document.author_crm_user_id,
        openers,
        document.chosen_signer_crm_user_id,
        author_may_sign=await docflow_settings.author_may_sign_own_letter(session),
    )


async def letter_signers(
    session: AsyncSession, documents: Sequence[Document], today: date
) -> dict[uuid.UUID, SignerCandidate | None]:
    """Вычисленный подписант каждого письма из `documents` одним чтением реестра: для очереди «Подписать ИСХ» и
    колонки «На подписи у …» в реестре (то же правило, что `letter_signer`)."""
    if not documents:
        return {}
    grants, people = await load_registry(session, DocumentKind.LETTER_OUT.value)
    openers = await draft_openers(session, set(people), today)
    may_sign_own = await docflow_settings.author_may_sign_own_letter(session)
    resolutions: dict[tuple[str, Decimal | None, str | None], SigningResolution] = {}
    picked: dict[uuid.UUID, SignerCandidate | None] = {}
    for document in documents:
        key = (document.kind, document.amount, document.currency)
        if key not in resolutions:
            resolutions[key] = evaluate(
                kind=document.kind,
                amount=document.amount,
                currency=document.currency,
                on_date=today,
                grants=grants,
                people=people,
            )
        picked[document.id] = pick_letter_signer(
            resolutions[key],
            document.author_crm_user_id,
            openers,
            document.chosen_signer_crm_user_id,
            author_may_sign=may_sign_own,
        )
    return picked


@dataclass(frozen=True, slots=True)
class SignerOption:
    crm_user_id: int
    full_name: str
    position: str | None


async def letter_signer_options(session: AsyncSession, today: date) -> list[SignerOption]:
    """Кого можно выбрать подписантом письма (ЕД-6): активные держатели действующего полномочия на «исходящее письмо»
    (в том числе отсутствующие — задача перейдёт заместителю), кому доступен переданный черновик. Факт — реестр
    полномочий, а не роль."""
    result = await resolve(session, kind=DocumentKind.LETTER_OUT.value, amount=None, currency=None, on_date=today)
    holders = {c.signer.crm_user_id for c in result.candidates}  # полномочие у каждого своё
    holders |= {r.signer.crm_user_id for r in result.rejected if r.reason == "absent"}
    holders &= await draft_openers(session, holders, today)
    people = await load_holders(session, holders)
    options = [
        SignerOption(uid, people[uid].full_name, people[uid].position)
        for uid in holders
        if uid in people and people[uid].is_active
    ]
    return sorted(options, key=lambda o: (o.full_name.casefold(), o.crm_user_id))


async def check_signer(
    session: AsyncSession,
    crm_user_id: int,
    *,
    kind: str,
    amount: Decimal | None,
    currency: str | None,
    on_date: date,
    kind_label: str | None = None,
) -> SignerCheck:
    """Вправе ли именно этот сотрудник подписать: он среди кандидатов `resolve` (иначе — причина отказа)."""
    result = await resolve(session, kind=kind, amount=amount, currency=currency, on_date=on_date, kind_label=kind_label)
    return signer_check(result, crm_user_id)


def signer_check(result: SigningResolution, crm_user_id: int) -> SignerCheck:
    for item in result.candidates:
        if item.signer.crm_user_id == crm_user_id:
            return SignerCheck(allowed=True, candidate=item, reason=None, message="Вправе подписать.")
    for refusal in result.rejected:
        if refusal.signer.crm_user_id == crm_user_id:
            return SignerCheck(allowed=False, candidate=None, reason=refusal.reason, message=refusal.message)
    return SignerCheck(
        allowed=False,
        candidate=None,
        reason="no_authority",
        message="У сотрудника нет полномочия на этот вид документа. Полномочия ведутся в Настройках → «Права подписи».",
    )

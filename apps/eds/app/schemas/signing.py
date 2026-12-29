"""Схемы реестра полномочий подписи и ответа «кто вправе подписать» (eds.yaml: SigningAuthority*, SigningResolution)."""

import datetime as dt
import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.schemas.common import Amount, Currency, FileRef, PersonRef, Strict

BasisCode = Literal["charter", "order", "power_of_attorney"]
# Состояние полномочия на сегодня: действует; действует, но скоро окончится; ещё не началось; срок вышел; отозвано.
AuthorityStatus = Literal["active", "expiring", "scheduled", "expired", "revoked"]
# Фильтр списка: «действующие» = active + expiring; «недействующие» = scheduled + expired + revoked.
StatusFilter = Literal["active", "expiring", "inactive", "all"]
KindCode = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_]{0,31}$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True)]
# За сколько дней до окончания полномочие считается «истекающим» (экран) и уходит напоминание (задача по расписанию).
EXPIRING_DAYS = 30
REMINDER_DAYS = 14


class SigningAuthorityIn(Strict):
    """Держатель — РОВНО один из двух: сотрудник с учётной записью (`crm_user_id`) или человек без неё
    (`erp_person_id`, сущность «человек» PTY-16; такой человек подписывает вне системы, OBL-1)."""

    crm_user_id: int | None = None
    erp_person_id: int | None = None
    kinds: Annotated[list[KindCode], Field(min_length=1, max_length=30)]
    limit_amount: Amount | None = None
    limit_currency: Currency | None = None
    basis: BasisCode
    basis_number: Annotated[Text | None, Field(max_length=64)] = None
    basis_date: dt.date | None = None
    valid_from: dt.date
    valid_to: dt.date | None = None
    vakolat_url: Annotated[Text | None, Field(max_length=500)] = None
    note: Annotated[Text | None, Field(max_length=2000)] = None

    @model_validator(mode="after")
    def _one_holder(self) -> "SigningAuthorityIn":
        if (self.crm_user_id is None) == (self.erp_person_id is None):
            raise ValueError("Укажите ровно одного держателя: сотрудника или человека без учётной записи.")
        return self


class SigningAuthorityPatch(Strict):
    """Частичное изменение: переданное поле меняется, непереданное остаётся; `null` очищает необязательное поле.
    Владельца (`crm_user_id`) не меняют: другому человеку полномочие выдают заново."""

    kinds: Annotated[list[KindCode], Field(min_length=1, max_length=30)] | None = None
    limit_amount: Amount | None = None
    limit_currency: Currency | None = None
    basis: BasisCode | None = None
    basis_number: Annotated[Text | None, Field(max_length=64)] = None
    basis_date: dt.date | None = None
    valid_from: dt.date | None = None
    valid_to: dt.date | None = None
    vakolat_url: Annotated[Text | None, Field(max_length=500)] = None
    note: Annotated[Text | None, Field(max_length=2000)] = None


class SigningRevokeIn(Strict):
    reason: Annotated[Text, Field(min_length=3, max_length=1000)]


class SigningRevoked(BaseModel):
    at: dt.datetime
    by: PersonRef
    reason: str


class OffSystemHolder(BaseModel):
    """Человек без учётной записи (PTY-16): имя и должность — из проекции `people`, не набранные."""

    erp_person_id: int
    full_name: str
    position: str | None


class SigningAuthority(BaseModel):
    id: uuid.UUID
    # Нет у держателя без учётной записи — тогда заполнен `off_system_holder` (ровно одно из двух).
    holder: PersonRef | None
    off_system_holder: OffSystemHolder | None = None
    holder_position: str | None
    holder_active: bool
    kinds: list[str]
    limit_amount: Amount | None
    limit_currency: Currency | None
    basis: BasisCode
    basis_number: str | None
    basis_date: dt.date | None
    valid_from: dt.date
    valid_to: dt.date | None
    vakolat_url: str | None
    note: str | None
    file: FileRef | None
    status: AuthorityStatus
    expires_in_days: int | None
    revoked: SigningRevoked | None
    created_by: PersonRef
    created_at: dt.datetime
    updated_at: dt.datetime


class SigningAuthorityEvent(BaseModel):
    at: dt.datetime
    action: Literal["issued", "updated", "revoked", "file_replaced", "expiry_reminded"]
    by: PersonRef | None
    comment: str | None
    details: dict[str, object]


class SigningAuthorityDetail(SigningAuthority):
    journal: list[SigningAuthorityEvent]


class SigningAuthorityList(BaseModel):
    items: list[SigningAuthority]


class SigningSetupHint(BaseModel):
    """Подсказка первого запуска: кто подписывает по уставу (из бланка компании) и есть ли уже хоть одно полномочие."""

    has_authorities: bool
    signatory_name: str | None
    signatory_position: str | None
    director: PersonRef | None


# --- «кто вправе подписать» ------------------------------------------------------------------------------------------


class ResolvedAuthority(BaseModel):
    id: uuid.UUID
    basis: BasisCode
    basis_number: str | None
    basis_date: dt.date | None
    valid_to: dt.date | None
    limit_amount: Amount | None
    limit_currency: Currency | None


class SignerCandidate(BaseModel):
    """Кто вправе подписать: полномочие всегда своё. `acting_for` — отсутствующие держатели, чья задача подписи
    пришла этому человеку по замещению (пусто — он подписывает как держатель)."""

    signer: PersonRef
    position: str | None
    acting_for: list[PersonRef]
    authority: ResolvedAuthority
    authorities: list[ResolvedAuthority]
    basis_text: str | None


RejectReason = Literal[
    "revoked",
    "not_started",
    "expired",
    "limit_exceeded",
    "currency_mismatch",
    "holder_inactive",
    "holder_unlinked",
    "absent",
    "deputy_without_authority",
    "deputy_loop",
]


class RejectedSigner(BaseModel):
    signer: PersonRef
    authority_id: uuid.UUID | None
    reason: RejectReason
    message: str


class OffSystemSigner(BaseModel):
    """Уполномоченный без учётной записи: кликом подписать не может (входа нет), подписывает вне системы — бумагой —
    и выбирается подписантом внесённого оригинала (OBL-1)."""

    erp_person_id: int
    full_name: str
    position: str | None
    signs_off_system: Literal[True] = True
    authority: ResolvedAuthority
    authorities: list[ResolvedAuthority]
    basis_text: str | None


class RejectedOffSystemSigner(BaseModel):
    erp_person_id: int
    full_name: str
    authority_id: uuid.UUID
    reason: RejectReason
    message: str


class ResolveStep(BaseModel):
    code: str
    crm_user_id: int | None
    text: str
    erp_person_id: int | None = None


class SigningResolution(BaseModel):
    """Ответ «кто вправе подписать вид X на сумму Y на дату D»; `explanation` — для экрана и будущего помощника."""

    kind: str
    amount: Amount | None
    currency: Currency | None
    on_date: dt.date
    resolved: bool
    candidates: list[SignerCandidate]
    rejected: list[RejectedSigner]
    # OBL-1: полномочные без учётной записи (подпись вне системы) и отклонённые из них; не входят в `candidates`,
    # потому что шаг «Подписать» им выдать нельзя.
    off_system: list[OffSystemSigner] = []
    off_system_rejected: list[RejectedOffSystemSigner] = []
    explanation: list[ResolveStep]


class SignerCheck(BaseModel):
    """Вправе ли конкретный сотрудник подписать: `allowed` и причина отказа текстом."""

    allowed: bool
    candidate: SignerCandidate | None
    reason: RejectReason | Literal["no_authority"] | None
    message: str


class PaperSignerIn(Strict):
    """Подписант бумажного оригинала: сотрудник с учётной записью или человек без неё — ровно один."""

    crm_user_id: int | None = None
    erp_person_id: int | None = None

    @model_validator(mode="after")
    def _one(self) -> "PaperSignerIn":
        if (self.crm_user_id is None) == (self.erp_person_id is None):
            raise ValueError("Укажите ровно одного подписанта.")
        return self


class PaperSignerCheckIn(Strict):
    kind: KindCode
    amount: Amount | None = None
    currency: Currency | None = None
    on_date: dt.date | None = None
    signer: PaperSignerIn


class PaperSigner(BaseModel):
    """Кто подписал оригинал от нас: имя, должность и основание — как записаны в реестре и справочнике людей."""

    crm_user_id: int | None
    erp_person_id: int | None
    full_name: str
    position: str | None
    signs_off_system: bool
    authority: ResolvedAuthority
    basis_text: str | None


class PaperSignerCheck(BaseModel):
    allowed: bool
    signer: PaperSigner | None
    reason: RejectReason | Literal["no_authority"] | None
    message: str


class PaperSignerOptions(BaseModel):
    """Из кого выбирать подписанта бумажного оригинала вида X на сумму Y: уполномоченные с учётной записью и без."""

    kind: str
    on_date: dt.date
    signers: list[PaperSigner]
    #: SIGN-DEPUTY-2: holders who cannot sign because of a replacement and whose deputy has no authority
    blocked: list["SigningBlock"] = Field(default_factory=list)


class SigningPeople(BaseModel):
    """Люди своей компании (проекция PTY-16) для выбора держателя полномочия без учётной записи."""

    items: list[OffSystemHolder]


class SigningWaitingPerson(BaseModel):
    crm_user_id: int
    full_name: str


#: `no_authority` of this kind; the deputy's `limit` or its `currency`; the deputy is away too or disabled;
#: `assigned`: he has an authority, but the step is assigned to the absent holder personally
SigningBlockCause = Literal["no_authority", "limit", "currency", "deputy_absent", "deputy_disabled", "assigned"]


class SigningBlock(BaseModel):
    """SIGN-DEPUTY-2: the signature stands because of a replacement: why, who can fix it, what to do."""

    signer: PersonRef
    deputy: PersonRef
    #: last day of the replacement
    until: dt.date
    #: what actually stops the deputy; the advice follows it
    cause: SigningBlockCause
    #: the deputy is replaced too: only ending the signer's replacement helps
    deputy_away: bool = False
    #: who can give the deputy a signing authority (`signing.manage`)
    grant_by: list[PersonRef]
    #: the whole refusal in words
    message: str


class SigningReplacementGap(BaseModel):
    """SIGN-DEPUTY-2: a warning on saving a replacement, never a ban."""

    #: the deputy cannot sign something the holder signs in the period of the replacement
    gap: bool
    cause: SigningBlockCause | None = None
    #: the deputy has the authority for a part of the days of the replacement only
    partial: bool = False
    #: the deputy is replaced on these days too: giving him a right would not help
    deputy_away: bool = False
    grant_by: list[PersonRef]


class SigningDeputyVisa(BaseModel):
    """A visa a deputy put for an absent holder (SIGN-DEPUTY-1)."""

    permission: str
    by: SigningWaitingPerson
    on_behalf_of: SigningWaitingPerson


class SigningWaiting(BaseModel):
    """CONTRACT-SIGN-1: who is expected on the open signing route of an ERP document."""

    step: Literal["visa", "sign"] | None
    people: list[SigningWaitingPerson]
    #: SIGN-NEXT-1: the route the caller may decide on now; `None` when the step is not theirs.
    approval_id: uuid.UUID | None
    #: SIGN-DEPUTY-1: who puts the awaited visa for an absent one of `people`.
    deputies: list[SigningWaitingPerson]
    #: SIGN-DEPUTY-1: visas of the latest round that a deputy put.
    visas: list[SigningDeputyVisa]
    #: SIGN-DEPUTY-2: the awaited signature stands because its holder is replaced.
    block: "SigningBlock | None" = None

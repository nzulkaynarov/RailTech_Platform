"""Схемы реестра полномочий подписи и ответа «кто вправе подписать» (eds.yaml: SigningAuthority*, SigningResolution)."""

import datetime as dt
import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, Field, PrivateAttr, StringConstraints, model_validator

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


class SignerReplacement(BaseModel):
    """SIGN-DEPUTY-3: the holder is replaced on the day: who by and until when. The right stays theirs."""

    by: PersonRef
    until: dt.date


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
    #: absent holders who keep their own right to sign while the task is with a deputy; not part of the API
    _own_right: list[SignerCandidate] = PrivateAttr(default_factory=list)
    #: every absent holder with an own right: who replaces them and until when
    _replaced: dict[int, "SignerReplacement"] = PrivateAttr(default_factory=dict)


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


class SignedDocumentRef(Strict):
    """The ERP document and its edition a paper or company signature is recorded on (`kind` is the check's own)."""

    object_id: int = Field(ge=1)
    version: int | None = None


class PaperSignerCheckIn(Strict):
    kind: KindCode
    amount: Amount | None = None
    currency: Currency | None = None
    on_date: dt.date | None = None
    signer: PaperSignerIn
    document: SignedDocumentRef | None = None


class PaperSigner(BaseModel):
    """Кто подписал оригинал от нас: имя, должность и основание — как записаны в реестре и справочнике людей."""

    crm_user_id: int | None
    erp_person_id: int | None
    full_name: str
    position: str | None
    signs_off_system: bool
    authority: ResolvedAuthority
    basis_text: str | None
    #: false: may be named, but is never taken without a name (the replaced holder whose task goes to the deputy)
    by_default: bool = True
    replaced: SignerReplacement | None = None
    #: filled when the document is named: this person may not sign it (`own_deputy_visa`)
    signature_bar: "SignatureBar | None" = None


class PaperSignerCheck(BaseModel):
    allowed: bool
    signer: PaperSigner | None
    reason: RejectReason | Literal["no_authority", "own_deputy_visa"] | None
    message: str
    signature_bar: "SignatureBar | None" = None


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
    """SIGN-DEPUTY-2: only the replaced signer himself can sign this step: why the deputy cannot."""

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


class SignatureBar(BaseModel):
    """SIGN-DEPUTY-3: the signer of the step put a visa of this route for an absent holder, so may not sign it: the
    visa for the replaced person and the signature are different people (owner decision 2026-12-31)."""

    reason: Literal["own_deputy_visa"] = "own_deputy_visa"
    signer: PersonRef
    #: for whom the signer put a visa
    visas_for: list[PersonRef]
    #: those of them who can put the visa themselves on a new round
    own_visa_by: list[PersonRef]
    #: who else may be named as the signer, the replaced holders who keep their own right included
    other_signers: list[PersonRef]
    #: holders without an account: they sign on paper
    off_system_signers: list[str] = Field(default_factory=list)
    #: false for a signature recorded on paper: there is no step the barred signer could refuse
    refusable: bool = True
    #: false — the route gives the sender no window to choose a signer: no other person is named
    choosable: bool = True
    #: the step sits with the signer's deputy, who can sign: no refusal is advised
    deputy_signs: PersonRef | None = None
    #: the other way round: the signer is the barred deputy, and the holder they cover can take the step
    holder_signs: PersonRef | None = None
    #: whose replacement brought the task to the signer: ending it sends the document to them
    end_replacement_by: list[PersonRef]
    #: who can give a signing authority to another person; empty when `other_signers` is not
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
    #: SIGN-DEPUTY-2: the awaited signature is the replaced holder's alone.
    block: "SigningBlock | None" = None
    #: SIGN-DEPUTY-3: the awaited signer may not sign: they put a visa of this route for an absent one.
    signature_bar: SignatureBar | None = None

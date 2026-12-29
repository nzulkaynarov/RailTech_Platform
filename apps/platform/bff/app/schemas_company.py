"""Модели Admin · Компания — схемы `Company*`, `Brand*`, `Numbering*`, `QuoteDefaults*`, `Charge*`,
`DocumentTemplate*`, `EmailTemplate*`, `Reference*`, `Catalog*`, `CategoryRequest*`,
`PlatformSettings*`, `FxRate*` из packages/contracts/openapi/platform-bff.yaml (0.8.0, 0.13.0) и
перевод ответов ERP.

Поля с ограничением (правило 6 CONVENTIONS): маржа в условиях КП — группа `cost_margin`.
"""

import datetime
import hashlib
from collections.abc import Collection, Mapping
from typing import Annotated, Any, ClassVar, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.clients.erp_company import media_path
from app.schemas_dictionaries import LocalizedName, localized

DocumentKind = Literal["quote", "contract", "invoice", "act", "letter"]
NumberingKind = Literal[
    "request",
    "project",
    "quote",
    "contract",
    "invoice",
    "act",
    "receipt",
    "delivery_note",
    "purchase_order",
    "shipment",
    "partner_contract",
    "letter",
    "letter_in",
    "outgoing",
    "memo",
    "application",
    "report",
    "import",
    "ticket",
]
# Обращение сотрудника: обозначение хранит CRM (`/api/v1/staff-tickets/label`, СЦ-5).
TICKET_KIND: NumberingKind = "ticket"
# Виды номеров документооборота (EDS `/api/v1/numbering-labels`, задача «Н2»).
EDS_KINDS: tuple[NumberingKind, ...] = (
    "letter_in",
    "outgoing",
    "memo",
    "application",
    "report",
    "import",
)
ResetPeriod = Literal["never", "yearly", "monthly"]
ReferenceKind = Literal["countries", "currencies", "units", "delivery-basis"]
RequestStatus = Literal["pending", "approved", "rejected"]
TemplateKind = Literal[
    "letter", "report", "custom", "contract", "invoice", "act", "receipt", "delivery_note", "quote"
]

# Вид шаблона документа контракта <-> код вида ERP (`DocumentTemplateKind.code`).
TEMPLATE_KIND_TO_ERP: dict[str, str] = {
    "letter": "LETTER",
    "report": "REPORT",
    "custom": "CUSTOM",
    "contract": "CONTRACT",
    "invoice": "INVOICE",
    "act": "ACT",
    "receipt": "RECEIPT",
    "delivery_note": "DELIVERY_NOTE",
    "quote": "QUOTE",
}
TEMPLATE_KIND_FROM_ERP: dict[str, TemplateKind] = {
    "LETTER": "letter",
    "REPORT": "report",
    "CUSTOM": "custom",
    "CONTRACT": "contract",
    "INVOICE": "invoice",
    "ACT": "act",
    "RECEIPT": "receipt",
    "DELIVERY_NOTE": "delivery_note",
    "QUOTE": "quote",
}

# Вид номера контракта <-> код ERP (все виды номеров ERP, задача «Н»).
KIND_FROM_ERP: dict[str, NumberingKind] = {
    "REQ": "request",
    "PRJ": "project",
    "KP": "quote",
    "CT": "contract",
    "INV": "invoice",
    "ACT": "act",
    "RCP": "receipt",
    "DN": "delivery_note",
    "PO": "purchase_order",
    "SHP": "shipment",
    "PART": "partner_contract",
    "DOC": "letter",
}
KIND_TO_ERP: dict[str, str] = {kind: code for code, kind in KIND_FROM_ERP.items()}
MARGIN_FIELDS = (
    "default_margin_percent",
    "min_margin_percent",
    "target_margin_percent",
    "price_rounding_step",
)
COST_MARGIN_GROUP = "cost_margin"

_PREFIX = r"^[A-Za-z0-9_-]*$"
_ID = r"^[0-9]+$"


# --- общее ------------------------------------------------------------------------------------


class Body(BaseModel):
    """Тело запроса: лишних полей нет; `sent()` — только присланные поля (для запроса к ERP)."""

    model_config = ConfigDict(extra="forbid")

    def sent(self) -> dict[str, Any]:
        return self.model_dump(include=self.model_fields_set)


class Patch(Body):
    """Тело изменения: не присланное не меняется; хотя бы одно поле; `null` — где разрешён."""

    nullable: ClassVar[frozenset[str]] = frozenset()

    @model_validator(mode="after")
    def _not_empty(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("укажите хотя бы одно поле")
        for name in self.model_fields_set:
            if getattr(self, name) is None and name not in self.nullable:
                raise ValueError("поле не может быть пустым")
        return self


def text(value: Any) -> str:
    return "" if value is None else str(value)


def dec(value: Any) -> str | None:
    return None if value is None or value == "" else str(value)


def ident(value: Any) -> str:
    return str(value)


def opt_ident(value: Any) -> str | None:
    return None if value is None else str(value)


def flag(value: Any) -> bool:
    return bool(value)


def whole(value: Any, default: int = 0) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def maybe_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


# --- реквизиты ----------------------------------------------------------------------------------


class CompanyProfile(BaseModel):
    name: str
    inn: str | None
    bank_account: str
    mfo: str
    legal_address: str
    phone: str
    contact_person: str
    website: str
    email: str
    country: int | None
    has_iso9001: bool
    logo_url: str | None


class CompanyProfileUpdate(Patch):
    nullable: ClassVar[frozenset[str]] = frozenset({"inn", "country"})

    name: str | None = Field(default=None, min_length=1, max_length=255)
    inn: str | None = None
    bank_account: str | None = Field(default=None, max_length=50)
    mfo: str | None = Field(default=None, max_length=10)
    legal_address: str | None = None
    phone: str | None = Field(default=None, max_length=50)
    contact_person: str | None = Field(default=None, max_length=255)
    website: str | None = Field(default=None, max_length=255)
    email: str | None = Field(default=None, max_length=254)
    country: int | None = None
    has_iso9001: bool | None = None


COMPANY_LOGO_IMAGE = "/api/v1/admin/company/logo/image"
BRAND_LOGO_IMAGE = "/api/v1/admin/company/brand/logo/image"


def logo_ref(url: Any, endpoint: str) -> str | None:
    """Логотип для `<img>`: адрес BFF (тот же origin), не ERP; `v` сбрасывает кэш при замене."""
    path = media_path(url)
    if path is None:
        return None
    # версия — от всего адреса: путь логотипа компании один, новая загрузка меняет только `?v=`
    digest = hashlib.sha1(str(url).encode()).hexdigest()[:10]  # noqa: S324
    return f"{endpoint}?v={digest}"


def to_company(raw: Mapping[str, Any]) -> CompanyProfile:
    return CompanyProfile(
        name=text(raw.get("name")),
        inn=None if raw.get("inn") in (None, "") else text(raw["inn"]),
        bank_account=text(raw.get("bank_account")),
        mfo=text(raw.get("mfo")),
        legal_address=text(raw.get("legal_address")),
        phone=text(raw.get("phone")),
        contact_person=text(raw.get("contact_person")),
        website=text(raw.get("website")),
        email=text(raw.get("email")),
        country=maybe_int(raw.get("country")),
        has_iso9001=flag(raw.get("has_iso9001")),
        logo_url=logo_ref(raw.get("logo"), COMPANY_LOGO_IMAGE),
    )


# --- бланк и бренд -----------------------------------------------------------------------------

BRAND_TEXT = (
    "legal_name",
    "inn",
    "legal_address",
    "bank_details",
    "signatory_name",
    "signatory_position",
    "footer_text",
    "accent_color",
    "secondary_color",
    "contract_acceptance_text",
    "contract_liability_text",
    "contract_extra_terms_text",
    "act_closing_text",
)
BRAND_FLAGS = (
    "show_bank_in_header",
    "use_company_defaults",
    "show_logo",
    "show_lead_time",
    "show_fx_note",
)
_PRESETS = ("light", "boxed", "bold", "striped")
_FONTS = ("sans", "serif")


class BrandVariant(BaseModel):
    """Бланк на узбекском или английском (TPL-3): пустое поле — печатается русский текст."""

    model_config = ConfigDict(extra="forbid")

    legal_name: str = Field(default="", max_length=255)
    legal_address: str = Field(default="", max_length=2000)
    signatory_position: str = Field(default="", max_length=255)
    footer_text: str = Field(default="", max_length=2000)


class BrandTranslations(BaseModel):
    model_config = ConfigDict(extra="forbid")

    uz: BrandVariant = Field(default_factory=BrandVariant)
    en: BrandVariant = Field(default_factory=BrandVariant)


class BrandProfile(BaseModel):
    legal_name: str
    inn: str
    legal_address: str
    bank_details: str
    signatory_name: str
    signatory_position: str
    footer_text: str
    accent_color: str
    secondary_color: str
    contract_acceptance_text: str
    contract_liability_text: str
    contract_extra_terms_text: str
    act_closing_text: str
    layout_preset: Literal["light", "boxed", "bold", "striped"]
    font_family: Literal["sans", "serif"]
    show_bank_in_header: bool
    use_company_defaults: bool
    show_logo: bool
    show_lead_time: bool
    show_fx_note: bool
    logo_url: str | None
    inherited: dict[str, str] | None
    translations: BrandTranslations


class BrandProfileUpdate(Patch):
    legal_name: str | None = None
    inn: str | None = None
    legal_address: str | None = None
    bank_details: str | None = None
    signatory_name: str | None = None
    signatory_position: str | None = None
    footer_text: str | None = None
    accent_color: str | None = None
    secondary_color: str | None = None
    contract_acceptance_text: str | None = None
    contract_liability_text: str | None = None
    contract_extra_terms_text: str | None = None
    act_closing_text: str | None = None
    layout_preset: Literal["light", "boxed", "bold", "striped"] | None = None
    font_family: Literal["sans", "serif"] | None = None
    show_bank_in_header: bool | None = None
    use_company_defaults: bool | None = None
    show_logo: bool | None = None
    show_lead_time: bool | None = None
    show_fx_note: bool | None = None
    translations: BrandTranslations | None = None


class BrandPreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: DocumentKind
    draft: BrandProfileUpdate | None = None


class DocumentPreview(BaseModel):
    html: str
    warnings: list[str] | None = None


class QuoteTemplateParams(BaseModel):
    """Параметры вида «КП»: что печатает лист КП (TEMPLATES-QUOTE-KIND); умолчания ставит ERP."""

    model_config = ConfigDict(extra="forbid")

    show_cover: bool = Field(default=True, description="Печатать сопроводительный текст")
    print_own_article: bool = Field(
        default=False, description="Печатать внутренний артикул рядом с обозначением товара"
    )
    sign_place: bool = Field(default=False, description="Печатать строку подписи и места печати")


class DocumentSampleIn(Body):
    """Образец настоящим генератором (ДОК-14): `kind` — вид бланка («Реквизиты и бланк») либо
    `template_kind` + `body_html` — текст из редактора шаблонов."""

    kind: DocumentKind | None = None
    template_kind: TemplateKind | None = None
    body_html: str | None = None
    template_id: int | None = Field(
        default=None,
        description=(
            "Сохранённый шаблон: вместо `body_html` — его текст на языке `language` "
            "(пусто — русский), "
            "вид берётся у шаблона; вместе с `body_html` (шаблон открыт в редакторе, ПК-1) — "
            "название и подписи сторон образца договора"
        ),
    )
    draft: BrandProfileUpdate | None = None
    language: Literal["ru", "en", "uz"] | None = None
    quote_params: QuoteTemplateParams | None = Field(
        default=None,
        description="Несохранённые параметры вида «КП» из редактора: образец покажет их как есть",
    )


class DocumentSample(BaseModel):
    id: str
    status: Literal["pending", "ready", "failed"]
    warnings: list[str] | None = None
    failure_code: str | None = None


def to_brand(raw: Mapping[str, Any]) -> BrandProfile:
    inherited = raw.get("inherited_preview")
    preset = raw.get("layout_preset")
    font = raw.get("font_family")
    return BrandProfile(
        **{name: text(raw.get(name)) for name in BRAND_TEXT},
        **{name: flag(raw.get(name)) for name in BRAND_FLAGS},
        layout_preset=preset if preset in _PRESETS else "light",
        font_family=font if font in _FONTS else "sans",
        logo_url=logo_ref(raw.get("logo_url") or raw.get("logo"), BRAND_LOGO_IMAGE),
        inherited={k: text(v) for k, v in inherited.items()}
        if isinstance(inherited, dict)
        else None,
        translations=_translations(raw.get("translations")),
    )


def _translations(raw: Any) -> BrandTranslations:
    """Варианты бланка из ERP: только известные языки и поля, остальное отбрасывается."""
    if not isinstance(raw, dict):
        return BrandTranslations()
    fields = BrandVariant.model_fields

    def variant(value: Any) -> BrandVariant:
        if not isinstance(value, dict):
            return BrandVariant()
        return BrandVariant(**{k: text(v) for k, v in value.items() if k in fields})

    return BrandTranslations(uz=variant(raw.get("uz")), en=variant(raw.get("en")))


# --- нумерация ---------------------------------------------------------------------------------


class NumberingScheme(BaseModel):
    pattern: str
    padding: int
    reset_period: ResetPeriod
    start_value: int
    type_labels: dict[str, str]
    prefix: str
    is_effective: bool
    #: Шаблоны номеров видов, которые EDS даёт править (сейчас `import`): `{label}-{year}-{seq:4}`
    type_templates: dict[str, str] = Field(default_factory=dict)


class NumberingUpdate(Patch):
    pattern: str | None = Field(default=None, min_length=1, max_length=100)
    padding: int | None = Field(default=None, ge=1, le=10)
    reset_period: ResetPeriod | None = None
    start_value: int | None = Field(default=None, ge=0)
    type_labels: dict[str, str] | None = None
    prefix: str | None = Field(default=None, max_length=16, pattern=_PREFIX)
    type_templates: dict[str, Annotated[str, Field(max_length=64)]] | None = None


class NumberingPreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pattern: str = Field(min_length=1, max_length=100)
    padding: int = Field(ge=1, le=10)
    reset_period: ResetPeriod
    start_value: int = Field(ge=0)
    type_labels: dict[str, str] | None = None
    prefix: str | None = Field(default=None, max_length=16, pattern=_PREFIX)


class NumberingPreviewItem(BaseModel):
    kind: NumberingKind
    label: str
    number: str


class NumberingPreview(BaseModel):
    items: list[NumberingPreviewItem]


def labels_to_erp(labels: Mapping[str, str]) -> dict[str, str]:
    """Обозначения видов документов контракта -> коды ERP; неизвестный вид пропускается."""
    return {KIND_TO_ERP[k]: v for k, v in labels.items() if k in KIND_TO_ERP}


def to_numbering(raw: Mapping[str, Any]) -> NumberingScheme:
    labels = raw.get("type_labels")
    period = raw.get("reset_period")
    return NumberingScheme(
        pattern=text(raw.get("pattern")),
        padding=whole(raw.get("padding"), 5),
        reset_period=period if period in ("never", "yearly", "monthly") else "yearly",
        start_value=whole(raw.get("start_value")),
        type_labels={
            KIND_FROM_ERP[k]: text(v)
            for k, v in (labels.items() if isinstance(labels, dict) else [])
            if k in KIND_FROM_ERP
        },
        prefix=text(raw.get("prefix")),
        is_effective=flag(raw.get("is_effective")),
    )


def eds_labels(raw: Mapping[str, Any]) -> list[tuple[NumberingKind, str, str, str]]:
    """Ответ EDS `NumberLabels` -> (вид, обозначение, образец, шаблон); чужой вид пропускается."""
    out: list[tuple[NumberingKind, str, str, str]] = []
    for row in raw.get("items") or []:
        kind = row.get("kind") if isinstance(row, dict) else None
        if kind in EDS_KINDS:
            out.append(
                (kind, text(row.get("label")), text(row.get("example")), text(row.get("template")))
            )
    return out


def with_registry(
    rows: list[tuple[NumberingKind, str, str, str]], scheme: Mapping[str, Any]
) -> list[tuple[NumberingKind, str, str, str]]:
    """Настройка реестра из ERP (`registry_labels`, `registry_templates`, `registry_samples`) поверх
    строк копии EDS: копия отстаёт на доставку события, а экран обязан показать сохранённое."""
    labels = scheme.get("registry_labels") or {}
    templates = scheme.get("registry_templates") or {}
    samples = scheme.get("registry_samples") or {}
    out = []
    for kind, label, example, template in rows:
        new_label = text(labels.get(kind)) or label
        # Образец вида с заданным шаблоном считает ERP; иначе в образце копии меняется обозначение.
        sample = text(samples.get(kind)) or example.replace(label, new_label, 1)
        out.append((kind, new_label, sample, text(templates.get(kind)) or template))
    return out


def ticket_label(raw: Mapping[str, Any]) -> tuple[str, str]:
    """Ответ CRM `TicketLabelOut` -> (обозначение, образец)."""
    return text(raw.get("label")), text(raw.get("example"))


def ticket_preview(
    label: str, example: str, draft: Mapping[str, str] | None
) -> NumberingPreviewItem:
    """Образец номера обращения (`TK-0001`) с несохранённым обозначением из черновика формы."""
    wanted = ((draft or {}).get(TICKET_KIND) or "").strip().upper() or label
    tail = example.rsplit("-", 1)[1] if "-" in example else "0001"
    return NumberingPreviewItem(kind=TICKET_KIND, label=wanted, number=f"{wanted}-{tail}")


def eds_preview(
    rows: list[tuple[NumberingKind, str, str, str]], draft: Mapping[str, str] | None
) -> list[NumberingPreviewItem]:
    """Образец номеров EDS с несохранённым обозначением: в начале образца меняется само обозначение;
    образец с обозначением не в начале (свой шаблон) остаётся как есть."""
    items: list[NumberingPreviewItem] = []
    for kind, label, example, _ in rows:
        wanted = ((draft or {}).get(kind) or "").strip() or label
        number = wanted + example.removeprefix(label) if example.startswith(label) else example
        items.append(NumberingPreviewItem(kind=kind, label=wanted, number=number))
    return items


def to_numbering_preview(raw: Mapping[str, Any]) -> NumberingPreview:
    items: list[NumberingPreviewItem] = []
    for row in raw.get("results") or []:
        if isinstance(row, dict) and row.get("type_code") in KIND_FROM_ERP:
            items.append(
                NumberingPreviewItem(
                    kind=KIND_FROM_ERP[row["type_code"]],
                    label=text(row.get("label")),
                    number=text(row.get("number")),
                )
            )
    return NumberingPreview(items=items)


# --- условия КП --------------------------------------------------------------------------------


class QuoteDefaults(BaseModel):
    default_cost_currency: str | None
    default_delivery_basis: str | None
    default_vat_rate: str | None
    default_margin_percent: str | None = None
    min_margin_percent: str | None = None
    target_margin_percent: str | None = None
    price_rounding_step: str | None = None
    default_offer_validity_days: int | None
    payment_terms_days: int | None
    remind_overdue_invoices: bool
    notify_contract_renewal: bool
    default_payment_terms: str
    default_warranty_months: int | None
    catalog_price_visibility: Literal["cabinet", "on_request"]
    catalog_publish_threshold: int
    # X-16: обязательные коды для публикации карточки (МХИК; ТН ВЭД ввозимого товара).
    catalog_require_mxik: bool = True
    catalog_require_hs_imported: bool = True
    fx_rate_max_age_days: int
    # Сроки (задача «Н3c»): подтверждение и окончание цен партнёров, пауза напоминаний об акте.
    offer_confirm_days: int
    offer_expiring_days: int
    act_reminder_hours: int
    # ДОК-10: правила договора по шаблону («Правила работы · Продажи»)
    contract_auto_send: bool = True
    contract_sign_before_send: bool = True
    contract_deviations_allowed: bool = True
    request_resolution: Literal["always", "never"] = "always"
    contract_four_eyes: bool = True
    default_client_contract_template: int | None = None
    default_partner_contract_template: int | None = None
    # ДС-1: срок договора («Правила работы · Продажи»)
    contract_term_rule: Literal["calendar_year", "twelve_months", "open"] = "calendar_year"
    contract_auto_renew: bool = True
    contract_notice_days: int = 30
    contract_next_year_from_day: int = 1
    contract_remind_first_days: int = 30
    contract_remind_last_days: int = 7
    contract_foreign_remind_days: int = 45
    contract_expired_action: Literal["block", "warn"] = "block"
    contract_foreign_by_agreement: bool = True
    contract_gating_kinds: list[Literal["partner", "supply", "services"]] = []
    # ОСН-1: какие базовые документы получает кандидат в партнёры (настройка компании)
    partner_base_roles: list[Literal["partnership", "nda", "offer"]] = ["partnership", "nda"]


class QuoteDefaultsUpdate(Patch):
    nullable: ClassVar[frozenset[str]] = frozenset(
        {
            "default_cost_currency",
            "default_delivery_basis",
            "default_vat_rate",
            "default_margin_percent",
            "default_offer_validity_days",
            "payment_terms_days",
            "default_warranty_months",
            "default_client_contract_template",
            "default_partner_contract_template",
        }
    )

    default_cost_currency: str | None = None
    default_delivery_basis: str | None = None
    default_vat_rate: str | None = Field(default=None, pattern=r"^-?[0-9]+(\.[0-9]+)?$")
    default_margin_percent: str | None = Field(default=None, pattern=r"^-?[0-9]+(\.[0-9]+)?$")
    min_margin_percent: str | None = Field(default=None, pattern=r"^-?[0-9]+(\.[0-9]+)?$")
    target_margin_percent: str | None = Field(default=None, pattern=r"^-?[0-9]+(\.[0-9]+)?$")
    price_rounding_step: str | None = Field(default=None, pattern=r"^[0-9]+(\.[0-9]+)?$")
    default_offer_validity_days: int | None = Field(default=None, ge=0)
    payment_terms_days: int | None = Field(default=None, ge=0)
    remind_overdue_invoices: bool | None = None
    notify_contract_renewal: bool | None = None
    default_payment_terms: str | None = None
    default_warranty_months: int | None = Field(default=None, ge=0)
    catalog_price_visibility: Literal["cabinet", "on_request"] | None = None
    catalog_publish_threshold: int | None = Field(default=None, ge=1, le=100)
    catalog_require_mxik: bool | None = None
    catalog_require_hs_imported: bool | None = None
    fx_rate_max_age_days: int | None = Field(default=None, ge=1, le=90)
    offer_confirm_days: int | None = Field(default=None, ge=1, le=365)
    offer_expiring_days: int | None = Field(default=None, ge=1, le=90)
    act_reminder_hours: int | None = Field(default=None, ge=1, le=720)
    contract_auto_send: bool | None = None
    contract_sign_before_send: bool | None = None
    contract_deviations_allowed: bool | None = None
    request_resolution: Literal["always", "never"] | None = None
    contract_four_eyes: bool | None = None
    default_client_contract_template: int | None = None
    default_partner_contract_template: int | None = None
    contract_term_rule: Literal["calendar_year", "twelve_months", "open"] | None = None
    contract_auto_renew: bool | None = None
    contract_notice_days: int | None = Field(default=None, ge=0, le=365)
    contract_next_year_from_day: int | None = Field(default=None, ge=1, le=31)
    contract_remind_first_days: int | None = Field(default=None, ge=1, le=365)
    contract_remind_last_days: int | None = Field(default=None, ge=1, le=365)
    contract_foreign_remind_days: int | None = Field(default=None, ge=1, le=365)
    contract_expired_action: Literal["block", "warn"] | None = None
    contract_foreign_by_agreement: bool | None = None
    contract_gating_kinds: list[Literal["partner", "supply", "services"]] | None = None
    partner_base_roles: list[Literal["partnership", "nda", "offer"]] | None = None


def _pick(value: Any, allowed: tuple[str, ...], default: str) -> str:
    return value if isinstance(value, str) and value in allowed else default


def to_quote_defaults(raw: Mapping[str, Any], visible_groups: Collection[str]) -> QuoteDefaults:
    """Условия КП; поля маржи — только при праве на группу `cost_margin` (иначе в ответе их нет)."""
    visibility = raw.get("catalog_price_visibility")
    values: dict[str, Any] = {
        "default_cost_currency": raw.get("default_cost_currency_code") or None,
        "default_delivery_basis": raw.get("default_delivery_basis_code") or None,
        "default_vat_rate": dec(raw.get("default_vat_rate")),
        "default_offer_validity_days": maybe_int(raw.get("default_offer_validity_days")),
        "payment_terms_days": maybe_int(raw.get("payment_terms_days")),
        "remind_overdue_invoices": raw.get("remind_overdue_invoices") is True,
        "notify_contract_renewal": raw.get("notify_contract_renewal") is True,
        "default_payment_terms": text(raw.get("default_payment_terms")),
        "default_warranty_months": maybe_int(raw.get("default_warranty_months")),
        "catalog_price_visibility": visibility if visibility == "cabinet" else "on_request",
        "catalog_publish_threshold": whole(raw.get("catalog_publish_threshold"), 70),
        "catalog_require_mxik": raw.get("catalog_require_mxik") is not False,
        "catalog_require_hs_imported": raw.get("catalog_require_hs_imported") is not False,
        "fx_rate_max_age_days": whole(raw.get("fx_rate_max_age_days"), 7),
        "offer_confirm_days": whole(raw.get("offer_confirm_days"), 30),
        "offer_expiring_days": whole(raw.get("offer_expiring_days"), 14),
        "act_reminder_hours": whole(raw.get("act_reminder_hours"), 24),
        "contract_auto_send": raw.get("contract_auto_send") is not False,
        "contract_sign_before_send": raw.get("contract_sign_before_send") is not False,
        "contract_deviations_allowed": raw.get("contract_deviations_allowed") is not False,
        "request_resolution": "never" if raw.get("request_resolution") == "never" else "always",
        "contract_four_eyes": raw.get("contract_four_eyes") is not False,
        "default_client_contract_template": maybe_int(raw.get("default_client_contract_template")),
        "default_partner_contract_template": maybe_int(
            raw.get("default_partner_contract_template")
        ),
        "contract_term_rule": _pick(
            raw.get("contract_term_rule"),
            ("calendar_year", "twelve_months", "open"),
            "calendar_year",
        ),
        "contract_auto_renew": raw.get("contract_auto_renew") is not False,
        "contract_notice_days": whole(raw.get("contract_notice_days"), 30),
        "contract_next_year_from_day": whole(raw.get("contract_next_year_from_day"), 1),
        "contract_remind_first_days": whole(raw.get("contract_remind_first_days"), 30),
        "contract_remind_last_days": whole(raw.get("contract_remind_last_days"), 7),
        "contract_foreign_remind_days": whole(raw.get("contract_foreign_remind_days"), 45),
        "contract_foreign_by_agreement": raw.get("contract_foreign_by_agreement") is not False,
        "contract_gating_kinds": [
            k
            for k in (raw.get("contract_gating_kinds") or [])
            if k in ("partner", "supply", "services")
        ],
        "partner_base_roles": [
            r
            for r in (raw.get("partner_base_roles") or ["partnership", "nda"])
            if r in ("partnership", "nda", "offer")
        ],
        "contract_expired_action": _pick(
            raw.get("contract_expired_action"), ("block", "warn"), "block"
        ),
    }
    if COST_MARGIN_GROUP in visible_groups:
        for name in MARGIN_FIELDS:
            values[name] = dec(raw.get(name))
    return QuoteDefaults(**values)


# --- статьи расхода ----------------------------------------------------------------------------


class ChargeType(BaseModel):
    id: str
    code: str
    name: str


class ChargeTypeList(BaseModel):
    items: list[ChargeType]


class ChargeTemplate(BaseModel):
    id: str
    delivery_basis: str
    delivery_basis_name: str
    charge_type: str
    charge_type_name: str
    default_amount: str
    default_rate_percent: str | None
    is_deduction: bool
    sort_order: int
    is_active: bool


class ChargeTemplateList(BaseModel):
    items: list[ChargeTemplate]


_DECIMAL = r"^-?[0-9]+(\.[0-9]+)?$"


class ChargeTemplateIn(Body):
    delivery_basis: str = Field(min_length=1)
    charge_type: str = Field(min_length=1)
    default_amount: str | None = Field(default=None, pattern=_DECIMAL)
    default_rate_percent: str | None = Field(default=None, pattern=_DECIMAL)
    is_deduction: bool | None = None
    sort_order: int | None = None
    is_active: bool | None = None


class ChargeTemplateUpdate(Patch):
    nullable: ClassVar[frozenset[str]] = frozenset({"default_rate_percent"})

    delivery_basis: str | None = Field(default=None, min_length=1)
    charge_type: str | None = Field(default=None, min_length=1)
    default_amount: str | None = Field(default=None, pattern=_DECIMAL)
    default_rate_percent: str | None = Field(default=None, pattern=_DECIMAL)
    is_deduction: bool | None = None
    sort_order: int | None = None
    is_active: bool | None = None


def to_charge_type(raw: Mapping[str, Any]) -> ChargeType:
    return ChargeType(
        id=ident(raw.get("id")), code=text(raw.get("code")), name=text(raw.get("name"))
    )


def to_charge_template(raw: Mapping[str, Any]) -> ChargeTemplate:
    return ChargeTemplate(
        id=ident(raw.get("id")),
        delivery_basis=text(raw.get("delivery_basis")),
        delivery_basis_name=text(raw.get("delivery_basis_name")),
        charge_type=text(raw.get("charge_type")),
        charge_type_name=text(raw.get("charge_type_name")),
        default_amount=text(raw.get("default_amount")) or "0",
        default_rate_percent=dec(raw.get("default_rate_percent")),
        is_deduction=flag(raw.get("is_deduction")),
        sort_order=whole(raw.get("sort_order")),
        is_active=flag(raw.get("is_active", True)),
    )


# --- банковские счета компании (решение владельца 2026-11-11) ----------------------------------

_CURRENCY = r"^[A-Z]{3}$"


class CompanyBankAccount(BaseModel):
    id: str
    bank_country: str
    holder_name: str
    holder_name_latin: str
    bank_name: str
    bank_address: str
    mfo: str
    account: str
    currency: str
    swift: str
    intermediary_swift: str
    intermediary_account: str
    correspondent_bank: str
    is_default: bool
    is_active: bool
    order: int


class CompanyBankAccountList(BaseModel):
    items: list[CompanyBankAccount]


class CompanyBankAccountIn(Body):
    bank_country: str | None = Field(default=None, max_length=2)
    holder_name: str | None = Field(default=None, max_length=255)
    holder_name_latin: str | None = Field(default=None, max_length=140)
    bank_name: str | None = Field(default=None, max_length=255)
    bank_address: str | None = Field(default=None, max_length=255)
    mfo: str | None = Field(default=None, max_length=15)
    account: str = Field(min_length=1, max_length=50)
    currency: str = Field(pattern=_CURRENCY)
    swift: str | None = Field(default=None, max_length=11)
    intermediary_swift: str | None = Field(default=None, max_length=11)
    intermediary_account: str | None = Field(default=None, max_length=50)
    correspondent_bank: str | None = Field(default=None, max_length=2000)
    is_default: bool | None = None
    is_active: bool | None = None
    order: int | None = Field(default=None, ge=0)


class CompanyBankAccountUpdate(Patch):
    bank_country: str | None = Field(default=None, max_length=2)
    holder_name: str | None = Field(default=None, max_length=255)
    holder_name_latin: str | None = Field(default=None, max_length=140)
    bank_name: str | None = Field(default=None, max_length=255)
    bank_address: str | None = Field(default=None, max_length=255)
    mfo: str | None = Field(default=None, max_length=15)
    account: str | None = Field(default=None, min_length=1, max_length=50)
    currency: str | None = Field(default=None, pattern=_CURRENCY)
    swift: str | None = Field(default=None, max_length=11)
    intermediary_swift: str | None = Field(default=None, max_length=11)
    intermediary_account: str | None = Field(default=None, max_length=50)
    correspondent_bank: str | None = Field(default=None, max_length=2000)
    is_default: bool | None = None
    is_active: bool | None = None
    order: int | None = Field(default=None, ge=0)


def to_bank_account(raw: Mapping[str, Any]) -> CompanyBankAccount:
    return CompanyBankAccount(
        id=ident(raw.get("id")),
        bank_country=text(raw.get("bank_country")),
        holder_name=text(raw.get("holder_name")),
        holder_name_latin=text(raw.get("holder_name_latin")),
        bank_name=text(raw.get("bank_name")),
        bank_address=text(raw.get("bank_address")),
        mfo=text(raw.get("mfo")),
        account=text(raw.get("account")),
        currency=text(raw.get("currency")),
        swift=text(raw.get("swift")),
        intermediary_swift=text(raw.get("intermediary_swift")),
        intermediary_account=text(raw.get("intermediary_account")),
        correspondent_bank=text(raw.get("correspondent_bank")),
        is_default=flag(raw.get("is_default")),
        is_active=flag(raw.get("is_active", True)),
        order=whole(raw.get("order")),
    )


# --- шаблоны документов ------------------------------------------------------------------------


class DocumentTemplate(BaseModel):
    id: str
    name: str
    kind: TemplateKind
    kind_name: str
    body_html: str
    body_html_uz: str = Field(
        description="Текст на узбекском; пусто — в документе печатается русский"
    )
    body_html_en: str = Field(
        description="Текст на английском; пусто — в документе печатается русский"
    )
    params: QuoteTemplateParams | None = Field(
        default=None, description="Параметры вида; только у вида «КП», у остальных — null"
    )
    edition: int
    unknown_placeholders: list[str] = Field(
        description="Неизвестные поля текстов (коды и обрывки): заметка, ничего не блокирует"
    )
    is_locked: bool = Field(
        description="Закреплённый шаблон договора: правки только новой редакцией"
    )
    is_sample: bool
    is_owned: bool
    is_active: bool
    placeholders_used: list[str]
    updated_at: str


class DocumentTemplateList(BaseModel):
    items: list[DocumentTemplate]


class DocumentTemplateIn(Body):
    name: str = Field(min_length=1, max_length=255)
    kind: TemplateKind | None = None
    body_html: str | None = None
    body_html_uz: str | None = Field(
        default=None, description="Текст на узбекском; только у вида «КП»"
    )
    body_html_en: str | None = Field(
        default=None, description="Текст на английском; только у вида «КП»"
    )
    params: QuoteTemplateParams | None = None
    is_active: bool | None = None

    def sent(self) -> dict[str, Any]:
        data = super().sent()
        if data.get("kind") is not None:
            data["kind"] = TEMPLATE_KIND_TO_ERP[data["kind"]]
        else:
            data.pop(
                "kind", None
            )  # без вида ERP отвечает 400 TEMPLATE_KIND_INVALID (ДОК-13: вида «Произвольный» нет)
        return data


class DocumentTemplateUpdate(Patch):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    body_html: str | None = None
    body_html_uz: str | None = Field(
        default=None, description="Текст на узбекском; только у вида «КП»"
    )
    body_html_en: str | None = Field(
        default=None, description="Текст на английском; только у вида «КП»"
    )
    params: QuoteTemplateParams | None = None
    is_active: bool | None = None


class DocumentTemplateCopyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)


class DocumentTemplatePreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body_html: str
    kind: TemplateKind | None = None


class DocumentPlaceholder(BaseModel):
    code: str
    label: str


class DocumentPlaceholderGroup(BaseModel):
    key: str
    label: str
    items: list[DocumentPlaceholder]


class DocumentPlaceholders(BaseModel):
    groups: list[DocumentPlaceholderGroup]


def to_document_template(raw: Mapping[str, Any]) -> DocumentTemplate:
    used = raw.get("placeholders_used")
    return DocumentTemplate(
        id=ident(raw.get("id")),
        name=text(raw.get("name")),
        kind=TEMPLATE_KIND_FROM_ERP.get(text(raw.get("kind_code") or raw.get("kind")), "custom"),
        kind_name=text(raw.get("kind_name")),
        body_html=text(raw.get("body_html")),
        body_html_uz=text(raw.get("body_html_uz")),
        body_html_en=text(raw.get("body_html_en")),
        params=QuoteTemplateParams(**{k: bool(v) for k, v in raw["params"].items()})
        if raw.get("kind_code") == "QUOTE" and isinstance(raw.get("params"), dict)
        else None,
        edition=raw.get("edition") if isinstance(raw.get("edition"), int) else 1,
        is_locked=flag(raw.get("is_locked")),
        unknown_placeholders=[str(c) for c in raw.get("unknown_placeholders") or []],
        is_sample=flag(raw.get("is_sample")),
        is_owned=flag(raw.get("is_owned")),
        is_active=flag(raw.get("is_active", True)),
        placeholders_used=[str(p) for p in used] if isinstance(used, list) else [],
        updated_at=text(raw.get("updated_at")),
    )


def to_placeholders(raw: Mapping[str, Any]) -> DocumentPlaceholders:
    groups: list[DocumentPlaceholderGroup] = []
    for group in raw.get("groups") or []:
        if not isinstance(group, dict):
            continue
        items = [
            DocumentPlaceholder(code=text(i.get("code")), label=text(i.get("label")))
            for i in group.get("items") or []
            if isinstance(i, dict)
        ]
        groups.append(
            DocumentPlaceholderGroup(
                key=text(group.get("key")), label=text(group.get("label")), items=items
            )
        )
    return DocumentPlaceholders(groups=groups)


# --- шаблоны писем -----------------------------------------------------------------------------


class EmailTemplate(BaseModel):
    id: str
    key: str
    language: str
    subject: str
    html_body: str
    text_body: str
    available_variables: str
    is_active: bool
    updated_at: str
    updated_by: str | None = None
    protected: bool = False


class EmailTemplateList(BaseModel):
    items: list[EmailTemplate]


class EmailTemplateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=100)
    language: str | None = None
    subject: str = Field(min_length=1)
    html_body: str | None = None
    text_body: str = Field(min_length=1)
    available_variables: str | None = None
    is_active: bool | None = None


class EmailTemplateUpdate(Patch):
    key: str | None = Field(default=None, min_length=1, max_length=100)
    language: str | None = None
    subject: str | None = Field(default=None, min_length=1)
    html_body: str | None = None
    text_body: str | None = Field(default=None, min_length=1)
    available_variables: str | None = None
    is_active: bool | None = None


class EmailTemplatePreview(BaseModel):
    subject: str
    text_body: str
    html_body: str


def to_email_template(raw: Mapping[str, Any]) -> EmailTemplate:
    values: dict[str, Any] = {
        "id": ident(raw.get("id")),
        "key": text(raw.get("key")),
        "language": text(raw.get("language")),
        "subject": text(raw.get("subject")),
        "html_body": text(raw.get("html_body")),
        "text_body": text(raw.get("text_body")),
        "available_variables": text(raw.get("available_variables")),
        "is_active": flag(raw.get("is_active", True)),
        "updated_at": text(raw.get("updated_at")),
    }
    if raw.get("updated_by_email"):
        values["updated_by"] = text(raw["updated_by_email"])
    if raw.get("protected"):
        values["protected"] = True
    return EmailTemplate(**values)


# --- справочники -------------------------------------------------------------------------------

REFERENCE_PATH: dict[str, str] = {
    "countries": "master-data/countries/",
    "currencies": "master-data/currencies/",
    "units": "master-data/units/",
    "delivery-basis": "master-data/delivery-basis/",
}
_CORE = ("code", "name", "sort_order", "is_active")
REFERENCE_EXTRAS: dict[str, tuple[str, ...]] = {
    "countries": ("alpha2", "alpha3", "iso_numeric", "vat_rate"),
    "currencies": ("symbol",),
    "units": (),
    "delivery-basis": (
        "description",
        "seller_pays_freight",
        "seller_pays_insurance",
        "seller_pays_import",
        "seller_pays_delivery",
    ),
}


class ReferenceItem(BaseModel):
    id: str
    code: str
    name: str
    sort_order: int
    is_active: bool
    #: Название на трёх языках — у справочников «Расчёта», которые их хранят
    names: LocalizedName | None = None
    symbol: str | None = None
    alpha2: str | None = None
    alpha3: str | None = None
    iso_numeric: str | None = None
    vat_rate: str | None = None
    description: str | None = None
    seller_pays_freight: bool | None = None
    seller_pays_insurance: bool | None = None
    seller_pays_import: bool | None = None
    seller_pays_delivery: bool | None = None


class ReferenceItemList(BaseModel):
    items: list[ReferenceItem]


class ReferenceItemIn(Body):
    code: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=255)
    sort_order: int | None = None
    is_active: bool | None = None
    symbol: str | None = None
    alpha2: str | None = None
    alpha3: str | None = None
    iso_numeric: str | None = None
    vat_rate: str | None = Field(default=None, pattern=_DECIMAL)
    description: str | None = None
    seller_pays_freight: bool | None = None
    seller_pays_insurance: bool | None = None
    seller_pays_import: bool | None = None
    seller_pays_delivery: bool | None = None


class ReferenceItemUpdate(Patch):
    nullable: ClassVar[frozenset[str]] = frozenset({"vat_rate"})

    code: str | None = Field(default=None, min_length=1, max_length=50)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    sort_order: int | None = None
    is_active: bool | None = None
    symbol: str | None = None
    alpha2: str | None = None
    alpha3: str | None = None
    iso_numeric: str | None = None
    vat_rate: str | None = Field(default=None, pattern=_DECIMAL)
    description: str | None = None
    seller_pays_freight: bool | None = None
    seller_pays_insurance: bool | None = None
    seller_pays_import: bool | None = None
    seller_pays_delivery: bool | None = None


def foreign_reference_fields(kind: str, sent: Mapping[str, Any]) -> list[str]:
    """Поля, которых у этого справочника нет (например, `symbol` у стран)."""
    allowed = {*_CORE, *REFERENCE_EXTRAS[kind]}
    return sorted(name for name in sent if name not in allowed)


def to_reference_item(kind: str, raw: Mapping[str, Any]) -> ReferenceItem:
    values: dict[str, Any] = {
        "id": ident(raw.get("id")),
        "code": text(raw.get("code")),
        "name": text(raw.get("name")),
        "sort_order": whole(raw.get("sort_order")),
        "is_active": flag(raw.get("is_active", True)),
    }
    if "name_uz" in raw:
        values["names"] = localized(raw)
    for name in REFERENCE_EXTRAS[kind]:
        if name in raw:
            value = raw[name]
            values[name] = (
                dec(value)
                if name == "vat_rate"
                else (flag(value) if name.startswith("seller_pays_") else text(value))
            )
    return ReferenceItem(**values)


# --- категории ---------------------------------------------------------------------------------


# ADR-0021 (L0-3): учёт единиц категории — данные, товар наследует.
TrackingClass = Literal["serial", "lot", "none"]


class CatalogCategory(BaseModel):
    id: str
    name: str
    parent_id: str | None
    tracking: TrackingClass
    requires_conformity_doc: bool


class CatalogCategoryList(BaseModel):
    items: list[CatalogCategory]


class CatalogCategoryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    parent_id: str | None = Field(default=None, pattern=_ID)
    tracking: TrackingClass = "none"
    requires_conformity_doc: bool = False


class CatalogCategoryUpdate(Patch):
    nullable: ClassVar[frozenset[str]] = frozenset({"parent_id"})

    name: str | None = Field(default=None, min_length=1, max_length=255)
    parent_id: str | None = Field(default=None, pattern=_ID)
    tracking: TrackingClass | None = None
    requires_conformity_doc: bool | None = None


class CategoryRequest(BaseModel):
    id: str
    proposed_name: str
    parent_name: str | None = None
    justification: str | None = None
    status: RequestStatus
    company_name: str
    requested_by: str | None = None
    resulting_category_id: str | None = None
    resulting_category_name: str | None = None
    review_notes: str | None = None
    reviewed_at: str | None = None
    created_at: str


class CategoryRequestList(BaseModel):
    items: list[CategoryRequest]


class CategoryRequestApproveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category_id: str = Field(pattern=_ID)


class CategoryRequestRejectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=1000)


def to_category(raw: Mapping[str, Any]) -> CatalogCategory:
    tracking = raw.get("tracking")
    return CatalogCategory(
        id=ident(raw.get("id")),
        name=text(raw.get("name")),
        parent_id=opt_ident(raw.get("parent")),
        tracking=tracking if tracking in ("serial", "lot", "none") else "none",
        requires_conformity_doc=bool(raw.get("requires_conformity_doc")),
    )


def to_category_request(raw: Mapping[str, Any]) -> CategoryRequest:
    status = text(raw.get("status")).lower()
    values: dict[str, Any] = {
        "id": ident(raw.get("id")),
        "proposed_name": text(raw.get("proposed_name")),
        "status": status if status in ("pending", "approved", "rejected") else "pending",
        "company_name": text(raw.get("company_name")),
        "created_at": text(raw.get("created_at")),
    }
    optional = {
        "parent_name": raw.get("parent_name"),
        "justification": raw.get("justification"),
        "requested_by": raw.get("requested_by_email"),
        "resulting_category_id": opt_ident(raw.get("resulting_category")),
        "resulting_category_name": raw.get("resulting_category_name"),
        "review_notes": raw.get("review_notes"),
        "reviewed_at": raw.get("reviewed_at"),
    }
    values.update({k: v for k, v in optional.items() if v not in (None, "")})
    return CategoryRequest(**values)


# --- платформенные настройки -------------------------------------------------------------------


class PlatformSettings(BaseModel):
    vat_rate: str
    exchange_rate_usd_uzs: str | None
    updated_at: str
    support_email: str


class PlatformSettingsUpdate(Patch):
    vat_rate: str | None = Field(default=None, pattern=_DECIMAL)
    support_email: str | None = Field(
        default=None, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    )


def _real_email(value: object) -> str:
    """Адрес поддержки или пусто: заглушка `…@example.com/.org` — не адрес (как в письмах ERP)."""
    email = text(value).strip()
    return "" if email.lower().endswith(("@example.com", "@example.org")) else email


def to_platform_settings(raw: Mapping[str, Any]) -> PlatformSettings:
    return PlatformSettings(
        support_email=_real_email(raw.get("support_email")),
        vat_rate=text(raw.get("vat_rate")) or "0",
        exchange_rate_usd_uzs=dec(raw.get("exchange_rate_usd_uzs")),
        updated_at=text(raw.get("updated_at")),
    )


# --- курс USD→UZS: ручной ввод и журнал (W13C-F6) -------------------------------------------------


class FxRate(BaseModel):
    rate_to_uzs: str
    rate_date: str
    source: Literal["auto", "manual"]


class FxRateJournalEntry(BaseModel):
    id: str
    kind: Literal["manual", "auto_skipped"]
    rate_date: str
    rate_to_uzs: str
    previous_rate_to_uzs: str | None
    previous_source: Literal["auto", "manual"] | None
    entered_by: str | None
    entered_at: str


class FxCurrency(BaseModel):
    code: str
    name: str


class FxRateOverview(BaseModel):
    currency: str = "USD"
    # Пункт 1.7 плана: курс любой включённой валюты; список выбора — от ERP (без валюты учёта).
    currencies: list[FxCurrency] = Field(default_factory=list)
    current: FxRate | None
    max_age_days: int
    journal: list[FxRateJournalEntry]
    journal_available: bool = True


class FxRateNoticeDates(BaseModel):
    last_rate_date: str
    stops_on: str
    stopped: bool
    currencies: list[str]


class FxRateNotice(BaseModel):
    notice: FxRateNoticeDates | None


class FxRateIn(Body):
    currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    rate_date: datetime.date
    rate_to_uzs: str = Field(pattern=_DECIMAL)

    def to_erp(self) -> dict[str, Any]:
        return {
            "currency": self.currency,
            "rate_date": self.rate_date.isoformat(),
            "rate_to_uzs": self.rate_to_uzs,
        }


def to_fx_notice(raw: Mapping[str, Any]) -> FxRateNotice:
    """Ответ ERP `exchange-rates/notice/` -> `FxRateNotice`."""
    row = raw.get("notice")
    if not isinstance(row, Mapping):
        return FxRateNotice(notice=None)
    return FxRateNotice(
        notice=FxRateNoticeDates(
            last_rate_date=text(row.get("last_rate_date")),
            stops_on=text(row.get("stops_on")),
            stopped=bool(row.get("stopped")),
            currencies=[text(code) for code in row.get("currencies") or []],
        )
    )


def _fx_source(value: Any) -> Literal["auto", "manual"]:
    return "manual" if str(value or "").upper() == "MANUAL" else "auto"


def to_fx_overview(
    current: Mapping[str, Any], journal: list[Mapping[str, Any]], *, journal_available: bool = True
) -> FxRateOverview:
    """Ответы ERP `exchange-rates/current/` и `exchange-rates/journal/` -> `FxRateOverview`."""
    row = current.get("current")
    entries = [
        FxRateJournalEntry(
            id=ident(item.get("id")),
            kind="auto_skipped" if item.get("kind") == "auto_skipped" else "manual",
            rate_date=text(item.get("rate_date")),
            rate_to_uzs=text(item.get("rate_to_uzs")),
            previous_rate_to_uzs=dec(item.get("previous_rate_to_uzs")),
            previous_source=(
                _fx_source(item["previous_source"]) if item.get("previous_source") else None
            ),
            entered_by=text(item.get("entered_by_name") or item.get("entered_by_email")) or None,
            entered_at=text(item.get("entered_at")),
        )
        for item in journal
    ]
    currencies = [
        FxCurrency(code=text(c.get("code")), name=text(c.get("name")) or text(c.get("code")))
        for c in current.get("currencies") or []
        if isinstance(c, Mapping) and c.get("code")
    ]
    return FxRateOverview(
        currency=text(current.get("currency")) or "USD",
        currencies=currencies,
        current=(
            FxRate(
                rate_to_uzs=text(row.get("rate_to_uzs")),
                rate_date=text(row.get("rate_date")),
                source=_fx_source(row.get("source")),
            )
            if isinstance(row, Mapping)
            else None
        ),
        max_age_days=int(current.get("max_age_days") or 0),
        journal=entries,
        journal_available=journal_available,
    )

"""Настройки своей компании в ERP для Admin · Компания (контракт BFF 0.8.0, tag `admin`).

Вызовы идут от имени сотрудника через `Authed.call` (токен ERP из сессии). Право на операцию решает
ERP (`settings.edit`, `settings.charge_templates`, администратор платформы); BFF проверяет раздел
каталога `company.settings`, находит id своей компании по профилю сотрудника в ERP и переводит
ответы и ошибки ERP в формат контракта.
"""

import base64
import re
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlparse

import httpx

from app.errors import PlatformError, backend_code, from_backend
from app.refusal import who_can_of

Call = Callable[..., Awaitable[httpx.Response]]

API = "/api/v1/"
PAGE_SIZE = 200
MAX_PAGES = 25  # потолок обхода: 5000 строк на один справочник — заведомо больше любой настройки

COMPANY_NOT_SET_MESSAGE = (
    "Своя компания ещё не создана. Создайте её в мастере первого запуска и обновите страницу."
)

# Отказы ERP, которые для сотрудника не «ошибка полей», а конфликт с данными:
# код ERP -> (причина, текст).
_CONFLICTS: dict[str, tuple[str, str]] = {
    "LOOKUP_IN_USE": (
        "lookup_in_use",
        "Строка используется в документах и данных. Отключите её вместо удаления.",
    ),
    "PRODUCT_IN_DOCUMENTS": (
        "product_in_documents",
        "Карточка используется в документах. Уберите её в архив вместо удаления.",
    ),
    "COMPANY_EXISTS": (
        "company_exists",
        "Такая компания уже есть. Найдите её в списке.",
    ),
    "ROLE_IN_USE": (
        "role_in_use",
        "Роль занята: у компании есть предложения или бренды. Сначала уберите их.",
    ),
    "CATEGORY_HAS_CHILDREN": (
        "category_has_children",
        "У категории есть подкатегории. Сначала перенесите или удалите их.",
    ),
    "CATEGORY_REQUEST_ALREADY_REVIEWED": (
        "already_reviewed",
        "Запрос уже рассмотрен. Обновите список.",
    ),
    # ДОК-10: шаблоны договоров с утверждением
    "TEMPLATE_LOCKED": (
        "template_locked",
        "Утверждённый текст не правится. Создайте новую редакцию.",
    ),
    "TEMPLATE_EDITION_NEEDS_APPROVED": (
        "template_edition_needs_approved",
        "Новая редакция делается от утверждённого шаблона.",
    ),
    "TEMPLATE_EDITION_IN_PROGRESS": (
        "template_edition_in_progress",
        "Новая редакция уже в работе: откройте её.",
    ),
    "TEMPLATE_TRANSITION_NOT_ALLOWED": (
        "template_transition_not_allowed",
        "Шаблон сейчас в другом статусе. Обновите страницу.",
    ),
    "TEMPLATE_COUNTERPARTY_REQUIRED": (
        "template_counterparty_required",
        "Укажите, для кого шаблон и какой у него предмет.",
    ),
    "TEMPLATE_APPROVAL_FORBIDDEN": (
        "template_approval_forbidden",
        "Утверждает держатель зоны «Право».",
    ),
    "TEMPLATE_IN_USE": (
        "template_in_use",
        "По шаблону уже оформлены документы. Отключите его вместо удаления.",
    ),
    "DOC_PREFIX_TAKEN": (
        "doc_prefix_taken",
        "Такой префикс нумерации уже занят другой компанией. Выберите другой.",
    ),
    # FX-4: решение по запросу на смену банковских реквизитов контрагента
    "BANK_CHANGE_NOT_PENDING": ("bank_change_not_pending", "Запрос уже решён. Обновите очередь."),
    "BANK_CHANGE_STALE": (
        "bank_change_stale",
        "Реквизиты изменились после подачи запроса. Отклоните его и попросите подать заново.",
    ),
    "BANK_CHANGE_ALREADY_PENDING": (
        "bank_change_already_pending",
        "По этой компании уже есть запрос на проверке. Дождитесь решения.",
    ),
    "COMPANY_ARCHIVED": ("company_archived", "Компания в архиве: реквизиты не применить."),
    # ДВ-5: редакции оферты и политики Кабинета
    "LEGAL_DRAFT_EXISTS": (
        "legal_draft_exists",
        "Черновик этого документа уже есть: откройте его и правьте.",
    ),
    "LEGAL_EDITION_PUBLISHED": (
        "legal_edition_published",
        "Редакция уже опубликована и не меняется. Создайте новую.",
    ),
    "LEGAL_LABEL_TAKEN": ("legal_label_taken", "Такое название уже есть. Выберите другое."),
    # D2-3: справочники «Номенклатура и поставщики»
    "HS_CODE_EXISTS": ("hs_code_exists", "Такой код ТН ВЭД уже есть в справочнике."),
    "MANUFACTURER_EXISTS": ("manufacturer_exists", "Такой производитель уже есть в справочнике."),
    # CAT-1: поставщики, цены поставщиков, изменения карточек от поставщиков, публикация
    "SUPPLIER_EXISTS": ("supplier_exists", "Такой поставщик уже есть: найдите его в списке."),
    "OFFER_EXISTS": ("offer_exists", "Цена этого поставщика на товар уже есть — измените её."),
    "PROPOSAL_DECIDED": ("proposal_decided", "Изменение уже решено. Обновите карточку."),
    "PROPOSAL_STALE": ("proposal_stale", "Значения больше нет в справочнике. Отклоните изменение."),
    "PRODUCT_INCOMPLETE": ("product_incomplete", "Заполните недостающие поля, затем опубликуйте."),
    # ADR-0027: слияние карточек
    "MERGE_SAME_PRODUCT": ("merge_same_product", "Выберите другую карточку для слияния."),
    # PART-3: очередь проверки партнёров
    "PRODUCT_NOT_ON_REVIEW": (
        "product_not_on_review",
        "Карточка уже не на проверке: её решили или партнёр не отправлял. Обновите страницу.",
    ),
    "CATEGORY_REQUEST_ALREADY_PENDING": (
        "already_pending",
        "Запрос на такую категорию уже на рассмотрении.",
    ),
    # PART-1: доступ партнёра в кабинет
    "CONTACT_EXISTS": ("contact_exists", "Контакт с таким адресом у компании уже есть."),
    # Х-8: у компании отметка «Не работать» — причина и кто отметил едут в `details.do_not_work`
    "COMPANY_DO_NOT_WORK": (
        "company_do_not_work",
        "С компанией не работаем: новые КП, договоры, заказы, заявки и приглашения закрыты.",
    ),
    # ШАБЛ-1: текст шаблона успели поменять между проверкой Word и «Принять»
    "WORD_BASE_CHANGED": (
        "word_base_changed",
        "Текст шаблона изменился после проверки. Загрузите файл ещё раз.",
    ),
    "WORD_FILE_CHANGED": (
        "word_file_changed",
        "Загружен не тот файл, что проверялся. Загрузите файл ещё раз.",
    ),
    "CONTACT_EMAIL_AMBIGUOUS": (
        "contact_email_ambiguous",
        "Этот адрес уже указан у контакта другой компании кабинета. Укажите другой адрес.",
    ),
}
# Код ERP -> поле контракта (`details.fields`), когда отказ относится к одному полю.
ARCHIVED_MESSAGE = "Карточка в архиве. Верните её из архива в «Товары → Позиции»."

_FIELD_OF: dict[str, str] = {
    "INVALID_NUMBERING_PATTERN": "pattern",
    "DOC_PREFIX_TAKEN": "prefix",
    "BAD_CURRENCY": "default_cost_currency",
    "BAD_DELIVERY_BASIS": "default_delivery_basis",
    "BAD_PRICE_VISIBILITY": "catalog_price_visibility",
    "BAD_PUBLISH_THRESHOLD": "catalog_publish_threshold",
    "BAD_FX_RATE_MAX_AGE_DAYS": "fx_rate_max_age_days",
    "BAD_CONTRACT_TEMPLATE": "default_client_contract_template",
    "FX_RATE_INVALID": "rate_to_uzs",
    "FX_RATE_DATE_INVALID": "rate_date",
    "FX_RATE_DATE_IN_FUTURE": "rate_date",
    "FX_RATE_DATE_TOO_OLD": "rate_date",
    "REASON_REQUIRED": "reason",
    "UNTIL_PAST": "until",
    "CATEGORY_REQUIRED": "category_id",
    "CATEGORY_REQUEST_NAME_REQUIRED": "name",
    # WAY-2: a system letter key is refused at the key field, not under `message`
    "EMAIL_TEMPLATE_PROTECTED": "key",
    # D2-3: коды ERP «Номенклатура и поставщики» -> поле формы
    "ITEM_NAME_REQUIRED": "name",
    "ITEM_KIND_INVALID": "kind",
    "VAT_RATE_INVALID": "vat_rate",
    "UNIT_NOT_FOUND": "unit_id",
    "CATEGORY_NOT_FOUND": "category_id",
    "OFFER_PRICE_INVALID": "price",
    "OFFER_CURRENCY_INVALID": "price",
    "OFFER_VALIDITY_RANGE_INVALID": "valid_until",
    "STOCK_STATUS_NOT_FOUND": "stock_status",
    "BRIGADE_NAME_REQUIRED": "name",
    # CAT-1
    "SUPPLIER_NAME_REQUIRED": "name",
    "COMPANY_NAME_REQUIRED": "name",
    "SUPPLIER_ID_REQUIRED": "tin",
    "TIN_INVALID": "tin",
    "COUNTRY_NOT_FOUND": "country_id",
    "CURRENCY_NOT_FOUND": "currency",
    "BRAND_NOT_FOUND": "brand_id",
    "ITEM_HS_CODE_INVALID": "hs_code",
    "DELIVERY_BASIS_NOT_FOUND": "delivery_basis",
    "OFFER_SOURCE_INVALID": "source",
    "ITEM_NOT_FOUND": "product_id",
    "SUPPLIER_NOT_FOUND": "supplier_id",
    "SUPPLIER_INVALID": "supplier_id",
    "VALID_DATE_INVALID": "valid_until",
    "ROWS_TOKEN_INVALID": "rows_token",
    "BRIGADE_KIND_INVALID": "kind",
    "BRIGADE_HEADCOUNT_INVALID": "headcount",
    "RATE_UNIT_INVALID": "rate_unit",
    "CREW_RATE_INVALID": "rate",
    "CREW_CURRENCY_INVALID": "rate",
    "HS_CODE_INVALID": "code",
    "HS_NAME_REQUIRED": "name",
    "HS_VALIDITY_RANGE_INVALID": "valid_until",
    "FILE_TOO_LARGE": "file",
    "FILE_TYPE_NOT_ALLOWED": "file",
    "FILE_CONTENT_MISMATCH": "file",
    "NO_FILE_PROVIDED": "file",
    "TECH_DOC_LINK_REQUIRED": "product_id",
    "TECH_DOC_KIND_INVALID": "kind",
    "PRODUCT_NOT_FOUND": "product_id",
    "PRODUCT_ARCHIVED": "product_id",
    "DEAL_NOT_FOUND": "deal_id",
    # PART-3
    "REVIEW_REASON_REQUIRED": "reason",
    "REVIEW_REASON_TOO_LONG": "reason",
    "REVIEW_ISSUES_INVALID": "issues",
    # PART-1
    "CONTACT_NAME_REQUIRED": "name",
    "CONTACT_EMAIL_REQUIRED": "email",
    "MODULE_NOT_ALLOWED": "modules",
    "RESPONSIBLE_NOT_ELIGIBLE": "responsible_id",
    # CAT-CARD-1: фото, документы товара, страна и гарантия
    "IMAGE_LIMIT_REACHED": "image",
    "IMAGE_MAIN_REQUIRED": "is_main",
    "IMAGE_ORDER_INVALID": "sort_order",
    "WARRANTY_MONTHS_INVALID": "warranty_months",
    "TECH_DOC_DATE_INVALID": "valid_until",
    "TECH_DOC_VALIDITY_RANGE_INVALID": "valid_until",
}
# Отказ ERP по настройке нумерации реестра EDS (SET-01): причина по полю -> текст у поля.
_REGISTRY_REASONS: dict[str, str] = {
    "label_taken": "Такое обозначение уже у другого вида номера.",
    "label_used": "Это обозначение в этом году было у другого вида — номера повторятся.",
    "invalid_label": "Обозначение: до 16 знаков, только латинские буквы и цифры.",
    "invalid_template": "Шаблон номера: {label}, {year} или {yy} и один {seq:N} (N от 1 до 9), "
    "разделители - / .",
    "too_long": "Номер по такому шаблону длиннее 64 знаков. Сократите шаблон.",
}
_CODE = re.compile(r"^[A-Z][A-Z0-9_]*(:.*)?$")

# Публичные логотипы компании и бланка в хранилище ERP (core/urls.py: `public-media`);
# других путей BFF не запрашивает.
_MEDIA_PATH = re.compile(
    r"^(?:/media/companies/\d+/doc-profile/logo/[^/]+|/api/v1/parties/organizations/\d+/logo/)$"
)
# Фото товаров в публичном бакете ERP (core/urls.py: `public-media`, `products/<id>/images`) —
# только они, и только растр.
_PRODUCT_IMAGE_PATH = re.compile(r"^/media/products/(\d+)/images/[^/]+$")
PRODUCT_IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/webp"})
LOGO_IMAGE_TYPES = frozenset(
    {"image/png", "image/jpeg", "image/webp", "image/svg+xml", "image/gif"}
)
# Ссылки на эти логотипы в HTML образца документа: ERP строит их от своего адреса,
# а он для браузера внутренний.
_MEDIA_SRC = re.compile(r"""(src=["'])(?:https?://[^"'/\s]+)?(/media/[^"'\s>]+)(["'])""")
MAX_INLINE_IMAGES = 4
MAX_LOGO_FILE_BYTES = 5 * 1024 * 1024  # потолок файла логотипа, как у ERP
MAX_INLINE_BYTES = 2 * 1024 * 1024


def media_path(url: Any) -> str | None:
    """Путь `/media/...` логотипа из адреса ERP; любой другой путь — `None`."""
    if not isinstance(url, str) or not url:
        return None
    path = urlparse(url).path
    return path if _MEDIA_PATH.match(path) else None


def company_not_set() -> PlatformError:
    return PlatformError("COMPANY_NOT_SET", COMPANY_NOT_SET_MESSAGE, status_code=409, source="erp")


def _body(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _validation_fields(body: Any) -> list[str]:
    """Поля DRF-ошибки `{"поле": ["текст"]}`; `detail` и `non_field_errors` полями не считаются."""
    if not isinstance(body, dict):
        return []
    return sorted(k for k in body if k not in ("detail", "non_field_errors", "missing_blocks"))


_REASON = re.compile(r"^[a-z][a-z_]{1,40}$")


def _validation_reasons(body: Any) -> dict[str, str]:
    """Причины по полям из DRF-ошибки ERP `{"поле": ["uz_format"]}` — только коды (ADR-0029)."""
    if not isinstance(body, dict):
        return {}
    reasons: dict[str, str] = {}
    for key, value in body.items():
        first = value[0] if isinstance(value, list) and value else value
        skip = key in ("detail", "non_field_errors", "missing_blocks")
        if not skip and isinstance(first, str) and _REASON.match(first):
            reasons[key] = first
    return reasons


def _missing_blocks(body: Any) -> list[dict[str, str]]:
    """Недостающие блоки из отказа ERP `TEMPLATE_MISSING_REQUIRED_BLOCKS`: `[{code, label}]`."""
    raw = body.get("missing_blocks") if isinstance(body, dict) else None
    if not isinstance(raw, list):
        return []
    return [
        {"code": item["code"], "label": item["label"]}
        for item in raw[:20]
        if isinstance(item, dict)
        and isinstance(item.get("code"), str)
        and isinstance(item.get("label"), str)
    ]


def _used_in(raw: Any) -> list[dict[str, Any]]:
    """Где используется карточка (`catalog.usage`): вид, число и первые номера документов."""
    found: list[dict[str, Any]] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("kind"), str):
            continue
        refs = [
            {"id": str(r["id"]), "number": str(r.get("number") or "")}
            for r in item.get("refs") or []
            if isinstance(r, dict) and r.get("id") is not None
        ]
        count = item.get("count")
        found.append(
            {
                "kind": item["kind"],
                "count": count if isinstance(count, int) and not isinstance(count, bool) else 0,
                "refs": refs,
            }
        )
    return found


def erp_error(response: httpx.Response) -> PlatformError:
    """Ответ ERP 4xx -> ошибка контракта (`source = erp`).

    400 у ERP — отказ проверки: 422 `VALIDATION_FAILED` с `details.reason` (код ERP в нижнем
    регистре) и `details.fields`, у `TEMPLATE_MISSING_REQUIRED_BLOCKS` — ещё
    `details.missing_blocks` (`[{code, label}]`); отказы «используется» и «уже рассмотрен» —
    409 `CONFLICT`.
    403, 404, 409 и 429 переводит общий `from_backend`.
    """
    body = _body(response)
    code = backend_code(response)
    known_conflict = (
        response.status_code == 409
        and code is not None
        and _CODE.match(code) is not None
        and code.split(":", 1)[0] in _CONFLICTS
    )
    if response.status_code not in (400, 422) and not known_conflict:
        return from_backend("erp", response)
    details: dict[str, Any] = {"backend_status": response.status_code}
    if code is not None:
        details["backend_code"] = code
    erp_code = code.split(":", 1)[0] if code and _CODE.match(code) else None
    if erp_code in _CONFLICTS:
        reason, message = _CONFLICTS[erp_code]
        details["reason"] = reason
        if erp_code in _FIELD_OF:
            details["fields"] = [_FIELD_OF[erp_code]]
        if erp_code == "PRODUCT_IN_DOCUMENTS" and isinstance(body, dict):
            details["used_in"] = _used_in(body.get("used_in"))
        facts = body.get("do_not_work") if isinstance(body, dict) else None
        if erp_code == "COMPANY_DO_NOT_WORK" and isinstance(facts, dict):
            details["do_not_work"] = facts
        # дубль называет уже существующую запись: её выбирают, а не заводят заново
        existing = body.get("existing_id") if isinstance(body, dict) else None
        if isinstance(existing, int) and not isinstance(existing, bool):
            details["existing_id"] = str(existing)
            # ERP puts the twin's picker row in the refusal: the twin's own card may be unreadable
            row = body.get("existing") if isinstance(body, dict) else None
            if isinstance(row, dict) and row.get("id") == existing and row.get("name"):
                details["existing"] = row
        return PlatformError("CONFLICT", message, status_code=409, source="erp", details=details)
    fields = _validation_fields(body)
    if erp_code is not None:
        details["reason"] = erp_code.lower()
        if erp_code in _FIELD_OF:
            fields = [_FIELD_OF[erp_code]]
        elif erp_code == "BAD_BOOLEAN" and code is not None and ":" in code:
            fields = [code.split(":", 1)[1]]  # ERP names the flag that failed
    if fields:
        details["fields"] = fields
        if reasons := {k: v for k, v in _validation_reasons(body).items() if k in fields}:
            details["field_reasons"] = reasons
    message = "Проверьте заполнение полей."
    if erp_code == "PRODUCT_ARCHIVED":
        message = ARCHIVED_MESSAGE
    elif erp_code == "INVALID_REGISTRY_NUMBERING":
        reasons = details.get("field_reasons") or {}
        known = [
            _REGISTRY_REASONS[key]
            for r in reasons.values()
            if (key := "label_used" if r.startswith("label_used_by_") else r) in _REGISTRY_REASONS
        ]
        message = known[0] if known else message
    if erp_code == "TEMPLATE_MISSING_REQUIRED_BLOCKS" and (blocks := _missing_blocks(body)):
        details["missing_blocks"] = blocks
    # the refusal names who gives the access instead: the company's administrators
    people = (
        body.get("who_can")
        if erp_code == "COMPANY_HAS_CABINET" and isinstance(body, dict)
        else None
    )
    return PlatformError(
        "VALIDATION_FAILED",
        message,
        status_code=422,
        source="erp",
        details=details,
        who_can=who_can_of([p for p in people if isinstance(p, dict)])
        if isinstance(people, list)
        else None,
    )


def rows_of(data: Any) -> list[dict[str, Any]]:
    """Строки ответа списка: массив или страница DRF (`results`)."""
    if isinstance(data, dict):
        data = data.get("results", [])
    return [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []


async def counterparty_snapshot(
    call: Call, company_id: str, contact_id: str | None, *, field: str
) -> dict[str, Any]:
    """Компания ERP и человек письма (ADR-0028 п. 5, СУЩ-2.6): снимок карточки, не текст формы.

    Компании нет или она не видна — 422 (`field`, `company_not_found`); человек не из этой
    компании — 422 (`contact_not_found`). В ответе — имя человека для строки «контактное лицо».
    """
    try:
        card = await ErpCompany(call).data("GET", f"parties/organizations/{company_id}/")
    except PlatformError as exc:
        if exc.status_code == 404:
            raise _bad_counterparty(field, "company_not_found") from exc
        raise
    people = {str(person.get("id")): person for person in card.get("people") or []}
    person = people.get(contact_id) if contact_id is not None else None
    if contact_id is not None and person is None:
        raise _bad_counterparty(field, "contact_not_found")
    return {
        "name": str(card.get("name") or ""),
        "inn": card.get("inn") or None,
        "company_id": int(company_id),
        "contact_id": int(contact_id) if contact_id else None,
        "contact_name": str(person.get("name") or "") or None if person else None,
    }


def _bad_counterparty(field: str, reason: str) -> PlatformError:
    return PlatformError(
        "VALIDATION_FAILED",
        "Человек не из этой компании."
        if reason == "contact_not_found"
        else "Компания не найдена среди контрагентов.",
        status_code=422,
        details={"fields": [field], "reason": reason},
    )


class ErpCompany:
    """Один запрос Admin · Компания: вызовы ERP от имени сотрудника и своя компания (лениво)."""

    def __init__(self, call: Call) -> None:
        self._call = call
        self._company_id: int | None = None

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        content: bytes | None = None,
        content_type: str | None = None,
        wait_seconds: float | None = None,
        preparatory: bool = False,
    ) -> httpx.Response:
        response = await self._call(
            "erp",
            method,
            f"{API}{path}",
            json=json,
            params=params,
            content=content,
            content_type=content_type,
            wait_seconds=wait_seconds,
            preparatory=preparatory,
        )
        if response.status_code >= 400:
            raise erp_error(response)
        return response

    async def data(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        wait_seconds: float | None = None,
        preparatory: bool = False,
    ) -> Any:
        response = await self.request(
            method,
            path,
            json=json,
            params=params,
            wait_seconds=wait_seconds,
            preparatory=preparatory,
        )
        return response.json()

    async def pages(self, path: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Все строки списка ERP: страницы DRF обходятся до конца, массив отдаётся как есть."""
        rows: list[dict[str, Any]] = []
        for page in range(1, MAX_PAGES + 1):
            query = {"page": page, "page_size": PAGE_SIZE, **(params or {})}
            data = await self.data("GET", path, params=query)
            rows.extend(rows_of(data))
            if not (isinstance(data, dict) and data.get("next")):
                break
        return rows

    async def company_id(self) -> int:
        """Id своей компании: `own_company_id` из `setup/status/` ERP (core.tenant).

        Администратор ERP (суперпользователь) работает без членства: профиль сотрудника не годится.
        Ответ без поля (старая ERP) — основное членство сотрудника из `accounts/me/`. `null` — своей
        компании ещё нет: 409 `COMPANY_NOT_SET`.
        """
        if self._company_id is not None:
            return self._company_id
        status = await self.data("GET", "setup/status/")
        if isinstance(status, dict) and "own_company_id" in status:
            found = _int(status["own_company_id"])
        else:
            profile = await self.data("GET", "accounts/me/")
            found = _membership_company(profile if isinstance(profile, dict) else {})
        if found is None:
            raise company_not_set()
        self._company_id = found
        return found

    async def media(self, url: Any, *, product_id: str | None = None) -> httpx.Response | None:
        """Файл по адресу из ответа ERP или `None`.

        Без `product_id` — только публичные пути логотипов своей компании. С `product_id`
        (CAT-CARD-1) — только фото этого товара (`/media/products/<id>/images/…`, JPEG, PNG или
        WebP до 5 МБ); других путей BFF не запрашивает.
        """
        if product_id is not None:
            return await self._product_image(url, product_id)
        path = media_path(url)
        if path is None:
            return None
        # Только файлы своей компании: чужой `companies/<id>/...` BFF не запрашивает.
        own = await self.company_id()
        if not path.startswith(
            (f"/media/companies/{own}/", f"/api/v1/parties/organizations/{own}/logo/")
        ):
            return None
        response = await self._call("erp", "GET", path)
        if response.status_code != 200 or len(response.content) > MAX_LOGO_FILE_BYTES:
            return None
        if (
            response.headers.get("content-type", "").split(";")[0].strip().lower()
            not in LOGO_IMAGE_TYPES
        ):
            return None
        return response

    async def _product_image(self, url: Any, product_id: str) -> httpx.Response | None:
        path = urlparse(url).path if isinstance(url, str) and url else ""
        found = _PRODUCT_IMAGE_PATH.match(path)
        if found is None or found.group(1) != product_id:
            return None
        response = await self._call("erp", "GET", path)
        if response.status_code != 200 or len(response.content) > MAX_LOGO_FILE_BYTES:
            return None
        mime = response.headers.get("content-type", "").split(";")[0].strip().lower()
        return response if mime in PRODUCT_IMAGE_TYPES else None

    async def inline_logos(self, html: str) -> str:
        """Образец документа: логотипы ERP — данными в самом HTML (CSP чужих не пускает)."""
        replaced: dict[str, str] = {}
        for match in _MEDIA_SRC.finditer(html):
            path = match.group(2)
            if path in replaced or len(replaced) >= MAX_INLINE_IMAGES:
                continue
            file = await self.media(path)
            if file is None or len(file.content) > MAX_INLINE_BYTES:
                continue
            mime = file.headers["content-type"].split(";")[0].strip().lower()
            replaced[path] = f"data:{mime};base64,{base64.b64encode(file.content).decode('ascii')}"
        return _MEDIA_SRC.sub(
            lambda m: (
                f"{m.group(1)}{replaced[m.group(2)]}{m.group(3)}"
                if m.group(2) in replaced
                else m.group(0)
            ),
            html,
        )

    async def company_path(self, suffix: str = "") -> str:
        return f"accounts/companies/{await self.company_id()}/{suffix}"


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _membership_company(profile: dict[str, Any]) -> int | None:
    primary = profile.get("primary_company")
    if isinstance(primary, dict) and (found := _int(primary.get("id"))) is not None:
        return found
    memberships = [
        m for m in profile.get("memberships") or [] if isinstance(m, dict) and m.get("is_active")
    ]
    memberships.sort(key=lambda m: not m.get("is_primary"))
    return _int(memberships[0].get("company")) if memberships else None

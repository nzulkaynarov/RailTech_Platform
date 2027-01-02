"""Какой тип импорта кому доступен: одна карта «тип документа импорта → возможность раздела»
(ADR-0034, ADR-0033).

Держатель `eds.inbox.register` («Импорт») регистрирует любой тип. Остальные — только тип, чьи
записи попадают в
раздел, где у них полный доступ: прайс — снабжение (`erp.stock`), заявка — расчёт (`erp.calc`).
Регистрация через общее
окно и прежние входы (`legacy:*`, уйдут вместе с ними) пользуются этой картой; EDS принимает ключ
`section:<тип>`, как
принимает `legacy:*`.
"""

from typing import Final

from app.deps import Authed
from app.rbac import allows

PRICE_LIST: Final = "price_list"
REQUEST: Final = "request"
DICTIONARY: Final = "dictionary"
IMPORT_CAPABILITY: Final = "eds.inbox.register"

#: тип документа импорта → возможности раздела (любая из них), куда попадают записи;
#: справочник — тот же круг, что правит его вручную
#: (`api/dictionaries.py`: администратор и «Настройки компании»)
TYPE_CAPABILITY: Final[dict[str, tuple[str, ...]]] = {
    PRICE_LIST: ("erp.stock",),
    REQUEST: ("erp.calc",),
    DICTIONARY: ("company.settings", "admin"),
}
SECTION_PREFIX: Final = "section:"
#: Расширения, которые импорт принимает (EDS `files.ALLOWED`) и читает (ERP `recognition`).
IMPORT_FORMATS: Final = ("pdf", "docx", "xlsx", "xls", "jpg", "png", "webp", "gif")


def can_register_any(authed: Authed) -> bool:
    """«Импорт» без ограничения типа."""
    return allows(authed.access, IMPORT_CAPABILITY, "full")


#: Что обрабатывает общее окно «Импорт»: тип узнаётся по файлу или называется на проверке.
#: Справочник по файлу не узнаётся — его грузят со страницы справочников, окно его не называет.
WINDOW_TYPES: Final = (PRICE_LIST, REQUEST)


def offered_types(authed: Authed) -> list[str]:
    """Типы, которые общее окно «Импорт» называет этому сотруднику."""
    if can_register_any(authed):
        return list(WINDOW_TYPES)
    return [code for code in registrable_types(authed) if code in WINDOW_TYPES]


def registrable_types(authed: Authed) -> list[str]:
    """Типы, которые сотрудник может зарегистрировать по праву раздела; пусто — только держателю
    «Импорта» (любой тип)."""
    return [
        code
        for code, resources in TYPE_CAPABILITY.items()
        if any(allows(authed.access, resource, "full") for resource in resources)
    ]


def may_register(authed: Authed, type_code: str | None) -> bool:
    """Тип `None` — «любой, определит код»: только держателю «Импорта»."""
    if can_register_any(authed):
        return True
    return type_code in registrable_types(authed)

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
IMPORT_CAPABILITY: Final = "eds.inbox.register"

#: тип документа импорта → возможность раздела, куда попадают записи
TYPE_CAPABILITY: Final[dict[str, str]] = {PRICE_LIST: "erp.stock", REQUEST: "erp.calc"}
SECTION_PREFIX: Final = "section:"


def can_register_any(authed: Authed) -> bool:
    """«Импорт» без ограничения типа."""
    return allows(authed.access, IMPORT_CAPABILITY, "full")


def registrable_types(authed: Authed) -> list[str]:
    """Типы, которые сотрудник может зарегистрировать по праву раздела; пусто — только держателю
    «Импорта» (любой тип)."""
    return [
        code
        for code, resource in TYPE_CAPABILITY.items()
        if allows(authed.access, resource, "full")
    ]


def may_register(authed: Authed, type_code: str | None) -> bool:
    """Тип `None` — «любой, определит код»: только держателю «Импорта»."""
    if can_register_any(authed):
        return True
    return type_code in registrable_types(authed)

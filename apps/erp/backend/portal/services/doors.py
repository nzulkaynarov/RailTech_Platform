"""Куда ведёт уведомление: получателю называют только раздел кабинета, который у его компании есть.

Разделы — модули сессии (`roles.py`); экран — путь Cabinet (`NAV_ITEMS` и `navItemFor` в `apps/cabinet/src/app/nav.ts`,
сверка — тест). Ссылку и формулировку выбирает сервер: при записи уведомления, в ленте и в письме.
"""

from __future__ import annotations

from typing import Iterable, Optional

#: Экран кабинета → модуль, который его открывает.
SCREEN_MODULES = {
    "/my-products": "my_products",
    "/partner/orders": "my_products",
    "/requests": "catalog_requests",
    "/catalog": "catalog_requests",
    "/quotes": "quotes",
    "/deals": "quotes",  # web-links: ignore (Cabinet route prefix of /deals/:id, checked by test_notice_doors)
    "/contracts": "contracts",
    "/invoices": "invoices",
    "/acts": "acts",
    "/letters": "letters",
    "/documents": "documents",
    "/deliveries": "deliveries",
    "/messages": "messages",
    "/company": "company",
    "/team": "team",
    "/profile": "profile",
}

#: Чат с менеджером есть у любой компании кабинета (`roles.ALWAYS_ON`): сюда ведёт всё, чей раздел получателю закрыт.
FALLBACK_LINK = "/messages"

NEW_DEVICE_KIND = "new_device_login"
#: Где получатель завершает вход: раздел «Компания» или «Профиль». Администратор видит там весь журнал безопасности,
#: основной контакт без этих прав — только «Входы с новых устройств» (`…_sign_ins`).
PLACE_COMPANY = "company"
PLACE_PROFILE = "profile"
SIGN_INS_SUFFIX = "_sign_ins"
_SECURITY_LINKS = {PLACE_COMPANY: "/company", PLACE_PROFILE: "/profile#security"}


def screen_module(link: str) -> Optional[str]:
    """Модуль экрана, на который ведёт ссылка; незнакомый экран — `None`."""
    path = link.split("?", 1)[0].split("#", 1)[0]
    for screen, module in SCREEN_MODULES.items():
        if path == screen or path.startswith(f"{screen}/"):
            return module
    return None


def _security_page(modules: Iterable[str]) -> str:
    return PLACE_COMPANY if "company" in set(modules) else PLACE_PROFILE


def security_place(modules: Iterable[str], is_admin: bool) -> str:
    """Раздел, который называют получателю уведомления о входе, — под тем названием, какое он там увидит."""
    page = _security_page(modules)
    return page if is_admin else f"{page}{SIGN_INS_SUFFIX}"


def door(kind_code: str, link: str, modules: Iterable[str]) -> str:
    """Ссылка уведомления для получателя с этими модулями."""
    modules = set(modules)
    if kind_code == NEW_DEVICE_KIND:
        return _SECURITY_LINKS[_security_page(modules)]
    return link if screen_module(link) in modules else FALLBACK_LINK

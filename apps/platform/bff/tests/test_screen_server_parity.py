"""Экран и сервер видят права одинаково (ACCESS-0).

Меню Платформы строится по `menu` каталога (`platform-rbac.yaml`), а данные экрана отдаёт
маршрут BFF со своими правилами раздела. Тест сверяет их по всем предустановленным ролям: пункт
виден — основной запрос его экрана проходит, пункта нет — запрос отказывает (403 до обращения к
бэкенду). Расхождения, которые решены намеренно, перечислены ниже с причиной; новое расхождение
или новый изменяющий маршрут без правила раздела роняет тест, пока решение не записано.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.routing import APIRoute

from app.deps import GUARD_ATTR
from app.main import app
from app.rbac import allows, menu_for
from tests.rbac_oracle import LEVELS, MATRIX, ROLES

Guard = tuple[str, tuple[tuple[str, str], ...]]


def _guards_of(dependant: Any, found: list[Guard]) -> None:
    guard = getattr(dependant.call, GUARD_ATTR, None)
    if guard is not None:
        found.append(guard)
    for sub in dependant.dependencies:
        _guards_of(sub, found)


def _routes(
    router: Any, prefix: str, inherited: list[Any]
) -> Iterator[tuple[str, APIRoute, list[Any]]]:
    for route in router.routes:
        if isinstance(route, APIRoute):
            yield prefix + route.path, route, inherited
        elif hasattr(route, "original_router"):
            context = route.include_context
            yield from _routes(
                route.original_router,
                prefix + context.prefix,
                inherited + [d.dependency for d in context.dependencies],
            )


def _table() -> dict[tuple[str, str], list[Guard]]:
    table: dict[tuple[str, str], list[Guard]] = {}
    for path, route, inherited in _routes(app.router, "", []):
        found: list[Guard] = []
        _guards_of(route.dependant, found)
        found += [g for g in (getattr(dep, GUARD_ATTR, None) for dep in inherited) if g is not None]
        for method in route.methods or ():
            table[(method, path)] = found
    return table


TABLE = _table()
API = "/api/v1"


def _passes(access: dict[str, str], guards: list[Guard]) -> bool:
    for mode, rules in guards:
        if mode == "any" and not any(allows(access, res, need) for res, need in rules):  # type: ignore[arg-type]
            return False
        if mode == "all" and not all(allows(access, res, need) for res, need in rules):  # type: ignore[arg-type]
            return False
        if mode == "any_section" and not access:
            return False
    return True


def _access_of(role: str) -> dict[str, str]:
    column = ROLES.index(role)
    return {
        key: LEVELS[row[column]] for key, row in MATRIX.items() if LEVELS[row[column]] != "hidden"
    }


# (модуль меню, пункт) → основной запрос экрана пункта.
SCREEN_READS: dict[tuple[str, str], str] = {
    ("dashboard", "queue"): f"{API}/queue",
    ("crm", "leads"): f"{API}/crm/leads",
    ("crm", "clients"): f"{API}/people/counterparties",
    ("crm", "kb"): f"{API}/crm/kb/documents",
    ("eds", "documents"): f"{API}/eds/documents",
    ("eds", "inbox"): f"{API}/eds/letters",
    ("eds", "imports"): f"{API}/eds/imports",
    ("eds", "projects"): f"{API}/eds/projects",
    ("eds", "drafts"): f"{API}/eds/quotes",
    ("eds", "approvals"): f"{API}/eds/memo-approvals",
    ("eds", "payments"): f"{API}/eds/payments",
    ("erp", "requests"): f"{API}/erp/calc/requests",
    ("erp", "stock"): f"{API}/erp/stock/orders",
    ("erp", "catalog"): f"{API}/erp/catalog/items",
    ("erp", "docs"): f"{API}/erp/docs/files",
    ("chats", "contacts"): f"{API}/people/contacts",
    ("admin", "roles"): f"{API}/admin/roles",
    ("admin", "org"): f"{API}/admin/users",
    ("admin", "zones"): f"{API}/admin/responsibility-zones",
    ("admin", "signing"): f"{API}/eds/signing/authorities",
    ("admin", "company"): f"{API}/admin/company",
    ("admin", "articles"): f"{API}/admin/company-articles",
    ("admin", "audit"): f"{API}/admin/audit",
    ("admin", "legal"): f"{API}/admin/legal-editions",
    ("admin", "telegram"): f"{API}/admin/integrations/telegram",
    ("admin", "mail"): f"{API}/admin/integrations/imap",
    ("admin", "integrations"): f"{API}/admin/integrations/services",
    ("admin", "spend"): f"{API}/admin/integrations/spend",
}

# Намеренные расхождения «пункт меню ↔ запрос»: (роль, модуль, пункт) → причина.
KNOWN_SPLITS: dict[tuple[str, str, str], str] = {
    (
        "ADMIN",
        "crm",
        "clients",
    ): "список контрагентов нужен и автору служебной записки (`eds.memo.create` есть у всех ролей)",
    (
        "ADMIN",
        "crm",
        "kb",
    ): "базу знаний бота администратор открывает из Настроек · Telegram (`menuAccess` раздела)",
}


@pytest.mark.parametrize("role", ROLES)
def test_menu_item_visible_exactly_when_its_screen_request_passes(role: str) -> None:
    access = _access_of(role)
    menu = menu_for(access)
    wrong: list[str] = []
    for (module, item), path in SCREEN_READS.items():
        guards = TABLE.get(("GET", path))
        assert guards is not None, f"нет маршрута {path}"
        visible = item in menu[module]  # type: ignore[index]
        if visible != _passes(access, guards) and (role, module, item) not in KNOWN_SPLITS:
            wrong.append(f"{module}.{item}: меню={visible}, сервер={not visible} ({path})")
    assert not wrong, wrong


def test_known_splits_are_still_real() -> None:
    """Запись о расхождении не переживает его устранения: нашлась лишняя строка — уберите её."""
    stale = []
    for (role, module, item), _ in KNOWN_SPLITS.items():
        access = _access_of(role)
        visible = item in menu_for(access)[module]  # type: ignore[index]
        if visible == _passes(access, TABLE[("GET", SCREEN_READS[(module, item)])]):
            stale.append((role, module, item))
    assert not stale


# Изменяющие маршруты без правила раздела: решение принимает бэкенд по сотруднику (токен от
# его имени). Новый маршрут сюда не добавляют без причины — у него
# должно быть `require*`.
OWN_OR_BACKEND_DECIDES = {
    # вход, выход, пароль, профиль и настройки самого сотрудника
    "/auth/",
    "/me",
    "/setup/admin",
    "/bus/v1/events",
    # справочники: чьи они, решает владелец каждого вида (`OWNERS` в `dictionaries.py`)
    "/dictionaries",
    # письма и поручения: участие в письме и право на ответ решают CRM и EDS по сотруднику
    "/inbound-mail",
    "/mail/sent",
    "/eds/letters",
    "/eds/instructions",
    "/eds/letter-assist",
    # свои уведомления: отметка «прочитано» у самого сотрудника, строки чужих лент бэкенды не отдают
    "/notifications/",
    # обращение сотрудника в поддержку
    "/tickets",
    # SIG-3: переключатель подписи стоит в ответе лиду, письму и в окнах «Отправка» разных разделов;
    # выбирается одна из двух подписей компании, любого сотрудника принимает CRM
    "/mail-signature",
}


def test_every_changing_route_names_its_section_or_is_listed() -> None:
    open_routes = []
    for (method, path), guards in sorted(TABLE.items()):
        if method in {"GET", "HEAD", "OPTIONS"}:
            continue
        if any(mode in {"any", "all"} for mode, _ in guards):
            continue
        short = path.removeprefix(API)
        if not any(short.startswith(prefix) for prefix in OWN_OR_BACKEND_DECIDES):
            open_routes.append(f"{method} {path}")
    assert not open_routes, open_routes

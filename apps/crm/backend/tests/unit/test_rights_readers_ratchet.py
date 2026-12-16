"""Храповик: права человека читают только по личной строке (ADR-0033 п. 2).

Связь «человек — набор» (модель `UserPlatformRoleReserve`, таблица `user_platform_roles_reserve`,
функции `set_links_*`, `holders_of_set`, `holders_by_role`, `member_counts`) нужна только тем, кто
пишет саму связь или показывает «какие наборы назначены»; прочие читатели прав берут
`roles_of_user` / `roles_by_user`. Разрешение — по паре «файл::функция»: новый читатель связи
(в том числе сырым SQL или по строковому имени) вне списка — красный тест, а не вопрос на ревью."""

import ast
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
LINKS = re.compile(
    r"UserPlatformRoleReserve|user_platform_roles_reserve|set_links_of_user|set_links_by_user"
    r"|set_link_ids_of_user|holders_of_set|holders_by_role|member_counts|set_links"
)
ALLOWED = {
    # владелец связи: функции чтения и записи
    "repositories/platform_roles.py::member_counts",
    "repositories/platform_roles.py::set_link_ids_of_user",
    "repositories/platform_roles.py::set_links_of_user",
    "repositories/platform_roles.py::set_links_by_user",
    "repositories/platform_roles.py::holders_by_role",
    "repositories/platform_roles.py::holders_of_set",
    "repositories/platform_roles.py::set_user_roles",
    "repositories/platform_roles.py::materialize_personal",
    "repositories/platform_roles.py::ensure_personal",
    # модель
    "models/platform_roles.py::UserPlatformRoleReserve",
    # материализация, превью правки набора, держатели набора, «сколько держит набор»
    "services/platform_roles.py::PlatformRoleService.list_roles",
    "services/platform_roles.py::PlatformRoleService.get",
    "services/platform_roles.py::PlatformRoleService.update",
    "services/platform_roles.py::PlatformRoleService.delete",
    "services/platform_roles.py::_guard_holders_of_set",
    "services/platform_roles.py::_recompute_holders",
    "services/platform_roles.py::_impact",
    # карточка: «какие наборы назначены», выдача наборов, коды наборов в событии
    "services/users.py::UserService.list_all",
    "services/users.py::UserService.update",
    "services/users.py::_adds_roles",
    "services/users.py::_upsert_admin",
    "services/users.py::_loaded_view",
    "services/user_positions.py::UserPositionService.bind",
    "bus/snapshots.py::user_snapshot",
    "services/user_access.py::_published",
    # сверка строк с наборами
    "cli/verify_personal_rows.py::verify",
}


class _Finder(ast.NodeVisitor):
    def __init__(self, tree: ast.AST) -> None:
        # Псевдонимы импортированных имён связи (`... import set_links_of_user as sets_of`):
        # обращение к псевдониму — то же чтение связи
        self.aliases = {
            alias.asname
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            for alias in node.names
            if alias.asname and LINKS.search(alias.name)
        }
        self.scope: list[str] = []
        self.found: set[str] = set()
        self.docstrings: set[int] = set()

    def _scoped(self, node: ast.AST, name: str) -> None:
        body = getattr(node, "body", [])
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
            self.docstrings.add(id(body[0].value))  # docstring — не чтение связи
        self.scope.append(name)
        self.generic_visit(node)
        self.scope.pop()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._scoped(node, node.name)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._scoped(node, node.name)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._scoped(node, node.name)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        # Импорт под другим именем сам считается обращением: переэкспорт через промежуточный модуль
        # (`from ... import set_links_of_user as links`) не должен проходить мимо списка.
        for alias in node.names:
            if alias.asname and alias.asname != alias.name:
                self._hit(alias.name)

    def _hit(self, text: str) -> None:
        if LINKS.search(text) or text in self.aliases:
            self.found.add(".".join(self.scope) or "<module>")

    def visit_Name(self, node: ast.Name) -> None:
        self._hit(node.id)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        self._hit(node.attr)
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str) and id(node) not in self.docstrings:
            self._hit(node.value)  # строка: `getattr(repo, "set_links…")`, сырой SQL

    def visit_arg(self, node: ast.arg) -> None:
        self._hit(node.arg)


def _scopes_of(source: str) -> set[str]:
    tree = ast.parse(source)
    finder = _Finder(tree)
    finder.visit(tree)
    return finder.found


def _used() -> set[str]:
    used: set[str] = set()
    for path in APP.rglob("*.py"):
        rel = str(path.relative_to(APP))
        used |= {f"{rel}::{scope}" for scope in _scopes_of(path.read_text())}
    return used


def test_set_links_are_read_only_where_the_link_itself_is_needed() -> None:
    used = _used()
    assert sorted(used - ALLOWED) == []


def test_the_allowed_list_has_no_stale_entries() -> None:
    assert sorted(ALLOWED - _used()) == []


def test_the_ratchet_sees_a_link_read_through_an_import_alias() -> None:
    function = (
        "from app.repositories.platform_roles import set_links_of_user as sets_of_user\n"
        "async def f(session):\n    return await sets_of_user(session, 1)\n"
    )
    model = (
        "from app.models.platform_roles import UserPlatformRoleReserve as Link\n"
        "def g():\n    return select(Link.role_id)\n"
    )
    counts = (
        "from app.repositories.platform_roles import member_counts as how_many\n"
        "async def h(session):\n    return await how_many(session)\n"
    )
    assert _scopes_of(function) == {"<module>", "f"}
    assert _scopes_of(model) == {"<module>", "g"}
    assert _scopes_of(counts) == {"<module>", "h"}
    reexport = "from app.repositories.platform_roles import set_links_of_user as links\n"
    assert _scopes_of(reexport) == {"<module>"}  # переэкспорт без единого вызова
    same_name = "from app.repositories.platform_roles import set_links_of_user\n"
    assert _scopes_of(same_name) == set()  # без псевдонима чтение видно по вызову, не по импорту
    assert _scopes_of("def ok():\n    return 1\n") == set()

"""RESP-OWNER-1: the ERP superuser is asked for in the places listed here and nowhere else (DECISIONS 2026-12-21, RESP-3).

Sections, settings, the granting of rights and what a person sees belong to him. An action on an object (request,
calculation, quote, contract, payment, card) asks for a right of his roles, as for everyone: use
`accounts.services.permissions.member_has_permission` / `holds_by_role`, never `is_superuser`.

A place is «file :: function :: statement». `superuser_places.txt` lists them all: a new, moved or reworded place fails
here and is written down in the same PR (`python core/tests/test_superuser_places.py` rewrites the file; read the diff).

Not caught: an exception made under another name (`is_staff`, a role code; only a record's `.get("admin")` is), a helper that itself asks (its callers are
not listed), and a move between two identical statements of one function.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIST = Path(__file__).with_name("superuser_places.txt")
SKIP = {"tests", "migrations", ".venv", "node_modules"}
NAMES = {"is_superuser", "ADMIN_ONLY", "IsPlatformAdmin", "sees_all_deals"}


def _asks(node: ast.AST) -> bool:
    if isinstance(node, ast.Attribute):
        return node.attr in NAMES
    if isinstance(node, ast.Name):
        return node.id in NAMES
    if isinstance(node, ast.Constant):
        return node.value == "is_superuser"  # getattr(user, "is_superuser", …), update_fields
    if isinstance(node, ast.Call):  # the same flag kept on a record under another name: vote.get("admin")
        first = node.args[0] if node.args else None
        return (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "get"
            and (isinstance(first, ast.Constant) and first.value == "admin")
        )
    if isinstance(node, ast.keyword):
        return bool(node.arg) and (node.arg == "is_superuser" or node.arg.endswith("__is_superuser"))
    return False


def _statement(chain: list[ast.AST]) -> str:
    """The statement around the match, last in `chain`: a condition alone, a dict entry alone, else the whole one."""
    for parent, child in zip(reversed(chain[:-1]), reversed(chain[1:])):
        if isinstance(parent, ast.Dict) and child in parent.values:
            key = parent.keys[parent.values.index(child)]
            return f"{ast.unparse(key) if key else '**'}: {ast.unparse(child)}"
        if isinstance(child, ast.stmt):
            break
    statement = next(node for node in reversed(chain) if isinstance(node, ast.stmt))
    if isinstance(statement, (ast.If, ast.While)):
        return f"if {ast.unparse(statement.test)}"
    if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return f"header of {statement.name}: {ast.unparse(chain[-1])}"
    if isinstance(statement, (ast.For, ast.With)):
        return ast.unparse(statement).split("\n")[0]
    return " ".join(ast.unparse(statement).split())


def _places_of(path: Path) -> list[str]:
    found: list[str] = []

    def walk(node: ast.AST, chain: list[ast.AST], scope: list[str]) -> None:
        chain = [*chain, node]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            scope = [*scope, node.name]
        if _asks(node):
            where = ".".join(scope) or "<module>"
            found.append(f"{path.relative_to(ROOT).as_posix()} :: {where} :: {_statement(chain)}")
        for child in ast.iter_child_nodes(node):
            walk(child, chain, scope)

    walk(ast.parse(path.read_text(encoding="utf-8")), [], [])
    return found


def places() -> list[str]:
    found: list[str] = []
    for path in ROOT.rglob("*.py"):
        relative = path.relative_to(ROOT)
        if SKIP.intersection(relative.parts) or path.name.startswith("test_") or path.name == "conftest.py":
            continue
        found += _places_of(path)
    return sorted(found)


def test_the_superuser_is_asked_for_only_in_the_listed_places():
    assert places() == LIST.read_text(encoding="utf-8").splitlines()


def test_a_place_moved_inside_one_file_is_noticed(tmp_path, monkeypatch):
    monkeypatch.setattr("core.tests.test_superuser_places.ROOT", tmp_path)
    before = "def a(u):\n    if u.is_superuser:\n        return 1\n\n\ndef b(u):\n    return 0\n"
    after = "def a(u):\n    return 0\n\n\ndef b(u):\n    if u.is_superuser:\n        return 1\n"
    module = tmp_path / "service.py"
    module.write_text(before, encoding="utf-8")
    first = places()
    module.write_text(after, encoding="utf-8")
    assert len(first) == len(places()) == 1 and first != places()


if __name__ == "__main__":
    LIST.write_text("\n".join(places()) + "\n", encoding="utf-8")

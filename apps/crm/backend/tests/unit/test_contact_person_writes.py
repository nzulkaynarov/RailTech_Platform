"""Сторож (PTY-16, срез 3): данные человека у контакта CRM пишутся только через `contact_person`.

Ловится в `app/`: создание `ClientContact(...)`, `insert`/`update` по таблице и присваивание
(или `setattr`) колонок человека в файлах, где есть `ClientContact`.
"""

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
WRITER = "services/contact_person.py"
COLUMNS = {"full_name", "position", "email", "phone_e164"}
#: Присваивания тех же имён не контакту: (файл, переменная)
OTHER_RECORDS: set[tuple[str, str]] = {
    # перебор полей своей записи, не контакта
    ("services/erp_event_handlers.py", "setattr"),
}


def _on_contacts(node: ast.AST) -> bool:
    """Цепочка вызовов начинается с `update(ClientContact)` или `insert(ClientContact)`."""
    for inner in ast.walk(node):
        if isinstance(inner, ast.Call):
            name = getattr(inner.func, "id", None) or getattr(inner.func, "attr", None)
            first = inner.args[0] if inner.args else None
            if name in {"insert", "update"} and getattr(first, "id", None) == "ClientContact":
                return True
    return False


def violations(path: str, source: str) -> list[str]:
    tree = ast.parse(source)
    if not any(isinstance(n, ast.Name) and n.id == "ClientContact" for n in ast.walk(tree)):
        return []
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name == "ClientContact":
                found.append(f"{path}:{node.lineno}: ClientContact(...)")
            elif name == "values" and _on_contacts(node.func):
                # `update/insert(ClientContact)...values(col=...)`; `**x` — колонки не видны
                if any(k.arg is None or k.arg in COLUMNS for k in node.keywords):
                    found.append(f"{path}:{node.lineno}: values() of person columns")
            elif name == "setattr" and len(node.args) == 3:
                attr = node.args[1]
                dynamic = not isinstance(attr, ast.Constant)
                if (dynamic and (path, "setattr") not in OTHER_RECORDS) or (
                    isinstance(attr, ast.Constant) and attr.value in COLUMNS
                ):
                    found.append(f"{path}:{node.lineno}: setattr")
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign | ast.AugAssign):
            targets = [node.target]
        for target in targets:
            if isinstance(target, ast.Attribute) and target.attr in COLUMNS:
                owner = getattr(target.value, "id", "?")
                if (path, owner) not in OTHER_RECORDS:
                    found.append(f"{path}:{target.lineno}: {owner}.{target.attr} =")
    return found


def test_person_columns_are_written_only_by_contact_person() -> None:
    found = []
    for file in sorted(APP.rglob("*.py")):
        path = file.relative_to(APP).as_posix()
        if path != WRITER and not path.startswith("models/"):
            found += violations(path, file.read_text(encoding="utf-8"))
    assert not found, "пиши через app/services/contact_person.py:\n" + "\n".join(found)


def test_the_guard_sees_each_way_of_writing() -> None:
    source = (
        "row = ClientContact(full_name='a')\n"
        "row.email = 'a'\n"
        "row.phone_e164: str = 'a'\n"
        "setattr(row, 'position', 'a')\n"
        "update(ClientContact).where(x).values(email='a')\n"
        "insert(ClientContact).values(**data)\n"
    )
    assert len(violations("services/x.py", source)) == 6
    assert violations("services/x.py", "lead.email = 'a'\n") == []
    flag = "update(ClientContact).values(is_primary=False)\n"
    assert violations("services/x.py", flag) == []

"""Сторож (PTY-16, срез 3): данные человека у контакта CRM пишутся только через `contact_person`.

Ловится в `app/`: создание `ClientContact(...)` (и через модуль, `m.ClientContact`),
`insert`/`update`/`pg_insert` по таблице с колонками человека в `.values(...)`, словарём или
строками вторым аргументом `execute`, `bulk_*_mappings`, SQL текстом по `client_contacts`;
присваивание (и кортежем) или `setattr` колонок человека — в файлах, где есть `ClientContact`, а
в прочих — у переменной с `contact` в имени.

Не ловится (AST не знает типов): присваивание объекту с посторонним именем в файле без имени
модели; имя таблицы или колонки, собранное во время работы; модель под другим именем (`import
... as`); запись из другого приложения.
"""

import ast
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
WRITER = "services/contact_person.py"
COLUMNS = {"full_name", "position", "email", "phone_e164"}
#: Присваивания тех же имён не контакту: (файл, переменная)
OTHER_RECORDS: set[tuple[str, str]] = {
    # перебор полей своей записи, не контакта
    ("services/erp_event_handlers.py", "setattr"),
}


BULK = {"bulk_insert_mappings", "bulk_update_mappings"}
RAW_SQL = re.compile(r"\b(insert\s+into|update)\s+client_contacts\b", re.IGNORECASE)


def _name(node: ast.AST | None) -> str | None:
    """`x` и `модуль.x` — одно имя."""
    return getattr(node, "id", None) or getattr(node, "attr", None)


def _on_contacts(node: ast.AST) -> bool:
    """В цепочке есть `update`, `insert` или `pg_insert` по `ClientContact`."""
    for inner in ast.walk(node):
        if isinstance(inner, ast.Call) and inner.args:
            name = _name(inner.func) or ""
            if name.endswith(("insert", "update")) and _name(inner.args[0]) == "ClientContact":
                return True
    return False


def _flat(node: ast.expr) -> list[ast.expr]:
    if isinstance(node, ast.Tuple | ast.List):
        return [leaf for item in node.elts for leaf in _flat(item)]
    return [node.value if isinstance(node, ast.Starred) else node]


def violations(path: str, source: str) -> list[str]:
    tree = ast.parse(source)
    knows_model = any(_name(n) == "ClientContact" for n in ast.walk(tree))

    def foreign(owner: str) -> bool:
        return (path, owner) in OTHER_RECORDS or not (knows_model or "contact" in owner.lower())

    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if RAW_SQL.search(node.value):
                found.append(f"{path}:{node.lineno}: SQL")
        elif isinstance(node, ast.Call):
            name = _name(node.func)
            if name == "ClientContact":
                found.append(f"{path}:{node.lineno}: ClientContact(...)")
            elif name == "values" and _on_contacts(node.func):
                # позиционный словарь и `**x` — колонки не видны
                if node.args or any(k.arg is None or k.arg in COLUMNS for k in node.keywords):
                    found.append(f"{path}:{node.lineno}: values() of person columns")
            elif name == "execute" and len(node.args) > 1 and _on_contacts(node.args[0]):
                found.append(f"{path}:{node.lineno}: execute() with rows")
            elif name in BULK and node.args and _name(node.args[0]) == "ClientContact":
                found.append(f"{path}:{node.lineno}: {name}")
            elif name == "setattr" and len(node.args) == 3:
                attr = node.args[1]
                if isinstance(attr, ast.Constant):
                    bad = attr.value in COLUMNS and not foreign(_name(node.args[0]) or "?")
                else:
                    bad = knows_model and (path, "setattr") not in OTHER_RECORDS
                if bad:
                    found.append(f"{path}:{node.lineno}: setattr")
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign | ast.AugAssign):
            targets = [node.target]
        for target in (leaf for each in targets for leaf in _flat(each)):
            if isinstance(target, ast.Attribute) and target.attr in COLUMNS:
                owner = _name(target.value) or "?"
                if not foreign(owner):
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
    ways = (
        "row = ClientContact(full_name='a')",
        "row = m.ClientContact(full_name='a')",
        "row: ClientContact\nrow.email = 'a'",
        "row: ClientContact\nrow.phone_e164: str = 'a'",
        "row: ClientContact\nrow.email, row.position = pair",
        "row: ClientContact\nsetattr(row, 'position', 'a')",
        "update(ClientContact).where(x).values(email='a')",
        "update(ClientContact).values({'email': 'a'})",
        "insert(ClientContact).values(**data)",
        "pg_insert(ClientContact).values(email='a')",
        "session.execute(update(ClientContact), rows)",
        "session.bulk_update_mappings(ClientContact, rows)",
        "text('UPDATE client_contacts SET email = :e')",
        "contact.email = 'a'",
        "setattr(self.contact, 'email', 'a')",
    )
    for way in ways:
        assert len(violations("services/x.py", way + "\n")) >= 1, way
    assert violations("services/x.py", "lead.email = 'a'\n") == []
    flag = "update(ClientContact).values(is_primary=False)\n"
    assert violations("services/x.py", flag) == []

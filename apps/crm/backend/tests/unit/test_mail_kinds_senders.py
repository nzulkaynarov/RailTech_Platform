"""MAIL-MISSED-LIST-1: a code that CRM or EDS code sends as a literal is described in the table.

An undescribed code is silently «a secret»: the text is not kept and nothing repeats the letter.
The scan takes the codes from the sending sites; a site that passes a variable is named below, so a
new sender cannot slip past.
"""

import ast
from pathlib import Path

from app.domain.mail_kinds import KINDS

CRM = Path(__file__).resolve().parents[2]
ROOTS = (CRM / "app", CRM.parents[1] / "eds" / "app")

#: Sites that pass a code held in a variable; where it comes from is read by `_codes` below.
VARIABLE_SITES = {
    ("mail.py", "template"),  # `send` -> `send_rendered`
    ("user_invites.py", "template"),  # the third argument of `_send_link`
    ("web_lead_fallback.py", "template"),  # `template = {...}[signal.kind]`
    ("notice_mail.py", "template"),  # the `track` of an ERP event, or "erp_event"
}


def _strings(node: ast.AST, names: dict[str, str]) -> set[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.Name) and node.id in names:
        return {names[node.id]}
    return set()


def _constants(tree: ast.Module) -> dict[str, str]:
    found: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign | ast.AnnAssign) and isinstance(node.value, ast.Constant):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name) and isinstance(node.value.value, str):
                    found[target.id] = node.value.value
    return found


def _codes() -> tuple[set[str], set[tuple[str, str]]]:
    trees = {p: ast.parse(p.read_text()) for root in ROOTS for p in root.rglob("*.py")}
    shared: dict[str, str] = {}
    for tree in trees.values():
        shared.update(_constants(tree))
    codes: set[str] = set()
    unresolved: set[tuple[str, str]] = set()
    for path, tree in trees.items():
        names = {**shared, **_constants(tree)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = ast.unparse(node.func)
                if func.endswith(("mail.send", "send_rendered")) and node.args:
                    if func.endswith("notice_mail.send"):
                        continue  # the code is the `track` collected below
                    found = _strings(node.args[0], names)
                    codes |= found
                    if not found:
                        unresolved.add((path.name, ast.unparse(node.args[0])))
                if func.endswith("_send_link") and len(node.args) == 3:
                    codes |= _strings(node.args[2], names)
                if func.endswith("request_mail"):
                    for keyword in node.keywords:
                        if keyword.arg == "purpose":
                            codes |= _strings(keyword.value, names)
                if func == "_Mail" and len(node.args) > 1:
                    for part in ast.walk(node.args[1]):
                        if isinstance(part, ast.Constant) and part.value != "track":
                            codes |= _strings(part, names)
            if isinstance(node, ast.Assign):
                target = node.targets[0]
                if isinstance(target, ast.Subscript) and ast.unparse(target.slice) == "'track'":
                    codes |= _strings(node.value, names)
                if isinstance(target, ast.Name) and target.id == "template":
                    for part in ast.walk(node.value):
                        if isinstance(part, ast.Dict):
                            for value in part.values:
                                codes |= _strings(value, names)
    return codes, unresolved


def test_every_code_the_services_send_has_a_kind() -> None:
    codes, unresolved = _codes()
    # The scan itself: one code of every way a sender names it
    assert codes >= {
        "erp_event",
        "invite",
        "outgoing_letter",
        "password_reset",
        "request_accepted",
        "telegram_linked",
        "web_confirmation",
        "web_lead_overdue",
    }
    assert unresolved <= VARIABLE_SITES, "a new sender: say where its code comes from"
    assert sorted(codes - set(KINDS)) == []

"""Every action and object the CRM writes to the audit journal has a word on the «История» screen.

The journal shows words, never codes. The codes are collected from the source itself: a new
`audit.record` call fails this test until the code is in `AUDIT_ACTIONS` / `AUDIT_ENTITIES` of the
Platform and has a word in ru, uz and en.
"""

import ast
import json
import re
from collections.abc import Iterator
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
WEB = Path(__file__).resolve().parents[4] / "platform/web/src"
LANGUAGES = ("ru", "uz", "en")

# Codes that are built from a value at run time: the source text of the expression -> every code
# it can give. A new expression of this kind fails the collection until it is listed here.
BUILT = {
    'f"deal.{plan.stage.value}"': {"deal.won", "deal.lost"},
    'f"export.{entity}"': {"export.leads", "export.clients", "export.deals"},
    "access_audit_action(before, after)": {
        "platform_access.granted",
        "platform_access.revoked",
    },
    'f"lead.close_{outcome}"': {"lead.close_won", "lead.close_lost"},
    'f"lead.discard_{kind}"': {"lead.discard_spam", "lead.discard_test", "lead.discard_duplicate"},
}
# Objects whose type is a parameter of a route or of a service: the values its annotation allows.
TYPED = {
    "body.kind": {"erp_contact", "lead"},
    "body.about.kind": {"lead", "inbound_mail", "outgoing_document"},
    "kind": {"lead", "client", "deal", "mail"},
}

Function = ast.FunctionDef | ast.AsyncFunctionDef


class Module:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.source = path.read_text(encoding="utf-8")
        self.tree = ast.parse(self.source)
        self.constants: dict[str, ast.expr] = {}
        for node in self.tree.body:
            for name, value in _assignments(node):
                self.constants[name] = value
        self.calls: list[tuple[ast.Call, Function | None]] = list(_calls(self.tree, None))


def _assignments(node: ast.AST) -> Iterator[tuple[str, ast.expr]]:
    if isinstance(node, ast.Assign):
        for target in node.targets:
            if isinstance(target, ast.Name):
                yield target.id, node.value
    elif isinstance(node, ast.AnnAssign) and node.value and isinstance(node.target, ast.Name):
        yield node.target.id, node.value


def _calls(node: ast.AST, inside: Function | None) -> Iterator[tuple[ast.Call, Function | None]]:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.Call):
            yield child, inside
        here = child if isinstance(child, Function) else inside
        yield from _calls(child, here)


def _name(call: ast.Call) -> str:
    func = call.func
    if isinstance(func, ast.Attribute):
        return func.attr
    return func.id if isinstance(func, ast.Name) else ""


def _argument(call: ast.Call, position: int, keyword: str) -> ast.expr | None:
    if len(call.args) > position:
        return call.args[position]
    return next((k.value for k in call.keywords if k.arg == keyword), None)


def _values(module: Module, expr: ast.expr, inside: Function | None, seen: set[str]) -> set[str]:
    """Every string `expr` can be: a literal, a choice, a variable, a constant, a parameter."""
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return {expr.value}
    if isinstance(expr, ast.IfExp):
        return _values(module, expr.body, inside, seen) | _values(module, expr.orelse, inside, seen)
    if isinstance(expr, ast.Subscript) and isinstance(expr.value, ast.Name):
        table = module.constants.get(expr.value.id)
        if isinstance(table, ast.Dict):
            return set().union(*(_values(module, v, inside, seen) for v in table.values))
    text = ast.get_source_segment(module.source, expr) or ""
    if text in BUILT:
        return BUILT[text]
    if isinstance(expr, ast.Name):
        if inside is not None:
            local = [
                value
                for node in ast.walk(inside)
                for name, value in _assignments(node)
                if name == expr.id
            ]
            if local:
                return set().union(*(_values(module, v, inside, seen) for v in local))
            passed = _passed(module, inside, expr.id, seen)
            if passed:
                return passed
        if expr.id in module.constants:
            return _values(module, module.constants[expr.id], None, seen)
    if text in TYPED:
        return TYPED[text]
    raise AssertionError(
        f"{module.path.relative_to(APP)}:{expr.lineno}: cannot tell which audit codes `{text}` "
        "gives; list them in BUILT or TYPED"
    )


def _passed(module: Module, function: Function, parameter: str, seen: set[str]) -> set[str]:
    """What the callers in the same module pass as `parameter` of `function`."""
    args = [a.arg for a in [*function.args.posonlyargs, *function.args.args]]
    keyword_only = [a.arg for a in function.args.kwonlyargs]
    if parameter not in args and parameter not in keyword_only:
        return set()
    key = f"{module.path}:{function.name}:{parameter}"
    if key in seen:
        return set()
    seen.add(key)
    position = args.index(parameter) if parameter in args else 10**6
    if args[:1] == ["self"]:
        position -= 1
    found: set[str] = set()
    for call, inside in module.calls:
        if _name(call) != function.name:
            continue
        value = _argument(call, position, parameter)
        if value is not None:
            found |= _values(module, value, inside, seen)
    return found


def _written() -> tuple[set[str], set[str]]:
    actions: set[str] = set()
    entities: set[str] = set()
    for path in sorted(APP.rglob("*.py")):
        module = Module(path)
        for call, inside in module.calls:
            if ast.unparse(call.func) != "audit.record":
                continue
            action = _argument(call, 2, "action")
            entity = _argument(call, 3, "entity_type")
            where = f"{path}:{call.lineno}"
            assert action is not None, where
            assert entity is not None, where
            # `unowned.hand_over` names the object by its kind, a parameter of a public function.
            actions |= _values(module, action, inside, set())
            entities |= (
                TYPED["kind"]
                if isinstance(entity, ast.Name) and entity.id == "kind"
                else _values(module, entity, inside, set())
            )
    return actions, entities


def _listed(name: str) -> set[str]:
    source = (WEB / "entities/audit/labels.ts").read_text(encoding="utf-8")
    block = re.search(rf"export const {name} = \[(.*?)\] as const;", source, re.DOTALL)
    assert block is not None, name
    return set(re.findall(r'"([^"]+)"', block.group(1)))


def _words(language: str, section: str) -> set[str]:
    """Keys of a section of the dictionary, nested ones joined by a dot."""
    path = WEB / f"shared/i18n/{language}/audit.json"
    tree = json.loads(path.read_text(encoding="utf-8"))[section]
    found: set[str] = set()
    for name, value in tree.items():
        if isinstance(value, dict):
            found |= {f"{name}.{verb}" for verb in value}
        else:
            found.add(name)
    return found


def _key(code: str) -> str:
    group, dot, verb = code.partition(".")
    return f"{group}{dot}{verb.replace('.', '_')}"


def test_every_written_action_has_a_word() -> None:
    actions, _ = _written()
    assert len(actions) > 150, "the collection lost most of the calls"
    assert sorted(actions - _listed("AUDIT_ACTIONS")) == [], "add to AUDIT_ACTIONS"
    for language in LANGUAGES:
        missing = {a for a in actions if _key(a) not in _words(language, "actions")}
        assert sorted(missing) == [], f"add a word to {language}/audit.json"


def test_every_written_object_has_a_word() -> None:
    _, entities = _written()
    assert sorted(entities - _listed("AUDIT_ENTITIES")) == [], "add to AUDIT_ENTITIES"
    for language in LANGUAGES:
        assert sorted(entities - _words(language, "entities")) == [], f"{language}/audit.json"

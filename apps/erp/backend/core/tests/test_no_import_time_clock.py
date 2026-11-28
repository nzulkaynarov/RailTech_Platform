"""ЧАСЫ-1, сторож: тест не читает часы при сборе (на уровне модуля, класса, в декораторах и значениях по умолчанию).

Причина трёх ночных падений ERP 2026-11-29 — «сегодня»/«завтра» в константе модуля или в аргументах `parametrize`: значение
считается один раз при сборе тестов, а прогон идёт после полуночи по Ташкенту, и «завтра» становится «сегодня». Этот тест
разбирает исходники всех тестовых файлов ERP (AST) и красный, если нашёл чтение часов вне тела функции. Часы читаются
в теле теста или фикстуры (`def …: today = timezone.localdate()`); в `parametrize` кладут маркер («tomorrow») и считают
дату в теле. Осознанное исключение — комментарий `# clock-ok: <почему>` в строке вызова.
"""

import ast
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]

#: Имя вызываемого, оканчивающееся на одно из этих, читает часы.
CLOCK_CALLS = {
    "date.today",
    "datetime.today",
    "datetime.now",
    "datetime.utcnow",
    "timezone.now",
    "timezone.localdate",
    "timezone.localtime",
    "time.time",
}


def _dotted(node: ast.AST) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _is_clock_call(node: ast.Call) -> bool:
    name = _dotted(node.func)
    return any(name == c or name.endswith("." + c) for c in CLOCK_CALLS)


def import_time_clock_reads(source: str) -> list[int]:
    """Номера строк, где часы читаются при импорте модуля (не в теле функции или лямбды)."""
    tree = ast.parse(source)
    lines = source.splitlines()
    found: list[int] = []

    def visit(node: ast.AST, deferred: bool) -> None:
        if isinstance(node, ast.Call) and not deferred and _is_clock_call(node):
            if "clock-ok" not in lines[node.lineno - 1]:
                found.append(node.lineno)
        if isinstance(node, ast.Lambda):
            # аргументы по умолчанию считаются сразу, тело — позже
            for d in [*node.args.defaults, *node.args.kw_defaults]:
                if d is not None:
                    visit(d, deferred)
            visit(node.body, True)
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for d in node.decorator_list:
                visit(d, deferred)
            for d in [*node.args.defaults, *node.args.kw_defaults]:
                if d is not None:
                    visit(d, deferred)
            for stmt in node.body:
                visit(stmt, True)
            return
        for child in ast.iter_child_nodes(node):
            visit(child, deferred)

    visit(tree, False)
    return sorted(set(found))


def _test_files() -> list[Path]:
    files: list[Path] = []
    for path in BACKEND.rglob("*.py"):
        rel = path.relative_to(BACKEND)
        if "migrations" in rel.parts or ".venv" in rel.parts or "node_modules" in rel.parts:
            continue
        if "tests" in rel.parts or path.name in {"conftest.py"} or path.name.startswith("test_"):
            files.append(path)
    return sorted(files)


def test_no_test_reads_the_clock_at_import_time():
    offenders = []
    for path in _test_files():
        for line in import_time_clock_reads(path.read_text(encoding="utf-8")):
            offenders.append(f"{path.relative_to(BACKEND)}:{line}")
    assert not offenders, (
        "Часы читаются при сборе тестов (после полуночи по Ташкенту значение устареет). Считайте дату в теле теста или "
        "фикстуры, в parametrize кладите маркер:\n  " + "\n  ".join(offenders)
    )


def test_the_guard_catches_the_known_shapes():
    bad = (
        "import datetime\nfrom django.utils import timezone\nimport pytest\n"
        "TODAY = datetime.date.today()\n"
        "YEAR = timezone.localdate().year\n"
        "@pytest.mark.parametrize('b', [(timezone.localdate() + datetime.timedelta(days=1))])\n"
        "def test_x(b, d=timezone.now()):\n    pass\n"
        "class K:\n    NOW = timezone.now()\n"
    )
    assert import_time_clock_reads(bad) == [4, 5, 6, 7, 10]
    good = (
        "from django.utils import timezone\n"
        "def test_x():\n    today = timezone.localdate()\n"
        "F = lambda: timezone.now()\n"
        "OK = timezone.now()  # clock-ok: frozen below\n"
    )
    assert import_time_clock_reads(good) == []

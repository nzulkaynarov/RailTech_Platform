"""Fast check that every migration graph has exactly one leaf (Django) / one head (Alembic).

Two branches that are each green can still leave main with two leaves when both add migration N
on top of N-1. This reads the migration files statically (no Django, no database), so it runs in
well under a second and can be used before every push and before enabling auto-merge.

Usage: python3 scripts/migration_leaves.py [repo_root]   — exit 1 and «BLOCKER: …» lines on failure.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ERP_APPS = Path("apps/erp/backend")
ALEMBIC_DIRS = (
    Path("apps/crm/backend/alembic/versions"),
    Path("apps/eds/alembic/versions"),
)


def _literal(node: ast.AST) -> object:
    try:
        return ast.literal_eval(node)
    except (ValueError, SyntaxError):
        return None


def django_leaves(migrations_dir: Path) -> list[str]:
    app = migrations_dir.parent.name
    names: set[str] = set()
    parents: set[str] = set()
    for path in migrations_dir.glob("[0-9]*.py"):
        names.add(path.stem)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "dependencies" for t in node.targets
            ):
                if not isinstance(node.value, (ast.List, ast.Tuple)):
                    continue
                for item in node.value.elts:
                    dep = _literal(item)
                    if isinstance(dep, tuple) and len(dep) == 2 and dep[0] == app:
                        parents.add(str(dep[1]))
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "replaces" for t in node.targets
            ):
                replaced = _literal(node.value) or []
                parents.update(
                    str(r[1]) for r in replaced if isinstance(r, tuple) and r[0] == app
                )
    return sorted(names - parents)


def alembic_heads(versions_dir: Path) -> list[str]:
    revisions: set[str] = set()
    parents: set[str] = set()
    for path in versions_dir.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            target, value = None, None
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                target, value = node.targets[0].id, node.value
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                target, value = node.target.id, node.value
            if target == "revision" and value is not None:
                rev = _literal(value)
                if isinstance(rev, str):
                    revisions.add(rev)
            elif target == "down_revision" and value is not None:
                down = _literal(value)
                if isinstance(down, str):
                    parents.add(down)
                elif isinstance(down, (tuple, list)):
                    parents.update(str(d) for d in down)
    return sorted(revisions - parents)


def main(root: Path) -> int:
    problems: list[str] = []
    for migrations_dir in sorted((root / ERP_APPS).glob("*/migrations")):
        leaves = django_leaves(migrations_dir)
        if len(leaves) > 1:
            app = migrations_dir.parent.name
            problems.append(f"ERP {app}: несколько листов миграций {leaves}")
    for versions_dir in ALEMBIC_DIRS:
        if (root / versions_dir).is_dir():
            heads = alembic_heads(root / versions_dir)
            if len(heads) > 1:
                problems.append(
                    f"{versions_dir.parts[1].upper()}: несколько голов Alembic {heads}"
                )
    for problem in problems:
        print(
            f"BLOCKER: {problem} — влейте свежий origin/main и сведите их одной миграцией слияния"
        )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")))

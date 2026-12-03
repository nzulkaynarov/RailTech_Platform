"""Каждая функция ИИ EDS и ERP имеет подставной ответ шлюза стенда — или записана в исключения с причиной.

Без записи в `packages/contracts/ai/stub-answers.json` стенд отвечает функции текстом «[stub] …», разбор его
отбрасывает, и приёмка видит пустой помощник. Списки функций читаются из исходников клиентов (ast, без импорта
приложений), поэтому тест идёт в задании контрактов и не зависит от их окружений. Схему и разбор ответа проверяют
тесты самих доменов (ERP `ai/tests/test_stub_answers.py`, EDS `tests/test_stub_answers.py`).
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ANSWERS = ROOT / "packages" / "contracts" / "ai" / "stub-answers.json"

# (файл клиента, имя словаря «функция → алиас»)
CALLERS = {
    "eds": (ROOT / "apps" / "eds" / "app" / "ai" / "gateway.py", "FUNCTION_ALIASES"),
    "erp": (ROOT / "apps" / "erp" / "backend" / "ai" / "services" / "gateway.py", "FEATURE_ALIASES"),
}

# Функция → причина, почему подставного ответа нет. Пусто: ответы есть у всех.
EXCLUDED: dict[str, str] = {}


def functions(system: str) -> set[str]:
    path, name = CALLERS[system]
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        target = node.target if isinstance(node, ast.AnnAssign) else None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
        if isinstance(target, ast.Name) and target.id == name and isinstance(node.value, ast.Dict):  # type: ignore[union-attr]
            return {k.value for k in node.value.keys if isinstance(k, ast.Constant)}  # type: ignore[union-attr]
    raise AssertionError(f"{name} не найден в {path}")


def test_every_caller_function_has_a_stub_answer_or_a_reason() -> None:
    keys = {k for k in json.loads(ANSWERS.read_text(encoding="utf-8")) if not k.startswith("$")}
    for system in CALLERS:
        called = functions(system)
        assert called, system
        missing = called - keys - set(EXCLUDED)
        assert not missing, (
            f"{system}: функции {sorted(missing)} без подставного ответа в packages/contracts/ai/stub-answers.json "
            "(добавьте ответ по схеме функции и копию в infra/ai/litellm/rt_ai_gateway или запишите причину в EXCLUDED)"
        )


def test_excluded_functions_are_real_and_not_answered() -> None:
    keys = set(json.loads(ANSWERS.read_text(encoding="utf-8")))
    called = functions("eds") | functions("erp")
    for function, reason in EXCLUDED.items():
        assert reason.strip() and function in called and function not in keys

"""Architecture guards for provider- and application-neutral identity reuse."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / "blueprints"
IDENTITY_SOURCE = HARNESS / "shared" / "identity" / "src"
OBSERVABILITY_SOURCE = HARNESS / "shared" / "observability" / "src"
FORBIDDEN_IMPORT_ROOTS = {
    "app",
    "configs",
    "example_application.agentic.agents",
}


def _imported_module(node: ast.AST) -> tuple[str, ...]:
    if isinstance(node, ast.Import):
        return tuple(alias.name for alias in node.names)
    if isinstance(node, ast.ImportFrom) and node.module:
        return (node.module,)
    return ()


def test_harness_never_imports_consumer_application_modules():
    violations: list[str] = []
    for path in HARNESS.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            for module in _imported_module(node):
                if any(
                    module == forbidden or module.startswith(f"{forbidden}.")
                    for forbidden in FORBIDDEN_IMPORT_ROOTS
                ):
                    violations.append(f"{path.relative_to(ROOT)}:{node.lineno} imports {module}")

    assert violations == []


def _forbidden_imports(source: Path, forbidden_roots: set[str]) -> list[str]:
    violations: list[str] = []
    for path in source.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            for module in _imported_module(node):
                if any(
                    module == forbidden or module.startswith(f"{forbidden}.")
                    for forbidden in forbidden_roots
                ):
                    violations.append(f"{path.relative_to(ROOT)}:{node.lineno} imports {module}")
    return violations


def test_identity_and_observability_remain_independently_reusable():
    """Their integration belongs to Harness/application composition, never either package."""

    assert _forbidden_imports(IDENTITY_SOURCE, {"agentic_harness.shared.observability"}) == []
    assert _forbidden_imports(OBSERVABILITY_SOURCE, {"agentic_harness.shared.identity"}) == []

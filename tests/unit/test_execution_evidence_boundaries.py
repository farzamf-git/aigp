"""Dependency guards for modular execution evidence hooks."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
EXECUTION = ROOT / "blueprints" / "execution"


@pytest.mark.parametrize(
    ("package", "forbidden"),
    [
        (
            "cache",
            {
                "agentic_harness.shared.identity",
                "agentic_harness.shared.observability",
                "app",
                "agentic",
            },
        ),
        (
            "memory",
            {
                "agentic_harness.shared.identity",
                "agentic_harness.shared.observability",
                "app",
                "agentic",
            },
        ),
        (
            "orchestration",
            {
                "agentic_harness.shared.identity",
                "agentic_harness.shared.observability",
                "app",
                "agentic",
            },
        ),
        ("inference", {"agentic_harness.shared.identity", "app", "agentic"}),
    ],
)
def test_execution_evidence_hooks_preserve_package_boundaries(
    package: str,
    forbidden: set[str],
) -> None:
    source = EXECUTION / package / "src"
    violations: list[tuple[str, str]] = []
    for path in source.rglob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root in forbidden:
                        violations.append((str(path.relative_to(source)), root))
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                if root in forbidden:
                    violations.append((str(path.relative_to(source)), root))
    assert violations == []

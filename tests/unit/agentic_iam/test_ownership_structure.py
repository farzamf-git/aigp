"""Source ownership checks for the independently released IAM capability."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PACKAGE = ROOT / "sdk" / "delivery" / "src" / "agentic_harness_delivery" / "iam"


def test_iam_harness_has_explicit_ownership_packages() -> None:
    expected = {
        "compatibility",
        "contracts",
        "documents",
        "evidence",
        "integrations",
        "lifecycle",
        "planning",
        "profiles",
        "providers",
        "validation",
    }

    assert expected <= {path.name for path in PACKAGE.iterdir() if path.is_dir()}


def test_iam_harness_does_not_import_application_packages() -> None:
    forbidden = {"app", "agentic", "configs", "deploy", "ops", "scripts", "tools", "utils"}
    for path in PACKAGE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported = {alias.name.split(".", 1)[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported = {node.module.split(".", 1)[0]}
            else:
                continue
            assert not imported & forbidden, f"{path} imports {imported & forbidden}"

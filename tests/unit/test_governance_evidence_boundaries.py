"""Architecture checks for optional Governance evidence integrations."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GOVERNANCE = ROOT / "sdk" / "runtime" / "src" / "agentic_harness" / "governance"
PACKAGES = ("policies", "guardrails", "hitl", "evaluation", "health", "finops")


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    return imported


def test_governance_core_does_not_depend_on_observability_or_applications() -> None:
    allowed_observability_adapters = {
        GOVERNANCE / "health" / "observability.py",
        GOVERNANCE / "health" / "integrations" / "observability.py",
        GOVERNANCE / "finops" / "integrations" / "adapters.py",
    }
    forbidden_prefixes = ("app", "agentic_harness.shared.identity", "consumer")
    for package in PACKAGES:
        for path in (GOVERNANCE / package).rglob("*.py"):
            imports = _imports(path)
            assert not any(
                name == prefix or name.startswith(f"{prefix}.")
                for name in imports
                for prefix in forbidden_prefixes
            ), path
            if path not in allowed_observability_adapters:
                assert not any(
                    name == "agentic_harness.shared.observability"
                    or name.startswith("agentic_harness.shared.observability.")
                    for name in imports
                ), path


def test_every_governance_evidence_module_uses_contracts_not_observability() -> None:
    for package in PACKAGES:
        source_root = GOVERNANCE / package
        evidence_modules = tuple(
            path
            for path in source_root.rglob("*.py")
            if path.name == "evidence.py" or "evidence" in path.relative_to(source_root).parts
        )
        assert evidence_modules, f"{package} has no evidence ownership module"
        imports = set().union(*(_imports(path) for path in evidence_modules))
        assert "agentic_harness.shared.contracts" in imports, evidence_modules
        assert not any(name.startswith("agentic_harness.shared.observability") for name in imports)

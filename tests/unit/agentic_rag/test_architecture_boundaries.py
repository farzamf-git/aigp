"""Architecture boundaries for the optional, provider-neutral RAG capability."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

from agentic_harness import CAPABILITIES

ROOT = Path(__file__).resolve().parents[3]
RAG_ROOT = (
    ROOT
    / "sdk"
    / "runtime"
    / "src"
    / "agentic_harness"
    / "execution"
    / "rag"
)
BEDROCK_PROVIDER = RAG_ROOT / "providers" / "bedrock_managed"


def _absolute_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.partition(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.partition(".")[0])
    return roots


def test_rag_is_an_optional_execution_capability() -> None:
    capability = next(item for item in CAPABILITIES if item.name == "rag")

    assert capability.folder == "execution/rag"
    assert capability.domain.value == "execution"
    assert frozenset(capability.package_requires) == frozenset(
        {"config", "context", "contracts"}
    )
    assert {"identity", "observability", "policies", "guardrails"} <= set(
        capability.profile_requires
    )


def test_provider_neutral_rag_core_does_not_import_aws_sdks() -> None:
    violations: list[str] = []
    assert RAG_ROOT.is_dir()

    for source_file in sorted(RAG_ROOT.rglob("*.py")):
        if source_file.is_relative_to(BEDROCK_PROVIDER):
            continue
        forbidden = _absolute_imports(source_file) & {"boto3", "botocore"}
        if forbidden:
            violations.append(
                f"{source_file.relative_to(ROOT)} imports {', '.join(sorted(forbidden))}"
            )

    assert not violations, "Provider-neutral RAG imported AWS SDK modules:\n" + "\n".join(
        violations
    )


def test_provider_neutral_rag_import_does_not_require_aws_sdk() -> None:
    script = """
import importlib.abc
import sys

class BlockAwsSdk(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.partition(".")[0] in {"boto3", "botocore"}:
            raise ModuleNotFoundError(f"blocked optional dependency: {fullname}")
        return None

sys.meta_path.insert(0, BlockAwsSdk())
import agentic_harness.execution.rag
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr

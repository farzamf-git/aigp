"""Repository architecture and AIGP import-boundary tests."""

import ast
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from agentic_harness import CAPABILITIES

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
BLUEPRINTS_ROOT = REPOSITORY_ROOT / "blueprints"
SDK_ROOT = REPOSITORY_ROOT / "sdk"
RUNTIME_SOURCE = REPOSITORY_ROOT / "sdk" / "runtime" / "src"
DELIVERY_SOURCE = REPOSITORY_ROOT / "sdk" / "delivery" / "src"
TESTING_SOURCE = REPOSITORY_ROOT / "sdk" / "testing" / "src"
FORBIDDEN_PROJECT_ROOTS = {
    "agentic",
    "app",
    "configs",
    "deploy",
    "ops",
    "scripts",
    "tools",
    "utils",
}
CAPABILITY_BY_NAME = {capability.name: capability for capability in CAPABILITIES}
FORBIDDEN_GENERIC_LIBRARY_BUCKETS = ("common", "helpers", "lib", "libs", "utils")


def test_repository_layout_has_one_sdk_and_one_blueprint_root() -> None:
    assert SDK_ROOT.is_dir()
    assert BLUEPRINTS_ROOT.is_dir()
    assert not (REPOSITORY_ROOT / "packages").exists()
    assert not (REPOSITORY_ROOT / "harness").exists()


def _absolute_import_roots(source_file: Path) -> list[tuple[int, str]]:
    tree = ast.parse(source_file.read_text(encoding="utf-8"), filename=str(source_file))
    imports: list[tuple[int, str]] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend((node.lineno, alias.name.partition(".")[0]) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            imports.append((node.lineno, node.module.partition(".")[0]))

    return imports


def test_harness_do_not_import_project_roots() -> None:
    violations: list[str] = []
    source_files = sorted(
        path
        for source_root in (RUNTIME_SOURCE, DELIVERY_SOURCE, TESTING_SOURCE)
        for path in source_root.rglob("*.py")
    )

    assert source_files, "Expected Python source under sdk/<distribution>/src"

    for source_file in source_files:
        for line_number, import_root in _absolute_import_roots(source_file):
            if import_root in FORBIDDEN_PROJECT_ROOTS:
                relative_path = source_file.relative_to(REPOSITORY_ROOT)
                violations.append(f"{relative_path}:{line_number} imports {import_root}")

    assert not violations, "AIGP packages import forbidden project roots:\n" + "\n".join(
        violations
    )


def test_reusable_code_uses_owned_package_boundaries() -> None:
    """Reject parallel catch-all library trees that bypass capability ownership."""

    repository_buckets = [
        name for name in FORBIDDEN_GENERIC_LIBRARY_BUCKETS if (REPOSITORY_ROOT / name).exists()
    ]
    package_buckets = [
        path.relative_to(REPOSITORY_ROOT).as_posix()
        for package_root in (
            RUNTIME_SOURCE / "agentic_harness",
            DELIVERY_SOURCE / "agentic_harness_delivery",
            TESTING_SOURCE / "agentic_harness_testing",
        )
        for name in FORBIDDEN_GENERIC_LIBRARY_BUCKETS
        if (path := package_root / name).exists()
    ]

    assert repository_buckets == []
    assert package_buckets == []


def _capability_source(capability) -> Path:
    source_root = DELIVERY_SOURCE if capability.domain.value == "delivery" else RUNTIME_SOURCE
    return source_root.joinpath(*capability.import_name.split("."))


def test_harness_catalog_matches_nested_package_metadata() -> None:
    identities: dict[str, set[str]] = {
        "name": set(),
        "import_name": set(),
        "folder": set(),
    }

    for capability in CAPABILITIES:
        for field_name in identities:
            value = str(getattr(capability, field_name))
            assert value not in identities[field_name], f"Duplicate {field_name}: {value}"
            identities[field_name].add(value)

        import_root = _capability_source(capability)
        assert import_root.is_dir(), f"Missing import package for {capability.name}: {import_root}"

        related = {
            *capability.package_requires,
            *capability.profile_requires,
            *capability.integrates_with,
        }
        unknown = related - CAPABILITY_BY_NAME.keys()
        assert not unknown, f"{capability.name} references unknown capabilities: {sorted(unknown)}"

    assert {capability.distribution for capability in CAPABILITIES} == {
        "aigp-agentic-harness",
        "aigp-agentic-harness-delivery",
    }
    runtime_metadata = tomllib.loads(
        (REPOSITORY_ROOT / "sdk/runtime/pyproject.toml").read_text(encoding="utf-8")
    )
    delivery_metadata = tomllib.loads(
        (REPOSITORY_ROOT / "sdk/delivery/pyproject.toml").read_text(encoding="utf-8")
    )
    assert runtime_metadata["project"]["name"] == "aigp-agentic-harness"
    assert delivery_metadata["project"]["name"] == "aigp-agentic-harness-delivery"


def test_harness_hard_dependency_graph_is_acyclic() -> None:
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(capability_name: str, path: tuple[str, ...]) -> None:
        if capability_name in visiting:
            raise AssertionError(
                "AIGP package dependency cycle: " + " -> ".join((*path, capability_name))
            )
        if capability_name in visited:
            return
        visiting.add(capability_name)
        capability = CAPABILITY_BY_NAME[capability_name]
        for dependency in capability.package_requires:
            visit(dependency, (*path, capability_name))
        visiting.remove(capability_name)
        visited.add(capability_name)

    for capability_name in CAPABILITY_BY_NAME:
        visit(capability_name, ())


def test_runtime_domains_do_not_import_delivery_packages() -> None:
    violations: list[str] = []

    for source_file in RUNTIME_SOURCE.rglob("*.py"):
        for line_number, import_root in _absolute_import_roots(source_file):
            if import_root == "agentic_harness_delivery":
                relative_path = source_file.relative_to(REPOSITORY_ROOT)
                violations.append(f"{relative_path}:{line_number} imports {import_root}")

    assert not violations, "Runtime-side AIGP packages import delivery:\n" + "\n".join(
        violations
    )


def test_testing_tooling_is_not_a_runtime_capability_or_dependency() -> None:
    assert "testing" not in CAPABILITY_BY_NAME
    assert all(
        capability.distribution != "aigp-agentic-harness-testing" for capability in CAPABILITIES
    )
    assert all(capability.import_name != "agentic_harness_testing" for capability in CAPABILITIES)

    violations: list[str] = []
    source_files = (*RUNTIME_SOURCE.rglob("*.py"), *DELIVERY_SOURCE.rglob("*.py"))
    for source_file in source_files:
        for line_number, import_root in _absolute_import_roots(source_file):
            if import_root == "agentic_harness_testing":
                relative_path = source_file.relative_to(REPOSITORY_ROOT)
                violations.append(f"{relative_path}:{line_number} imports agentic_harness_testing")

    assert not violations, (
        "Runtime AIGP packages must not depend on certification tooling:\n"
        + "\n".join(violations)
    )


def test_generated_infrastructure_reference_values_are_not_tracked() -> None:
    result = subprocess.run(
        ["git", "ls-files", "*infrastructure-references.yaml"],
        cwd=REPOSITORY_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode == 0:
        tracked = tuple(line for line in result.stdout.splitlines() if line)
    else:
        # AWS-native CI receives an immutable ``git archive`` source bundle, so
        # no .git directory exists there. Any matching file in that bundle was
        # necessarily source-controlled; generated build state is absent.
        tracked = tuple(
            path.relative_to(REPOSITORY_ROOT).as_posix()
            for path in REPOSITORY_ROOT.rglob("infrastructure-references.yaml")
            if ".venv" not in path.parts
        )

    assert not tracked, (
        "infrastructure-references.yaml is generated deployment state and must remain gitignored"
    )


def _assert_importable_from_workspace(tmp_path: Path, module_name: str, distribution: str) -> None:
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    result = subprocess.run(
        [sys.executable, "-I", "-c", f"import {module_name}; print({module_name}.__file__)"],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    imported_path = Path(result.stdout.strip()).resolve()
    expected_package_root = (REPOSITORY_ROOT / "sdk" / distribution / "src").resolve()
    assert imported_path.is_relative_to(expected_package_root)


@pytest.mark.parametrize(
    ("module_name", "distribution"),
    [
        *(
            (
                capability.import_name,
                "delivery" if capability.domain.value == "delivery" else "runtime",
            )
            for capability in CAPABILITIES
        ),
    ],
)
def test_reusable_package_is_importable_from_workspace(
    tmp_path: Path, module_name: str, distribution: str
) -> None:
    _assert_importable_from_workspace(tmp_path, module_name, distribution)


def test_inference_is_importable_from_workspace_package(tmp_path: Path) -> None:
    _assert_importable_from_workspace(tmp_path, "agentic_harness.execution.inference", "runtime")


def test_testing_is_importable_as_separate_workspace_tooling(tmp_path: Path) -> None:
    _assert_importable_from_workspace(tmp_path, "agentic_harness_testing", "testing")

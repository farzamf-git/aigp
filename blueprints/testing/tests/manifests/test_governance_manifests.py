"""Semantic certification tests for the Governance domain."""

from __future__ import annotations

import importlib
import json
from collections.abc import Callable
from pathlib import Path

from agentic_harness import CAPABILITIES
from agentic_harness_testing.catalog import FileManifestLoader
from agentic_harness_testing.contracts import RunnerKind, SideEffectClass
from agentic_harness_testing.planning import fingerprint_files

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
GOVERNANCE_CAPABILITIES = (
    "policies",
    "guardrails",
    "hitl",
    "evaluation",
    "health",
    "finops",
)
EXPECTED_EDGES = {
    "policies": {
        ("contracts", "policies"),
        ("identity", "policies"),
        ("observability", "policies"),
    },
    "guardrails": {
        ("config", "guardrails"),
        ("contracts", "guardrails"),
        ("observability", "guardrails"),
    },
    "hitl": {
        ("config", "hitl"),
        ("contracts", "hitl"),
        ("identity", "hitl"),
        ("policies", "hitl"),
        ("observability", "hitl"),
        ("durable", "hitl"),
    },
    "evaluation": {
        ("config", "evaluation"),
        ("contracts", "evaluation"),
        ("identity", "evaluation"),
        ("observability", "evaluation"),
        ("health", "evaluation"),
        ("finops", "evaluation"),
        ("inference", "evaluation"),
        ("routing", "evaluation"),
    },
    "health": {
        ("config", "health"),
        ("contracts", "health"),
        ("observability", "health"),
        ("registry", "health"),
        ("durable", "health"),
        ("finops", "health"),
    },
    "finops": {
        ("config", "finops"),
        ("contracts", "finops"),
        ("identity", "finops"),
        ("observability", "finops"),
    },
}


def _manifest_path(capability: str) -> Path:
    return (
        REPOSITORY_ROOT / "blueprints" / "governance" / capability / "certification" / "manifest.json"
    )


def _resolve_runner(reference: str) -> Callable[[], tuple[str, ...]]:
    module_name, attribute = reference.split(":", maxsplit=1)
    runner = getattr(importlib.import_module(module_name), attribute)
    assert callable(runner)
    return runner


def _stub_document(capability: object) -> dict[str, object]:
    name = str(getattr(capability, "name"))
    import_name = str(getattr(capability, "import_name"))
    distribution = str(getattr(capability, "distribution"))
    package_root = (
        "sdk/delivery/src"
        if distribution == "aigp-agentic-harness-delivery"
        else "sdk/runtime/src"
    )
    return {
        "capability": name,
        "owner": distribution,
        "catalog_ref": name,
        "fingerprint_paths": [f"{package_root}/{import_name.replace('.', '/')}/**"],
        "probes": [
            {
                "probe_id": f"{name}.catalog-stub",
                "title": f"{name} catalog presence",
                "owner": distribution,
                "phase": "catalog",
                "runner_kind": "adapter",
                "runner_ref": f"certification.catalog.{name}",
            }
        ],
    }


def _load_governance_with_catalog_stubs():
    documents = [
        json.loads(_manifest_path(capability).read_text(encoding="utf-8"))
        for capability in GOVERNANCE_CAPABILITIES
    ]
    documents.extend(
        _stub_document(capability)
        for capability in CAPABILITIES
        if capability.name not in GOVERNANCE_CAPABILITIES
    )
    return FileManifestLoader(
        catalog_owners={capability.name: capability.name for capability in CAPABILITIES}
    ).load_documents(documents)


def test_governance_manifests_load_against_the_canonical_catalog() -> None:
    catalog = _load_governance_with_catalog_stubs()
    loaded = {
        manifest.capability: manifest
        for manifest in catalog.manifests
        if manifest.capability in GOVERNANCE_CAPABILITIES
    }

    assert tuple(loaded) == tuple(sorted(GOVERNANCE_CAPABILITIES))
    assert set(loaded) == set(GOVERNANCE_CAPABILITIES)


def test_governance_probes_are_local_deterministic_and_adapter_owned() -> None:
    catalog = _load_governance_with_catalog_stubs()
    manifests = {
        manifest.capability: manifest
        for manifest in catalog.manifests
        if manifest.capability in GOVERNANCE_CAPABILITIES
    }

    for capability, manifest in manifests.items():
        phase_by_id = {probe.probe_id: probe.phase for probe in manifest.probes}
        assert phase_by_id[f"{capability}.local"] == "local"
        assert phase_by_id[f"{capability}.architecture"] == "architecture"
        assert phase_by_id[f"{capability}.contracts"] == "contracts"
        for probe in manifest.probes:
            assert probe.runner_kind is RunnerKind.ADAPTER
            assert probe.runner_ref.startswith(
                f"blueprints.governance.{capability}.certification.adapters:"
            )
            assert probe.side_effect is SideEffectClass.NONE
            assert probe.budget.provider_calls == 0
            assert probe.budget.aws_mutation_calls == 0
            assert probe.budget.model_calls == 0


def test_governance_runner_references_are_importable_shell_free_commands() -> None:
    shell_tokens = {";", "&&", "||", "|", ">", "<"}
    catalog = _load_governance_with_catalog_stubs()

    for manifest in catalog.manifests:
        if manifest.capability not in GOVERNANCE_CAPABILITIES:
            continue
        commands = {_resolve_runner(probe.runner_ref)() for probe in manifest.probes}
        assert len(commands) == 1
        for command in commands:
            assert command[:2] == ("uv", "run")
            assert command.count("pytest") == 1
            assert not shell_tokens.intersection(command)
            assert all("$" not in argument and "`" not in argument for argument in command)

            test_paths = command[command.index("-q") + 1 :]
            assert test_paths
            assert all((REPOSITORY_ROOT / path).is_file() for path in test_paths)


def test_governance_edges_are_declared_only_by_actual_consumers() -> None:
    catalog = _load_governance_with_catalog_stubs()
    manifests = {
        manifest.capability: manifest
        for manifest in catalog.manifests
        if manifest.capability in GOVERNANCE_CAPABILITIES
    }

    for capability, expected in EXPECTED_EDGES.items():
        actual = {
            (edge.provider, edge.consumer) for edge in manifests[capability].integration_edges
        }
        assert actual == expected
        assert all(edge.consumer == capability for edge in manifests[capability].integration_edges)


def test_governance_fingerprints_are_safe_nonempty_and_application_neutral() -> None:
    catalog = _load_governance_with_catalog_stubs()

    for manifest in catalog.manifests:
        if manifest.capability not in GOVERNANCE_CAPABILITIES:
            continue
        forbidden = "mort" + "gage"
        assert all(forbidden not in path.lower() for path in manifest.fingerprint_paths)
        assert len(fingerprint_files(REPOSITORY_ROOT, manifest.fingerprint_paths)) == 64
        serialized = _manifest_path(manifest.capability).read_text(encoding="utf-8").lower()
        assert forbidden not in serialized


def test_governance_runtime_packages_do_not_import_testing_engine() -> None:
    for capability in GOVERNANCE_CAPABILITIES:
        source_root = (
            REPOSITORY_ROOT
            / "sdk"
            / "runtime"
            / "src"
            / "agentic_harness"
            / "governance"
            / capability
        )
        for path in source_root.rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            assert "import agentic_harness_testing" not in source
            assert "from agentic_harness_testing" not in source

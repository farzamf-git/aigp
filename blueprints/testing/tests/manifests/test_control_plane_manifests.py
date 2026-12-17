"""Certification registration tests for the control-plane domain."""

from __future__ import annotations

import importlib
import json
from collections.abc import Callable
from pathlib import Path

from agentic_harness import CAPABILITIES, HarnessDomain
from agentic_harness_testing.catalog import FileManifestLoader
from agentic_harness_testing.contracts import RunnerKind

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
CONTROL_PLANE_CAPABILITIES = tuple(
    capability for capability in CAPABILITIES if capability.domain is HarnessDomain.CONTROL_PLANE
)
CONTROL_PLANE_MANIFESTS = tuple(
    REPOSITORY_ROOT / "blueprints" / capability.folder / "certification" / "manifest.json"
    for capability in CONTROL_PLANE_CAPABILITIES
)

EXPECTED_PROVIDERS = {
    "gateway": {"contracts", "identity", "observability", "policies"},
    "registry": {"contracts", "identity", "prompts"},
    "routing": {"contracts", "gateway", "observability", "policies", "registry"},
}
EXPECTED_CONTRACTS = {
    "gateway": {
        "agentic.contracts.component-contract@v1",
        "agentic.identity.authorization-request@v1",
        "agentic.observability.instrumentation@v1",
        "agentic.policies.gateway-governance-binding@v1",
    },
    "registry": {
        "agentic.contracts.safe-reference-and-evidence@v1",
        "agentic.identity.target-requirements@v1",
        "agentic.prompts.reference-catalog@v1",
    },
    "routing": {
        "agentic.contracts.inference-target@v1",
        "agentic.gateway.inference-target-definition@v1",
        "agentic.observability.journey-and-identity-evidence@v1",
        "agentic.policies.gateway-governance-binding@v1",
        "agentic.registry.model-target-manifest@v1",
    },
}


def _resolve_runner(reference: str) -> Callable[[], tuple[str, ...]]:
    module_name, attribute = reference.split(":", maxsplit=1)
    runner = getattr(importlib.import_module(module_name), attribute)
    assert callable(runner)
    return runner


def _documents() -> list[dict[str, object]]:
    return [json.loads(path.read_text(encoding="utf-8")) for path in CONTROL_PLANE_MANIFESTS]


def _provider_stub(capability: str) -> dict[str, object]:
    return {
        "capability": capability,
        "owner": f"agentic-{capability}",
        "catalog_ref": capability,
        "fingerprint_paths": [f"blueprints/{capability}/**"],
        "probes": [
            {
                "probe_id": f"test-provider.{capability}.local",
                "title": f"{capability} provider stub",
                "owner": f"agentic-{capability}",
                "phase": "local",
                "runner_kind": "adapter",
                "runner_ref": f"test-provider.{capability}.local",
            }
        ],
    }


def _load_control_plane_catalog():
    documents = _documents()
    control_names = {str(document["capability"]) for document in documents}
    provider_names = set().union(*EXPECTED_PROVIDERS.values()) - control_names
    return FileManifestLoader(
        catalog_owners={capability.name: capability.name for capability in CAPABILITIES}
    ).load_documents(
        [_provider_stub(capability) for capability in sorted(provider_names)] + documents
    )


def test_control_plane_catalog_has_exact_capabilities_and_valid_manifests() -> None:
    catalog = _load_control_plane_catalog()
    registered = {
        manifest.capability
        for manifest in catalog.manifests
        if manifest.capability in EXPECTED_PROVIDERS
    }

    assert registered == {"gateway", "registry", "routing"}
    assert registered == {capability.name for capability in CONTROL_PLANE_CAPABILITIES}


def test_control_plane_manifest_ownership_and_fingerprint_scope() -> None:
    documents = {str(document["capability"]): document for document in _documents()}

    for capability in CONTROL_PLANE_CAPABILITIES:
        document = documents[capability.name]
        ownership_path = f"blueprints/{capability.folder}/**"
        source_path = f"sdk/runtime/src/{capability.import_name.replace('.', '/')}/**"
        assert document["owner"] == capability.distribution
        assert document["catalog_ref"] == capability.name
        assert ownership_path in document["fingerprint_paths"]
        assert source_path in document["fingerprint_paths"]
        assert (REPOSITORY_ROOT / "blueprints" / capability.folder).is_dir()
        assert (
            REPOSITORY_ROOT
            / "sdk"
            / "runtime"
            / "src"
            / Path(*capability.import_name.split("."))
        ).is_dir()


def test_control_plane_registers_stable_local_architecture_contract_adapters() -> None:
    catalog = _load_control_plane_catalog()

    for manifest in catalog.manifests:
        if manifest.capability not in EXPECTED_PROVIDERS:
            continue
        prefix = f"control_plane.{manifest.capability}"
        expected_ids = {
            f"{prefix}.local",
            f"{prefix}.architecture",
            f"{prefix}.contracts",
        }
        assert {probe.probe_id for probe in manifest.probes} == expected_ids
        assert {probe.phase for probe in manifest.probes} == {
            "local",
            "architecture",
            "contracts",
        }
        assert all(probe.runner_kind is RunnerKind.ADAPTER for probe in manifest.probes)
        assert all(
            probe.runner_ref
            == (f"blueprints.control_plane.{manifest.capability}.certification.adapters:{probe.phase}")
            for probe in manifest.probes
        )
        assert all(probe.side_effect.value == "none" for probe in manifest.probes)
        assert all(probe.budget.model_calls == 0 for probe in manifest.probes)
        assert all(probe.budget.aws_mutation_calls == 0 for probe in manifest.probes)


def test_control_plane_runner_references_are_importable_shell_free_commands() -> None:
    shell_tokens = {";", "&&", "||", "|", ">", "<"}
    catalog = _load_control_plane_catalog()

    for manifest in catalog.manifests:
        if manifest.capability not in EXPECTED_PROVIDERS:
            continue
        for probe in manifest.probes:
            command = _resolve_runner(probe.runner_ref)()

            assert command[:2] == ("uv", "run")
            assert command.count("pytest") == 1
            assert not shell_tokens.intersection(command)
            assert all("$" not in argument and "`" not in argument for argument in command)

            test_paths = command[command.index("-q") + 1 :]
            assert test_paths
            assert all((REPOSITORY_ROOT / path).is_file() for path in test_paths)


def test_control_plane_edges_are_consumer_owned_and_match_real_public_seams() -> None:
    catalog = _load_control_plane_catalog()

    for manifest in catalog.manifests:
        if manifest.capability not in EXPECTED_PROVIDERS:
            continue
        assert {edge.provider for edge in manifest.integration_edges} == EXPECTED_PROVIDERS[
            manifest.capability
        ]
        assert {edge.contract for edge in manifest.integration_edges} == EXPECTED_CONTRACTS[
            manifest.capability
        ]
        assert all(edge.consumer == manifest.capability for edge in manifest.integration_edges)
        assert all(
            edge.probe_id == f"control_plane.{manifest.capability}.contracts"
            for edge in manifest.integration_edges
        )


def test_control_plane_manifests_are_application_neutral() -> None:
    forbidden = ("mort" + "gage", "app/", "configs/", "deploy/", "scripts/")

    for path in CONTROL_PLANE_MANIFESTS:
        content = path.read_text(encoding="utf-8").lower()
        assert not any(term in content for term in forbidden)


def test_control_plane_runtime_packages_do_not_import_testing_engine() -> None:
    for capability in CONTROL_PLANE_CAPABILITIES:
        source_root = REPOSITORY_ROOT / "blueprints" / capability.folder / "src"
        for path in source_root.rglob("*.py"):
            assert "agentic_harness_testing" not in path.read_text(encoding="utf-8")


def test_control_plane_docs_define_local_and_provider_live_evidence() -> None:
    for capability in CONTROL_PLANE_CAPABILITIES:
        root = REPOSITORY_ROOT / "blueprints" / capability.folder
        readme = (root / "README.md").read_text(encoding="utf-8")
        architecture = (root / "ARCHITECTURE.md").read_text(encoding="utf-8")
        boundaries = (root / "BOUNDARIES.md").read_text(encoding="utf-8")
        best_practices = (root / "BEST_PRACTICES.md").read_text(encoding="utf-8")

        assert "## Certification" in readme
        assert "Local evidence" in readme
        assert "Provider-live evidence" in readme
        assert "Certification boundary" in architecture
        assert "Certification ownership" in boundaries
        assert "Certification evidence" in best_practices

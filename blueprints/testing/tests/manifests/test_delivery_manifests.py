"""Delivery-domain capability registration tests."""

import importlib
from collections.abc import Callable
from pathlib import Path

from agentic_harness import CAPABILITIES, HarnessDomain
from agentic_harness_testing.contracts import RunnerKind, SideEffectClass
from agentic_harness_testing.integrations import load_harness_catalog

ROOT = Path(__file__).resolve().parents[4]
DELIVERY_CAPABILITIES = tuple(
    capability for capability in CAPABILITIES if capability.domain is HarnessDomain.DELIVERY
)
EXPECTED_EDGE_PROVIDERS = {
    "deployment": {"observability"},
    "iam": {"deployment", "identity", "observability", "policies"},
    "ci": {"evaluation", "observability"},
    "cd": {
        "ci",
        "deployment",
        "evaluation",
        "health",
        "identity",
        "observability",
        "policies",
    },
}


def _resolve_runner(reference: str) -> Callable[[], tuple[str, ...]]:
    module_name, attribute = reference.split(":", maxsplit=1)
    runner = getattr(importlib.import_module(module_name), attribute)
    assert callable(runner)
    return runner


def test_delivery_manifests_match_catalog_and_local_certification_standard() -> None:
    manifests = {
        manifest.capability: manifest
        for manifest in load_harness_catalog(ROOT).manifests
        if manifest.capability in {capability.name for capability in DELIVERY_CAPABILITIES}
    }

    assert set(manifests) == {capability.name for capability in DELIVERY_CAPABILITIES}
    for capability in DELIVERY_CAPABILITIES:
        manifest = manifests[capability.name]
        assert manifest.owner == capability.distribution
        assert manifest.catalog_ref == capability.name
        assert {"contracts", "architecture", "local"} <= {probe.phase for probe in manifest.probes}
        assert all(probe.runner_kind is RunnerKind.ADAPTER for probe in manifest.probes)
        assert all(
            probe.side_effect in {SideEffectClass.NONE, SideEffectClass.READ_ONLY}
            for probe in manifest.probes
        )
        assert {edge.provider for edge in manifest.integration_edges} == EXPECTED_EDGE_PROVIDERS[
            capability.name
        ]
        assert all(edge.consumer == capability.name for edge in manifest.integration_edges)


def test_delivery_runner_references_are_importable_shell_free_commands() -> None:
    shell_tokens = {";", "&&", "||", "|", ">", "<"}
    manifests = {
        manifest.capability: manifest
        for manifest in load_harness_catalog(ROOT).manifests
        if manifest.capability in {capability.name for capability in DELIVERY_CAPABILITIES}
    }

    for capability in DELIVERY_CAPABILITIES:
        commands = {
            _resolve_runner(probe.runner_ref)() for probe in manifests[capability.name].probes
        }
        assert len(commands) == 1
        for command in commands:
            assert command[:2] == ("uv", "run")
            assert command.count("pytest") == 1
            assert not shell_tokens.intersection(command)
            assert all("$" not in argument and "`" not in argument for argument in command)

            test_paths = command[command.index("-q") + 1 :]
            assert test_paths
            assert all((ROOT / path).is_file() for path in test_paths)


def test_delivery_documentation_links_certification_scope() -> None:
    for capability in DELIVERY_CAPABILITIES:
        root = ROOT / "blueprints" / capability.folder
        readme = (root / "README.md").read_text(encoding="utf-8").lower()
        architecture = (root / "ARCHITECTURE.md").read_text(encoding="utf-8").lower()
        boundaries = (root / "BOUNDARIES.md").read_text(encoding="utf-8").lower()

        assert "certification" in readme
        assert "certification manifest" in architecture
        assert "certification" in boundaries

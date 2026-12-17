"""Execution-domain capability registration tests."""

from __future__ import annotations

import importlib
import json
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from agentic_harness import CAPABILITY_BY_NAME
from agentic_harness_testing.catalog import FileManifestLoader
from agentic_harness_testing.contracts import CapabilityManifest, RunnerKind, SideEffectClass

ROOT = Path(__file__).resolve().parents[4]
EXECUTION_ROOT = ROOT / "blueprints" / "execution"
CAPABILITIES = (
    "agentcore_runtime",
    "inference",
    "orchestration",
    "durable",
    "memory",
    "rag",
    "cache",
)
EXTERNAL_EDGE_PROVIDERS = {
    "aws",
    "context",
    "contracts",
    "finops",
    "guardrails",
    "health",
    "identity",
    "observability",
    "policies",
    "prompts",
}
EXPECTED_EDGES = {
    "agentcore_runtime": {
        ("contracts", "agentic.contracts.execution@v1"),
        ("observability", "agentic.observability.propagation@v1"),
        ("health", "agentic.health.check@v1"),
    },
    "inference": {
        ("contracts", "agentic.contracts.inference@v1"),
        ("aws", "agentic.aws.client-factory@v1"),
        ("guardrails", "agentic.guardrails.llm@v1"),
        ("observability", "agentic.observability.instrumentation@v1"),
    },
    "orchestration": {
        ("contracts", "agentic.contracts.immutable-schema@v1"),
        ("finops", "agentic.orchestration.execution-usage@v1"),
        ("policies", "agentic.orchestration.policy-session@v1"),
    },
    "durable": {
        ("observability", "agentic.observability.journey-continuation@v1"),
    },
    "memory": {
        ("contracts", "agentic.contracts.immutable-schema@v1"),
        ("aws", "agentic.aws.client-factory@v1"),
    },
    "rag": {
        ("contracts", "agentic.contracts.knowledge@v1"),
        ("context", "agentic.context.retrieved-evidence@v1"),
        ("identity", "agentic.identity.authority@v1"),
        ("policies", "agentic.policies.authorization@v1"),
        ("guardrails", "agentic.guardrails.retrieved-content@v1"),
        ("observability", "agentic.observability.instrumentation@v1"),
    },
    "cache": {
        ("identity", "agentic.identity.context@v1"),
        ("contracts", "agentic.contracts.validation@v1"),
        ("observability", "agentic.observability.instrumentation@v1"),
        ("prompts", "agentic.prompts.reference@v1"),
    },
}


def _manifest_path(capability: str) -> Path:
    return EXECUTION_ROOT / capability / "certification" / "manifest.json"


def _load_manifest(capability: str) -> CapabilityManifest:
    return CapabilityManifest.model_validate_json(_manifest_path(capability).read_text())


def _resolve_runner(reference: str) -> Callable[[], tuple[str, ...]]:
    module_name, attribute = reference.split(":", maxsplit=1)
    runner = getattr(importlib.import_module(module_name), attribute)
    assert callable(runner)
    return runner


def _provider_stub(capability: str) -> dict[str, object]:
    return {
        "capability": capability,
        "owner": CAPABILITY_BY_NAME[capability].distribution,
        "catalog_ref": capability,
        "fingerprint_paths": [f"blueprints/{CAPABILITY_BY_NAME[capability].folder}/**"],
        "probes": [
            {
                "probe_id": f"{capability}.registration",
                "title": f"{capability} registration",
                "owner": CAPABILITY_BY_NAME[capability].distribution,
                "phase": "contracts",
                "runner_ref": f"registration:{capability}",
            }
        ],
    }


def test_execution_manifests_are_strict_canonical_and_consumer_neutral() -> None:
    for capability in CAPABILITIES:
        manifest = _load_manifest(capability)
        catalog = CAPABILITY_BY_NAME[capability]

        assert manifest.capability == catalog.name
        assert manifest.catalog_ref == catalog.name
        assert manifest.owner == catalog.distribution
        assert tuple(probe.phase for probe in manifest.probes) == (
            "contracts",
            "architecture",
            "local",
        )
        assert all(probe.owner == manifest.owner for probe in manifest.probes)
        assert all(probe.runner_kind is RunnerKind.ADAPTER for probe in manifest.probes)
        assert all(probe.side_effect is SideEffectClass.NONE for probe in manifest.probes)

        serialized = json.dumps(manifest.model_dump(mode="json")).lower()
        for forbidden in ("mort" + "gage", "configs/", "scripts/", "infra/", "app/"):
            assert forbidden not in serialized


def test_execution_fingerprint_paths_are_confined_and_exist() -> None:
    for capability in CAPABILITIES:
        manifest = _load_manifest(capability)
        catalog = CAPABILITY_BY_NAME[capability]
        source_root = f"sdk/runtime/src/{catalog.import_name.replace('.', '/')}/"
        for raw_path in manifest.fingerprint_paths:
            path = PurePosixPath(raw_path)
            assert not path.is_absolute()
            assert ".." not in path.parts
            assert raw_path.startswith(
                (
                    f"blueprints/execution/{capability}/",
                    source_root,
                    "tests/unit/agentic_",
                )
            )

            static_prefix = raw_path.split("*", maxsplit=1)[0].rstrip("/")
            assert (ROOT / static_prefix).exists(), raw_path


def test_execution_runner_references_are_importable_shell_free_commands() -> None:
    shell_tokens = {";", "&&", "||", "|", ">", "<"}
    for capability in CAPABILITIES:
        for probe in _load_manifest(capability).probes:
            command = _resolve_runner(probe.runner_ref)()

            assert command[:2] == ("uv", "run")
            assert command.count("pytest") == 1
            assert not shell_tokens.intersection(command)
            assert all("$" not in argument and "`" not in argument for argument in command)

            test_paths = command[command.index("-q") + 1 :]
            assert test_paths
            assert all((ROOT / path).is_file() for path in test_paths)


def test_execution_edges_are_consumer_owned_and_proven_by_local_registration() -> None:
    documents = [json.loads(_manifest_path(capability).read_text()) for capability in CAPABILITIES]
    documents.extend(_provider_stub(provider) for provider in sorted(EXTERNAL_EDGE_PROVIDERS))
    owners = {name: name for name in (*CAPABILITIES, *EXTERNAL_EDGE_PROVIDERS)}

    catalog = FileManifestLoader(catalog_owners=owners).load_documents(documents)
    loaded = {manifest.capability: manifest for manifest in catalog.manifests}

    for capability in CAPABILITIES:
        edges = loaded[capability].integration_edges
        assert {(edge.provider, edge.contract) for edge in edges} == EXPECTED_EDGES[capability]
        assert all(edge.consumer == capability for edge in edges)
        assert all(
            edge.probe_id in {probe.probe_id for probe in loaded[capability].probes}
            for edge in edges
        )


def test_execution_runtime_packages_do_not_depend_on_agentic_testing() -> None:
    for capability in CAPABILITIES:
        source_root = EXECUTION_ROOT / capability / "src"
        for source in source_root.rglob("*.py"):
            assert "agentic_harness_testing" not in source.read_text(), source

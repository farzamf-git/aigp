"""Tests for capability change impact and bounded live-canary planning."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from agentic_harness_testing.catalog import FileManifestLoader
from agentic_harness_testing.planning.errors import SelectionError
from agentic_harness_testing.planning.impact import CapabilityImpactPlanner, plan_change_impact


def _probe(
    probe_id: str,
    *,
    dependencies: tuple[str, ...] = (),
) -> dict[str, object]:
    return {
        "probe_id": probe_id,
        "title": probe_id,
        "owner": probe_id.split(".", maxsplit=1)[0],
        "phase": "local",
        "dependencies": list(dependencies),
        "runner_ref": f"tests:{probe_id}",
    }


def _manifest(
    capability: str,
    *,
    dependencies: tuple[str, ...] = (),
    fingerprint_paths: tuple[str, ...] | None = None,
    edge_providers: tuple[str, ...] = (),
    live_requirement: str | None = None,
    live_required: bool = True,
) -> dict[str, object]:
    probe_id = f"{capability}.local"
    return {
        "capability": capability,
        "owner": f"agentic-{capability}",
        "catalog_ref": capability,
        "fingerprint_paths": list(fingerprint_paths or (f"blueprints/{capability}/**",)),
        "probes": [_probe(probe_id, dependencies=dependencies)],
        "integration_edges": [
            {
                "edge_id": f"{capability}.{provider}.edge",
                "provider": provider,
                "consumer": capability,
                "contract": f"agentic.{provider}@v1",
                "probe_id": probe_id,
            }
            for provider in edge_providers
        ],
        "provider_live_requirements": (
            [
                {
                    "requirement_id": live_requirement,
                    "evidence_contract": "agentic.testing.provider-live-evidence@v1",
                    "description": f"Prove {capability} against its live provider.",
                    "required": live_required,
                }
            ]
            if live_requirement
            else []
        ),
    }


def _planner() -> CapabilityImpactPlanner:
    catalog = FileManifestLoader().load_documents(
        [
            _manifest("contracts", live_requirement="provider-live.contracts"),
            _manifest(
                "identity",
                dependencies=("contracts.local",),
                live_requirement="provider-live.identity",
            ),
            _manifest(
                "gateway",
                dependencies=("contracts.local",),
                edge_providers=("identity",),
                live_requirement="provider-live.gateway",
            ),
            _manifest(
                "audit",
                dependencies=("gateway.local",),
                live_requirement="provider-live.audit",
                live_required=False,
            ),
            _manifest("config", live_requirement="provider-live.config"),
            _manifest(
                "deployment",
                dependencies=("config.local",),
                live_requirement="provider-live.deployment",
            ),
            _manifest(
                "iam",
                dependencies=("deployment.local",),
                live_requirement="provider-live.iam",
            ),
            _manifest("isolated"),
        ]
    )
    return CapabilityImpactPlanner(
        catalog,
        capability_dependencies={
            "audit": ("gateway",),
            "config": (),
            "contracts": (),
            "deployment": ("config",),
            "gateway": ("contracts",),
            "iam": ("deployment",),
            "identity": ("contracts",),
            "isolated": (),
        },
    )


def test_direct_change_adds_dependency_and_integration_consumers() -> None:
    report = _planner().plan(("blueprints/identity/src/identity.py",))

    assert report.directly_affected_capabilities == ("identity",)
    assert report.dependent_consumer_capabilities == ("gateway", "audit")
    assert report.selected_capabilities == (
        "contracts",
        "identity",
        "gateway",
        "audit",
    )
    assert report.selected_probe_ids == (
        "contracts.local",
        "identity.local",
        "gateway.local",
        "audit.local",
    )


def test_live_canaries_are_bounded_to_affected_capabilities_not_prerequisites() -> None:
    report = _planner().plan(("blueprints/gateway/src/gateway.py",))

    assert report.selected_capabilities == (
        "contracts",
        "identity",
        "gateway",
        "audit",
    )
    assert report.live_canary_capabilities == ("gateway",)
    assert report.provider_live_requirement_ids == (
        "provider-live.gateway",
        "provider-live.audit",
    )
    assert report.required_provider_live_requirement_ids == ("provider-live.gateway",)
    assert report.live_canaries_required
    assert report.requires_live_canaries


def test_optional_provider_live_requirements_do_not_force_a_canary() -> None:
    report = _planner().plan(("blueprints/audit/consumer.py",))

    assert report.provider_live_requirement_ids == ("provider-live.audit",)
    assert report.required_provider_live_requirement_ids == ()
    assert report.live_canary_capabilities == ()
    assert not report.live_canaries_required


def test_shared_testing_engine_or_schema_change_selects_every_capability() -> None:
    planner = _planner()

    source = planner.plan(("sdk/testing/src/agentic_harness_testing/planning/planner.py",))
    schema = planner.plan(
        ("sdk/testing/src/agentic_harness_testing/schemas/certification-plan-v1.json",)
    )

    expected = {
        "audit",
        "config",
        "contracts",
        "deployment",
        "gateway",
        "iam",
        "identity",
        "isolated",
    }
    assert set(source.directly_affected_capabilities) == expected
    assert set(schema.directly_affected_capabilities) == expected
    assert source.dependent_consumer_capabilities == ()
    assert source.conservative_expansion_reasons == ("shared-testing-engine-or-schema",)


def test_unknown_infrastructure_path_fails_safe_to_config_deployment_and_iam() -> None:
    report = _planner().plan(("infra/generated/provider-bindings.yaml",))

    assert report.directly_affected_capabilities == (
        "config",
        "deployment",
        "iam",
    )
    assert report.dependent_consumer_capabilities == ()
    assert report.selected_capabilities == (
        "config",
        "deployment",
        "iam",
    )
    assert report.conservative_expansion_reasons == ("unknown-deployment-or-config-path",)


def test_unknown_unrelated_path_does_not_expand_the_plan() -> None:
    report = _planner().plan(("notes/review.txt",))

    assert report.directly_affected_capabilities == ()
    assert report.dependent_consumer_capabilities == ()
    assert report.selected_capabilities == ()
    assert report.selected_probe_ids == ()
    assert not report.live_canaries_required


def test_report_is_stable_deduplicated_content_addressed_and_immutable() -> None:
    planner = _planner()
    first = planner.plan(
        (
            "./blueprints/identity/src/identity.py",
            "blueprints/gateway/src/gateway.py",
            "blueprints/identity/src/identity.py",
        )
    )
    second = planner.analyze(
        (
            "blueprints/gateway/src/gateway.py",
            "blueprints/identity/src/identity.py",
        )
    )
    different = planner.plan(("blueprints/isolated/src/isolated.py",))

    assert first == second
    assert first.changed_paths == (
        "blueprints/gateway/src/gateway.py",
        "blueprints/identity/src/identity.py",
    )
    assert first.digest == second.digest
    assert first.digest != different.digest
    assert len(first.digest) == 64
    with pytest.raises(ValidationError):
        first.live_canaries_required = False


def test_convenience_function_returns_the_same_deterministic_report() -> None:
    planner = _planner()
    report = plan_change_impact(
        planner._catalog,  # noqa: SLF001 - fixture verifies the convenience API.
        capability_dependencies={
            "audit": ("gateway",),
            "config": (),
            "contracts": (),
            "deployment": ("config",),
            "gateway": ("contracts",),
            "iam": ("deployment",),
            "identity": ("contracts",),
            "isolated": (),
        },
        changed_paths=("blueprints/identity/src/identity.py",),
    )

    assert report == planner.plan(("blueprints/identity/src/identity.py",))


@pytest.mark.parametrize(
    "path",
    (
        "../outside.py",
        "/absolute/path.py",
        "",
        ".",
    ),
)
def test_changed_paths_must_be_safe_repository_relative_paths(path: str) -> None:
    with pytest.raises(ValueError, match="safe repository-relative"):
        _planner().plan((path,))


def test_capability_dependency_graph_must_exactly_match_catalog() -> None:
    catalog = FileManifestLoader().load_documents([_manifest("contracts")])

    with pytest.raises(SelectionError, match="exactly match"):
        CapabilityImpactPlanner(
            catalog,
            capability_dependencies={"contracts": (), "unknown": ()},
        )

"""Tests for deterministic profile and selector planning."""

from __future__ import annotations

import pytest

from agentic_harness_testing.catalog import FileManifestLoader
from agentic_harness_testing.contracts import PlanRequest
from agentic_harness_testing.planning import (
    DeterministicCertificationPlanner,
    ProfilePolicy,
    SelectionError,
)


def _probe(
    probe_id: str,
    *,
    phase: str = "local",
    dependencies: tuple[str, ...] = (),
    requirement: str = "required",
) -> dict[str, object]:
    return {
        "probe_id": probe_id,
        "title": probe_id,
        "owner": probe_id.split(".", maxsplit=1)[0],
        "phase": phase,
        "dependencies": list(dependencies),
        "requirement": requirement,
        "runner_ref": f"tests:{probe_id}",
    }


def _manifest(
    capability: str,
    probes: list[dict[str, object]],
    *,
    edges: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "capability": capability,
        "owner": f"agentic-{capability}",
        "catalog_ref": capability,
        "fingerprint_paths": [f"blueprints/{capability}/**"],
        "probes": probes,
        "integration_edges": edges or [],
    }


def _planner() -> DeterministicCertificationPlanner:
    catalog = FileManifestLoader().load_documents(
        [
            _manifest(
                "contracts",
                [
                    _probe("contracts.local"),
                    _probe("contracts.container", phase="container"),
                ],
            ),
            _manifest(
                "identity",
                [
                    _probe(
                        "identity.local",
                        dependencies=("contracts.local",),
                    ),
                    _probe(
                        "identity.optional",
                        dependencies=("identity.local",),
                        requirement="optional",
                    ),
                ],
            ),
            _manifest(
                "gateway",
                [
                    _probe(
                        "gateway.local",
                        dependencies=("identity.local",),
                    ),
                    _probe(
                        "gateway.identity.edge",
                        dependencies=("gateway.local",),
                        requirement="optional",
                    ),
                    _probe(
                        "gateway.live",
                        phase="live",
                        dependencies=("gateway.identity.edge",),
                    ),
                ],
                edges=[
                    {
                        "edge_id": "gateway.identity.authorization",
                        "provider": "identity",
                        "consumer": "gateway",
                        "contract": "agentic.identity.authority@v1",
                        "probe_id": "gateway.identity.edge",
                    }
                ],
            ),
        ]
    )
    return DeterministicCertificationPlanner(
        catalog,
        capability_dependencies={
            "contracts": (),
            "identity": ("contracts",),
            "gateway": ("identity",),
        },
    )


def test_capability_selection_adds_dependency_closure_and_required_edges() -> None:
    plan = _planner().plan(
        PlanRequest(request_id="request-1", profile="local"),
        capabilities=("gateway",),
    )

    assert tuple(probe.probe_id for probe in plan.probes) == (
        "contracts.local",
        "identity.local",
        "gateway.local",
        "gateway.identity.edge",
    )


def test_profile_selection_is_local_first_and_excludes_optional_probes() -> None:
    planner = _planner()

    local = planner.plan(PlanRequest(request_id="local", profile="local"))
    container = planner.plan(PlanRequest(request_id="container", profile="container"))
    full = planner.plan(PlanRequest(request_id="full", profile="full"))

    assert "contracts.container" not in {probe.probe_id for probe in local.probes}
    assert "contracts.container" in {probe.probe_id for probe in container.probes}
    assert "gateway.live" in {probe.probe_id for probe in full.probes}
    assert "identity.optional" not in {probe.probe_id for probe in full.probes}


def test_local_profile_includes_contract_architecture_and_integration_phases() -> None:
    catalog = FileManifestLoader().load_documents(
        [
            _manifest(
                "contracts",
                [
                    _probe("contracts.contracts", phase="contracts"),
                    _probe(
                        "contracts.architecture",
                        phase="architecture",
                        dependencies=("contracts.contracts",),
                    ),
                    _probe(
                        "contracts.local",
                        dependencies=("contracts.architecture",),
                    ),
                    _probe(
                        "contracts.integration",
                        phase="integration",
                        dependencies=("contracts.local",),
                    ),
                ],
            )
        ]
    )
    planner = DeterministicCertificationPlanner(
        catalog,
        capability_dependencies={"contracts": ()},
    )

    plan = planner.plan(PlanRequest(request_id="local", profile="local"))

    assert tuple(probe.probe_id for probe in plan.probes) == (
        "contracts.contracts",
        "contracts.architecture",
        "contracts.local",
        "contracts.integration",
    )


def test_explicit_probe_selection_remains_dependency_complete() -> None:
    plan = _planner().plan(
        PlanRequest(
            request_id="request-1",
            profile="full",
            selected_probe_ids=("gateway.live",),
        ),
        capabilities=("gateway",),
    )

    assert tuple(probe.probe_id for probe in plan.probes) == (
        "contracts.local",
        "identity.local",
        "gateway.local",
        "gateway.identity.edge",
        "gateway.live",
    )


def test_selected_probe_must_match_the_requested_profile() -> None:
    with pytest.raises(SelectionError, match="do not match profile"):
        _planner().plan(
            PlanRequest(
                request_id="request-1",
                profile="local",
                selected_probe_ids=("gateway.live",),
            )
        )


def test_explicit_selector_can_opt_into_an_optional_probe() -> None:
    plan = _planner().plan(
        PlanRequest(
            request_id="request-1",
            profile="local",
            selected_probe_ids=("identity.optional",),
        ),
        capabilities=("identity",),
    )

    assert tuple(probe.probe_id for probe in plan.probes) == (
        "contracts.local",
        "identity.local",
        "identity.optional",
    )


def test_custom_profile_can_include_optional_probes() -> None:
    base = _planner()
    catalog = base._catalog  # noqa: SLF001 - fixture reuse verifies constructor policy.
    planner = DeterministicCertificationPlanner(
        catalog,
        capability_dependencies={
            "contracts": (),
            "identity": ("contracts",),
            "gateway": ("identity",),
        },
        profiles={
            "diagnostic": ProfilePolicy(
                "diagnostic",
                include_phases=frozenset({"local"}),
                include_optional=True,
            )
        },
    )

    plan = planner.plan(PlanRequest(request_id="diagnostic", profile="diagnostic"))

    assert "identity.optional" in {probe.probe_id for probe in plan.probes}


def test_dependency_closure_cannot_cross_an_excluded_profile_phase() -> None:
    catalog = FileManifestLoader().load_documents(
        [
            _manifest(
                "gateway",
                [
                    _probe("gateway.live", phase="live"),
                    _probe(
                        "gateway.local",
                        dependencies=("gateway.live",),
                    ),
                ],
            )
        ]
    )
    planner = DeterministicCertificationPlanner(
        catalog,
        capability_dependencies={"gateway": ()},
    )

    with pytest.raises(SelectionError, match="crosses excluded phases"):
        planner.plan(PlanRequest(request_id="local", profile="local"))


def test_probe_dependencies_cannot_escape_capability_closure() -> None:
    catalog = FileManifestLoader().load_documents(
        [
            _manifest("contracts", [_probe("contracts.local")]),
            _manifest(
                "gateway",
                [
                    _probe(
                        "gateway.local",
                        dependencies=("contracts.local",),
                    )
                ],
            ),
        ]
    )
    planner = DeterministicCertificationPlanner(
        catalog,
        capability_dependencies={
            "contracts": (),
            "gateway": (),
        },
    )

    with pytest.raises(SelectionError, match="escapes the selected capability closure"):
        planner.plan(
            PlanRequest(request_id="gateway", profile="local"),
            capabilities=("gateway",),
        )


def test_plan_and_source_fingerprints_are_stable_and_input_sensitive() -> None:
    request = PlanRequest(request_id="request-1", profile="local")

    first = _planner().plan(request, capabilities=("gateway",))
    second = _planner().plan(request, capabilities=("gateway",))
    different = _planner().plan(
        PlanRequest(request_id="request-2", profile="local"),
        capabilities=("gateway",),
    )

    assert first == second
    assert first.digest == second.digest
    assert first.source_fingerprint == different.source_fingerprint
    assert first.digest != different.digest


def test_artifact_fingerprint_invalidates_only_the_source_plan() -> None:
    base = _planner()
    graph = {
        "contracts": (),
        "identity": ("contracts",),
        "gateway": ("identity",),
    }
    first = DeterministicCertificationPlanner(
        base._catalog,  # noqa: SLF001 - fixture reuse verifies source invalidation.
        capability_dependencies=graph,
        artifact_fingerprints={"gateway": "a" * 64},
    ).plan(PlanRequest(request_id="request-1", profile="local"))
    second = DeterministicCertificationPlanner(
        base._catalog,  # noqa: SLF001 - fixture reuse verifies source invalidation.
        capability_dependencies=graph,
        artifact_fingerprints={"gateway": "b" * 64},
    ).plan(PlanRequest(request_id="request-1", profile="local"))

    assert first.source_fingerprint != second.source_fingerprint
    assert first.digest != second.digest


def test_testing_engine_fingerprint_invalidates_stale_execution_evidence() -> None:
    base = _planner()
    graph = {
        "contracts": (),
        "identity": ("contracts",),
        "gateway": ("identity",),
    }
    first = DeterministicCertificationPlanner(
        base._catalog,  # noqa: SLF001 - fixture reuse verifies engine invalidation.
        capability_dependencies=graph,
        engine_fingerprint="a" * 64,
    ).plan(PlanRequest(request_id="request-1", profile="local"))
    second = DeterministicCertificationPlanner(
        base._catalog,  # noqa: SLF001 - fixture reuse verifies engine invalidation.
        capability_dependencies=graph,
        engine_fingerprint="b" * 64,
    ).plan(PlanRequest(request_id="request-1", profile="local"))

    assert first.source_fingerprint != second.source_fingerprint
    assert first.digest != second.digest


def test_graph_and_catalog_must_have_the_same_capabilities() -> None:
    catalog = FileManifestLoader().load_documents(
        [_manifest("contracts", [_probe("contracts.local")])]
    )

    with pytest.raises(SelectionError, match="exactly match"):
        DeterministicCertificationPlanner(
            catalog,
            capability_dependencies={"contracts": (), "unknown": ()},
        )
